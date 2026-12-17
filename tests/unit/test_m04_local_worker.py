"""Local verification: deterministic synthetic worker execution over M04 tasks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.local_worker import (
    LocalSyntheticWorker,
    LocalWorkerRejected,
    WorkerTick,
    synthetic_result_digest,
)
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_recovery import SyntheticTaskRecovery
from poc.scheduler.task_state import Priority, TaskState


def setup(tmp_path: Path, *, failures: frozenset[str] = frozenset()):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'worker.sqlite3'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    dispatcher = SyntheticAgentDispatcher(journal)
    recovery = SyntheticTaskRecovery(journal)
    worker = LocalSyntheticWorker(journal, simulated_failures=failures)
    return engine, journal, dispatcher, recovery, worker


def test_tick_claims_and_finishes_ready_task_with_synthetic_digest(tmp_path: Path) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=3, lease_duration=60, retry_delay=5, now=100)

        tick = worker.tick(100)

        assert tick == WorkerTick(executed=("T1",), succeeded=("T1",))
        task = journal.load("T1")
        assert task.state is TaskState.SUCCEEDED
        assert task.attempts == 1
        assert task.revision == 2
        assert task.result == synthetic_result_digest("T1", 1)
        assert task.result == hashlib.sha256(b"local-synthetic-worker:T1:1").hexdigest()
        assert journal.assignment("T1") == {
            "agent_id": "A05",
            "work_type": "BACKTEST",
            "required_tools": [],
        }
    finally:
        engine.dispose()


def test_simulated_failure_retries_then_exhausts_attempts(tmp_path: Path) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(tmp_path, failures=frozenset({"T-F"}))
    try:
        journal.create("T-F", max_attempts=2, lease_duration=60, retry_delay=5, now=100)

        first = worker.tick(100)
        assert first == WorkerTick(executed=("T-F",), retried=("T-F",))
        task = journal.load("T-F")
        assert task.state is TaskState.RETRY_WAIT
        assert task.attempts == 1
        assert task.ready_at == 105

        assert worker.tick(104) == WorkerTick()
        second = worker.tick(105)
        assert second == WorkerTick(executed=("T-F",), failed=("T-F",))
        task = journal.load("T-F")
        assert task.state is TaskState.FAILED
        assert task.attempts == 2
        assert task.result is None
        assert worker.tick(106) == WorkerTick()
    finally:
        engine.dispose()


def test_dependent_chain_respects_budget_and_starts_parent_first(tmp_path: Path) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create("A-PARENT", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
        journal.create(
            "B-CHILD",
            max_attempts=2,
            lease_duration=60,
            retry_delay=5,
            now=100,
            depends_on=("A-PARENT",),
        )

        first = worker.tick(100, max_tasks=1)
        assert first == WorkerTick(executed=("A-PARENT",), succeeded=("A-PARENT",))
        assert journal.load("B-CHILD").state is TaskState.READY

        second = worker.tick(100, max_tasks=1)
        assert second == WorkerTick(executed=("B-CHILD",), succeeded=("B-CHILD",))
        assert journal.load("B-CHILD").state is TaskState.SUCCEEDED
    finally:
        engine.dispose()


def test_waiting_child_is_not_executed_when_parent_retries(tmp_path: Path) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(
        tmp_path, failures=frozenset({"A-PARENT"})
    )
    try:
        journal.create("A-PARENT", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
        journal.create(
            "B-CHILD",
            max_attempts=2,
            lease_duration=60,
            retry_delay=5,
            now=100,
            depends_on=("A-PARENT",),
        )

        tick = worker.tick(100, max_tasks=5)

        assert tick == WorkerTick(executed=("A-PARENT",), retried=("A-PARENT",))
        assert journal.load("B-CHILD").state is TaskState.READY
        assert journal.load("B-CHILD").attempts == 0
    finally:
        engine.dispose()


def test_quarantined_task_is_skipped_until_released(tmp_path: Path) -> None:
    engine, journal, _dispatcher, recovery, worker = setup(tmp_path)
    try:
        journal.create("T-Q", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
        recovery.quarantine("T-Q", reason="manual_hold", now=100)

        assert worker.tick(100) == WorkerTick()
        assert journal.load("T-Q").state is TaskState.PAUSED

        recovery.release("T-Q", now=100)
        tick = worker.tick(100)
        assert tick == WorkerTick(executed=("T-Q",), succeeded=("T-Q",))
        assert journal.load("T-Q").state is TaskState.SUCCEEDED
    finally:
        engine.dispose()


def test_running_task_reassigned_by_recovery_is_taken_over_and_finished(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery, worker = setup(tmp_path)
    try:
        journal.create("T-R", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        dispatcher.claim("T-R", WorkType.BACKTEST, revision=0, now=100)
        assert recovery.recover(111).retried == ("T-R",)
        assert recovery.recover(116).reassigned == ("T-R",)
        assert journal.load("T-R").state is TaskState.RUNNING

        tick = worker.tick(116)

        assert tick == WorkerTick(executed=("T-R",), succeeded=("T-R",))
        task = journal.load("T-R")
        assert task.state is TaskState.SUCCEEDED
        assert task.attempts == 2
        assert task.result == synthetic_result_digest("T-R", 2)
    finally:
        engine.dispose()


def test_expired_lease_is_scanned_and_exhausted_task_fails_without_execution(
    tmp_path: Path,
) -> None:
    engine, journal, dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create("T-X", max_attempts=1, lease_duration=10, retry_delay=5, now=100)
        dispatcher.claim("T-X", WorkType.BACKTEST, revision=0, now=100)

        tick = worker.tick(111)

        assert tick == WorkerTick(expired=("T-X",), failed=("T-X",))
        assert tick.executed == ()
        assert journal.load("T-X").state is TaskState.FAILED
    finally:
        engine.dispose()


def test_tampered_assignment_is_quarantined_instead_of_executed(tmp_path: Path) -> None:
    engine, journal, dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create("T-BAD", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        dispatch = dispatcher.claim("T-BAD", WorkType.BACKTEST, revision=0, now=100)
        dispatcher.fail(dispatch, now=101)
        key = hashlib.sha256(b"T-BAD").hexdigest()
        tampered = json.dumps({"agent_id": "A09", "work_type": "backtest", "required_tools": []})
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE aqs_synthetic_task_assignment SET binding = ? WHERE task_key = ?",
                (tampered, key),
            )

        tick = worker.tick(106)

        assert tick == WorkerTick(quarantined=("T-BAD",))
        assert tick.executed == ()
        assert journal.load("T-BAD").state is TaskState.PAUSED
    finally:
        engine.dispose()


def test_priority_order_picks_highest_priority_first(tmp_path: Path) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create(
            "T-BACKGROUND",
            max_attempts=2,
            lease_duration=60,
            retry_delay=5,
            now=100,
            priority=Priority.BACKGROUND,
        )
        journal.create(
            "T-SAFETY",
            max_attempts=2,
            lease_duration=60,
            retry_delay=5,
            now=100,
            priority=Priority.SAFETY,
        )

        tick = worker.tick(100, max_tasks=1)

        assert tick == WorkerTick(executed=("T-SAFETY",), succeeded=("T-SAFETY",))
        assert journal.load("T-BACKGROUND").state is TaskState.READY
    finally:
        engine.dispose()


def test_worker_honours_persisted_work_type_when_reclaiming_retry(tmp_path: Path) -> None:
    engine, journal, dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create("T-DATA", max_attempts=2, lease_duration=10, retry_delay=5, now=100)
        dispatch = dispatcher.claim("T-DATA", WorkType.DATA_RESEARCH, revision=0, now=100)
        assert dispatch.assignment.agent_id is AgentId.A03
        dispatcher.fail(dispatch, now=101)

        tick = worker.tick(106)

        assert tick == WorkerTick(executed=("T-DATA",), succeeded=("T-DATA",))
        task = journal.load("T-DATA")
        assert task.attempts == 2
        assert task.result == synthetic_result_digest("T-DATA", 2)
        assert journal.assignment("T-DATA")["agent_id"] == "A03"
    finally:
        engine.dispose()


def test_tick_budget_is_bounded_and_repeated_ticks_are_idempotent(tmp_path: Path) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(tmp_path)
    try:
        for task_id in ("T-1", "T-2", "T-3"):
            journal.create(task_id, max_attempts=2, lease_duration=60, retry_delay=5, now=100)

        first = worker.tick(100, max_tasks=2)
        assert first.executed == ("T-1", "T-2")
        assert journal.load("T-3").state is TaskState.READY

        second = worker.tick(100, max_tasks=2)
        assert second == WorkerTick(executed=("T-3",), succeeded=("T-3",))
        assert worker.tick(101) == WorkerTick()
        assert worker.tick(101).empty is True
    finally:
        engine.dispose()


@pytest.mark.parametrize("bad_now", [-1, 1.5, True, "100"])
def test_invalid_timestamps_and_budgets_are_rejected(tmp_path: Path, bad_now) -> None:
    engine, journal, _dispatcher, _recovery, worker = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
        with pytest.raises(LocalWorkerRejected, match="timestamp"):
            worker.tick(bad_now)
        with pytest.raises(LocalWorkerRejected, match="max_tasks"):
            worker.tick(100, max_tasks=0)
        with pytest.raises(LocalWorkerRejected, match="max_expiries"):
            worker.tick(100, max_expiries=0)
    finally:
        engine.dispose()


def test_constructor_and_digest_validation(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'validation.sqlite3'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    try:
        with pytest.raises(LocalWorkerRejected, match="typed task journal"):
            LocalSyntheticWorker(object())  # type: ignore[arg-type]
        with pytest.raises(LocalWorkerRejected, match="typed default work type"):
            LocalSyntheticWorker(journal, work_type="BACKTEST")  # type: ignore[arg-type]
        with pytest.raises(LocalWorkerRejected, match="simulated failures"):
            LocalSyntheticWorker(journal, simulated_failures=["T1"])  # type: ignore[arg-type]
        with pytest.raises(LocalWorkerRejected, match="task id"):
            synthetic_result_digest("", 1)
        with pytest.raises(LocalWorkerRejected, match="attempt"):
            synthetic_result_digest("T1", 0)
    finally:
        engine.dispose()
