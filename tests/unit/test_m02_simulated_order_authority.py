"""M02-V / AT11 / REP-10 slice: real isolated SQLite and existing SafetyControl."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event, current_thread

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

from poc.replay.simulated_order_journal import (
    SimulatedOrderConflict,
    SimulatedOrderJournal,
    SimulatedOrderUnavailable,
    SyntheticOrderIntent,
)
from poc.security.control import OperationBlocked, SafetyControl, SafetyControlUnavailable

_SERVICE = "synthetic-order-writer"
_INTENT = SyntheticOrderIntent("a" * 32, 1, "SYN_ALPHA", "BUY", 2, 15)


def _engine(path, *, sqlite_timeout=4):
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path)), connect_args={"timeout": sqlite_timeout}
    )

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def _rows(path):
    with sqlite3.connect(path) as conn:
        return conn.execute(
            "SELECT ordinal, quantity_lots, created_fence FROM m02_synthetic_order_intent "
            "ORDER BY ordinal"
        ).fetchall()


@pytest.fixture
def local_authority(tmp_path):
    path = tmp_path / "order-authority.sqlite3"
    engine = _engine(path)
    control = SafetyControl(engine, services=(_SERVICE,), local_fixture=True)
    journal = SimulatedOrderJournal(control)
    try:
        control.initialize()
        journal.initialize()
        control.acknowledge_stopped(
            service_id=_SERVICE, fencing_token=control.snapshot().fencing_token
        )
        running = control.recover(actor="local-test", reason="fixture start", human_confirmed=True)
        yield path, control, journal, running.fencing_token
    finally:
        engine.dispose()


def test_stop_and_recovery_keep_old_orders_and_block_new_old_epoch(local_authority):
    path, control, journal, fence = local_authority
    second = replace(_INTENT, ordinal=2)
    first = journal.record(_INTENT, fencing_token=fence)
    assert first.inserted and first.created_fence == fence
    assert journal.record(_INTENT, fencing_token=fence) == replace(first, inserted=False)
    with pytest.raises(SimulatedOrderConflict):
        journal.record(replace(_INTENT, quantity_lots=3), fencing_token=fence)

    stopping = control.stop(actor="local-test", reason="fixture stop")
    assert stopping.status == "STOPPING"
    # Current stop token is not an authorization, and duplicates are not a fallback.
    for input_fence, intent in (
        (fence, _INTENT),
        (fence, second),
        (stopping.fencing_token, second),
    ):
        with pytest.raises(OperationBlocked):
            journal.record(intent, fencing_token=input_fence)
    stopped = control.acknowledge_stopped(service_id=_SERVICE, fencing_token=stopping.fencing_token)
    assert stopped.status == "STOPPED"
    with pytest.raises(OperationBlocked):
        journal.record(second, fencing_token=stopped.fencing_token)
    assert _rows(path) == [(1, 2, fence)]

    resumed = control.recover(actor="local-test", reason="fixture resume", human_confirmed=True)
    with pytest.raises(OperationBlocked):
        journal.record(second, fencing_token=fence)
    assert journal.record(_INTENT, fencing_token=resumed.fencing_token) == replace(
        first, inserted=False
    )
    assert journal.record(second, fencing_token=resumed.fencing_token).inserted
    assert _rows(path) == [(1, 2, fence), (2, 2, resumed.fencing_token)]
    assert control.verify_audit_chain()


def test_order_and_stop_serialize_inside_the_authority_database(local_authority):
    path, control, journal, fence = local_authority
    with control.engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE order_stop_trace (seq INTEGER PRIMARY KEY, action TEXT)")
        conn.exec_driver_sql("""
            CREATE TRIGGER order_trace AFTER INSERT ON m02_synthetic_order_intent BEGIN
                INSERT INTO order_stop_trace(action) VALUES ('ORDER');
            END
        """)
        conn.exec_driver_sql("""
            CREATE TRIGGER stop_trace AFTER INSERT ON safety_control_audit
            WHEN NEW.operation = 'STOP_REQUEST' BEGIN
                INSERT INTO order_stop_trace(action) VALUES ('STOP');
            END
        """)
    inserted = Event()
    stop_attempted = Event()
    release = Event()

    def _after_execute(_conn, _cur, stmt, _params, _ctx, _multi):
        if stmt.startswith("INSERT INTO m02_synthetic_order_intent"):
            inserted.set()
            if not release.wait(5):
                raise AssertionError("test did not release the order transaction")

    def _before_execute(_conn, _cur, stmt, _params, _ctx, _multi):
        if stmt == "BEGIN IMMEDIATE" and current_thread().name.startswith("m02-stop"):
            stop_attempted.set()

    event.listen(control.engine, "before_cursor_execute", _before_execute)
    event.listen(control.engine, "after_cursor_execute", _after_execute)
    try:
        with (
            ThreadPoolExecutor(max_workers=1) as writer,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="m02-stop") as stopper,
        ):
            order = writer.submit(journal.record, _INTENT, fencing_token=fence)
            try:
                assert inserted.wait(3)
                stop = stopper.submit(control.stop, actor="local-test", reason="won't race order")
                assert stop_attempted.wait(3)
                assert not stop.done()
            finally:
                release.set()
            assert order.result(4).inserted
            assert stop.result(4).status == "STOPPING"
    finally:
        event.remove(control.engine, "after_cursor_execute", _after_execute)
        event.remove(control.engine, "before_cursor_execute", _before_execute)

    with pytest.raises(OperationBlocked):
        journal.record(replace(_INTENT, ordinal=2), fencing_token=fence)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT action FROM order_stop_trace ORDER BY seq").fetchall() == [
            ("ORDER",),
            ("STOP",),
        ]
    assert _rows(path) == [(1, 2, fence)]


def test_busy_authority_rejects_new_intent_even_while_running(local_authority):
    path, control, _, fence = local_authority
    engine = _engine(path, sqlite_timeout=0.1)
    other_control = SafetyControl(engine, services=(_SERVICE,), local_fixture=True)
    journal = SimulatedOrderJournal(other_control)
    try:
        with control.engine.begin(), pytest.raises(OperationalError, match="locked"):
            journal.record(_INTENT, fencing_token=fence)
    finally:
        engine.dispose()
    assert control.snapshot().status == "RUNNING"
    assert _rows(path) == []


def test_logical_transaction_without_physical_transaction_is_rejected(local_authority):
    path, control, _, fence = local_authority
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path)), isolation_level="AUTOCOMMIT"
    )
    try:
        journal = SimulatedOrderJournal(SafetyControl(engine, services=(_SERVICE,), local_fixture=True))
        with pytest.raises(SimulatedOrderUnavailable, match="physical authority transaction"):
            journal.record(_INTENT, fencing_token=fence)
    finally:
        engine.dispose()
    assert control.snapshot().status == "RUNNING"
    assert _rows(path) == []


def test_uninitialized_safety_store_does_not_allow_writes(tmp_path):
    path = tmp_path / "orders-without-authority.sqlite3"
    engine = _engine(path)
    try:
        journal = SimulatedOrderJournal(SafetyControl(engine, services=(_SERVICE,), local_fixture=True))
        journal.initialize()
        with pytest.raises(SafetyControlUnavailable):
            journal.record(_INTENT, fencing_token=1)
    finally:
        engine.dispose()
    assert _rows(path) == []


def test_order_lifecycle_requires_running_authority_and_is_terminal(local_authority):
    _, _control, journal, fence = local_authority
    journal.record(_INTENT, fencing_token=fence)
    assert journal.lifecycle(_INTENT)["status"] == "RECORDED"
    digest = "a" * 64
    assert journal.transition(_INTENT, "MATCHED", fencing_token=fence, evidence_digest=digest)
    assert not journal.transition(_INTENT, "MATCHED", fencing_token=fence, evidence_digest=digest)
    with pytest.raises(SimulatedOrderConflict, match="terminal"):
        journal.transition(_INTENT, "CANCELLED", fencing_token=fence, reason_code="USER_CANCELLED")
    assert journal.lifecycle(_INTENT)["evidence_digest"] == digest


def test_order_lifecycle_is_fenced_after_stop(local_authority):
    _, control, journal, fence = local_authority
    journal.record(_INTENT, fencing_token=fence)
    stopping = control.stop(actor="local-test", reason="block lifecycle")
    with pytest.raises(OperationBlocked):
        journal.transition(_INTENT, "CANCELLED", fencing_token=fence, reason_code="USER_CANCELLED")
    control.acknowledge_stopped(service_id=_SERVICE, fencing_token=stopping.fencing_token)
    assert journal.lifecycle(_INTENT)["status"] == "RECORDED"


def test_order_lifecycle_rejects_unbound_or_invalid_evidence(local_authority):
    _, _, journal, fence = local_authority
    with pytest.raises(SimulatedOrderUnavailable):
        journal.transition(_INTENT, "CANCELLED", fencing_token=fence, reason_code="USER_CANCELLED")
    journal.record(_INTENT, fencing_token=fence)
    with pytest.raises(ValueError, match="digest"):
        journal.transition(_INTENT, "MATCHED", fencing_token=fence, evidence_digest="bad")


@pytest.mark.parametrize("status,kwargs", [
    ("REJECTED", {"reason_code": "RISK_LIMIT"}),
    ("CANCELLED", {"reason_code": "OPERATOR_CANCEL"}),
])
def test_rejected_and_cancelled_orders_are_terminal(local_authority, status, kwargs):
    _, _, journal, fence = local_authority
    journal.record(_INTENT, fencing_token=fence)
    assert journal.transition(_INTENT, status, fencing_token=fence, **kwargs)
    assert journal.lifecycle(_INTENT)["status"] == status
    assert not journal.transition(_INTENT, status, fencing_token=fence, **kwargs)
    with pytest.raises(SimulatedOrderConflict, match="terminal"):
        journal.transition(_INTENT, "MATCHED", fencing_token=fence, evidence_digest="b" * 64)


def test_lifecycle_rejects_noncanonical_reason_and_unknown_status(local_authority):
    _, _, journal, fence = local_authority
    journal.record(_INTENT, fencing_token=fence)
    with pytest.raises(ValueError, match="canonical reason"):
        journal.transition(_INTENT, "REJECTED", fencing_token=fence, reason_code="risk limit")
    with pytest.raises(ValueError, match="terminal"):
        journal.transition(_INTENT, "SUBMITTED", fencing_token=fence)
