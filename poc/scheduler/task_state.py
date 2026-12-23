"""Pure task lifecycle rules; storage, authorization and execution are host concerns."""

import re
from dataclasses import dataclass, replace
from enum import IntEnum, StrEnum

_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_ID = re.compile(r"[a-zA-Z0-9_.-]{1,64}", re.ASCII)


class Priority(IntEnum):
    """Seven-level scheduler priority; lower value wins. Independent of safety or budget."""

    SAFETY = 0
    REALTIME_MONITOR = 1
    HUMAN_DIRECTIVE = 2
    INDEPENDENT_AUDIT = 3
    ACTIVE_RESEARCH = 4
    NEW_OPPORTUNITY = 5
    BACKGROUND = 6


class TaskState(StrEnum):
    READY = "ready"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TransitionDenied(ValueError):
    pass


def _uint(value: int) -> bool:
    return type(value) is int and value >= 0


def _digest(value: str) -> str:
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        raise TransitionDenied("expected immutable SHA-256 reference")
    return value


def _priority(value: Priority) -> Priority:
    if type(value) is not Priority:
        raise TransitionDenied("invalid task priority")
    return value


@dataclass(frozen=True)
class LeaseRef:
    task_id: str
    worker_id: str
    generation: int


@dataclass(frozen=True)
class Task:
    task_id: str
    max_attempts: int
    lease_duration: int
    retry_delay: int
    updated_at: int
    state: TaskState = TaskState.READY
    revision: int = 0
    attempts: int = 0
    ready_at: int = 0
    lease: LeaseRef | None = None
    expires_at: int | None = None
    checkpoint: str | None = None
    result: str | None = None
    priority: Priority = Priority.ACTIVE_RESEARCH
    mode_revision: int = 0

    @classmethod
    def new(
        cls,
        task_id: str,
        *,
        max_attempts: int,
        lease_duration: int,
        retry_delay: int,
        now: int,
        priority: Priority = Priority.ACTIVE_RESEARCH,
    ) -> "Task":
        if not isinstance(task_id, str) or _ID.fullmatch(task_id) is None:
            raise TransitionDenied("invalid task id")
        if not all(_uint(v) and v > 0 for v in (max_attempts, lease_duration, retry_delay)):
            raise TransitionDenied("attempts, lease duration and retry delay must be positive")
        if not _uint(now):
            raise TransitionDenied("invalid time")
        return cls(
            task_id,
            max_attempts,
            lease_duration,
            retry_delay,
            now,
            ready_at=now,
            priority=_priority(priority),
        )

    def _guard(self, revision: int, now: int) -> None:
        if not _uint(revision) or revision != self.revision:
            raise TransitionDenied("stale task revision")
        if not _uint(now) or now < self.updated_at:
            raise TransitionDenied("task clock moved backwards")

    def _worker(self, ref: LeaseRef, revision: int, now: int) -> None:
        self._guard(revision, now)
        if (
            self.state is not TaskState.RUNNING
            or not isinstance(ref, LeaseRef)
            or not _uint(ref.generation)
            or ref != self.lease
            or self.expires_at is None
            or now >= self.expires_at
        ):
            raise TransitionDenied("wrong or expired task lease")

    def _next(self, now: int, **changes) -> "Task":
        return replace(self, revision=self.revision + 1, updated_at=now, **changes)

    def claim(self, worker_id: str, *, revision: int, now: int) -> "Task":
        self._guard(revision, now)
        if not isinstance(worker_id, str) or _ID.fullmatch(worker_id) is None:
            raise TransitionDenied("invalid worker id")
        if (
            self.state not in (TaskState.READY, TaskState.RETRY_WAIT)
            or now < self.ready_at
            or self.attempts >= self.max_attempts
        ):
            raise TransitionDenied("task is not eligible for a lease")
        generation = self.attempts + 1
        return self._next(
            now,
            state=TaskState.RUNNING,
            attempts=generation,
            lease=LeaseRef(self.task_id, worker_id, generation),
            expires_at=now + self.lease_duration,
        )

    def check_lease(self, ref: LeaseRef, *, now: int) -> None:
        """Check a delivery against the current worker, generation and deadline."""
        self._worker(ref, self.revision, now)

    def reject(self, *, now: int) -> "Task":
        """Host terminal rejection (including expired authority), never a technical retry."""
        self._guard(self.revision, now)
        if self.state not in (
            TaskState.READY,
            TaskState.RUNNING,
            TaskState.PAUSED,
            TaskState.RETRY_WAIT,
        ):
            raise TransitionDenied("terminal task cannot be rejected")
        return self._next(now, state=TaskState.FAILED, lease=None, expires_at=None)

    def heartbeat(self, ref: LeaseRef, *, revision: int, now: int) -> "Task":
        self._worker(ref, revision, now)
        return self._next(now, expires_at=now + self.lease_duration)

    def write_checkpoint(
        self,
        ref: LeaseRef,
        digest: str,
        *,
        revision: int,
        now: int,
        mode_revision: int | None = None,
    ) -> "Task":
        self._worker(ref, revision, now)
        changes: dict[str, object] = {"checkpoint": _digest(digest)}
        if mode_revision is not None:
            if not _uint(mode_revision):
                raise TransitionDenied("invalid mode revision")
            changes["mode_revision"] = mode_revision
        return self._next(now, **changes)

    def succeed(self, ref: LeaseRef, digest: str, *, revision: int, now: int) -> "Task":
        self._worker(ref, revision, now)
        return self._next(
            now, state=TaskState.SUCCEEDED, lease=None, expires_at=None, result=_digest(digest)
        )

    def _retry_or_fail(self, now: int) -> "Task":
        retry = self.attempts < self.max_attempts
        return self._next(
            now,
            state=TaskState.RETRY_WAIT if retry else TaskState.FAILED,
            ready_at=now + self.retry_delay if retry else now,
            lease=None,
            expires_at=None,
        )

    def fail(self, ref: LeaseRef, *, revision: int, now: int) -> "Task":
        self._worker(ref, revision, now)
        return self._retry_or_fail(now)

    def expire(self, *, revision: int, now: int) -> "Task":
        self._guard(revision, now)
        if self.state is not TaskState.RUNNING or self.expires_at is None or now < self.expires_at:
            raise TransitionDenied("task lease has not expired")
        return self._retry_or_fail(now)

    def pause(self, *, revision: int, now: int) -> "Task":
        self._guard(revision, now)
        if self.state not in (TaskState.READY, TaskState.RUNNING, TaskState.RETRY_WAIT):
            raise TransitionDenied("task is not pausable")
        return self._next(now, state=TaskState.PAUSED, lease=None, expires_at=None)

    def _confirm_archived_wakeup(self, digest: str, *, revision: int, now: int) -> "Task":
        """Close a previously dispatched window without granting an execution lease."""
        self._guard(revision, now)
        if (
            self.state is not TaskState.PAUSED
            or not re.fullmatch(r"wake-[0-9a-f]{40}", self.task_id)
            or not 1 <= self.attempts <= self.max_attempts
            or self.lease is not None
            or self.expires_at is not None
            or self.result is not None
        ):
            raise TransitionDenied("not a paused wake-up awaiting confirmation")
        return self._next(now, state=TaskState.SUCCEEDED, result=_digest(digest))

    def resume(self, *, revision: int, now: int) -> "Task":
        self._guard(revision, now)
        if self.state is not TaskState.PAUSED or self.attempts >= self.max_attempts:
            raise TransitionDenied("task has no resumable attempts")
        state = TaskState.RETRY_WAIT if now < self.ready_at else TaskState.READY
        return self._next(now, state=state)

    def cancel(self, *, revision: int, now: int) -> "Task":
        self._guard(revision, now)
        if self.state not in (
            TaskState.READY,
            TaskState.RUNNING,
            TaskState.RETRY_WAIT,
            TaskState.PAUSED,
        ):
            raise TransitionDenied("terminal task cannot be cancelled")
        return self._next(now, state=TaskState.CANCELLED, lease=None, expires_at=None)

    def reprioritize(self, priority: Priority, *, revision: int, now: int) -> "Task":
        """Adjust priority of unfinished work; terminal tasks keep their final priority."""
        self._guard(revision, now)
        if self.state in (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED):
            raise TransitionDenied("terminal task priority is fixed")
        return self._next(now, priority=_priority(priority))
