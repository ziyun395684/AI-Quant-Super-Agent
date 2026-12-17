from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, select, text

from poc.security.control import (
    AuditIntegrityError,
    InvalidRecovery,
    InvalidStopAcknowledgement,
    OperationBlocked,
    SafetyControl,
    SafetyControlError,
    SafetyControlUnavailable,
    audit_chain,
    control_audit,
    control_state,
    required_services,
    service_stop_ack,
)


def build_control():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
    control.initialize()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE effects (id INTEGER PRIMARY KEY, value TEXT NOT NULL)"))
    return engine, control


def confirm_all_stopped(control, snapshot):
    for service_id in ("executor", "scheduler"):
        snapshot = control.acknowledge_stopped(
            service_id=service_id, fencing_token=snapshot.fencing_token
        )
    return snapshot


def test_audit_verifier_rejects_valid_prefix_missing_current_stop_confirmation():
    engine, control = build_control()
    stopped = confirm_all_stopped(control, control.snapshot())
    assert stopped.status == "STOPPED"
    assert control.verify_audit_chain()

    with engine.begin() as conn:
        audit_id = conn.execute(
            select(control_audit.c.audit_id).where(control_audit.c.operation == "STOP_COMPLETE")
        ).scalar_one()
        conn.execute(audit_chain.delete().where(audit_chain.c.audit_id == audit_id))
        conn.execute(control_audit.delete().where(control_audit.c.audit_id == audit_id))

    assert not control.verify_audit_chain()


def test_new_installation_fails_closed_and_restart_preserves_stopped_state():
    # Keep the isolated SQLite file under the project cache because the host's
    # default pytest temp directory is access-restricted in this environment.
    database = Path.cwd() / ".pytest_cache" / f"safety-control-{uuid4().hex}.sqlite3"
    try:
        engine = create_engine(f"sqlite+pysqlite:///{database}")
        control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
        control.initialize()
        first = control.snapshot()
        assert (first.status, first.fencing_token) == ("STOPPING", 0)
        assert control.pending_stop_services() == ("executor", "scheduler")
        first = confirm_all_stopped(control, first)
        assert first.status == "STOPPED"

        stopped = control.stop(actor="operator", reason="incident")
        assert stopped.status == "STOPPING"
        stopped = confirm_all_stopped(control, stopped)
        assert stopped.status == "STOPPED"
        engine.dispose()

        # A new engine instance models process restart against the same durable store.
        restarted_engine = create_engine(f"sqlite+pysqlite:///{database}")
        restarted_control = SafetyControl(
            restarted_engine, services=("executor", "scheduler"), local_fixture=True
        )
        restarted_control.initialize()
        after_restart = restarted_control.snapshot()
        assert (after_restart.status, after_restart.fencing_token) == ("STOPPED", 1)
        with restarted_engine.connect() as conn:
            audit = (
                conn.execute(
                    select(control_audit)
                    .join(audit_chain, control_audit.c.audit_id == audit_chain.c.audit_id)
                    .order_by(audit_chain.c.sequence)
                )
                .mappings()
                .all()
            )
        assert [item["operation"] for item in audit][-4:] == [
            "STOP_REQUEST",
            "STOP_ACK",
            "STOP_ACK",
            "STOP_COMPLETE",
        ]
        restarted_engine.dispose()
    finally:
        if database.exists():
            database.unlink()


def test_explicit_recovery_advances_fence_and_stale_tokens_are_denied():
    engine, control = build_control()
    initial = control.stop(actor="operator", reason="test stop")
    with pytest.raises(InvalidRecovery, match="services"):
        control.recover(actor="operator", reason="premature", human_confirmed=True)
    with pytest.raises(InvalidRecovery):
        control.recover(actor="operator", reason="not confirmed")
    initial = confirm_all_stopped(control, initial)

    running = control.recover(actor="operator", reason="checks complete", human_confirmed=True)
    assert (running.status, running.fencing_token) == ("RUNNING", initial.fencing_token + 1)

    with engine.begin() as conn:
        with pytest.raises(OperationBlocked):
            control.assert_allowed(conn, initial.fencing_token)
        control.assert_allowed(conn, running.fencing_token)
        conn.execute(text("INSERT INTO effects VALUES (1, 'allowed')"))

    stopped = confirm_all_stopped(control, control.stop(actor="operator", reason="second stop"))
    with engine.connect() as conn:
        audit = (
            conn.execute(
                select(control_audit)
                .join(audit_chain, control_audit.c.audit_id == audit_chain.c.audit_id)
                .order_by(audit_chain.c.sequence)
            )
            .mappings()
            .all()
        )
    assert [entry["operation"] for entry in audit[-5:]] == [
        "RECOVER",
        "STOP_REQUEST",
        "STOP_ACK",
        "STOP_ACK",
        "STOP_COMPLETE",
    ]
    assert audit[-5]["actor"] == "operator" and audit[-5]["reason"] == "checks complete"
    assert control.verify_audit_chain()

    with engine.begin() as conn:
        with pytest.raises(OperationBlocked):
            control.assert_allowed(conn, running.fencing_token)
        assert conn.execute(text("SELECT COUNT(*) FROM effects")).scalar_one() == 1
    assert stopped.fencing_token > running.fencing_token
    engine.dispose()


