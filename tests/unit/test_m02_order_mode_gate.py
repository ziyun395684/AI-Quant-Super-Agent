"""M02/M04 slice: the global operation mode gates synthetic replay order intents."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event

from poc.replay.simulated_order_gate import (
    ApprovalGatedSimulatedOrderJournal,
    SimulatedOrderRejected,
    order_binding,
)
from poc.replay.simulated_order_journal import (
    SimulatedOrderJournal,
    SimulatedOrderUnavailable,
    SyntheticOrderIntent,
)
from poc.security.approval import BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import OperationBlocked, SafetyControl

SERVICE = "synthetic-order-writer"
HUMAN = Principal("alice", Role.HUMAN_ADMIN, "human-credential")
COMMANDER = Principal("commander", Role.COMMANDER, "commander-credential")
INTENT = SyntheticOrderIntent("a" * 32, 1, "SYN_ALPHA", "BUY", 2, 15)


def build(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'order-gate.sqlite3'}")

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    def authenticate(token: str) -> Principal | None:
        return {HUMAN.credential_id: HUMAN, COMMANDER.credential_id: COMMANDER}.get(token)

    authorizer = ServerAuthorizer(authenticate)
    control = SafetyControl(engine, services=(SERVICE,), local_fixture=True)
    control.initialize()
    approvals = BoundApprovalLedger(
        engine,
        authorizer,
        verify_execution_start=lambda *_: True,
        verify_execution_result=lambda *_: True,
    )
    approvals.initialize()
    journal = SimulatedOrderJournal(control)
    journal.initialize()
    control.acknowledge_stopped(service_id=SERVICE, fencing_token=control.snapshot().fencing_token)
    fence = control.recover(
        actor="local-test", reason="fixture start", human_confirmed=True
    ).fencing_token
    gate = ApprovalGatedSimulatedOrderJournal(control, approvals, journal)
    return engine, control, approvals, gate, fence


def approved(approvals, intent=INTENT, *, minutes: int = 30) -> str:
    binding = order_binding(intent, expires_at=datetime.now(UTC) + timedelta(minutes=minutes))
    request = approvals.submit(COMMANDER.credential_id, binding)
    approvals.decide(HUMAN.credential_id, request.approval_id, decision="APPROVED", evidence="go")
    return request.approval_id


@pytest.mark.parametrize("mode", ["AUTONOMOUS", "GUIDED"])
def test_non_approval_modes_record_without_approval(tmp_path, mode):
    engine, control, _approvals, gate, fence = build(tmp_path)
    try:
        control.set_operation_mode(mode, actor="alice", reason="daily work", human_confirmed=True)
        assert gate.record(INTENT, fencing_token=fence).inserted is True
    finally:
        engine.dispose()


def test_approval_mode_rejects_orders_without_approval(tmp_path):
    engine, control, _approvals, gate, fence = build(tmp_path)
    try:
        control.set_operation_mode(
            "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
        )
        with pytest.raises(SimulatedOrderRejected, match="bound human approval"):
            gate.record(INTENT, fencing_token=fence)
        with pytest.raises(SimulatedOrderUnavailable):
            gate._journal.lifecycle(INTENT)
    finally:
        engine.dispose()


def test_approval_mode_records_with_bound_approval(tmp_path):
    engine, control, approvals, gate, fence = build(tmp_path)
    try:
        control.set_operation_mode(
            "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
        )
        approval_id = approved(approvals)
        assert gate.record(INTENT, fencing_token=fence, approval_id=approval_id).inserted
        # replaying the same intent stays idempotent
        assert gate.record(INTENT, fencing_token=fence, approval_id=approval_id).inserted is False
    finally:
        engine.dispose()


def test_approval_must_match_intent_and_still_allow_emergency_stop(tmp_path):
    engine, control, approvals, gate, fence = build(tmp_path)
    try:
        control.set_operation_mode(
            "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
        )
        other = replace(INTENT, quantity_lots=3)
        with pytest.raises(SimulatedOrderRejected, match="not bound to this synthetic order"):
            gate.record(other, fencing_token=fence, approval_id=approved(approvals))
        stale = approved(approvals, minutes=5)
        with pytest.raises(SimulatedOrderRejected, match="expired"):
            gate.record(
                INTENT,
                fencing_token=fence,
                approval_id=stale,
                now=datetime.now(UTC) + timedelta(minutes=10),
            )
        control.stop(actor="local-test", reason="emergency")
        with pytest.raises(OperationBlocked):
            gate.record(INTENT, fencing_token=fence, approval_id=approved(approvals))
    finally:
        engine.dispose()
