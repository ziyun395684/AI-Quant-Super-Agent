import pytest
from datetime import UTC, datetime, timedelta
from sqlalchemy import create_engine
from poc.events.store import OutboxStore
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_wakeup import SyntheticTaskWakeups, WakeupRejected

NOW = datetime(2026, 12, 13, tzinfo=UTC)

def test_task_events_wake_only_ready_or_retryable_tasks(tmp_path):
    db = tmp_path / "wake.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=1)
    wakeups = SyntheticTaskWakeups(db)
    events = OutboxStore(engine).authoritative_events()
    event = events[0]
    from poc.events.store import Event
    evt = Event(event["event_id"], event["aggregate_id"], event["aggregate_version"], event["event_type"], event["payload"], event["created_at"].replace(tzinfo=UTC) if event["created_at"].tzinfo is None else event["created_at"])
    assert wakeups.consume(evt)
    assert not wakeups.consume(evt)
    claim_time = evt.created_at.replace(tzinfo=UTC) + timedelta(seconds=1)
    claimed = wakeups.claim("worker-1", now=claim_time)
    assert len(claimed) == 1 and claimed[0]["task_id"] == "task-1"
    with pytest.raises(WakeupRejected, match="lease lost"):
        wakeups.acknowledge(evt.event_id, "worker-2", now=claim_time + timedelta(seconds=1), generation=1)
    wakeups.acknowledge(evt.event_id, "worker-1", now=claim_time + timedelta(seconds=1), generation=1)
    assert wakeups.claim("worker-1", now=claim_time + timedelta(seconds=2)) == ()
    wakeups.close()
    engine.dispose()

def test_expired_wakeup_lease_can_be_reclaimed(tmp_path):
    db = tmp_path / "lease.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("task-2", max_attempts=1, lease_duration=10, retry_delay=2, now=1)
    wakeups = SyntheticTaskWakeups(db)
    row = OutboxStore(engine).authoritative_events()[0]
    from poc.events.store import Event
    evt = Event(row["event_id"], row["aggregate_id"], row["aggregate_version"], row["event_type"], row["payload"], row["created_at"].replace(tzinfo=UTC) if row["created_at"].tzinfo is None else row["created_at"])
    wakeups.consume(evt)
    claim_time = evt.created_at.replace(tzinfo=UTC) + timedelta(seconds=1)
    first = wakeups.claim("worker-1", now=claim_time, lease_seconds=2)[0]
    second = wakeups.claim("worker-2", now=claim_time + timedelta(seconds=3), lease_seconds=2)[0]
    assert first["event_id"] == second["event_id"]
    assert second["attempts"] == 2
    with pytest.raises(WakeupRejected):
        wakeups.acknowledge(evt.event_id, "worker-1", now=claim_time + timedelta(seconds=3), generation=1)
    wakeups.acknowledge(evt.event_id, "worker-2", now=claim_time + timedelta(seconds=4), generation=2)
    wakeups.close()
    engine.dispose()


def test_acknowledgement_is_idempotent_after_client_retry(tmp_path):
    db = tmp_path / "ack.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("task-3", max_attempts=1, lease_duration=10, retry_delay=2, now=1)
    wakeups = SyntheticTaskWakeups(db)
    row = OutboxStore(engine).authoritative_events()[0]
    from poc.events.store import Event
    evt = Event(row["event_id"], row["aggregate_id"], row["aggregate_version"], row["event_type"], row["payload"], row["created_at"].replace(tzinfo=UTC) if row["created_at"].tzinfo is None else row["created_at"])
    wakeups.consume(evt)
    now = evt.created_at.replace(tzinfo=UTC) + timedelta(seconds=1)
    wakeups.claim("worker-1", now=now)
    assert wakeups.acknowledge(evt.event_id, "worker-1", now=now+timedelta(seconds=1), generation=1) is True
    assert wakeups.acknowledge(evt.event_id, "worker-1", now=now+timedelta(seconds=2), generation=1) is False
    assert wakeups.claim("worker-2", now=now+timedelta(seconds=3)) == ()
    wakeups.close()
    engine.dispose()


