from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select

from poc.security.application import SafetyControlApplication
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import (
    SafetyControl,
    SafetyControlUnavailable,
    control_audit,
)
from poc.security.recovery import CheckEvidence, RecoveryCheck, RecoveryEvidence

SERVICES = ("executor", "scheduler")


def make_control(*, local_fixture: bool = False) -> SafetyControl:
    control = SafetyControl(
        create_engine("sqlite+pysqlite:///:memory:"),
        services=SERVICES,
        local_fixture=local_fixture,
    )
    control.initialize()
    return control


def make_application(control: SafetyControl) -> SafetyControlApplication:
    admin = Principal("human-admin-01", Role.HUMAN_ADMIN, "admin-credential")
    authorizer = ServerAuthorizer(lambda token: admin if token == "admin-credential" else None)

    def evidence(token: int) -> RecoveryEvidence:
        now = datetime.now(UTC)
        return RecoveryEvidence(
            token,
            tuple(
                CheckEvidence(check, True, "a" * 64, now, now + timedelta(minutes=1))
                for check in RecoveryCheck
            ),
        )

    return SafetyControlApplication(control, authorizer, recovery_evidence=evidence)


def test_default_control_rejects_every_low_level_mutator_without_state_change() -> None:
    control = make_control()
    before = control.snapshot()
    with control.engine.connect() as conn:
        audit_before = conn.execute(select(control_audit)).all()

    attempts = [
        lambda: control.stop(actor="operator", reason="bypass"),
        lambda: control.acknowledge_stopped(service_id="executor", fencing_token=0),
        lambda: control.begin_recovery(
            actor="operator", reason="bypass", human_confirmed=True, proof=None
        ),
        lambda: control.confirm_released(service_id="executor", fencing_token=1),
        lambda: control.finalize_recovery(actor="operator", reason="bypass"),
        lambda: control.abort_recovery(actor="operator", reason="bypass"),
        lambda: control.recover(actor="operator", reason="bypass", human_confirmed=True),
        lambda: control.set_operation_mode(
            "APPROVAL", actor="operator", reason="bypass", human_confirmed=True
        ),
    ]
    for attempt in attempts:
        with pytest.raises(SafetyControlUnavailable, match="mutators are closed"):
            attempt()

    assert control.snapshot() == before
    with control.engine.connect() as conn:
        assert conn.execute(select(control_audit)).all() == audit_before


def test_local_fixture_control_keeps_low_level_writers_available() -> None:
    control = make_control(local_fixture=True)
    stopping = control.stop(actor="operator", reason="fixture incident")
    for service_id in SERVICES:
        stopped = control.acknowledge_stopped(
            service_id=service_id, fencing_token=stopping.fencing_token
        )
    assert stopped.status == "STOPPED"
    running = control.recover(actor="operator", reason="fixture resume", human_confirmed=True)
    assert running.status == "RUNNING"


def test_application_is_the_only_writer_and_completes_stop_mode_and_recovery() -> None:
    control = make_control()
    application = make_application(control)
    fixture = SafetyControl(control.engine, services=SERVICES, local_fixture=True)

    mode = application.switch_global_mode(
        "admin-credential", mode="APPROVAL", reason="tighten", confirmed=True
    )
    assert mode.mode == "APPROVAL"

    stopping = application.request_emergency_stop("admin-credential", reason="incident")
    assert stopping.status == "STOPPING"
    with pytest.raises(SafetyControlUnavailable):
        control.acknowledge_stopped(service_id="executor", fencing_token=stopping.fencing_token)
    for service_id in SERVICES:
        stopped = fixture.acknowledge_stopped(
            service_id=service_id, fencing_token=stopping.fencing_token
        )
    assert stopped.status == "STOPPED"

    recovered = application.recover_global_run(
        "admin-credential", reason="checks passed", confirmed=True
    )
    assert recovered.status == "RUNNING"
