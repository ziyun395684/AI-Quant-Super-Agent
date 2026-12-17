"""Run a local synthetic worker tick and publish truthful chat receipts.

This bridge wires the M04 local worker executor to the M14 terminal receipt
and anomaly notification modules. It posts only what the durable task journal
actually recorded: no terminal state, no receipt; no anomaly, no incident.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from poc.chat.public_chat import PublicChat
from poc.chat.task_notifications import notify_task_anomalies
from poc.chat.task_receipts import ReceiptSyncRejected, sync_task_receipts
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.local_worker import LocalSyntheticWorker, WorkerTick
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import TaskExecutionResult, TaskRequest


@dataclass(frozen=True, slots=True)
class TaskExecutionTick:
    """Combined local execution and chat publication outcome."""

    worker: WorkerTick
    receipts: tuple[str, ...] = ()
    notifications: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, list[str]]:
        return {
            "expired": list(self.worker.expired),
            "executed": list(self.worker.executed),
            "succeeded": list(self.worker.succeeded),
            "failed": list(self.worker.failed),
            "retried": list(self.worker.retried),
            "quarantined": list(self.worker.quarantined),
            "receipts": list(self.receipts),
            "notifications": list(self.notifications),
        }


class LocalTaskRunner:
    """Execute local tasks once per call and synchronise resulting chat cards."""

    def __init__(
        self,
        journal: SyntheticTaskJournal,
        chat: PublicChat,
        *,
        work_type: WorkType = WorkType.BACKTEST,
        simulated_failures: frozenset[str] = frozenset(),
        request_executor: Callable[[str, TaskRequest], TaskExecutionResult] | None = None,
    ) -> None:
        if not isinstance(journal, SyntheticTaskJournal) or not isinstance(chat, PublicChat):
            raise ReceiptSyncRejected("typed journal and public chat required")
        self._journal = journal
        self._chat = chat
        self._worker = LocalSyntheticWorker(
            journal,
            work_type=work_type,
            simulated_failures=simulated_failures,
            request_executor=request_executor,
        )

    def tick(
        self,
        *,
        task_now: int,
        now: datetime | None = None,
        max_tasks: int = 5,
        max_expiries: int = 2,
    ) -> TaskExecutionTick:
        """Run one executor tick and then publish terminal receipts/anomalies."""
        stamp = now if now is not None else datetime.now(UTC)
        if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
            raise ReceiptSyncRejected("timezone-aware timestamp required")
        worker = self._worker.tick(
            task_now,
            max_tasks=max_tasks,
            max_expiries=max_expiries,
        )
        receipts = sync_task_receipts(self._journal, self._chat, now=stamp)
        notifications = notify_task_anomalies(self._journal, self._chat, now=stamp)
        return TaskExecutionTick(
            worker=worker,
            receipts=tuple(message["message_id"] for message in receipts),
            notifications=tuple(message["message_id"] for message in notifications),
        )