def test_existing_wakeup_table_migrates_ack_columns(tmp_path):
    import sqlite3
    db = tmp_path / "legacy.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE m04_task_wakeups (event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, state TEXT NOT NULL, available_at TEXT NOT NULL, lease_owner TEXT, lease_until TEXT, attempts INTEGER NOT NULL DEFAULT 0)")
    wakeups = SyntheticTaskWakeups(db)
    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(m04_task_wakeups)")}
    assert {"status", "acknowledged_by", "acknowledged_at"} <= columns
    wakeups.close()


def test_nonready_events_advance_inbox_sequence(tmp_path):
    from poc.events.store import Event
    from poc.scheduler.task_journal import Action, Command
    db = tmp_path / "sequence.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("task-4", max_attempts=2, lease_duration=10, retry_delay=2, now=1)
    active = journal.transition("task-4", Command(Action.CLAIM, 0, 1, worker_id="A05"))
    journal.transition("task-4", Command(Action.FAIL, 1, 2, lease=active.lease))
    wakeups = SyntheticTaskWakeups(db)
    for row in OutboxStore(engine).authoritative_events():
        event = Event(row["event_id"], row["aggregate_id"], row["aggregate_version"],
                      row["event_type"], row["payload"], row["created_at"].replace(tzinfo=UTC))
        assert wakeups.consume(event)
    assert wakeups.claim("worker", now=event.created_at + timedelta(seconds=1)) == ()
    claimed = wakeups.claim("worker", now=event.created_at + timedelta(seconds=2))
    assert len(claimed) == 1 and claimed[0]["state"] == "retry_wait"
    wakeups.close()
    engine.dispose()


def test_same_owner_stale_generation_cannot_acknowledge(tmp_path):
    from poc.events.store import Event
    wakeups = SyntheticTaskWakeups(tmp_path / "fence.sqlite")
    event = Event("event-1", "task-stream", 1, "synthetic.task.created",
                  {"task_id": "task-1", "state": "ready"}, NOW)
    wakeups.consume(event)
    first = wakeups.claim("worker", now=NOW, lease_seconds=1)[0]
    second = wakeups.claim("worker", now=NOW+timedelta(seconds=2))[0]
    with pytest.raises(WakeupRejected, match="lease lost"):
        wakeups.acknowledge(event.event_id, "worker", now=NOW+timedelta(seconds=3), generation=first["attempts"])
    assert wakeups.acknowledge(event.event_id, "worker", now=NOW+timedelta(seconds=3), generation=second["attempts"])
    wakeups.close()


def test_pause_supersedes_claimed_notification(tmp_path):
    from poc.events.store import Event
    wakeups = SyntheticTaskWakeups(tmp_path / "supersede.sqlite")
    ready = Event("event-1", "task-stream", 1, "synthetic.task.created",
                  {"task_id": "task-1", "state": "ready"}, NOW)
    paused = Event("event-2", "task-stream", 2, "synthetic.task.pause",
                   {"task_id": "task-1", "state": "paused"}, NOW)
    wakeups.consume(ready)
    wakeups.claim("worker", now=NOW)
    wakeups.consume(paused)
    assert wakeups.claim("other", now=NOW+timedelta(seconds=60)) == ()
    with pytest.raises(WakeupRejected):
        wakeups.acknowledge("event-1", "worker", now=NOW, generation=1)
    wakeups.close()


def test_invalid_retry_delay_does_not_consume_event(tmp_path):
    from poc.events.store import Event
    wakeups = SyntheticTaskWakeups(tmp_path / "delay.sqlite")
    for payload in ({"schema_version": 2}, {"schema_version": 2, "delay_seconds": -1},
                    {"schema_version": 1}, {"schema_version": 2, "delay_seconds": 0}):
        event = Event("event-1", "task-stream", 1, "synthetic.task.fail",
                      {"task_id": "task-1", "state": "retry_wait", **payload}, NOW)
        with pytest.raises(WakeupRejected):
            wakeups.consume(event)
    valid = Event("event-1", "task-stream", 1, "synthetic.task.fail",
                  {"task_id": "task-1", "state": "retry_wait",
                   "schema_version": 2, "delay_seconds": 5}, NOW)
    assert wakeups.consume(valid)
    assert wakeups.claim("worker", now=NOW+timedelta(seconds=4)) == ()
    assert len(wakeups.claim("worker", now=NOW+timedelta(seconds=5))) == 1
    wakeups.close()