def test_guard_must_share_side_effect_transaction_and_fail_closed_if_uninitialized():
    engine, control = build_control()
    with engine.connect() as conn, pytest.raises(SafetyControlError, match="active transaction"):
        control.assert_allowed(conn, 0)
    with engine.begin() as conn, pytest.raises(OperationBlocked):
        control.assert_allowed(conn, 0)
    engine.dispose()

    uninitialized_engine = create_engine("sqlite+pysqlite:///:memory:")
    uninitialized_control = SafetyControl(
        uninitialized_engine, services=("executor",), local_fixture=True
    )
    with uninitialized_engine.begin() as conn, pytest.raises(SafetyControlUnavailable):
        uninitialized_control.assert_allowed(conn, 0)
    uninitialized_engine.dispose()


def test_control_requests_require_auditable_actor_and_reason():
    engine, control = build_control()
    with pytest.raises(ValueError):
        control.stop(actor=" ", reason="incident")
    with pytest.raises(ValueError):
        control.recover(actor="operator", reason=" ", human_confirmed=True)
    assert control.snapshot().status == "STOPPING"
    engine.dispose()


def test_audit_chain_detects_tampering_and_never_blocks_emergency_stop():
    engine, control = build_control()
    stopped = control.stop(actor="operator", reason="initial emergency stop")
    stopped = confirm_all_stopped(control, stopped)
    assert control.verify_audit_chain()

    with engine.begin() as conn:
        conn.execute(
            control_audit.update()
            .where(control_audit.c.fencing_token == stopped.fencing_token)
            .values(reason="tampered reason")
        )
    assert not control.verify_audit_chain()

    with pytest.raises(AuditIntegrityError):
        control.recover(actor="operator", reason="attempt after tamper", human_confirmed=True)
    assert control.snapshot().status == "STOPPED"

    # The emergency stop path must stay usable even when the audit integrity check fails.
    second_stop = control.stop(actor="operator", reason="repeat stop despite audit alert")
    assert second_stop.status == "STOPPING"
    assert control.pending_stop_services() == ("executor", "scheduler")
    assert second_stop.fencing_token > stopped.fencing_token
    assert not control.verify_audit_chain()
    engine.dispose()


def test_initialize_does_not_silently_rebuild_a_deleted_audit_chain():
    engine, control = build_control()
    control.stop(actor="operator", reason="seed auditable stop")
    with engine.begin() as conn:
        conn.execute(audit_chain.delete())

    with pytest.raises(AuditIntegrityError, match="records disappeared"):
        control.initialize()

    # A broken audit chain must not prevent an emergency stop from being recorded.
    repeated_stop = control.stop(actor="operator", reason="emergency stop remains available")
    assert repeated_stop.status == "STOPPING"
    assert not control.verify_audit_chain()
    engine.dispose()


def test_first_initialization_backfills_legacy_audit_and_normalizes_new_timestamp():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    control_audit.metadata.create_all(engine, tables=[control_state, control_audit])
    with engine.begin() as conn:
        conn.execute(
            insert(control_state).values(
                singleton_id="global",
                status="STOPPED",
                fencing_token=1,
                updated_at=datetime.now(UTC),
                actor="legacy-operator",
                reason="legacy stopped",
            )
        )
        conn.execute(
            insert(control_audit).values(
                audit_id=uuid4().hex,
                operation="STOP",
                fencing_token=1,
                created_at=datetime(2026, 12, 12, 12, 0, 0, 654321, tzinfo=UTC),
                actor="legacy-operator",
                reason="pre-chain audit entry",
            )
        )

    control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
    with pytest.raises(SafetyControlUnavailable, match="review explicit fenced migration"):
        control.initialize()
    control.initialize(migrate_legacy=True)
    assert (control.snapshot().status, control.snapshot().fencing_token) == ("STOPPING", 2)
    assert control.verify_audit_chain()

    control.stop(actor="operator", reason="normalized timestamp")
    with engine.connect() as conn:
        timestamp_rows = conn.execute(
            select(control_audit.c.reason, control_audit.c.created_at)
        ).all()
    timestamps = {reason: created_at for reason, created_at in timestamp_rows}
    assert timestamps["pre-chain audit entry"].microsecond == 654321
    assert timestamps["normalized timestamp"].microsecond == 0
    assert control.verify_audit_chain()
    engine.dispose()


