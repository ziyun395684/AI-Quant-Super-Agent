from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, event

from poc.events.store import OutboxStore
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import TaskState, TransitionDenied


def open_journal(path):
    engine = create_engine(f"sqlite+pysqlite:///{path}")
    return engine, SyntheticTaskJournal(engine)


def seed(journal):
    journal.initialize()
    journal.create("fixed-task", max_attempts=2, lease_duration=5, retry_delay=3, now=10)


def test_durable_reopen_preserves_lease_checkpoint_and_event_versions(tmp_path):
    path = tmp_path / "task.sqlite"
    engine, journal = open_journal(path)
    seed(journal)
    running = journal.transition("fixed-task", Command(Action.CLAIM, 0, 10, worker_id="worker"))
    saved = journal.transition(
        "fixed-task", Command(Action.CHECKPOINT, 1, 11, lease=running.lease, digest="a" * 64)
    )
    engine.dispose()
    engine, reopened = open_journal(path)
    assert reopened.load("fixed-task") == saved
    with pytest.raises(TransitionDenied, match="stale"):
        reopened.transition(
            "fixed-task", Command(Action.CHECKPOINT, 1, 11, lease=running.lease, digest="a" * 64)
        )
    expired = reopened.transition("fixed-task", Command(Action.EXPIRE, 2, 15))
    assert (expired.state, expired.checkpoint) == (TaskState.RETRY_WAIT, "a" * 64)
    events = OutboxStore(engine).authoritative_events()
    assert sorted(item["aggregate_version"] for item in events) == [1, 2, 3, 4]
    assert {tuple(sorted(item["payload"])) for item in events} == {
        ("delay_seconds", "revision", "schema_version", "state", "task_id")
    }
    assert all(item["payload"]["schema_version"] == 2 for item in events)
    assert events[-1]["payload"]["delay_seconds"] == 3
    engine.dispose()


def test_outbox_failure_rolls_back_task_write(tmp_path):
    engine, journal = open_journal(tmp_path / "atomic.sqlite")
    seed(journal)
    prior = journal.load("fixed-task")

    def fail_outbox(conn, cursor, statement, params, context, executemany):
        if statement.startswith("INSERT INTO aqs_outbox_events "):
            raise RuntimeError("synthetic outbox failure")

    event.listen(engine, "before_cursor_execute", fail_outbox)
    try:
        with pytest.raises(RuntimeError, match="outbox failure"):
            journal.transition("fixed-task", Command(Action.CLAIM, 0, 10, worker_id="worker"))
    finally:
        event.remove(engine, "before_cursor_execute", fail_outbox)
    assert journal.load("fixed-task") == prior
    assert len(OutboxStore(engine).authoritative_events()) == 1
    engine.dispose()


def test_two_readers_on_same_revision_cannot_both_claim(tmp_path):
    engine, journal = open_journal(tmp_path / "race.sqlite")
    seed(journal)
    both_read = Barrier(2, timeout=5)

    def align_reads(conn, cursor, statement, params, context, executemany):
        if statement.startswith("SELECT aqs_synthetic_task_journal."):
            both_read.wait()

    def claim(worker):
        try:
            return journal.transition("fixed-task", Command(Action.CLAIM, 0, 10, worker_id=worker))
        except TransitionDenied as exc:
            assert str(exc) == "stale task revision"
            return None

    event.listen(engine, "after_cursor_execute", align_reads)
    try:
        with ThreadPoolExecutor(max_workers=2) as threads:
            winners = [task for task in threads.map(claim, ("worker-a", "worker-b")) if task]
    finally:
        event.remove(engine, "after_cursor_execute", align_reads)
    assert len(winners) == 1 and journal.load("fixed-task") == winners[0]
    assert len(OutboxStore(engine).authoritative_events()) == 2
    engine.dispose()


def test_dependency_status_distinguishes_waiting_ready_and_blocked(tmp_path):
    engine, journal = open_journal(tmp_path / "dependency-status.sqlite")
    seed(journal)
    journal.create("child", max_attempts=1, lease_duration=5, retry_delay=2, now=10,
                   depends_on=("fixed-task",))
    assert journal.dependency_status("child") == "WAITING"
    parent = journal.transition("fixed-task", Command(Action.CLAIM, 0, 10, worker_id="worker"))
    retry = journal.transition("fixed-task", Command(Action.FAIL, 1, 11, lease=parent.lease))
    assert retry.state is TaskState.RETRY_WAIT
    second = journal.transition("fixed-task", Command(Action.CLAIM, retry.revision, 14, worker_id="worker"))
    failed = journal.transition("fixed-task", Command(Action.FAIL, second.revision, 15, lease=second.lease))
    assert failed.state is TaskState.FAILED
    assert journal.dependency_status("child") == "BLOCKED"
    with pytest.raises(TransitionDenied, match="dependency"):
        journal.transition("child", Command(Action.CLAIM, 0, 12, worker_id="worker"))
    engine.dispose()


def test_dependency_status_ready_only_after_parent_success(tmp_path):
    engine, journal = open_journal(tmp_path / "dependency-ready.sqlite")
    seed(journal)
    journal.create("child", max_attempts=1, lease_duration=5, retry_delay=2, now=10,
                   depends_on=("fixed-task",))
    parent = journal.transition("fixed-task", Command(Action.CLAIM, 0, 10, worker_id="worker"))
    journal.transition("fixed-task", Command(Action.SUCCEED, 1, 11, lease=parent.lease,
                                               digest="b" * 64))
    assert journal.dependency_status("child") == "READY"
    engine.dispose()


def test_nested_dependency_failure_propagates_to_leaf(tmp_path):
    engine, journal = open_journal(tmp_path / "nested-dependency.sqlite")
    seed(journal)
    journal.create("middle", max_attempts=1, lease_duration=5, retry_delay=2, now=10,
                   depends_on=("fixed-task",))
    journal.create("leaf", max_attempts=1, lease_duration=5, retry_delay=2, now=10,
                   depends_on=("middle",))
    assert journal.dependency_status("leaf") == "WAITING"
    parent = journal.transition("fixed-task", Command(Action.CLAIM, 0, 10, worker_id="worker"))
    retry = journal.transition("fixed-task", Command(Action.FAIL, 1, 11, lease=parent.lease))
    second = journal.transition("fixed-task", Command(Action.CLAIM, retry.revision, 14, worker_id="worker"))
    journal.transition("fixed-task", Command(Action.FAIL, second.revision, 15, lease=second.lease))
    assert journal.dependency_status("middle") == "BLOCKED"
    assert journal.dependency_status("leaf") == "BLOCKED"
    with pytest.raises(TransitionDenied, match="dependency"):
        journal.transition("leaf", Command(Action.CLAIM, 0, 16, worker_id="worker"))
    engine.dispose()
