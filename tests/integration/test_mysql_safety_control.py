from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import sleep

import pytest
from sqlalchemy import Column, MetaData, String, Table, func, select

from poc.security.control import (
    InvalidRecovery,
    InvalidStopAcknowledgement,
    OperationBlocked,
    SafetyControl,
    SafetyControlUnavailable,
    audit_chain,
    control_audit,
    control_state,
)

SERVICES = ("exec-simulator", "exec_scheduler")

effects = Table(
    "aqs_safety_effects",
    MetaData(),
    Column("effect_id", String(64), primary_key=True),
    Column("fencing_token", String(32), nullable=False),
)


def _start_running(engine):
    control = SafetyControl(engine, services=SERVICES, local_fixture=True)
    control.initialize()
    initial = control.snapshot()
    for service in SERVICES:
        control.acknowledge_stopped(service_id=service, fencing_token=initial.fencing_token)
    running = control.recover(
        actor="mysql-integration", reason="explicit integration test recovery", human_confirmed=True
    )
    return control, running


def test_mysql_stop_waits_for_inflight_effect_and_blocks_stale_fence(
    retained_control_schema, unique_prefix
):
    engine = retained_control_schema
    control, running = _start_running(engine)
    effects.metadata.create_all(engine, tables=[effects])

    effect_id = f"{unique_prefix}-committed-before-stop"
    transaction_locked = Event()
    release_transaction = Event()
    stop_started = Event()

    def protected_effect():
        with engine.begin() as conn:
            control.assert_allowed(conn, running.fencing_token)
            transaction_locked.set()
            if not release_transaction.wait(timeout=10):
                raise TimeoutError("test did not release protected transaction")
            conn.execute(
                effects.insert().values(
                    effect_id=effect_id, fencing_token=str(running.fencing_token)
                )
            )

    def stop_control():
        stop_started.set()
        return control.stop(actor="mysql-integration", reason="concurrent emergency stop")

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            effect_future = pool.submit(protected_effect)
            assert transaction_locked.wait(timeout=5)
            stop_future = pool.submit(stop_control)
            assert stop_started.wait(timeout=5)
            sleep(0.4)
            assert not stop_future.done(), (
                "stop returned while a protected transaction held the fence"
            )
            release_transaction.set()
            effect_future.result(timeout=10)
            stopped = stop_future.result(timeout=10)
    finally:
        release_transaction.set()

    assert stopped.status == "STOPPING"
    assert stopped.fencing_token > running.fencing_token
    assert control.verify_audit_chain()
    with pytest.raises(OperationBlocked), engine.begin() as conn:
        control.assert_allowed(conn, running.fencing_token)
        conn.execute(
            effects.insert().values(
                effect_id=f"{unique_prefix}-forbidden-after-stop",
                fencing_token=str(running.fencing_token),
            )
        )
    with engine.connect() as conn:
        count = conn.execute(
            select(func.count()).select_from(effects).where(effects.c.effect_id == effect_id)
        ).scalar_one()
        forbidden_count = conn.execute(
            select(func.count())
            .select_from(effects)
            .where(effects.c.effect_id == f"{unique_prefix}-forbidden-after-stop")
        ).scalar_one()
    assert count == 1
    assert forbidden_count == 0


def test_mysql_stop_round_blocks_prefetched_guard_and_merges_concurrent_receipts(
    retained_control_schema,
):
    engine = retained_control_schema
    control, running = _start_running(engine)
    with engine.begin() as worker_tx:
        # Establish a REPEATABLE READ snapshot before committing STOP elsewhere.
        assert worker_tx.execute(select(control_state.c.status)).scalar_one() == "RUNNING"
        old = control.stop(actor="mysql-integration", reason="first request")
        current = control.stop(actor="mysql-integration", reason="refresh request")
        assert worker_tx.execute(select(control_state.c.status)).scalar_one() == "RUNNING"
        with pytest.raises(OperationBlocked):
            control.assert_allowed(worker_tx, running.fencing_token)

    assert current.status == "STOPPING" and current.fencing_token > old.fencing_token
    with pytest.raises(InvalidStopAcknowledgement):
        control.acknowledge_stopped(service_id=SERVICES[0], fencing_token=old.fencing_token)
    with pytest.raises(InvalidStopAcknowledgement):
        control.acknowledge_stopped(
            service_id=SERVICES[0].upper(), fencing_token=current.fencing_token
        )
    with pytest.raises(InvalidRecovery):
        control.recover(actor="mysql-integration", reason="premature", human_confirmed=True)
    assert control.pending_stop_services() == SERVICES

    contenders = (SERVICES[0], SERVICES[1], SERVICES[0])
    start_together = Barrier(len(contenders))

    def acknowledge(service):
        start_together.wait(timeout=5)
        return control.acknowledge_stopped(service_id=service, fencing_token=current.fencing_token)

    with ThreadPoolExecutor(max_workers=len(contenders)) as pool:
        results = [
            job.result(timeout=10) for job in [pool.submit(acknowledge, s) for s in contenders]
        ]
    assert any(result.status == "STOPPED" for result in results)
    restarted = SafetyControl(engine, services=reversed(SERVICES), local_fixture=True)
    restarted.initialize()
    assert restarted.snapshot().status == "STOPPED"
    assert restarted.pending_stop_services() == ()
    with engine.connect() as conn:
        actions = conn.execute(
            select(control_audit.c.operation, control_audit.c.actor)
            .join(audit_chain, control_audit.c.audit_id == audit_chain.c.audit_id)
            .where(control_audit.c.fencing_token == current.fencing_token)
            .order_by(audit_chain.c.sequence)
        ).all()
    assert [op for op, _ in actions] == ["STOP_REQUEST", "STOP_ACK", "STOP_ACK", "STOP_COMPLETE"]
    assert {actor for op, actor in actions if op == "STOP_ACK"} == set(SERVICES)
    assert restarted.verify_audit_chain()
    resumed = restarted.recover(
        actor="mysql-integration", reason="all confirmed", human_confirmed=True
    )
    with engine.begin() as conn:
        restarted.assert_allowed(conn, resumed.fencing_token)


def test_mysql_guard_denies_autocommit_and_lost_authority_before_effect(retained_control_schema):
    engine = retained_control_schema
    control, running = _start_running(engine)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn, conn.begin():
        assert conn.in_transaction()
        with pytest.raises(SafetyControlUnavailable, match="non-autocommit"):
            control.assert_allowed(conn, running.fencing_token)

    with (
        pytest.raises(SafetyControlUnavailable, match="cannot be read"),
        engine.connect() as conn,
        conn.begin(),
    ):
        # Break just this transaction's actual DBAPI connection; no server outage.
        assert conn.execute(select(control_state.c.status)).scalar_one() == "RUNNING"
        conn.invalidate()
        control.assert_allowed(conn, running.fencing_token)
    assert control.snapshot().status == "RUNNING"
