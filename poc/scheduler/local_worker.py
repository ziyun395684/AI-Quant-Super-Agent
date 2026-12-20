"""Local synthetic worker executor over the durable M04 task journal.

The executor claims eligible tasks through the ten-agent router, performs one
deterministic synthetic execution step and records the outcome through the
existing task state machine. The result digest is evidence of a local synthetic
execution only: no model is called, no tool is run and no market, order or
business side effect is produced. Real worker processes stay out of scope.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from poc.scheduler.agent_dispatcher import (
    AgentDispatch,
    DispatchRejected,
    SyntheticAgentDispatcher,
)
from poc.scheduler.agent_roster import Assignment, WorkType, route_task
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_recovery import SyntheticTaskRecovery, TaskRecoveryRejected
from poc.scheduler.task_requests import (
    LAB_TASK_PREFIX,
    TaskExecutionResult,
    TaskRequest,
    TaskRequestRejected,
    load_task_request,
    record_task_result,
)
from poc.scheduler.task_state import Task, TaskState, TransitionDenied


class LocalWorkerRejected(ValueError):
    """The local worker tick inputs or durable assignment cannot be executed."""


@dataclass(frozen=True, slots=True)
class WorkerTick:
    """Deterministic outcome of one local synthetic worker tick."""

    expired: tuple[str, ...] = ()
    executed: tuple[str, ...] = ()
    succeeded: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    retried: tuple[str, ...] = ()
    quarantined: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.expired or self.executed or self.quarantined)


def synthetic_result_digest(task_id: str, attempt: int) -> str:
    """Deterministic evidence digest for one synthetic local execution step."""
    if not isinstance(task_id, str) or not task_id:
        raise LocalWorkerRejected("valid task id required")
    if type(attempt) is not int or attempt < 1:
        raise LocalWorkerRejected("positive attempt number required")
    return hashlib.sha256(f"local-synthetic-worker:{task_id}:{attempt}".encode()).hexdigest()


class LocalSyntheticWorker:
    """Claim and finish local tasks deterministically; never route by caller whim."""

    def __init__(
        self,
        journal: SyntheticTaskJournal,
        *,
        work_type: WorkType = WorkType.BACKTEST,
        simulated_failures: frozenset[str] = frozenset(),
        request_executor: Callable[[str, TaskRequest], TaskExecutionResult] | None = None,
    ) -> None:
        if not isinstance(journal, SyntheticTaskJournal):
            raise LocalWorkerRejected("typed task journal required")
        if type(work_type) is not WorkType:
            raise LocalWorkerRejected("typed default work type required")
        if type(simulated_failures) is not frozenset or any(
            not isinstance(task_id, str) or not task_id for task_id in simulated_failures
        ):
            raise LocalWorkerRejected("simulated failures must be an immutable task id set")
        if request_executor is not None and not callable(request_executor):
            raise LocalWorkerRejected("request_executor must be callable")
        self._journal = journal
        self._dispatcher = SyntheticAgentDispatcher(journal)
        self._recovery = SyntheticTaskRecovery(journal)
        self._work_type = work_type
        self._simulated_failures = simulated_failures
        self._request_executor = request_executor

    def _binding(self, task_id: str) -> Assignment | None:
        binding = self._journal.assignment(task_id)
        if binding is None:
            return None
        try:
            if not isinstance(binding, dict) or set(binding) != {
                "agent_id",
                "work_type",
                "required_tools",
            }:
                raise ValueError("malformed assignment binding")
            assignment = route_task(
                task_id,
                WorkType(binding["work_type"]),
                required_tools=frozenset(binding["required_tools"]),
            )
        except (TypeError, ValueError) as exc:
            raise LocalWorkerRejected("durable task assignment violates role policy") from exc
        expected = {
            "agent_id": assignment.agent_id.value,
            "work_type": assignment.work_type.value,
            "required_tools": sorted(assignment.required_tools),
        }
        if binding != expected:
            raise LocalWorkerRejected("durable task assignment differs from role policy")
        return assignment

    def _quarantine(self, task_id: str, reason: str, detail: str, now: int) -> bool:
        try:
            self._recovery.quarantine(task_id, reason=reason, detail=detail, now=now)
        except (TaskRecoveryRejected, TransitionDenied):
            return False
        return True

    @staticmethod
    def _order(tasks: list[Task]) -> list[Task]:
        return sorted(tasks, key=lambda task: (int(task.priority), task.ready_at, task.task_id))

    def _requires_unavailable_executor(self, task_id: str) -> bool:
        if self._request_executor is not None:
            return False
        try:
            return load_task_request(self._journal, task_id) is not None
        except TaskRequestRejected:
            return True

    def _next_dispatch(
        self, task_now: int, *, skipped: set[str], quarantined: list[str]
    ) -> tuple[AgentDispatch | None, str]:
        tasks = [task for task in self._journal.list_tasks() if not task.task_id.startswith(LAB_TASK_PREFIX)]
        running = self._order(
            [
                task
                for task in tasks
                if task.task_id not in skipped
                and task.state is TaskState.RUNNING
                and task.expires_at is not None
                and task.expires_at > task_now
                and not self._recovery.is_quarantined(task.task_id)
                and not self._requires_unavailable_executor(task.task_id)
            ]
        )
        for task in running:
            try:
                binding = self._binding(task.task_id)
            except LocalWorkerRejected as exc:
                skipped.add(task.task_id)
                if self._quarantine(task.task_id, "assignment_rejected", str(exc), task_now):
                    quarantined.append(task.task_id)
                return None, "skipped"
            if binding is None:
                skipped.add(task.task_id)
                if self._quarantine(
                    task.task_id, "assignment_rejected", "persisted assignment missing", task_now
                ):
                    quarantined.append(task.task_id)
                return None, "skipped"
            if task.lease is None or task.lease.worker_id != binding.agent_id.value:
                skipped.add(task.task_id)
                if self._quarantine(
                    task.task_id,
                    "assignment_rejected",
                    "lease owner differs from binding",
                    task_now,
                ):
                    quarantined.append(task.task_id)
                return None, "skipped"
            return AgentDispatch(binding, task), "dispatch"

        eligible = self._order(
            [
                task
                for task in tasks
                if task.task_id not in skipped
                and task.state in (TaskState.READY, TaskState.RETRY_WAIT)
                and task.ready_at <= task_now
                and not self._recovery.is_quarantined(task.task_id)
                and not self._requires_unavailable_executor(task.task_id)
                and self._journal.dependency_status(task.task_id) == "READY"
            ]
        )
        if not eligible:
            return None, "idle"
        task = eligible[0]
        try:
            binding = self._binding(task.task_id)
        except LocalWorkerRejected as exc:
            skipped.add(task.task_id)
            if self._quarantine(task.task_id, "assignment_rejected", str(exc), task_now):
                quarantined.append(task.task_id)
            return None, "skipped"
        work_type = binding.work_type if binding is not None else self._work_type
        tools = binding.required_tools if binding is not None else frozenset()
        try:
            dispatch = self._dispatcher.claim(
                task.task_id,
                work_type,
                revision=task.revision,
                now=task_now,
                required_tools=tools,
            )
        except (DispatchRejected, TransitionDenied, ValueError) as exc:
            skipped.add(task.task_id)
            if self._quarantine(task.task_id, "claim_rejected", str(exc), task_now):
                quarantined.append(task.task_id)
            return None, "skipped"
        return dispatch, "dispatch"

    def _execute_request(self, dispatch: AgentDispatch, request: TaskRequest, task_now: int) -> str:
        task_id = dispatch.assignment.task_id
        assert self._request_executor is not None
        try:
            outcome = self._request_executor(task_id, request)
        except Exception as exc:  # noqa: BLE001 - executor failures become truthful failures
            outcome = TaskExecutionResult(
                ok=False,
                digest=hashlib.sha256(
                    f"executor-error:{task_id}:{type(exc).__name__}".encode()
                ).hexdigest(),
                summary=f"本地工具执行异常：{type(exc).__name__}",
            )
        if not isinstance(outcome, TaskExecutionResult):
            outcome = TaskExecutionResult(
                ok=False,
                digest=hashlib.sha256(f"invalid-outcome:{task_id}".encode()).hexdigest(),
                summary="本地工具返回了无效执行结果",
            )
        record_task_result(self._journal, task_id, outcome, now=task_now)
        if outcome.ok:
            changed = self._dispatcher.succeed(dispatch, outcome.digest, now=task_now)
            if changed.state is not TaskState.SUCCEEDED:
                raise LocalWorkerRejected("succeeded transition did not reach a succeeded task")
            return "succeeded"
        changed = self._dispatcher.fail(dispatch, now=task_now)
        return "retried" if changed.state is TaskState.RETRY_WAIT else "failed"

    def _execute(self, dispatch: AgentDispatch, task_now: int) -> str:
        task_id = dispatch.assignment.task_id
        if task_id in self._simulated_failures:
            changed = self._dispatcher.fail(dispatch, now=task_now)
            if changed.state is TaskState.RETRY_WAIT:
                return "retried"
            return "failed"
        request = load_task_request(self._journal, task_id)
        if request is not None:
            if self._request_executor is None:
                raise LocalWorkerRejected("requested task has no local executor")
            return self._execute_request(dispatch, request, task_now)
        digest = synthetic_result_digest(task_id, dispatch.task.attempts)
        changed = self._dispatcher.succeed(dispatch, digest, now=task_now)
        if changed.state is not TaskState.SUCCEEDED:
            raise LocalWorkerRejected("succeeded transition did not reach a succeeded task")
        return "succeeded"

    def tick(
        self,
        task_now: int,
        *,
        max_tasks: int = 5,
        max_expiries: int = 2,
    ) -> WorkerTick:
        """Expire stale leases, execute up to ``max_tasks`` tasks, report outcomes."""
        if type(task_now) is not int or task_now < 0:
            raise LocalWorkerRejected("invalid task timestamp")
        if type(max_tasks) is not int or max_tasks < 1:
            raise LocalWorkerRejected("max_tasks must be a positive integer")
        if type(max_expiries) is not int or max_expiries < 1:
            raise LocalWorkerRejected("max_expiries must be a positive integer")

        expired = self._recovery.scan_expired(task_now, max_expiries=max_expiries)
        quarantined = list(expired.quarantined)
        failed = list(expired.failed)
        executed: list[str] = []
        succeeded: list[str] = []
        retried: list[str] = []
        skipped: set[str] = set()
        remaining = max_tasks
        while remaining > 0:
            dispatch, status = self._next_dispatch(
                task_now, skipped=skipped, quarantined=quarantined
            )
            if dispatch is None:
                if status == "idle":
                    break
                continue
            task_id = dispatch.assignment.task_id
            try:
                outcome = self._execute(dispatch, task_now)
            except (DispatchRejected, TransitionDenied, ValueError) as exc:
                skipped.add(task_id)
                if self._quarantine(task_id, "execution_rejected", str(exc), task_now):
                    quarantined.append(task_id)
                continue
            executed.append(task_id)
            remaining -= 1
            if outcome == "succeeded":
                succeeded.append(task_id)
            elif outcome == "retried":
                retried.append(task_id)
            else:
                failed.append(task_id)
        return WorkerTick(
            expired=expired.expired,
            executed=tuple(executed),
            succeeded=tuple(succeeded),
            failed=tuple(failed),
            retried=tuple(retried),
            quarantined=tuple(quarantined),
        )
