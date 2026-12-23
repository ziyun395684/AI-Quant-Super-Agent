"""Local abnormal-task quarantine and automatic re-assignment over the task journal.

The M04 journal already owns immutable assignments, leases and retry accounting.
This module adds a thin recovery loop for the local synthetic scheduler:

* a running task whose lease has expired is returned to ``retry_wait`` (or
  ``failed`` when attempts are exhausted) through the existing state machine;
* a task whose lease keeps expiring, or whose persisted assignment no longer
  matches the role policy, is quarantined as ``paused`` with an auditable
  reason and cannot be claimed until a human releases it;
* ready/retry-waiting tasks with a persisted assignment are re-claimed for the
  same policy-routed agent once their retry delay elapses.

No real worker is started, no model is called, and no task state is modified
outside the journal's CAS transitions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from poc.scheduler.agent_dispatcher import (
    AgentDispatch,
    DispatchRejected,
    SyntheticAgentDispatcher,
)
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import Task, TaskState, TransitionDenied

_TERMINAL = (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)


class TaskRecoveryRejected(ValueError):
    """A task cannot be quarantined, released or re-assigned in its current state."""


@dataclass(frozen=True, slots=True)
class RecoverySummary:
    """Deterministic outcome of one local recovery tick."""

    expired: tuple[str, ...] = ()
    retried: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    quarantined: tuple[str, ...] = ()
    reassigned: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (
            self.expired or self.retried or self.failed or self.quarantined or self.reassigned
        )


def _validate_now(now: int) -> str:
    if type(now) is not int or now < 0:
        raise TaskRecoveryRejected("invalid recovery timestamp")
    return datetime.fromtimestamp(now, UTC).isoformat()


class SyntheticTaskRecovery:
    """Quarantine abnormal local tasks and re-assign recoverable ones."""

    def __init__(self, journal: SyntheticTaskJournal) -> None:
        self._journal = journal
        self._dispatcher = SyntheticAgentDispatcher(journal)
        self._ensure_tables()

    def isolate_mission(self, conn, task_id, node_prefix, *, now, terminal):
        """Fence an interrupted research dispatch without automatic reassignment."""
        _validate_now(now)
        for task in self._journal.list_tasks(connection=conn):
            if task.state in _TERMINAL:
                continue
            if task.task_id == task_id:
                action = Action.CANCEL if terminal else Action.PAUSE
            elif task.task_id.startswith(node_prefix):
                # An incomplete native round has no safe automatic replay.
                action = Action.CANCEL
            else:
                continue
            if action == Action.PAUSE and task.state == TaskState.PAUSED:
                continue
            self._journal.transition(
                task.task_id,
                Command(action, task.revision, max(task.updated_at, now)),
                connection=conn,
            )

    def _ensure_tables(self) -> None:
        with self._journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS aqs_synthetic_task_quarantine ("
                "task_id TEXT PRIMARY KEY, reason TEXT NOT NULL, detail TEXT, "
                "isolated_at TEXT NOT NULL, released_at TEXT)"
            )
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS aqs_synthetic_task_recovery_events ("
                "event_id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
                "kind TEXT NOT NULL, detail TEXT, occurred_at TEXT NOT NULL)"
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS aqs_task_recovery_events_scan "
                "ON aqs_synthetic_task_recovery_events(task_id, kind)"
            )

    def _record(self, task_id: str, kind: str, detail: str, occurred_at: str) -> None:
        with self._journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO aqs_synthetic_task_recovery_events "
                "(task_id, kind, detail, occurred_at) VALUES (?, ?, ?, ?)",
                (task_id, kind, detail, occurred_at),
            )

    def _event_count(self, task_id: str, kind: str) -> int:
        with self._journal.engine.connect() as conn:
            row = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM aqs_synthetic_task_recovery_events "
                "WHERE task_id = ? AND kind = ?",
                (task_id, kind),
            ).first()
        return int(row[0]) if row is not None else 0

    def quarantine_record(self, task_id: str) -> dict | None:
        with self._journal.engine.connect() as conn:
            row = (
                conn.exec_driver_sql(
                    "SELECT task_id, reason, detail, isolated_at, released_at "
                    "FROM aqs_synthetic_task_quarantine WHERE task_id = ?",
                    (task_id,),
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def is_quarantined(self, task_id: str) -> bool:
        record = self.quarantine_record(task_id)
        return record is not None and record["released_at"] is None

    def quarantine(self, task_id: str, *, reason: str, detail: str = "", now: int) -> Task:
        """Pause an unfinished task and record why it was isolated."""
        occurred = _validate_now(now)
        if type(reason) is not str or not reason.strip() or len(reason) > 200:
            raise TaskRecoveryRejected("quarantine reason must be a bounded non-empty string")
        if type(detail) is not str or len(detail) > 500:
            raise TaskRecoveryRejected("quarantine detail must be bounded text")
        current = self._journal.load(task_id)
        if current.state in _TERMINAL:
            raise TaskRecoveryRejected("terminal task cannot be quarantined")
        if self.is_quarantined(task_id):
            return current
        if current.state is TaskState.PAUSED:
            changed = current
        else:
            changed = self._journal.transition(
                task_id,
                Command(Action.PAUSE, current.revision, now),
            )
        with self._journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "DELETE FROM aqs_synthetic_task_quarantine WHERE task_id = ?", (task_id,)
            )
            conn.exec_driver_sql(
                "INSERT INTO aqs_synthetic_task_quarantine "
                "(task_id, reason, detail, isolated_at, released_at) VALUES (?, ?, ?, ?, NULL)",
                (task_id, reason.strip(), detail.strip() or None, occurred),
            )
        self._record(task_id, "quarantined", reason.strip(), occurred)
        return changed

    def release(self, task_id: str, *, now: int) -> Task:
        """Lift a quarantine and resume the task through the normal state machine."""
        occurred = _validate_now(now)
        if not self.is_quarantined(task_id):
            raise TaskRecoveryRejected("task is not quarantined")
        current = self._journal.load(task_id)
        if current.state is not TaskState.PAUSED:
            raise TaskRecoveryRejected("quarantined task is not paused")
        try:
            changed = self._journal.transition(
                task_id,
                Command(Action.RESUME, current.revision, now),
            )
        except TransitionDenied as exc:
            raise TaskRecoveryRejected(str(exc)) from exc
        with self._journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE aqs_synthetic_task_quarantine SET released_at = ? WHERE task_id = ?",
                (occurred, task_id),
            )
        self._record(task_id, "released", changed.state.value, occurred)
        return changed

    def scan_expired(self, now: int, *, max_expiries: int = 2) -> RecoverySummary:
        """Expire running leases; quarantine tasks that exceeded the expiry budget."""
        occurred = _validate_now(now)
        if type(max_expiries) is not int or max_expiries < 1:
            raise TaskRecoveryRejected("max_expiries must be a positive integer")
        expired: list[str] = []
        retried: list[str] = []
        failed: list[str] = []
        quarantined: list[str] = []
        for task in self._journal.list_tasks():
            if (
                task.state is not TaskState.RUNNING
                or task.expires_at is None
                or task.expires_at > now
            ):
                continue
            expiries = self._event_count(task.task_id, "lease_expired") + 1
            if expiries >= max_expiries:
                self.quarantine(
                    task.task_id,
                    reason="repeated_lease_expiry",
                    detail=f"lease expired {expiries} time(s)",
                    now=now,
                )
                quarantined.append(task.task_id)
                continue
            try:
                changed = self._journal.transition(
                    task.task_id,
                    Command(Action.EXPIRE, task.revision, now),
                )
            except TransitionDenied:
                continue
            expired.append(task.task_id)
            self._record(
                task.task_id,
                "lease_expired",
                f"attempt {task.attempts}",
                occurred,
            )
            if changed.state is TaskState.FAILED:
                failed.append(task.task_id)
            else:
                retried.append(task.task_id)
        return RecoverySummary(
            expired=tuple(expired),
            retried=tuple(retried),
            failed=tuple(failed),
            quarantined=tuple(quarantined),
        )

    def reassign(self, task_id: str, *, now: int) -> AgentDispatch:
        """Re-claim one ready/retry task for its persisted policy-routed agent."""
        occurred = _validate_now(now)
        if self.is_quarantined(task_id):
            raise TaskRecoveryRejected("task is quarantined")
        task = self._journal.load(task_id)
        if task.state not in (TaskState.READY, TaskState.RETRY_WAIT):
            raise TaskRecoveryRejected("task is not eligible for re-assignment")
        if now < task.ready_at:
            raise TaskRecoveryRejected("task retry delay has not elapsed")
        if self._journal.dependency_status(task_id) != "READY":
            raise TaskRecoveryRejected("task dependencies are not ready")
        if self._journal.assignment(task_id) is None:
            raise TaskRecoveryRejected("persisted assignment required for re-assignment")
        try:
            dispatch = self._dispatcher.recover_claim(task_id, revision=task.revision, now=now)
        except (DispatchRejected, TransitionDenied) as exc:
            raise TaskRecoveryRejected(str(exc)) from exc
        self._record(task_id, "reassigned", dispatch.assignment.agent_id.value, occurred)
        return dispatch

    def recover(self, now: int, *, max_expiries: int = 2) -> RecoverySummary:
        """Run one deterministic local tick: expire leases, then re-assign eligible work."""
        expired = self.scan_expired(now, max_expiries=max_expiries)
        reassigned: list[str] = []
        quarantined = list(expired.quarantined)
        for task in self._journal.list_tasks():
            if (
                task.state not in (TaskState.READY, TaskState.RETRY_WAIT)
                or task.ready_at > now
                or self.is_quarantined(task.task_id)
                or self._journal.assignment(task.task_id) is None
                or self._journal.dependency_status(task.task_id) != "READY"
            ):
                continue
            try:
                self.reassign(task.task_id, now=now)
            except TaskRecoveryRejected as exc:
                self.quarantine(
                    task.task_id,
                    reason="assignment_rejected",
                    detail=str(exc),
                    now=now,
                )
                quarantined.append(task.task_id)
            else:
                reassigned.append(task.task_id)
        return RecoverySummary(
            expired=expired.expired,
            retried=expired.retried,
            failed=expired.failed,
            quarantined=tuple(sorted(set(quarantined))),
            reassigned=tuple(reassigned),
        )
