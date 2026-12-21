"""Bind the global operation mode to paid research spending; mechanism-only PoC."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.engine import Connection

from poc.budget.ledger import BudgetLedger, Reservation
from poc.security.approval import ApprovalError, ApprovalSnapshot, BoundApprovalLedger
from poc.security.control import SafetyControl


class PaidCallRejected(RuntimeError):
    """A paid research call is not permitted under the current operation mode."""


@dataclass(frozen=True, slots=True)
class PaidCallAuthorization:
    mode: str
    approval_id: str | None
    reservation: Reservation


class PaidResearchGate:
    """APPROVAL mode requires an approved, unexpired bound ceiling for each paid call."""

    def __init__(
        self,
        control: SafetyControl,
        approvals: BoundApprovalLedger,
        budget: BudgetLedger,
    ) -> None:
        self._control = control
        self._approvals = approvals
        self._budget = budget

    def authorize(
        self,
        *,
        idempotency_key: str,
        amount_cents: int,
        scope_keys: Mapping[str, str],
        approval_id: str | None = None,
        low_priority: bool = False,
        now: datetime | None = None,
    ) -> PaidCallAuthorization:
        mode = self._control.operation_mode().mode
        if mode == "APPROVAL":
            approval = self._approved(approval_id, amount_cents, now or datetime.now(UTC))
        else:
            approval = None
        reservation = self._budget.reserve(
            idempotency_key,
            amount_cents,
            dict(scope_keys),
            low_priority=low_priority,
        )
        return PaidCallAuthorization(
            mode=mode,
            approval_id=approval.approval_id if approval is not None else None,
            reservation=reservation,
        )

    def _approved(
        self,
        approval_id: str | None,
        amount_cents: int,
        moment: datetime,
        *,
        conn: Connection | None = None,
    ) -> ApprovalSnapshot:
        if not approval_id:
            raise PaidCallRejected("approval mode requires a bound human approval")
        try:
            approval = (
                self._approvals.get_in_transaction(conn, approval_id)
                if conn is not None
                else self._approvals.get(approval_id)
            )
        except ApprovalError as exc:
            raise PaidCallRejected("approval request not found") from exc
        if approval.approval_state != "APPROVED":
            raise PaidCallRejected("approval request is not approved")
        if approval.execution_state not in ("NOT_STARTED", "RUNNING"):
            raise PaidCallRejected("approval has already been executed")
        binding = json.loads(approval.binding_json)
        if conn is None and binding["content"].startswith("model-call:"):
            raise PaidCallRejected("model-call approvals require the unified call gate")
        if amount_cents > int(binding["budget_ceiling_minor"]):
            raise PaidCallRejected("approved budget ceiling is lower than the requested amount")
        expires_at = datetime.fromisoformat(binding["expires_at"])
        if expires_at <= moment.astimezone(UTC):
            raise PaidCallRejected("approval expired before the paid call")
        return approval
