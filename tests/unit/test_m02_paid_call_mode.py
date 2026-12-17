from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from poc.budget.ledger import BudgetLedger
from poc.security.approval import ApprovalBinding, BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from poc.security.paid_call import PaidCallRejected, PaidResearchGate

SERVICES = ("executor", "scheduler")
HUMAN = Principal("alice", Role.HUMAN_ADMIN, "human-credential")
AGENT = Principal("commander", Role.COMMANDER, "commander-credential")


def build():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    def authenticate(token: str) -> Principal | None:
        return {HUMAN.credential_id: HUMAN, AGENT.credential_id: AGENT}.get(token)

    authorizer = ServerAuthorizer(authenticate)
    control = SafetyControl(engine, services=SERVICES, local_fixture=True)
    control.initialize()
    approvals = BoundApprovalLedger(
        engine,
        authorizer,
        verify_execution_start=lambda *_: True,
        verify_execution_result=lambda *_: True,
    )
    approvals.initialize()
    budget = BudgetLedger(engine)
    budget.initialize()
    scopes = {
        "global_monthly": "2026-12",
        "global_daily": "2026-12-14",
        "project": "project-a",
        "task": "task-a",
    }
    for tier, key in scopes.items():
        budget.configure(tier, key, 10000)
    return control, approvals, budget, scopes


def approved(approvals: BoundApprovalLedger, *, ceiling: int, minutes: int = 30) -> str:
    binding = ApprovalBinding(
        content="run paid research experiment",
        target="experiment:e-1",
        change_version="v1",
        budget_ceiling_minor=ceiling,
        expires_at=datetime.now(UTC) + timedelta(minutes=minutes),
    )
    request = approvals.submit(AGENT.credential_id, binding)
    approvals.decide(HUMAN.credential_id, request.approval_id, decision="APPROVED", evidence="go")
    return request.approval_id


@pytest.mark.parametrize("mode", ["AUTONOMOUS", "GUIDED"])
def test_non_approval_modes_reserve_without_approval(mode):
    control, approvals, budget, scopes = build()
    control.set_operation_mode(mode, actor="alice", reason="daily work", human_confirmed=True)
    gate = PaidResearchGate(control, approvals, budget)
    result = gate.authorize(idempotency_key="call-1", amount_cents=500, scope_keys=scopes)
    assert result.mode == mode
    assert result.approval_id is None
    assert result.reservation.amount_cents == 500


def test_approval_mode_rejects_calls_without_approval():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    gate = PaidResearchGate(control, approvals, budget)
    with pytest.raises(PaidCallRejected, match="bound human approval"):
        gate.authorize(idempotency_key="call-1", amount_cents=500, scope_keys=scopes)
    assert budget.account("task", "task-a")["reserved_cents"] == 0


def test_approval_mode_spends_within_the_approved_ceiling():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    approval_id = approved(approvals, ceiling=800)
    gate = PaidResearchGate(control, approvals, budget)
    result = gate.authorize(
        idempotency_key="call-1", amount_cents=800, scope_keys=scopes, approval_id=approval_id
    )
    assert result.approval_id == approval_id
    assert budget.account("task", "task-a")["reserved_cents"] == 800


def test_approval_mode_rejects_over_ceiling_pending_and_expired_approvals():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    gate = PaidResearchGate(control, approvals, budget)
    small = approved(approvals, ceiling=100)
    with pytest.raises(PaidCallRejected, match="ceiling"):
        gate.authorize(
            idempotency_key="call-1", amount_cents=200, scope_keys=scopes, approval_id=small
        )

    pending_binding = ApprovalBinding(
        content="another experiment",
        target="experiment:e-2",
        change_version="v1",
        budget_ceiling_minor=1000,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    pending = approvals.submit(AGENT.credential_id, pending_binding)
    with pytest.raises(PaidCallRejected, match="not approved"):
        gate.authorize(
            idempotency_key="call-2",
            amount_cents=200,
            scope_keys=scopes,
            approval_id=pending.approval_id,
        )

    stale = approved(approvals, ceiling=1000)
    future = datetime.now(UTC) + timedelta(minutes=45)
    with pytest.raises(PaidCallRejected, match="expired"):
        gate.authorize(
            idempotency_key="call-3",
            amount_cents=200,
            scope_keys=scopes,
            approval_id=stale,
            now=future,
        )
    assert budget.account("task", "task-a")["reserved_cents"] == 0


def test_approval_mode_still_honours_budget_limits():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    approval_id = approved(approvals, ceiling=20000)
    gate = PaidResearchGate(control, approvals, budget)
    with pytest.raises(Exception, match="insufficient balance"):
        gate.authorize(
            idempotency_key="call-1", amount_cents=20000, scope_keys=scopes, approval_id=approval_id
        )