def test_superseded_notification_remains_invalid_after_reopen(tmp_path):
    from poc.events.store import Event
    path = tmp_path / "reopen.sqlite"
    queue = SyntheticTaskWakeups(path)
    ready = Event("event-1", "stream", 1, "synthetic.task.created",
                  {"task_id": "task-1", "state": "ready"}, NOW)
    cancelled = Event("event-2", "stream", 2, "synthetic.task.cancel",
                      {"task_id": "task-1", "state": "cancelled"}, NOW)
    queue.consume(ready)
    queue.claim("worker", now=NOW)
    queue.consume(cancelled)
    queue.close()
    queue = SyntheticTaskWakeups(path)
    assert not queue.consume(ready)
    assert queue.claim("worker", now=NOW+timedelta(seconds=60)) == ()
    with pytest.raises(WakeupRejected):
        queue.acknowledge("event-1", "worker", now=NOW, generation=1)
    queue.close()


def test_dependent_task_wakeup_waits_for_parent_success(tmp_path):
    from poc.events.store import Event
    from poc.scheduler.task_journal import Action, Command
    from poc.scheduler.task_state import TransitionDenied
    db = tmp_path / "dependency.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("parent", max_attempts=1, lease_duration=10, retry_delay=2, now=1)
    journal.create("child", max_attempts=1, lease_duration=10, retry_delay=2, now=1,
                   depends_on=("parent",))
    wakeups = SyntheticTaskWakeups(db)
    events = OutboxStore(engine).authoritative_events()
    for row in events:
        event = Event(row["event_id"], row["aggregate_id"], row["aggregate_version"],
                      row["event_type"], row["payload"],
                      row["created_at"].replace(tzinfo=UTC))
        wakeups.consume(event)
    claim_time = events[-1]["created_at"].replace(tzinfo=UTC) + timedelta(seconds=1)
    claimed = wakeups.claim("worker", now=claim_time, limit=1)
    assert [row["task_id"] for row in claimed] == ["parent"]
    with pytest.raises(TransitionDenied, match="dependency"):
        journal.transition("child", Command(
            Action.CLAIM, 0, 10, worker_id="worker"))
    parent = journal.transition("parent", Command(Action.CLAIM, 0, 10, worker_id="worker"))
    journal.transition("parent", Command(Action.SUCCEED, 1, 11, lease=parent.lease,
                                          digest="a" * 64))
    # The parent's terminal event supersedes its own old wake-up; child becomes eligible.
    for row in OutboxStore(engine).authoritative_events():
        wakeups.consume(Event(row["event_id"], row["aggregate_id"], row["aggregate_version"],
                              row["event_type"], row["payload"], row["created_at"].replace(tzinfo=UTC)))
    child_claim = wakeups.claim("worker-2", now=claim_time + timedelta(seconds=2))
    assert [row["task_id"] for row in child_claim] == ["child"]
    wakeups.close()
    engine.dispose()


def test_legacy_journal_notification_is_bound_on_migration(tmp_path):
    import sqlite3
    db = tmp_path / "legacy-bound.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{db}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    journal.create("parent", max_attempts=1, lease_duration=10, retry_delay=2, now=1)
    journal.create("child", max_attempts=1, lease_duration=10, retry_delay=2, now=1,
                   depends_on=("parent",))
    row = next(r for r in OutboxStore(engine).authoritative_events()
               if r["payload"]["task_id"] == "child")
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE m04_task_wakeups (event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, state TEXT NOT NULL, available_at TEXT NOT NULL, lease_owner TEXT, lease_until TEXT, attempts INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO m04_task_wakeups(event_id,task_id,state,available_at) VALUES(?,?,?,?)",
                     (row["event_id"], "child", "ready", NOW.isoformat(timespec="microseconds")))
    queue = SyntheticTaskWakeups(db)
    assert queue.claim("worker", now=NOW) == ()
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT journal_bound FROM m04_task_wakeups").fetchone() == (1,)
    queue.close()
    engine.dispose()
