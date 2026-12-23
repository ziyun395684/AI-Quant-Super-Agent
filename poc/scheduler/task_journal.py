"""Local synthetic task journal; no worker execution, authorization or relay starts here."""

import json
import re
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, insert, select, update
from sqlalchemy.engine import Connection, Engine

from poc.events.store import Event, OutboxStore, inbox, outbox
from poc.scheduler.agent_roster import AgentId, WorkType, route_task
from poc.scheduler.graph_journal import GraphJournal, GraphStopped
from poc.scheduler.task_state import LeaseRef, Priority, Task, TaskState, TransitionDenied

__all__ = ["Action", "Command", "GraphJournal", "GraphStopped", "SyntheticTaskJournal"]

metadata = MetaData()
_DEDUPE_KEY = re.compile(r"[a-zA-Z0-9_.:-]{1,128}", re.ASCII)
_TERMINAL = (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)
_tasks = Table(
    "aqs_synthetic_task_journal",
    metadata,
    Column("task_key", String(64), primary_key=True),
    Column("revision", Integer, nullable=False),
    Column("snapshot", JSON, nullable=False),
)


_assignments = Table(
    "aqs_synthetic_task_assignment",
    metadata,
    Column("task_key", String(64), primary_key=True),
    Column("binding", JSON, nullable=False),
)


_dependencies = Table(
    "aqs_synthetic_task_dependencies",
    metadata,
    Column("task_key", String(64), primary_key=True),
    Column("parent_key", String(64), primary_key=True),
)


_dedupe = Table(
    "aqs_synthetic_task_dedupe",
    metadata,
    Column("dedupe_key", String(128), primary_key=True),
    Column("task_key", String(64), nullable=False),
)


class Action(StrEnum):
    CLAIM = "claim"
    HEARTBEAT = "heartbeat"
    CHECKPOINT = "checkpoint"
    SUCCEED = "succeed"
    FAIL = "fail"
    EXPIRE = "expire"
    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"


@dataclass(frozen=True)
class Command:
    action: Action
    revision: int
    now: int
    worker_id: str | None = None
    lease: LeaseRef | None = None
    digest: str | None = None
    mode_revision: int | None = None

    def apply(self, task: Task) -> Task:
        fields = {"revision": self.revision, "now": self.now}
        if not isinstance(self.action, Action):
            raise TransitionDenied("invalid task action")
        if self.action is Action.CLAIM and self.worker_id is not None:
            return task.claim(self.worker_id, **fields)
        if self.lease is not None:
            match self.action:
                case Action.HEARTBEAT:
                    return task.heartbeat(self.lease, **fields)
                case Action.CHECKPOINT if self.digest is not None:
                    if self.mode_revision is not None:
                        fields["mode_revision"] = self.mode_revision
                    return task.write_checkpoint(self.lease, self.digest, **fields)
                case Action.SUCCEED if self.digest is not None:
                    return task.succeed(self.lease, self.digest, **fields)
                case Action.FAIL:
                    return task.fail(self.lease, **fields)
        match self.action:
            case Action.EXPIRE:
                return task.expire(**fields)
            case Action.PAUSE:
                return task.pause(**fields)
            case Action.RESUME:
                return task.resume(**fields)
            case Action.CANCEL:
                return task.cancel(**fields)
            case _:
                raise TransitionDenied("missing command inputs")


def mission_wakeup_id(mission: str, version: int) -> str:
    identity = json.dumps([mission, version], separators=(",", ":")).encode()
    return "wake-" + sha256(identity).hexdigest()[:40]


def _key(task_id: str) -> str:
    return sha256(task_id.encode("utf-8")).hexdigest()


