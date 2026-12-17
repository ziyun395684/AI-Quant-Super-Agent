from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select

from poc.security import control as control_module
from poc.security.application import SafetyControlApplication
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import InvalidRecovery, SafetyControl, audit_chain, control_audit
from poc.security.recovery import CheckEvidence, RecoveryCheck, RecoveryEvidence


def _synthetic_evidence(fence, now):
    return RecoveryEvidence(
        fence,
        tuple(
            CheckEvidence(check, True, "f" * 64, now, now + timedelta(minutes=1))
            for check in RecoveryCheck
        ),
    )


def test_mysql_audit_rejects_valid_prefix_without_current_stop_confirmation(
    retained_control_schema,
):
    engine = retained_control_schema
    control = SafetyControl(engine, services=("executor",), local_fixture=True)
    control.initialize()
    stopped = control.acknowledge_stopped(service_id="executor", fencing_token=0)
    assert stopped.status == "STOPPED"
    assert control.verify_audit_chain()

    with engine.begin() as conn:
        confirmation_id = conn.execute(
            select(control_audit.c.audit_id).where(control_audit.c.operation == "STOP_COMPLETE")
        ).scalar_one()
        conn.execute(audit_chain.delete().where(audit_chain.c.audit_id == confirmation_id))
        conn.execute(control_audit.delete().where(control_audit.c.audit_id == confirmation_id))

    assert not control.verify_audit_chain()


def test_mysql_verified_recovery_commits_state_and_both_audit_entries_atomically(
    retained_control_schema, monkeypatch
):
    engine = retained_control_schema
    exact_stop = datetime(2026, 1, 2, 3, 4, 5, 750000, tzinfo=UTC)
    monkeypatch.setattr(control_module, "_utc_now", lambda: exact_stop)
    control = SafetyControl(engine, services=("executor",), local_fixture=True)
    control.initialize()
    control.acknowledge_stopped(service_id="executor", fencing_token=0)
    principal = Principal("mysql-test-admin", Role.HUMAN_ADMIN, "synthetic")
    auth = ServerAuthorizer(lambda token: principal if token == "test-credential" else None)
    now = exact_stop + timedelta(milliseconds=100)
    monkeypatch.setattr(control_module, "_utc_now", lambda: now)
    observed = exact_stop + timedelta(milliseconds=50)
    stale = SafetyControlApplication(
        control, auth, recovery_evidence=lambda _: _synthetic_evidence(1, observed)
    )
    with pytest.raises(InvalidRecovery, match="current stopped fence"):
        stale.recover_global_run("test-credential", reason="stale", confirmed=True)

    before_stop = SafetyControlApplication(
        control,
        auth,
        recovery_evidence=lambda fence: _synthetic_evidence(
            fence, exact_stop - timedelta(microseconds=1)
        ),
    )
    with pytest.raises(InvalidRecovery, match="outside its valid time window"):
        before_stop.recover_global_run("test-credential", reason="too early", confirmed=True)

    application = SafetyControlApplication(
        control, auth, recovery_evidence=lambda fence: _synthetic_evidence(fence, observed)
    )

    def simulated_write_failure(conn, cursor, statement, params, context, executemany):
        compiled = context.compiled_parameters or ()
        if any(item.get("operation") == "RECOVER" for item in compiled):
            raise RuntimeError("synthetic failure before RECOVER is written")

    def evidence_rows():
        with engine.connect() as conn:
            return conn.execute(
                select(
                    control_audit.c.operation, control_audit.c.fencing_token, control_audit.c.reason
                )
                .join(audit_chain, control_audit.c.audit_id == audit_chain.c.audit_id)
                .order_by(audit_chain.c.sequence)
            ).all()

    event.listen(engine, "before_cursor_execute", simulated_write_failure)
    try:
        with pytest.raises(RuntimeError, match="synthetic failure"):
            application.recover_global_run(
                "test-credential", reason="rollback check", confirmed=True
            )
    finally:
        event.remove(engine, "before_cursor_execute", simulated_write_failure)
    # A failed promotion leaves the durable RECOVERING phase, never RUNNING.
    recovering = control.snapshot()
    assert (recovering.status, recovering.fencing_token) == ("RECOVERING", 1)
    assert control.pending_release_services() == ()
    assert [(row.operation, row.fencing_token) for row in evidence_rows()] == [
        ("STOP_REQUEST", 0),
        ("STOP_ACK", 0),
        ("STOP_COMPLETE", 0),
        ("RECOVERY_CHECK", 1),
        ("RECOVER_RELEASE", 1),
    ]
    assert control.verify_audit_chain()

    running = application.recover_global_run(
        "test-credential", reason="checks complete", confirmed=True
    )
    assert (running.status, running.fencing_token) == ("RUNNING", 1)
    rows = evidence_rows()
    check = next(row for row in rows if row.operation == "RECOVERY_CHECK")
    assert check.fencing_token == 1
    assert check.reason.startswith("independent evidence sha256:")
    assert not check.reason.endswith("f" * 64)
    resume = rows[-1]
    assert (resume.operation, resume.fencing_token) == ("RECOVER", 1)
    assert control.verify_audit_chain()
    with engine.begin() as conn:
        control.assert_allowed(conn, running.fencing_token)