@pytest.mark.parametrize(
    "services",
    [
        (),
        ("executor", "executor"),
        (1,),
        ("Executor",),
        ("",),
        (" executor",),
        ("a" * 129,),
        ("exécutör",),
    ],
)
def test_service_configuration_rejects_invalid_or_collation_sensitive_ids(services):
    with pytest.raises(ValueError):
        SafetyControl(None, services=services, local_fixture=True)


def test_service_config_rejects_a_single_string():
    with pytest.raises(TypeError):
        SafetyControl(None, services="executor", local_fixture=True)


def test_partial_round_persists_no_old_receipts_and_duplicates_do_not_audit_twice():
    engine, control = build_control()
    first = control.snapshot()
    partial = control.acknowledge_stopped(service_id="executor", fencing_token=first.fencing_token)
    assert partial.status == "STOPPING"
    restarted = SafetyControl(engine, services=("scheduler", "executor"), local_fixture=True)
    restarted.initialize()
    assert restarted.pending_stop_services() == ("scheduler",)
    assert restarted.acknowledge_stopped(service_id="executor", fencing_token=0) == partial
    for service_id, token in (
        ("unknown", 0),
        ("Executor", 0),
        ("scheduler", True),
        ("scheduler", 0.0),
        ("scheduler", "0"),
        ("scheduler", -1),
    ):
        with pytest.raises(InvalidStopAcknowledgement):
            restarted.acknowledge_stopped(service_id=service_id, fencing_token=token)
    with engine.connect() as conn:
        assert conn.execute(
            select(control_audit.c.actor).where(control_audit.c.operation == "STOP_ACK")
        ).scalars().all() == ["executor"]

    second = restarted.stop(actor="operator", reason="new emergency stop")
    assert second.fencing_token > first.fencing_token
    assert restarted.pending_stop_services() == ("executor", "scheduler")
    with pytest.raises(InvalidStopAcknowledgement):
        restarted.acknowledge_stopped(service_id="scheduler", fencing_token=first.fencing_token)
    final = confirm_all_stopped(restarted, second)
    assert final.status == "STOPPED"
    assert (
        restarted.acknowledge_stopped(service_id="executor", fencing_token=final.fencing_token)
        == final
    )
    assert restarted.verify_audit_chain()
    engine.dispose()


def test_missing_receipt_cannot_complete_or_be_regenerated_on_restart():
    engine, control = build_control()
    with engine.begin() as conn:
        conn.execute(service_stop_ack.delete().where(service_stop_ack.c.service_id == "scheduler"))
    with pytest.raises(SafetyControlUnavailable, match="stop round"):
        control.acknowledge_stopped(service_id="executor", fencing_token=0)
    with pytest.raises(SafetyControlUnavailable, match="stop round"):
        control.initialize()
    with pytest.raises(SafetyControlUnavailable, match="stop round"):
        control.pending_stop_services()
    assert control.snapshot().status == "STOPPING"
    with pytest.raises(InvalidRecovery):
        control.recover(actor="operator", reason="not ready", human_confirmed=True)
    # A new request starts an entirely new round, rather than repairing the old one.
    stopped = confirm_all_stopped(control, control.stop(actor="operator", reason="reissue stop"))
    assert stopped.status == "STOPPED"
    with engine.begin() as conn:
        conn.execute(
            service_stop_ack.delete().where(
                service_stop_ack.c.fencing_token == stopped.fencing_token,
                service_stop_ack.c.service_id == "scheduler",
            )
        )
    with pytest.raises(SafetyControlUnavailable, match="stop round"):
        control.snapshot()
    with pytest.raises(SafetyControlUnavailable, match="stop round"):
        control.recover(actor="operator", reason="missing confirmation", human_confirmed=True)
    engine.dispose()


