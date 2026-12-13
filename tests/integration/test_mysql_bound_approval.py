from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from poc.security.approval import ApprovalBinding, ApprovalConflict, BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer


def test_mysql_bound_approval_rejects_binding_drift_and_serializes_execution_start(
    engine, unique_prefix
):
    principals = {
        "requester": Principal("synthetic-requester", Role.SPECIALIST, "synthetic-credential-1"),
        "approver": Principal("synthetic-approver", Role.HUMAN_ADMIN, "synthetic-credential-2"),
    }
    ledger = BoundApprovalLedger(
        engine,
        ServerAuthorizer(lambda token: principals.get(token)),
        verify_execution_start=lambda _approval, _execution, proof: proof.startswith("trusted:"),
        verify_execution_result=lambda _approval, _execution, succeeded, proof: (
            succeeded and proof.startswith("verified:")
        ),
    )
    ledger.initialize()
    binding = ApprovalBinding(
        content="Synthetic scheduler patch",
        target="scheduler-integration-test",
        change_version=f"sha256:{unique_prefix}",
        budget_ceiling_minor=1700,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    request = ledger.submit("requester", binding)
    approved = ledger.decide(
        "approver", request.approval_id, decision="APPROVED", evidence="synthetic review"
    )
    assert approved.approval_state == "APPROVED"
    assert approved.execution_state == "NOT_STARTED"

    drifted = ApprovalBinding(
        content=binding.content,
        target=binding.target,
        change_version=binding.change_version,
        budget_ceiling_minor=binding.budget_ceiling_minor + 1,
        expires_at=binding.expires_at,
    )
    try:
        ledger.start_execution(
            request.approval_id,
            drifted,
            execution_id=f"{unique_prefix}-drift",
            attestation="trusted:integration",
        )
    except ApprovalConflict:
        pass
    else:
        raise AssertionError("changed budget binding must be rejected")

    barrier = Barrier(2)
    execution_ids = [f"{unique_prefix}-worker-{index}" for index in range(2)]

    def start(execution_id: str) -> str | None:
        barrier.wait(timeout=5)
        try:
            ledger.start_execution(
                request.approval_id,
                binding,
                execution_id=execution_id,
                attestation="trusted:integration",
            )
        except ApprovalConflict:
            return None
        return execution_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [
            future.result(timeout=10)
            for future in [pool.submit(start, item) for item in execution_ids]
        ]
    winner = [item for item in winners if item is not None]
    assert len(winner) == 1
    running = ledger.get(request.approval_id)
    assert running.execution_state == "RUNNING"
    assert running.execution_id == winner[0]

    finished = ledger.finish_execution(
        request.approval_id,
        execution_id=winner[0],
        succeeded=True,
        evidence="verified:synthetic-result",
    )
    assert finished.approval_state == "APPROVED"
    assert finished.execution_state == "SUCCEEDED"
