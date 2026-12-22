"""Connect deterministic ten-agent routing to the durable synthetic task journal.

The dispatcher claims tasks for declared agent identities. It does not invoke LLMs,
execute tools, or grant authorization beyond the existing local task lease.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.engine import Connection

from poc.scheduler.agent_roster import Assignment, WorkType, route_task
from poc.scheduler.mission_graph import Node, mission_graph, validate_graph
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import LeaseRef, Task, TaskState

__all__ = [
    "AgentDispatch",
    "DispatchRejected",
    "Node",
    "SyntheticAgentDispatcher",
    "mission_graph",
    "validate_graph",
]


class DispatchRejected(ValueError):
    """The routed task and durable lease do not match."""


@dataclass(frozen=True, slots=True)
class AgentDispatch:
    assignment: Assignment
    task: Task

    @property
    def lease(self) -> LeaseRef:
        if self.task.lease is None:
            raise DispatchRejected("dispatched task has no active lease")
        return self.task.lease


class SyntheticAgentDispatcher:
    """Route and claim task leases using the ten-agent role policy."""

    def __init__(self, journal: SyntheticTaskJournal) -> None:
        self._journal = journal

    def claim(
        self, task_id: str, work_type: WorkType, *, revision: int, now: int,
        required_tools: frozenset[str] = frozenset(),
        connection: Connection | None = None,
    ) -> AgentDispatch:
        assignment = route_task(task_id, work_type, required_tools=required_tools)
        changed = self._journal.transition(
            task_id,
            Command(Action.CLAIM, revision, now, worker_id=assignment.agent_id.value),
            assignment={"agent_id": assignment.agent_id.value, "work_type": work_type.value,
                        "required_tools": sorted(required_tools)},
            connection=connection,
        )
        if changed.lease is None or changed.lease.worker_id != assignment.agent_id.value:
            raise DispatchRejected("durable task lease does not match routed agent")
        return AgentDispatch(assignment, changed)

    def claim_mission_node(
        self, task_id: str, *, revision: int, now: int,
        connection: Connection | None = None,
    ) -> AgentDispatch:
        """Claim a V2 mission node only when its immutable request matches role policy."""
        from poc.scheduler.task_requests import (
            MISSION_NODE_KIND,
            TaskRequestRejected,
            load_task_request,
            validate_mission_node,
        )

        try:
            request = load_task_request(self._journal, task_id)
            if request.kind != MISSION_NODE_KIND:
                raise DispatchRejected("task is not a V2 mission node request")
            owner, work_type = validate_mission_node(task_id, request.payload)
        except DispatchRejected:
            raise
        except (TaskRequestRejected, ValueError) as exc:
            raise DispatchRejected("mission node request is not dispatchable") from exc
        dispatch = self.claim(
            task_id, work_type, revision=revision, now=now, connection=connection,
        )
        if dispatch.assignment.agent_id is not owner:
            raise DispatchRejected("mission node owner differs from durable route")
        return dispatch

    def recover_claim(self, task_id: str, *, revision: int, now: int) -> AgentDispatch:
        """Reclaim a retry using the immutable persisted route; never re-route by caller choice."""
        binding = self._journal.assignment(task_id)
        if not isinstance(binding, dict) or set(binding) != {"agent_id", "work_type", "required_tools"}:
            raise DispatchRejected("durable task assignment is missing or malformed")
        try:
            work_type = WorkType(binding["work_type"])
            tools = frozenset(binding["required_tools"])
            assignment = route_task(task_id, work_type, required_tools=tools)
        except (TypeError, ValueError) as exc:
            raise DispatchRejected("durable task assignment violates current role policy") from exc
        expected = {"agent_id": assignment.agent_id.value,
                    "work_type": assignment.work_type.value,
                    "required_tools": sorted(assignment.required_tools)}
        if binding != expected:
            raise DispatchRejected("durable task assignment differs from current role policy")
        changed = self._journal.transition(
            task_id,
            Command(Action.CLAIM, revision, now, worker_id=assignment.agent_id.value),
            assignment=expected,
        )
        if changed.lease is None or changed.lease.worker_id != assignment.agent_id.value:
            raise DispatchRejected("recovered lease does not match durable assignment")
        return AgentDispatch(assignment, changed)

    def _verify(self, dispatch: AgentDispatch, task: Task) -> None:
        if type(dispatch) is not AgentDispatch:
            raise DispatchRejected("typed dispatch receipt required")
        if task.task_id != dispatch.assignment.task_id:
            raise DispatchRejected("dispatch receipt belongs to another task")
        expected = {"agent_id": dispatch.assignment.agent_id.value,
                    "work_type": dispatch.assignment.work_type.value,
                    "required_tools": sorted(dispatch.assignment.required_tools)}
        if self._journal.assignment(task.task_id) != expected or dispatch.task.task_id != task.task_id:
            raise DispatchRejected("dispatch assignment differs from durable binding")
        if dispatch.task.lease is None or dispatch.task.lease.worker_id != dispatch.assignment.agent_id.value:
            raise DispatchRejected("dispatch agent and original lease disagree")
        if task.lease != dispatch.task.lease or task.state is not TaskState.RUNNING:
            raise DispatchRejected("task lease changed or is no longer running")

    def heartbeat(self, dispatch: AgentDispatch, *, now: int) -> AgentDispatch:
        current = self._journal.load(dispatch.assignment.task_id)
        self._verify(dispatch, current)
        changed = self._journal.transition(
            current.task_id,
            Command(Action.HEARTBEAT, current.revision, now, lease=dispatch.lease),
        )
        return AgentDispatch(dispatch.assignment, changed)

    def checkpoint(self, dispatch: AgentDispatch, digest: str, *, now: int) -> AgentDispatch:
        current = self._journal.load(dispatch.assignment.task_id)
        self._verify(dispatch, current)
        changed = self._journal.transition(
            current.task_id,
            Command(Action.CHECKPOINT, current.revision, now, lease=dispatch.lease, digest=digest),
        )
        return AgentDispatch(dispatch.assignment, changed)

    def succeed(self, dispatch: AgentDispatch, result_digest: str, *, now: int) -> Task:
        current = self._journal.load(dispatch.assignment.task_id)
        self._verify(dispatch, current)
        return self._journal.transition(
            current.task_id,
            Command(Action.SUCCEED, current.revision, now, lease=dispatch.lease, digest=result_digest),
        )

    def fail(self, dispatch: AgentDispatch, *, now: int) -> Task:
        current = self._journal.load(dispatch.assignment.task_id)
        self._verify(dispatch, current)
        return self._journal.transition(
            current.task_id,
            Command(Action.FAIL, current.revision, now, lease=dispatch.lease),
        )
