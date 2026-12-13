from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event, text

from poc.events.store import OutboxStore
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import TaskState, TransitionDenied


def test_mysql_same_revision_claim_and_outbox_commit_together(retained_control_schema):
    engine = retained_control_schema
    with engine.connect() as conn:
        print(f"MySQL version: {conn.execute(text('SELECT VERSION()')).scalar_one()}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("mysql-fixture", max_attempts=2, lease_duration=5, retry_delay=3, now=10)
    aligned = Barrier(2, timeout=5)

    def align_reads(conn, cursor, statement, params, context, executemany):
        if statement.startswith("SELECT aqs_synthetic_task_journal."):
            aligned.wait()

    def claim(worker):
        try:
            return journal.transition(
                "mysql-fixture", Command(Action.CLAIM, 0, 10, worker_id=worker)
            )
        except TransitionDenied as exc:
            assert str(exc) == "stale task revision"
            return None

    event.listen(engine, "after_cursor_execute", align_reads)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(claim, ("worker-a", "worker-b")))
    finally:
        event.remove(engine, "after_cursor_execute", align_reads)
    assert claims.count(None) == 1
    (winner,) = [claim for claim in claims if claim is not None]
    assert winner.state is TaskState.RUNNING
    checkpoint = Command(Action.CHECKPOINT, 1, 11, lease=winner.lease, digest="a" * 64)

    def fail_outbox(conn, cursor, statement, params, context, executemany):
        if statement.startswith("INSERT INTO aqs_outbox_events "):
            raise RuntimeError("fixed fault before outbox insertion")

    event.listen(engine, "before_cursor_execute", fail_outbox)
    try:
        with pytest.raises(RuntimeError, match="fixed fault"):
            journal.transition("mysql-fixture", checkpoint)
    finally:
        event.remove(engine, "before_cursor_execute", fail_outbox)
    assert journal.load("mysql-fixture") == winner
    assert len(OutboxStore(engine).authoritative_events()) == 2

    updated = journal.transition("mysql-fixture", checkpoint)
    engine.dispose()
    assert SyntheticTaskJournal(engine).load("mysql-fixture") == updated
    assert updated.checkpoint == "a" * 64
    versions = {
        item["aggregate_version"]: item["event_type"]
        for item in OutboxStore(engine).authoritative_events()
    }
    assert versions == {
        1: "synthetic.task.created",
        2: "synthetic.task.claim",
        3: "synthetic.task.checkpoint",
    }
