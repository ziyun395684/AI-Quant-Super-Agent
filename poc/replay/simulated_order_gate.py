"""Bind the global operation mode to synthetic replay order intents; mechanism-only PoC."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from poc.replay.simulated_order_journal import (
    OrderRecord,
    SimulatedOrderJournal,
    SyntheticOrderIntent,
)
from poc.security.approval import ApprovalBinding, ApprovalError, BoundApprovalLedger
from poc.security.control import SafetyControl


class SimulatedOrderRejected(RuntimeError):
    """A synthetic order intent is not permitted under the current operation mode."""


def order_target(intent: SyntheticOrderIntent) -> str:
    return f"synthetic-order:{intent.run_id}:{intent.ordinal}"


def order_content(intent: SyntheticOrderIntent) -> str:
    return json.dumps(
        {
            "instrument": intent.instrument,
            "limit_ticks": intent.limit_ticks,
            "ordinal": intent.ordinal,
            "quantity_lots": intent.quantity_lots,
            "run_id": intent.run_id,
            "side": intent.side,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def order_binding(
    intent: SyntheticOrderIntent, *, expires_at: datetime, change_version: str = "v1"
) -> ApprovalBinding:
    return ApprovalBinding(
        content=order_content(intent),
        target=order_target(intent),
        change_version=change_version,
        budget_ceiling_minor=0,
        expires_at=expires_at,
    )


class ApprovalGatedSimulatedOrderJournal:
    """APPROVAL mode requires an approved bound approval for each order intent."""

    def __init__(
        self,
        control: SafetyControl,
        approvals: BoundApprovalLedger,
        journal: SimulatedOrderJournal,
    ) -> None:
        self._control = control
        self._approvals = approvals
        self._journal = journal

    def record(
        self,
        intent: SyntheticOrderIntent,
        *,
        fencing_token: int,
        approval_id: str | None = None,
        now: datetime | None = None,
    ) -> OrderRecord:
        if type(intent) is not SyntheticOrderIntent:
            raise TypeError("only a validated synthetic order intent may be recorded")
        mode = self._control.operation_mode().mode
        if self.requires_approval(mode, approval_id):
            self._approved(approval_id, intent, now or datetime.now(UTC))
        return self._journal.record(intent, fencing_token=fencing_token)

    @staticmethod
    def requires_approval(mode: str, approval_id: str | None) -> bool:
        """Never treat an unrecognized control mode as permission to proceed."""
        if mode in ("AUTONOMOUS", "GUIDED"):
            return False
        if mode != "APPROVAL":
            raise SimulatedOrderRejected("unknown operation mode")
        if not approval_id:
            raise SimulatedOrderRejected("approval mode requires a bound human approval")
        return True

    def _approved(
        self, approval_id: str | None, intent: SyntheticOrderIntent, moment: datetime
    ) -> None:
        if not approval_id:
            raise SimulatedOrderRejected("approval mode requires a bound human approval")
        try:
            approval = self._approvals.get(approval_id)
        except ApprovalError as exc:
            raise SimulatedOrderRejected("approval request not found") from exc
        if approval.approval_state != "APPROVED":
            raise SimulatedOrderRejected("approval request is not approved")
        if approval.execution_state not in ("NOT_STARTED", "RUNNING"):
            raise SimulatedOrderRejected("approval has already been executed")
        binding = json.loads(approval.binding_json)
        if binding["target"] != order_target(intent) or binding["content"] != order_content(intent):
            raise SimulatedOrderRejected("approval is not bound to this synthetic order intent")
        if datetime.fromisoformat(binding["expires_at"]) <= moment.astimezone(UTC):
            raise SimulatedOrderRejected("approval expired before the order intent")
