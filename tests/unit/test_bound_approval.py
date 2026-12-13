from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from poc.security.approval import ApprovalBinding, ApprovalConflict, BoundApprovalLedger
from poc.security.authz import AuthorizationDenied, Principal, Role, ServerAuthorizer


def build_ledger():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    principals = {
        "admin": Principal("admin-1", Role.HUMAN_ADMIN, "credential-admin"),
        "specialist": Principal("specialist-1", Role.SPECIALIST, "credential-specialist"),
    }
    ledger = BoundApprovalLedger(
        engine,
        ServerAuthorizer(lambda token: principals.get(token)),
        verify_execution_start=lambda approval_id, execution_id, attestation: (
            attestation == "trusted-start"
        ),
        verify_execution_result=lambda approval_id, execution_id, succeeded, evidence: (
            evidence.startswith("verified:")
        ),
    )
    ledger.initialize()
    return ledger


def binding(**changes):
    fields = {
        "content": "Upgrade scheduler configuration",
        "target": "scheduler",
        "change_version": "sha256:abc123",
        "budget_ceiling_minor": 2500,
        "expires_at": datetime.now(UTC) + timedelta(minutes=30),
    }
    fields.update(changes)
    return ApprovalBinding(**fields)


def test_approval_keeps_execution_separate_and_records_verified_result():
    ledger = build_ledger()
    approved_binding = binding()
    pending = ledger.submit("specialist", approved_binding)
    approved = ledger.decide(
        "admin", pending.approval_id, decision="APPROVED", evidence="reviewed diff"
    )
    assert approved.approval_state == "APPROVED"
    assert approved.execution_state == "NOT_STARTED"
    running = ledger.start_execution(
        pending.approval_id, approved_binding, execution_id="run-1", attestation="trusted-start"
    )
    assert running.execution_state == "RUNNING"
    succeeded = ledger.finish_execution(
        pending.approval_id, execution_id="run-1", succeeded=True, evidence="verified:result-1"
    )
    assert succeeded.approval_state == "APPROVED"
    assert succeeded.execution_state == "SUCCEEDED"


def test_changed_binding_and_bad_attestation_are_denied_without_state_change():
    ledger = build_ledger()
    requested = binding()
    pending = ledger.submit("specialist", requested)
    ledger.decide("admin", pending.approval_id, decision="APPROVED", evidence="reviewed")
    changed = binding(change_version="sha256:different")
    with pytest.raises(ApprovalConflict):
        ledger.start_execution(
            pending.approval_id, changed, execution_id="run-2", attestation="trusted-start"
        )
    with pytest.raises(ApprovalConflict):
        ledger.start_execution(
            pending.approval_id, requested, execution_id="run-2", attestation="caller-claim"
        )
    assert ledger.get(pending.approval_id).execution_state == "NOT_STARTED"


def test_only_authorized_admin_can_decide_and_evidence_is_required():
    ledger = build_ledger()
    approved_binding = binding()
    pending = ledger.submit("specialist", approved_binding)
    with pytest.raises(AuthorizationDenied):
        ledger.decide("specialist", pending.approval_id, decision="APPROVED", evidence="fake")
    with pytest.raises(ValueError):
        ledger.decide("admin", pending.approval_id, decision="APPROVED", evidence=" ")
    assert ledger.get(pending.approval_id).approval_state == "PENDING"


def test_expired_request_cannot_be_approved_or_executed():
    ledger = build_ledger()
    now = datetime.now(UTC)
    pending = ledger.submit("specialist", binding(expires_at=now + timedelta(seconds=1)), now=now)
    with pytest.raises(ApprovalConflict):
        ledger.decide(
            "admin",
            pending.approval_id,
            decision="APPROVED",
            evidence="reviewed",
            now=now + timedelta(seconds=2),
        )
    assert ledger.get(pending.approval_id).approval_state == "EXPIRED"
