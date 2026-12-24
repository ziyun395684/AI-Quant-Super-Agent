"""Periodic local synthetic worker loop over the existing task runner.

The loop is the local scheduling entry point: it periodically invokes the
existing ``LocalTaskRunner`` tick (expire leases, execute synthetic tasks,
publish truthful chat receipts and anomaly notifications). It runs either
bounded with explicit deterministic timestamps or on a daemon thread with
wall-clock timestamps. No real worker process is started and no model, tool,
market or business side effect occurs.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from poc.chat.task_execution import LocalTaskRunner, TaskExecutionTick
from poc.scheduler.mission_worker import MissionWorker, WorkerPolicy, WorkerRejected

__all__ = [
    "LocalTaskLoop",
    "LocalTaskLoopRejected",
    "LoopStatus",
    "MissionWorker",
    "WorkerPolicy",
    "WorkerRejected",
]


class LocalTaskLoopRejected(ValueError):
    """Invalid loop configuration, state or timestamp."""


@dataclass(frozen=True, slots=True)
class LoopStatus:
    """Deterministic aggregate of every tick executed by the loop."""

    running: bool = False
    ticks: int = 0
    expired: int = 0
    executed: int = 0
    succeeded: int = 0
    failed: int = 0
    retried: int = 0
    quarantined: int = 0
    receipts: int = 0
    notifications: int = 0
    errors: int = 0
    last_error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "running": self.running,
            "ticks": self.ticks,
            "expired": self.expired,
            "executed": self.executed,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "retried": self.retried,
            "quarantined": self.quarantined,
            "receipts": self.receipts,
            "notifications": self.notifications,
            "errors": self.errors,
            "last_error": self.last_error,
        }


def _positive_int(value: object, name: str) -> int:
    if type(value) is not int or value < 1:
        raise LocalTaskLoopRejected(f"{name} must be a positive integer")
    return value


def _positive_seconds(value: object, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise LocalTaskLoopRejected(f"{name} must be a positive finite number")
    return float(value)


class LocalTaskLoop:
    """Drive the local task runner on a bounded plan or a daemon thread."""

    def __init__(
        self,
        runner: LocalTaskRunner,
        *,
        interval_seconds: float = 5.0,
        max_tasks: int = 5,
        max_expiries: int = 2,
        utcnow: Callable[[], datetime] | None = None,
        max_background_ticks: int | None = None,
    ) -> None:
        if not isinstance(runner, LocalTaskRunner):
            raise LocalTaskLoopRejected("typed local task runner required")
        self._runner = runner
        self._interval_seconds = _positive_seconds(interval_seconds, "interval_seconds")
        self._max_tasks = _positive_int(max_tasks, "max_tasks")
        self._max_expiries = _positive_int(max_expiries, "max_expiries")
        self._tick_limit = (
            None
            if max_background_ticks is None
            else _positive_int(max_background_ticks, "max_background_ticks")
        )
        clock = (lambda: datetime.now(UTC)) if utcnow is None else utcnow
        if not callable(clock):
            raise LocalTaskLoopRejected("utcnow must be callable")
        self._utcnow = clock
        self._run_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._status = LoopStatus()

    @property
    def interval_seconds(self) -> float:
        return self._interval_seconds

    @property
    def max_tasks(self) -> int:
        return self._max_tasks

    @property
    def max_expiries(self) -> int:
        return self._max_expiries

    @property
    def running(self) -> bool:
        with self._state_lock:
            thread = self._thread
        return thread is not None and thread.is_alive()

    def _aware_now(self, now: datetime | None) -> datetime:
        stamp = now
        if stamp is None:
            try:
                stamp = self._utcnow()
            except Exception as exc:
                raise LocalTaskLoopRejected("utcnow failed") from exc
        if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
            raise LocalTaskLoopRejected("timezone-aware timestamp required")
        return stamp

    @staticmethod
    def _task_time(task_now: int | None) -> int | None:
        if task_now is None:
            return None
        if type(task_now) is not int or task_now < 0:
            raise LocalTaskLoopRejected("task_now must be a non-negative integer")
        return task_now

    def _record(self, result: TaskExecutionTick) -> None:
        with self._status_lock:
            current = self._status
            self._status = replace(
                current,
                ticks=current.ticks + 1,
                expired=current.expired + len(result.worker.expired),
                executed=current.executed + len(result.worker.executed),
                succeeded=current.succeeded + len(result.worker.succeeded),
                failed=current.failed + len(result.worker.failed),
                retried=current.retried + len(result.worker.retried),
                quarantined=current.quarantined + len(result.worker.quarantined),
                receipts=current.receipts + len(result.receipts),
                notifications=current.notifications + len(result.notifications),
            )

    def _record_error(self, error: BaseException) -> None:
        message = f"{type(error).__name__}: {error}"
        with self._status_lock:
            current = self._status
            self._status = replace(current, errors=current.errors + 1, last_error=message)

    def tick(
        self,
        *,
        task_now: int | None = None,
        now: datetime | None = None,
    ) -> TaskExecutionTick:
        """Run exactly one local worker tick and aggregate its outcome."""
        checked_task_now = self._task_time(task_now)
        stamp = self._aware_now(now)
        task_stamp = int(stamp.timestamp()) if checked_task_now is None else checked_task_now
        with self._run_lock:
            result = self._runner.tick(
                task_now=task_stamp,
                now=stamp,
                max_tasks=self._max_tasks,
                max_expiries=self._max_expiries,
            )
            self._record(result)
        return result

    def run_ticks(
        self,
        count: int,
        *,
        task_now: int | None = None,
        now: datetime | None = None,
        sleep: Callable[[float], None] = time.sleep,
        stop_event: threading.Event | None = None,
    ) -> tuple[TaskExecutionTick, ...]:
        """Run ``count`` ticks; explicit timestamps advance by the interval each tick."""
        if type(count) is not int or count < 1:
            raise LocalTaskLoopRejected("count must be a positive integer")
        if not callable(sleep):
            raise LocalTaskLoopRejected("sleep must be callable")
        if stop_event is not None and not hasattr(stop_event, "is_set"):
            raise LocalTaskLoopRejected("stop_event must provide is_set")
        checked_task_now = self._task_time(task_now)
        explicit = checked_task_now is not None or now is not None
        start_stamp: datetime | None = None
        start_task: int | None = None
        if explicit:
            start_stamp = self._aware_now(now)
            start_task = (
                int(start_stamp.timestamp()) if checked_task_now is None else checked_task_now
            )
        results: list[TaskExecutionTick] = []
        for step in range(count):
            if stop_event is not None and stop_event.is_set():
                break
            if step > 0:
                sleep(self._interval_seconds)
                if stop_event is not None and stop_event.is_set():
                    break
            if explicit:
                assert start_stamp is not None and start_task is not None
                elapsed = step * self._interval_seconds
                results.append(
                    self.tick(
                        task_now=start_task + int(elapsed),
                        now=start_stamp + timedelta(seconds=elapsed),
                    )
                )
            else:
                results.append(self.tick())
        return tuple(results)

    def _background_serve(self) -> None:
        remaining = self._tick_limit
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - record and keep the daemon alive
                self._record_error(exc)
            if remaining is not None:
                remaining -= 1
                if remaining == 0:
                    break
            if self._stop_event.wait(self._interval_seconds):
                break

    def start(self) -> bool:
        """Start the daemon thread; refuses to start a second loop."""
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                raise LocalTaskLoopRejected("worker loop already running")
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._background_serve,
                name="aqs-local-worker-loop",
                daemon=True,
            )
            self._thread = thread
            thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop the daemon thread if running; return whether a loop was stopped."""
        wait_seconds = _positive_seconds(timeout, "timeout")
        with self._state_lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._thread = None
                return False
            if thread is threading.current_thread():
                raise LocalTaskLoopRejected("worker loop cannot stop itself")
            self._stop_event.set()
        thread.join(wait_seconds)
        if thread.is_alive():
            raise LocalTaskLoopRejected("worker loop did not stop within timeout")
        with self._state_lock:
            if self._thread is thread:
                self._thread = None
        return True

    def status(self) -> LoopStatus:
        """Snapshot of loop state and aggregate counters."""
        with self._status_lock:
            current = self._status
        return replace(current, running=self.running)
