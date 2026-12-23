"""T25: the real scheduler fence covers every durable simulation effect."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from sqlalchemy import URL, create_engine, event

from poc.replay.simulated_order_gate import SimulatedOrderRejected
from poc.replay.simulated_order_journal import SimulatedOrderConflict, SyntheticOrderIntent
from poc.security.control import (
    AuditIntegrityError,
    OperationBlocked,
    SafetyControl,
    SafetyControlUnavailable,
)

from .test_m02_order_mode_gate import build

INTENT = SyntheticOrderIntent("b" * 32, 2, "SYN_000001", "BUY", 1, 1010)
DIGEST = "d" * 64


@pytest.mark.parametrize("case", ["mode", "payload"])
def test_v33_t25_existing_gate_rejects_invalid_authority_or_order(tmp_path, case):
    engine, control, _, gate, fence = build(tmp_path)
    try:
        if case == "mode":
            with engine.begin() as txn:
                txn.exec_driver_sql("UPDATE safety_operation_mode SET mode='UNKNOWN'")
            with pytest.raises(SimulatedOrderRejected):
                gate.record(INTENT, fencing_token=fence)
        else:
            gate.record(INTENT, fencing_token=fence)
            with pytest.raises(SimulatedOrderConflict):
                gate._journal.transition(
                    replace(INTENT, side="SELL"),
                    "MATCHED",
                    fencing_token=fence,
                    evidence_digest=DIGEST,
                )
            assert gate._journal.lifecycle(INTENT)["status"] == "RECORDED"
        assert control.verify_audit_chain()
    finally:
        engine.dispose()


@pytest.fixture
def authority(tmp_path):
    db = tmp_path / "authority.db"
    engine = create_engine(URL.create("sqlite", database=str(db)))
    control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
    control.initialize()
    control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
    running = control.recover(actor="local", reason="offline", human_confirmed=True)
    try:
        yield db, control, running.fencing_token, tmp_path / "replay.db"
    finally:
        engine.dispose()


def _rows(path):
    with closing(sqlite3.connect(path)) as result:
        return result.execute(
            "SELECT ordinal, created_fence, status, evidence_digest, updated_fence "
            "FROM m02_synthetic_order_intent JOIN m02_synthetic_order_state "
            "USING(run_id, ordinal) ORDER BY ordinal"
        ).fetchall()


@pytest.mark.parametrize("begin", [None, "BEGIN", "BEGIN IMMEDIATE"])
def test_v33_t25_stock_gate_locks_source_until_result_commit(authority, begin):
    from poc.replay.stock_gate import StockGate

    source, control, fence, result = authority
    if begin:

        @event.listens_for(control.engine, "begin")
        def start(txn):
            txn.exec_driver_sql(begin)

    before = source.read_bytes()
    gate = StockGate(control.engine, result)
    try:
        assert gate.fence() == fence
        with gate.transaction(fence) as tx:
            assert tx.conn.in_transaction
            assert tx.record(INTENT).inserted
            assert not tx.record(INTENT).inserted
            with (
                closing(sqlite3.connect(source, timeout=0)) as stopper,
                pytest.raises(sqlite3.OperationalError, match="locked"),
            ):
                stopper.execute("BEGIN IMMEDIATE")
            tx.conn.execute("CREATE TABLE marker (tick INTEGER PRIMARY KEY)")
            tx.conn.execute("INSERT INTO marker VALUES (1)")
        with pytest.raises(RuntimeError, match="power loss"), gate.transaction(fence) as tx:
            assert tx.transition(INTENT, "MATCHED", evidence_digest=DIGEST)
            tx.conn.execute("INSERT INTO marker VALUES (2)")
            raise RuntimeError("power loss")
        assert _rows(result) == [(2, fence, "RECORDED", None, fence)]
        with gate.transaction(fence) as tx:
            assert tx.conn.execute("SELECT * FROM marker").fetchall() == [(1,)]
            assert tx.transition(INTENT, "MATCHED", evidence_digest=DIGEST)
            assert not tx.transition(INTENT, "MATCHED", evidence_digest=DIGEST)
        assert _rows(result) == [(2, fence, "MATCHED", DIGEST, fence)]
        with pytest.raises(SimulatedOrderConflict), gate.transaction(fence) as tx:
            tx.transition(replace(INTENT, side="SELL"), "MATCHED", evidence_digest=DIGEST)
    finally:
        gate.close()
    assert source.read_bytes() == before
    assert control.snapshot().status == "RUNNING"


def test_v33_t25_stop_recovery_rejects_reused_fence_even_for_pending_order(authority):
    from poc.replay.stock_gate import StockGate

    _, control, fence, result = authority
    with closing(StockGate(control.engine, result)) as gate, gate.transaction(fence) as tx:
        assert tx.record(INTENT).inserted
    stopping = control.stop(actor="local", reason="emergency")
    with closing(StockGate(control.engine, result)) as gate:
        with pytest.raises(OperationBlocked), gate.transaction(stopping.fencing_token) as tx:
            tx.record(replace(INTENT, ordinal=3))
        control.acknowledge_stopped(service_id="scheduler", fencing_token=stopping.fencing_token)
        with pytest.raises(OperationBlocked), gate.transaction(fence) as tx:
            tx.transition(INTENT, "MATCHED", evidence_digest=DIGEST)
        resumed = control.recover(actor="local", reason="confirmed", human_confirmed=True)
        with pytest.raises(OperationBlocked), gate.transaction(fence) as tx:
            tx.record(INTENT)
        assert _rows(result) == [(2, fence, "RECORDED", None, fence)]
        with gate.transaction(resumed.fencing_token) as tx:
            assert not tx.record(INTENT).inserted
            assert tx.transition(INTENT, "MATCHED", evidence_digest=DIGEST)
        assert _rows(result) == [(2, fence, "MATCHED", DIGEST, resumed.fencing_token)]


@pytest.mark.parametrize(
    "case, error",
    [
        ("approval", SimulatedOrderRejected),
        ("forged_mode", AuditIntegrityError),
        ("audit", AuditIntegrityError),
        ("manifest", SafetyControlUnavailable),
        ("bool", OperationBlocked),
    ],
)
def test_v33_t25_stock_control_denies_before_first_replay_write(authority, case, error):
    from poc.replay.stock_gate import StockGate

    source, control, fence, result = authority
    if case in ("approval", "forged_mode"):
        control.set_operation_mode("APPROVAL", actor="admin", reason="test", human_confirmed=True)
    fault = {
        "forged_mode": "UPDATE safety_operation_mode SET mode='GUIDED'",
        "audit": "DELETE FROM safety_control_audit_chain",
        "manifest": "DELETE FROM safety_required_service",
    }.get(case)
    if fault:
        with control.engine.begin() as txn:
            txn.exec_driver_sql(fault)
    before = source.read_bytes()
    with (
        closing(StockGate(control.engine, result)) as gate,
        pytest.raises(error),
        gate.transaction(True if case == "bool" else fence) as tx,
    ):
        tx.record(INTENT)
    assert not result.exists()
    assert before == source.read_bytes()


def test_v33_t25_stock_gate_separates_databases(authority):
    from poc.replay.stock_gate import StockGate

    source, control, _, _ = authority
    with pytest.raises(ValueError, match="separate"):
        StockGate(control.engine, source)


def test_v33_t25_guided_authority_rejects_conflicting_terminal_transition(authority):
    from poc.replay.stock_gate import StockGate

    _, control, fence, result = authority
    control.set_operation_mode("GUIDED", actor="admin", reason="test", human_confirmed=True)
    with closing(StockGate(control.engine, result)) as gate:
        with gate.transaction(fence) as tx:
            tx.record(INTENT)
            assert tx.transition(INTENT, "REJECTED", reason_code="SUSPENDED")
        with pytest.raises(SimulatedOrderConflict), gate.transaction(fence) as tx:
            tx.transition(INTENT, "MATCHED", evidence_digest=DIGEST)
    assert _rows(result) == [(2, fence, "REJECTED", None, fence)]