def test_manifest_drift_closes_guard_before_emergency_stop_and_is_not_overwritten():
    engine, control = build_control()
    confirm_all_stopped(control, control.snapshot())
    running = control.recover(actor="operator", reason="ready", human_confirmed=True)
    misconfigured = SafetyControl(engine, services=("executor",), local_fixture=True)
    with pytest.raises(SafetyControlUnavailable, match="manifest"):
        misconfigured.initialize()
    with engine.begin() as conn, pytest.raises(SafetyControlUnavailable, match="manifest"):
        misconfigured.assert_allowed(conn, running.fencing_token)
    with engine.begin() as conn:
        conn.execute(required_services.delete())
    with pytest.raises(SafetyControlUnavailable, match="manifest is missing"):
        control.initialize(migrate_legacy=True)
    with engine.begin() as conn, pytest.raises(SafetyControlUnavailable, match="manifest"):
        control.assert_allowed(conn, running.fencing_token)
    with pytest.raises(SafetyControlUnavailable, match="manifest"):
        control.snapshot()
    emergency = control.stop(actor="operator", reason="manifest incident")
    assert emergency.status == "STOPPING" and emergency.fencing_token > running.fencing_token
    with pytest.raises(SafetyControlUnavailable, match="manifest"):
        control.acknowledge_stopped(service_id="executor", fencing_token=emergency.fencing_token)
    engine.dispose()


def test_running_rejects_missing_confirmation_evidence_and_boolean_fence():
    engine, control = build_control()
    confirm_all_stopped(control, control.snapshot())
    running = control.recover(actor="operator", reason="ready", human_confirmed=True)
    assert running.fencing_token == 1
    with engine.begin() as conn, pytest.raises(OperationBlocked, match="invalid fencing token"):
        control.assert_allowed(conn, True)
    with engine.begin() as conn:
        conn.execute(service_stop_ack.delete().where(service_stop_ack.c.service_id == "scheduler"))
    with engine.begin() as conn, pytest.raises(SafetyControlUnavailable, match="stop round"):
        control.assert_allowed(conn, running.fencing_token)
    engine.dispose()


def test_legacy_running_gate_cannot_allow_effects_and_migration_advances_fence():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    control_state.metadata.create_all(engine, tables=[control_state, control_audit, audit_chain])
    with engine.begin() as conn:
        conn.execute(
            insert(control_state).values(
                singleton_id="global",
                status="RUNNING",
                fencing_token=3,
                updated_at=datetime.now(UTC),
                actor="legacy-operator",
                reason="legacy recovery",
            )
        )
    control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
    with engine.begin() as conn, pytest.raises(SafetyControlUnavailable):
        control.assert_allowed(conn, 3)
    with pytest.raises(SafetyControlUnavailable, match="explicit fenced migration"):
        control.initialize()
    control.initialize(migrate_legacy=True)
    assert (control.snapshot().status, control.snapshot().fencing_token) == ("STOPPING", 4)
    assert control.pending_stop_services() == ("executor", "scheduler")
    assert control.verify_audit_chain()
    engine.dispose()


def test_missing_audit_evidence_blocks_running_fence_even_with_confirmations():
    engine, control = build_control()
    confirm_all_stopped(control, control.snapshot())
    running = control.recover(actor="operator", reason="ready", human_confirmed=True)
    with engine.begin() as conn:
        # Simulate both tables truncated in an ephemeral SQLite database.
        conn.execute(audit_chain.delete())
        conn.execute(control_audit.delete())
    with engine.begin() as conn, pytest.raises(AuditIntegrityError, match="valid recovery"):
        control.assert_allowed(conn, running.fencing_token)
    with pytest.raises(AuditIntegrityError, match="valid recovery"):
        control.initialize()
    emergency = control.stop(actor="operator", reason="audit incident")
    assert emergency.status == "STOPPING"
    assert not control.verify_audit_chain()
    with pytest.raises(AuditIntegrityError):
        control.acknowledge_stopped(service_id="executor", fencing_token=emergency.fencing_token)
    engine.dispose()


def test_sqlalchemy_logical_begin_does_not_allow_autocommit_authority():
    engine, control = build_control()
    confirm_all_stopped(control, control.snapshot())
    running = control.recover(actor="operator", reason="ready", human_confirmed=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn, conn.begin():
        assert conn.in_transaction()
        with pytest.raises(SafetyControlUnavailable, match="non-autocommit"):
            control.assert_allowed(conn, running.fencing_token)
    engine.dispose()
