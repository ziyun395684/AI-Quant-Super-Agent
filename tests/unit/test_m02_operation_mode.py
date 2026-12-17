"""Global run mode authority: three documented modes, human-gated audited switches."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select, update

from poc.security.application import SafetyControlApplication
from poc.security.authz import AuthorizationDenied, Principal, Role, ServerAuthorizer
from poc.security.control import (
    AuditIntegrityError,
    OperationBlocked,
    SafetyControl,
    control_audit,
)


def build_application() -> tuple[SafetyControlApplication, SafetyControl]:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
    control.initialize()
    principals = {
        "admin": Principal("human-admin-01", Role.HUMAN_ADMIN, "credential-1"),
        "commander": Principal("commander-01", Role.COMMANDER, "credential-2"),
    }
    authorizer = ServerAuthorizer(lambda token: principals.get(token))
    return SafetyControlApplication(control, authorizer), control


def test_initialized_control_runs_autonomously_by_default() -> None:
    _, control = build_application()
    snapshot = control.operation_mode()
    assert snapshot.mode == "AUTONOMOUS"
    assert snapshot.scope == "global"
    assert snapshot.revision == 0


def test_mode_switch_requires_explicit_human_confirmation() -> None:
    _, control = build_application()
    with pytest.raises(OperationBlocked, match="human confirmation"):
        control.set_operation_mode("APPROVAL", actor="human-admin-01", reason="tighten")
    with pytest.raises(ValueError, match="invalid operation mode"):
        control.set_operation_mode(
            "MANUAL", actor="human-admin-01", reason="typo", human_confirmed=True
        )
    with pytest.raises(ValueError, match="scope"):
        control.set_operation_mode(
            "GUIDED", actor="human-admin-01", reason="guided", human_confirmed=True, scope="  "
        )
    assert control.operation_mode().mode == "AUTONOMOUS"


def test_switch_is_audited_and_keeps_control_readable() -> None:
    _, control = build_application()
    changed = control.set_operation_mode(
        "GUIDED",
        actor="human-admin-01",
        reason="guiding the next experiment",
        human_confirmed=True,
        scope="M04",
        now=datetime(2026, 12, 14, 9, tzinfo=UTC),
    )
    assert (changed.mode, changed.scope, changed.revision) == ("GUIDED", "M04", 1)
    assert control.snapshot().status == "STOPPING"
    assert control.verify_audit_chain() is True
    with control.engine.connect() as conn:
        rows = conn.execute(
            select(control_audit.c.operation, control_audit.c.reason).where(
                control_audit.c.operation == "MODE_CHANGE"
            )
        ).all()
    assert rows == [("MODE_CHANGE", "GUIDED scope=M04: guiding the next experiment")]


def test_repeating_the_current_mode_is_idempotent() -> None:
    _, control = build_application()
    control.set_operation_mode(
        "APPROVAL", actor="human-admin-01", reason="manual gate", human_confirmed=True
    )
    repeat = control.set_operation_mode(
        "APPROVAL", actor="human-admin-01", reason="manual gate", human_confirmed=True
    )
    assert repeat.revision == 1
    with control.engine.connect() as conn:
        count = len(
            conn.execute(
                select(control_audit.c.audit_id).where(control_audit.c.operation == "MODE_CHANGE")
            ).all()
        )
    assert count == 1


def test_mode_survives_reopen_and_tampering_is_detected(tmp_path) -> None:
    database = tmp_path / "mode.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{database}")
    control = SafetyControl(engine, services=("executor", "scheduler"), local_fixture=True)
    control.initialize()
    control.set_operation_mode(
        "APPROVAL", actor="human-admin-01", reason="manual gate", human_confirmed=True
    )
    engine.dispose()

    reopened = SafetyControl(
        create_engine(f"sqlite+pysqlite:///{database}"), services=("executor", "scheduler"), local_fixture=True)
    reopened.initialize()
    assert reopened.operation_mode().mode == "APPROVAL"

    with reopened.engine.begin() as conn:
        conn.execute(
            update(control_audit)
            .values(reason="tampered")
            .where(control_audit.c.operation == "MODE_CHANGE")
        )
    assert reopened.verify_audit_chain() is False
    tampered = SafetyControl(
        create_engine(f"sqlite+pysqlite:///{database}"), services=("executor", "scheduler"), local_fixture=True)
    with pytest.raises(AuditIntegrityError):
        tampered.initialize()


def test_commander_can_only_request_not_change_the_global_mode() -> None:
    application, control = build_application()
    with pytest.raises(AuthorizationDenied):
        application.switch_global_mode(
            "commander", mode="GUIDED", reason="request guidance", confirmed=True
        )
    with pytest.raises(Exception, match="human confirmation"):
        application.switch_global_mode(
            "admin", mode="GUIDED", reason="forgot confirmation", confirmed=False
        )
    switched = application.switch_global_mode(
        "admin", mode="GUIDED", reason="requested by commander", confirmed=True
    )
    assert switched.mode == "GUIDED"
    assert control.operation_mode().mode == "GUIDED"