class SyntheticTaskJournal:
    """A test host owns initialization and commands. Calling this does not grant execution."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def initialize(self) -> None:
        metadata.create_all(self._engine)
        OutboxStore(self._engine).initialize()

    def create(
        self,
        task_id: str,
        *,
        max_attempts: int,
        lease_duration: int,
        retry_delay: int,
        now: int,
        depends_on: tuple[str, ...] = (),
        priority: Priority = Priority.ACTIVE_RESEARCH,
        dedupe_key: str | None = None,
        connection: Connection | None = None,
    ) -> Task:
        if connection is not None and (
            connection.engine is not self._engine or not connection.in_transaction()
        ):
            raise TransitionDenied("task creation requires an active journal transaction")
        task = Task.new(
            task_id,
            max_attempts=max_attempts,
            lease_duration=lease_duration,
            retry_delay=retry_delay,
            now=now,
            priority=priority,
        )
        key = _key(task_id)
        if dedupe_key is not None and (
            not isinstance(dedupe_key, str) or _DEDUPE_KEY.fullmatch(dedupe_key) is None
        ):
            raise TransitionDenied("invalid dedupe key")
        if (
            type(depends_on) is not tuple
            or len(depends_on) > 64
            or any(
                not isinstance(parent, str) or not parent or parent == task_id
                for parent in depends_on
            )
            or len(set(depends_on)) != len(depends_on)
        ):
            raise TransitionDenied("invalid task dependencies")
        with self._engine.begin() if connection is None else nullcontext(connection) as conn:
            # Only existing tasks may be parents; edges are immutable after creation.
            # This construction prevents cycles without a mutable graph traversal.
            for parent in depends_on:
                self._load(conn, _key(parent))
            reused = None
            if dedupe_key is not None:
                existing = conn.execute(
                    select(_dedupe.c.task_key).where(_dedupe.c.dedupe_key == dedupe_key)
                ).scalar_one_or_none()
                if existing is not None:
                    prior = self._load(conn, existing)
                    # An unfinished duplicate is the same task: no new row, no new event.
                    if prior.state not in _TERMINAL:
                        return prior
                    reused = existing
            conn.execute(insert(_tasks).values(task_key=key, revision=0, snapshot=asdict(task)))
            for parent in depends_on:
                conn.execute(insert(_dependencies).values(task_key=key, parent_key=_key(parent)))
            if dedupe_key is not None:
                if reused is None:
                    conn.execute(insert(_dedupe).values(dedupe_key=dedupe_key, task_key=key))
                else:
                    conn.execute(
                        update(_dedupe)
                        .where(_dedupe.c.dedupe_key == dedupe_key)
                        .values(task_key=key)
                    )
            self._append(conn, key, task, "created")
        return task

    def list_tasks(self, *, connection: Connection | None = None) -> list[Task]:
        if connection is not None and connection.engine is not self._engine:
            raise TransitionDenied("task list requires the journal engine")
        with self._engine.connect() if connection is None else nullcontext(connection) as conn:
            keys = conn.execute(select(_tasks.c.task_key)).scalars().all()
            tasks = [self._load(conn, key) for key in keys]
        return sorted(tasks, key=lambda task: task.task_id)

    def load(self, task_id: str, *, connection: Connection | None = None) -> Task:
        if connection is not None and connection.engine is not self._engine:
            raise TransitionDenied("task read requires the journal engine")
        with self._engine.connect() if connection is None else nullcontext(connection) as conn:
            return self._load(conn, _key(task_id))

    def dependency_status(self, task_id: str) -> str:
        """Classify immutable prerequisites without mutating the task."""
        key = _key(task_id)
        with self._engine.connect() as conn:
            visiting: set[str] = set()
            memo: dict[str, str] = {}

            def classify(node: str) -> str:
                if node in memo:
                    return memo[node]
                if node in visiting:
                    raise TransitionDenied("dependency cycle detected")
                visiting.add(node)
                task = self._load(conn, node)
                if task.state in (TaskState.FAILED, TaskState.CANCELLED):
                    status = "BLOCKED"
                else:
                    parents = (
                        conn.execute(
                            select(_dependencies.c.parent_key).where(
                                _dependencies.c.task_key == node
                            )
                        )
                        .scalars()
                        .all()
                    )
                    parent_states = [classify(parent) for parent in parents]
                    status = (
                        "BLOCKED"
                        if "BLOCKED" in parent_states
                        else "WAITING"
                        if "WAITING" in parent_states
                        else "READY"
                    )
                    if status != "BLOCKED" and (
                        (node != key and task.state is not TaskState.SUCCEEDED)
                        or (
                            node == key
                            and task.state not in (TaskState.READY, TaskState.RETRY_WAIT)
                        )
                    ):
                        status = "WAITING"
                visiting.remove(node)
                memo[node] = status
                return status

            return classify(key)

    def dependencies_satisfied(self, task_id: str) -> bool:
        return self.dependency_status(task_id) == "READY"

    def assignment(self, task_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return conn.execute(
                select(_assignments.c.binding).where(_assignments.c.task_key == _key(task_id))
            ).scalar_one_or_none()

    def transition(
        self,
        task_id: str,
        command: Command,
        *,
        assignment: dict | None = None,
        connection: Connection | None = None,
    ) -> Task:
        if connection is not None and (
            connection.engine is not self._engine or not connection.in_transaction()
        ):
            raise TransitionDenied("task transition requires an active journal transaction")
        key = _key(task_id)
        with self._engine.begin() if connection is None else nullcontext(connection) as conn:
            current = self._load(conn, key)
            if command.action is Action.CLAIM:
                parents = (
                    conn.execute(
                        select(_dependencies.c.parent_key).where(_dependencies.c.task_key == key)
                    )
                    .scalars()
                    .all()
                )
                for parent in parents:
                    if self._load(conn, parent).state is not TaskState.SUCCEEDED:
                        raise TransitionDenied("task dependency has not succeeded")
            binding = conn.execute(
                select(_assignments.c.binding).where(_assignments.c.task_key == key)
            ).scalar_one_or_none()
            if binding is not None and command.action is Action.CLAIM and assignment != binding:
                raise TransitionDenied("immutable task assignment mismatch")
            if assignment is not None:
                if (
                    command.action is not Action.CLAIM
                    or assignment.get("agent_id") != command.worker_id
                ):
                    raise TransitionDenied("invalid assignment binding")
                try:
                    routed = route_task(
                        task_id,
                        WorkType(assignment["work_type"]),
                        required_tools=frozenset(assignment["required_tools"]),
                    )
                    canonical = {
                        "agent_id": routed.agent_id.value,
                        "work_type": routed.work_type.value,
                        "required_tools": sorted(routed.required_tools),
                    }
                except (KeyError, TypeError, ValueError) as exc:
                    raise TransitionDenied("invalid assignment policy") from exc
                if assignment != canonical:
                    raise TransitionDenied("invalid assignment policy")
                if binding is None:
                    conn.execute(insert(_assignments).values(task_key=key, binding=assignment))
            changed = command.apply(current)
            self._persist(conn, key, current, changed, command.action.value)
        return changed

    def _confirm_archived_wakeup(self, conn, task, *, event, consumer, now, digest):
        """Only the archive consumer may close a paused wake-up in its delivery transaction."""
        if conn.engine is not self._engine or not conn.in_transaction():
            raise TransitionDenied("confirmation requires the journal transaction")
        key = _key(task.task_id)
        current = self._load(conn, key)
        received = conn.execute(
            select(inbox.c.event_id).where(
                inbox.c.consumer == consumer, inbox.c.event_id == event.event_id
            )
        ).scalar_one_or_none()
        mid = event.aggregate_id.removeprefix("mission-data:")
        receipt = conn.execute(
            select(outbox.c.payload)
            .where(outbox.c.aggregate_id == "mission-worker:" + mid)
            .order_by(outbox.c.aggregate_version.desc())
            .limit(1)
        ).scalar_one_or_none()
        if (
            current != task
            or task.task_id != mission_wakeup_id(mid, event.aggregate_version)
            or received is None
            or not receipt
            or event.event_type != "mission.window.available"
            or receipt["mission"] != mid
            or receipt["rounds"] != event.aggregate_version
            or receipt["pending"] is not None
            or receipt["archive"] != digest
        ):
            raise TransitionDenied("missing or conflicting archive confirmation")
        changed = current._confirm_archived_wakeup(digest, revision=task.revision, now=now)
        self._persist(conn, key, current, changed, "archive_confirmed")

    def _persist(self, conn, key, current, changed, action):
        write = conn.execute(
            update(_tasks)
            .where(_tasks.c.task_key == key, _tasks.c.revision == current.revision)
            .values(revision=changed.revision, snapshot=asdict(changed))
        )
        if write.rowcount != 1:
            raise TransitionDenied("stale task revision")
        self._append(conn, key, changed, action)

    def claim_next(self, worker_id: str, *, now: int) -> Task | None:
        """Claim the highest-priority eligible task; ineligible claims are skipped, not forced."""
        # ponytail: full snapshot scan; switch to an indexed priority column if the journal grows.
        with self._engine.connect() as conn:
            rows = conn.execute(select(_tasks.c.snapshot)).mappings().all()
        candidates = [
            (
                int(row["snapshot"].get("priority", Priority.ACTIVE_RESEARCH)),
                int(row["snapshot"]["ready_at"]),
                row["snapshot"]["task_id"],
            )
            for row in rows
            if row["snapshot"]["state"] in (TaskState.READY.value, TaskState.RETRY_WAIT.value)
            and int(row["snapshot"]["ready_at"]) <= now
        ]
        for _, _, task_id in sorted(candidates):
            try:
                return self.transition(
                    task_id,
                    Command(Action.CLAIM, self.load(task_id).revision, now, worker_id=worker_id),
                )
            except TransitionDenied:
                continue
        return None

    def set_priority(self, task_id: str, priority: Priority, *, actor: AgentId, now: int) -> Task:
        """Commander-only priority adjustment; specialists must request it, never apply it."""
        if actor is not AgentId.A00:
            raise TransitionDenied("only the commander may adjust task priority")
        key = _key(task_id)
        with self._engine.begin() as conn:
            current = self._load(conn, key)
            changed = current.reprioritize(priority, revision=current.revision, now=now)
            write = conn.execute(
                update(_tasks)
                .where(_tasks.c.task_key == key, _tasks.c.revision == current.revision)
                .values(revision=changed.revision, snapshot=asdict(changed))
            )
            if write.rowcount != 1:
                raise TransitionDenied("stale task revision")
            self._append(conn, key, changed, "priority_changed")
        return changed

    @staticmethod
    def _load(conn: Connection, key: str) -> Task:
        row = conn.execute(select(_tasks).where(_tasks.c.task_key == key)).mappings().one_or_none()
        if row is None:
            raise TransitionDenied("synthetic task does not exist")
        body = dict(row["snapshot"])
        if row["revision"] != body["revision"] or key != _key(body["task_id"]):
            raise TransitionDenied("inconsistent synthetic task row")
        body["state"] = TaskState(body["state"])
        body["priority"] = Priority(body.setdefault("priority", Priority.ACTIVE_RESEARCH))
        if body["lease"] is not None:
            body["lease"] = LeaseRef(**body["lease"])
        return Task(**body)

    @staticmethod
    def _append(conn: Connection, key: str, task: Task, action: str) -> None:
        OutboxStore.append(
            conn,
            Event(
                event_id=uuid4().hex,
                aggregate_id=f"synthetic-task:{key}",
                aggregate_version=task.revision + 1,
                event_type=f"synthetic.task.{action}",
                payload={
                    "task_id": task.task_id,
                    "state": task.state.value,
                    "revision": task.revision,
                    "schema_version": 2,
                    "delay_seconds": max(0, task.ready_at - task.updated_at),
                },
                created_at=datetime.now(UTC),
            ),
        )
