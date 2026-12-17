"""M02-A phased recovery: durable RECOVERING phase, fenced releases, abort path."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.engine import Engine

from poc.security.application import SafetyControlApplication
from poc.security.authz import (
    Principal,
    Role,
    ServerAuthorizer,
)
from poc.security.control import (
    AuditIntegrityError,
    InvalidRecovery,
    OperationBlocked,
    SafetyControl,
    audit_chain,
    control_audit,
)
from poc.security.recovery import CheckEvidence, RecoveryCheck, RecoveryEvidence

SERVICES = ("executor", "scheduler")


def build_control(database: Path | None = None) -> tuple[Engine, SafetyControl]:
    engine = (
        create_engine(f"sqlite+pysqlite:///{database}")
        if database is not None
        else create_engine("sqlite+pysqlite:///:memory:")
    )
    control = SafetyControl(engine, services=SERVICES, local_fixture=True)
    control.initialize()
    with engine.begin() as conn:
        conn.execute(
            text("CREATE TABLE IF NOT EXISTS effects (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        )
    return engine, control


def confirm_all_stopped(control: SafetyControl, snapshot):
    for service_id in SERVICES:
        snapshot = control.acknowledge_stopped(
            service_id=service_id, fencing_token=snapshot.fencing_token
        )
    return snapshot


def stopped_control(engine: Engine, control: SafetyControl):
    return confirm_all_stopped(control, control.stop(actor="operator", reason="incident"))


def proof_for(fence: int) -> RecoveryEvidence:
    now = datetime.now(UTC)
    return RecoveryEvidence(
        fence,
        tuple(
            CheckEvidence(check, True, "a" * 64, now, now + timedelta(minutes=5))
            for check in RecoveryCheck
        ),
    )


def test_begin_persists_recovering_and_denies_effects():
    engine, control = build_control()
    stopped = stopped_control(engine, control)
    recovering = control.begin_recovery(
        actor="operator", reason="checks passed", human_confirmed=True, proof=None
    )
    assert (recovering.status, recovering.fencing_token) == (
        "RECOVERING",
        stopped.fencing_token + 1,
    )
    assert control.snapshot().status == "RECOVERING"
    assert control.pending_release_services() == SERVICES
    assert control.pending_stop_services() == ()

    with engine.begin() as conn, pytest.raises(OperationBlocked):
        control.assert_allowed(conn, recovering.fencing_token)
    with engine.begin() as conn, pytest.raises(OperationBlocked):
        control.assert_allowed(conn, stopped.fencing_token)
    # Effects table stays empty: the recovering gate is closed, not merely reported.
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM effects")).scalar_one() == 0


def test_finalize_requires_every_fenced_release():
    engine, control = build_control()
    stopped = stopped_control(engine, control)
    recovering = control.begin_recovery(
        actor="operator", reason="checks passed", human_confirmed=True, proof=None
    )

    with pytest.raises(InvalidRecovery, match="confirm release"):
        control.finalize_recovery(actor="operator", reason="too early")
    with pytest.raises(InvalidRecovery, match="recovery round"):
        control.confirm_released(service_id="executor", fencing_token=stopped.fencing_token)
    with pytest.raises(InvalidRecovery, match="required service"):
        control.confirm_released(service_id="unknown", fencing_token=recovering.fencing_token)

    control.confirm_released(service_id="executor", fencing_token=recovering.fencing_token)
    control.confirm_released(service_id="executor", fencing_token=recovering.fencing_token)
    assert control.pending_release_services() == ("scheduler",)
    with pytest.raises(InvalidRecovery, match="confirm release"):
        control.finalize_recovery(actor="operator", reason="still partial")

    control.confirm_released(service_id="scheduler", fencing_token=recovering.fencing_token)
    running = control.finalize_recovery(actor="operator", reason="released")
    assert (running.status, running.fencing_token) == ("RUNNING", recovering.fencing_token)
    assert control.pending_stop_services() == ()

    with engine.begin() as conn:
        control.assert_allowed(conn, running.fencing_token)
        with pytest.raises(OperationBlocked):
            control.assert_allowed(conn, stopped.fencing_token)


def test_restart_keeps_recovering_phase_and_pending_releases():
    database = Path.cwd() / ".pytest_cache" / f"phased-recovery-{uuid4().hex}.sqlite3"
    try:
        engine, control = build_control(database)
        stopped_control(engine, control)
        recovering = control.begin_recovery(
            actor="operator", reason="checks passed", human_confirmed=True, proof=None
        )
        control.confirm_released(service_id="executor", fencing_token=recovering.fencing_token)
        engine.dispose()

        restarted_engine, restarted = build_control(database)
        resumed = restarted.snapshot()
        assert (resumed.status, resumed.fencing_token) == ("RECOVERING", recovering.fencing_token)
        assert restarted.pending_release_services() == ("scheduler",)
        restarted.confirm_released(service_id="scheduler", fencing_token=resumed.fencing_token)
        running = restarted.finalize_recovery(actor="operator", reason="released after restart")
        assert running.status == "RUNNING"
        restarted_engine.dispose()
    finally:
        try:
            database.unlink(missing_ok=True)
        except PermissionError:  # Windows may hold the handle until the pool closes
            pass


def test_abort_recovery_requires_fresh_stop_and_rejects_old_evidence():
    engine, control = build_control()
    stopped = stopped_control(engine, control)
    proof = proof_for(stopped.fencing_token)
    recovering = control.begin_recovery(
        actor="operator", reason="checks passed", human_confirmed=True, proof=proof
    )
    assert recovering.fencing_token == stopped.fencing_token + 1

    aborting = control.abort_recovery(actor="operator", reason="checkpoint mismatch")
    assert (aborting.status, aborting.fencing_token) == (
        "STOPPING",
        recovering.fencing_token + 1,
    )
    assert control.pending_stop_services() == SERVICES
    with pytest.raises(InvalidRecovery, match="no recovery in progress"):
        control.abort_recovery(actor="operator", reason="twice")
    # Stale releases from the abandoned round cannot release the new round.
    with pytest.raises(InvalidRecovery, match="recovery round"):
        control.confirm_released(service_id="executor", fencing_token=recovering.fencing_token)

    stopped_again = confirm_all_stopped(control, aborting)
    with pytest.raises(InvalidRecovery, match="stopped fence"):
        control.begin_recovery(actor="operator", reason="reuse", human_confirmed=True, proof=proof)
    fresh = control.begin_recovery(
        actor="operator",
        reason="fresh evidence",
        human_confirmed=True,
        proof=proof_for(stopped_again.fencing_token),
    )
    assert fresh.status == "RECOVERING"


def test_tampered_recovery_audit_blocks_promotion():
    engine, control = build_control()
    stopped_control(engine, control)
    recovering = control.begin_recovery(
        actor="operator", reason="checks passed", human_confirmed=True, proof=None
    )
    for service_id in SERVICES:
        control.confirm_released(service_id=service_id, fencing_token=recovering.fencing_token)

    with engine.begin() as conn:
        audit_id = conn.execute(
            select(control_audit.c.audit_id).where(control_audit.c.operation == "RECOVERY_CHECK")
        ).scalar_one()
        conn.execute(
            update(control_audit)
            .where(control_audit.c.audit_id == audit_id)
            .values(reason="rewritten evidence")
        )
    assert not control.verify_audit_chain()
    with pytest.raises(AuditIntegrityError, match="valid audit evidence"):
        control.finalize_recovery(actor="operator", reason="tampered")
    with engine.connect() as conn:
        assert conn.execute(select(audit_chain.c.sequence).limit(1)).first() is not None


def test_application_recovery_records_every_service_release():
    engine, control = build_control()
    admin = Principal("human-admin-01", Role.HUMAN_ADMIN, "admin-credential")
    authorizer = ServerAuthorizer(lambda token: admin if token == admin.credential_id else None)
    application = SafetyControlApplication(control, authorizer, recovery_evidence=proof_for)

    confirm_all_stopped(
        control, application.request_emergency_stop(admin.credential_id, reason="stop")
    )
    running = application.recover_global_run(
        admin.credential_id, reason="checks passed", confirmed=True
    )
    assert running.status == "RUNNING"
    with engine.connect() as conn:
        operations = (
            conn.execute(
                select(control_audit.c.operation)
                .join(audit_chain, control_audit.c.audit_id == audit_chain.c.audit_id)
                .order_by(audit_chain.c.sequence)
            )
            .scalars()
            .all()
        )
    assert operations[-4:] == [
        "RECOVERY_CHECK",
        "RECOVER_RELEASE",
        "RECOVER_RELEASE",
        "RECOVER",
    ]
