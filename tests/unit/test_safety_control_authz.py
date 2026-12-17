from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select

from poc.security.application import SafetyControlApplication
from poc.security.authz import (
    AuthenticationDenied,
    AuthorizationDenied,
    Principal,
    Role,
    ServerAuthorizer,
)
from poc.security.control import InvalidRecovery, SafetyControl, control_audit
from poc.security.recovery import CheckEvidence, RecoveryCheck, RecoveryEvidence


def build_application(recovery_evidence=None) -> tuple[SafetyControlApplication, SafetyControl]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
    control.initialize()
    principals = {
        "admin": Principal("human-admin-01", Role.HUMAN_ADMIN, "credential-1"),
        "commander": Principal("commander-01", Role.COMMANDER, "credential-2"),
    }
    authorizer = ServerAuthorizer(lambda token: principals.get(token))
    return SafetyControlApplication(
        control, authorizer, recovery_evidence=recovery_evidence
    ), control


def _confirm(control, stopped):
    for service_id in ("executor", "scheduler"):
        control.acknowledge_stopped(service_id=service_id, fencing_token=stopped.fencing_token)


def _synthetic_evidence(token: int) -> RecoveryEvidence:
    now = datetime.now(UTC)
    return RecoveryEvidence(
        token,
        tuple(
            CheckEvidence(check, True, "a" * 64, now, now + timedelta(minutes=1))
            for check in RecoveryCheck
        ),
    )


def test_emergency_stop_uses_server_mapped_actor_not_request_claims() -> None:
    application, control = build_application()
    stopped = application.request_emergency_stop("commander", reason="synthetic incident")
    assert stopped.status == "STOPPING"
    assert stopped.actor == "commander-01"
    with pytest.raises(TypeError):
        application.request_emergency_stop(
            "commander",
            reason="forged actor",
            actor="human-admin-01",  # type: ignore[call-arg]
        )
    assert control.snapshot().actor == "commander-01"


def test_invalid_credential_cannot_change_safety_state() -> None:
    application, control = build_application()
    with pytest.raises(AuthenticationDenied):
        application.request_emergency_stop("unknown", reason="forged administrator")
    assert control.snapshot().fencing_token == 0


def test_commander_cannot_recover_and_admin_requires_explicit_confirmation() -> None:
    calls = []

    def provider(fence):
        calls.append(fence)
        return _synthetic_evidence(fence)

    application, control = build_application(provider)
    stopping = application.request_emergency_stop("commander", reason="stop")
    with pytest.raises(AuthorizationDenied):
        application.recover_global_run("commander", reason="resume", confirmed=True)
    with pytest.raises(InvalidRecovery, match="explicit human"):
        application.recover_global_run("admin", reason="resume", confirmed=False)
    with pytest.raises(InvalidRecovery, match="services"):
        application.recover_global_run("admin", reason="too early", confirmed=True)
    assert calls == []
    _confirm(control, stopping)
    with pytest.raises(TypeError):
        application.recover_global_run(
            "admin",
            reason="forged",
            confirmed=True,
            proof=_synthetic_evidence(stopping.fencing_token),
        )
    recovered = application.recover_global_run("admin", reason="checks passed", confirmed=True)
    assert recovered.status == "RUNNING"
    assert recovered.actor == "human-admin-01"
    assert calls == [stopping.fencing_token]


@pytest.mark.parametrize("provider", [None, lambda _fence: None])
def test_application_denies_recovery_without_independent_evidence(provider):
    application, control = build_application(provider)
    _confirm(control, control.snapshot())
    with pytest.raises(InvalidRecovery, match="independent recovery evidence"):
        application.recover_global_run("admin", reason="cannot self attest", confirmed=True)
    assert control.snapshot().status == "STOPPED"


def test_application_denies_proof_when_provider_times_out():
    def unavailable(_token):
        raise TimeoutError("provider timed out")

    application, control = build_application(unavailable)
    _confirm(control, control.snapshot())
    with pytest.raises(InvalidRecovery, match="provider is unavailable"):
        application.recover_global_run("admin", reason="not ready", confirmed=True)
    assert control.snapshot().status == "STOPPED"


def test_new_stop_in_the_provider_window_invalidates_old_proof():
    def new_stop(old_fence):
        newer = control.stop(actor="operator", reason="another incident")
        _confirm(control, newer)
        return _synthetic_evidence(old_fence)

    application, control = build_application(new_stop)
    _confirm(control, control.snapshot())
    with pytest.raises(InvalidRecovery, match="current stopped fence"):
        application.recover_global_run("admin", reason="old evidence", confirmed=True)
    assert (control.snapshot().status, control.snapshot().fencing_token) == ("STOPPED", 1)
    with control.engine.connect() as conn:
        assert (
            conn.execute(
                select(control_audit.c.operation).where(
                    control_audit.c.operation.in_(("RECOVERY_CHECK", "RECOVER"))
                )
            ).all()
            == []
        )


@pytest.mark.parametrize("change", ["revoke", "demote", "replace"])
def test_recovery_rechecks_same_authorized_principal_after_waiting_for_evidence(change):
    control = SafetyControl(
        create_engine("sqlite+pysqlite:///:memory:"), services=("executor", "scheduler"), local_fixture=True)
    control.initialize()
    current: Principal | None = Principal("synthetic-admin", Role.HUMAN_ADMIN, "current-credential")

    def evidence(fence):
        nonlocal current
        match change:
            case "revoke":
                current = None
            case "demote":
                current = Principal("synthetic-admin", Role.COMMANDER, "current-credential")
            case "replace":
                current = Principal("different-admin", Role.HUMAN_ADMIN, "other-credential")
        return _synthetic_evidence(fence)

    application = SafetyControlApplication(
        control, ServerAuthorizer(lambda _credential: current), recovery_evidence=evidence
    )
    _confirm(control, control.snapshot())
    stopped = control.snapshot()
    with pytest.raises((AuthenticationDenied, AuthorizationDenied)):
        application.recover_global_run("admin", reason="synthetic checks passed", confirmed=True)
    assert control.snapshot() == stopped
    with control.engine.connect() as conn:
        assert not conn.execute(
            select(control_audit).where(
                control_audit.c.operation.in_(("RECOVER", "RECOVERY_CHECK"))
            )
        ).all()
