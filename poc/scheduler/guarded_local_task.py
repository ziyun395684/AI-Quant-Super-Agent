"""Single-task LAB worker for the isolated SQLite research journal."""

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from threading import Lock
from time import time

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_requests import (
    LAB_TASK_PREFIX,
    TaskExecutionResult,
    TaskRequestRejected,
    failure_result,
    load_task_request,
    record_task_result,
)
from poc.scheduler.task_state import Task, TaskState, TransitionDenied
from poc.security.control import SafetyControl


class GuardedLocalTaskRunner:
    """Run host-allowlisted snapshot reads; only the fenced transaction publishes."""

    def __init__(
        self,
        journal: SyntheticTaskJournal,
        control: SafetyControl,
        store: FrozenOHLCVStore,
        *,
        fence: int,
        snapshots: Mapping[str, str],
        decision_time: datetime,
        clock: Callable[[], int] = lambda: int(time()),
    ) -> None:
        if journal.engine is not control.engine or journal.engine.dialect.name != "sqlite":
            raise ValueError("LAB requires a shared SQLite safety and journal engine")
        if decision_time.utcoffset() is None:
            raise ValueError("LAB decision time must be timezone-aware")
        self._journal = journal
        self._control = control
        self._dispatcher = SyntheticAgentDispatcher(journal)
        self._store = store
        self._fence = fence
        self._snapshots = dict(snapshots)
        self._decision_time = decision_time
        self._clock = clock
        self._busy = Lock()

    @contextmanager
    def _authority(self):
        with self._journal.engine.begin() as conn:
            # SQLite has no SELECT FOR UPDATE. Serialize STOP and evidence writes.
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            yield conn

    def tick(self, task_id: str) -> Task | None:
        """Drive at most one task; never adopt another tick's unexpired lease."""
        if not self._busy.acquire(blocking=False):
            raise TransitionDenied("LAB runner already has an active task")
        try:
            return self._tick(task_id)
        finally:
            self._busy.release()

    def _tick(self, task_id: str) -> Task | None:
        if not isinstance(task_id, str) or not task_id.startswith(LAB_TASK_PREFIX):
            raise TaskRequestRejected("LAB task id must use the reserved prefix")
        task = self._journal.load(task_id)
        if task.state not in (TaskState.RUNNING, TaskState.READY, TaskState.RETRY_WAIT):
            return None
        request = load_task_request(self._journal, task_id)
        if request is None or request.kind != "lab_snapshot_read":
            raise TaskRequestRejected("unknown LAB handler")
        ref = request.payload.get("snapshot_ref")
        if set(request.payload) != {"snapshot_ref"} or not isinstance(ref, str) or ref not in self._snapshots:
            raise TaskRequestRejected("LAB snapshot reference is not authorized")
        snapshot_id = self._snapshots[ref]
        with self._authority() as conn:
            now = self._clock()
            if task.state is TaskState.RUNNING:
                if task.expires_at is not None and now >= task.expires_at:
                    return self._journal.transition(
                        task_id, Command(Action.EXPIRE, task.revision, now), connection=conn
                    )
                return None
            if now < task.ready_at:
                return None
            dispatch = self._dispatcher.claim(
                task_id,
                WorkType.DATA_RESEARCH,
                revision=task.revision,
                now=now,
                required_tools=frozenset({"data.read.authorized", "feature.compute"}),
                connection=conn,
            )
        try:
            snapshot = self._store.get(snapshot_id, decision_time=self._decision_time)
        except ValueError:
            result = failure_result("LAB snapshot missing, invalid or not yet available")
        else:
            bar = snapshot.bar
            summary = f"LAB close={bar.close}; open_to_close={bar.close - bar.open}; volume_lots={bar.volume_lots}"
            digest = sha256(f"lab_snapshot_read:v1:{snapshot_id}:{summary}".encode()).hexdigest()
            result = TaskExecutionResult(True, digest, summary, evidence_digest=snapshot_id)
        with self._authority() as conn:
            now = self._clock()
            changed = self._journal.transition(
                task_id,
                Command(
                    Action.SUCCEED if result.ok else Action.FAIL,
                    dispatch.task.revision,
                    now,
                    lease=dispatch.lease,
                    digest=result.digest,
                ),
                connection=conn,
            )
            record_task_result(self._journal, task_id, result, now=now, connection=conn)
            return changed
