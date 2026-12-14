import pytest
from sqlalchemy import create_engine

from poc.events.store import OutboxStore
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import Priority, TaskState, TransitionDenied


def open_journal(path):
    engine = create_engine(f"sqlite+pysqlite:///{path}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    return engine, journal


def create(
    journal, task_id, *, now=10, priority=Priority.ACTIVE_RESEARCH, depends_on=(), dedupe_key=None
):
    return journal.create(
        task_id,
        max_attempts=2,
        lease_duration=5,
        retry_delay=3,
        now=now,
        priority=priority,
        depends_on=depends_on,
        dedupe_key=dedupe_key,
    )


def event_types(engine):
    return [item["event_type"] for item in OutboxStore(engine).authoritative_events()]


def test_priority_defaults_and_rejects_non_enum_values(tmp_path):
    _, journal = open_journal(tmp_path / "default.sqlite")
    assert create(journal, "research").priority is Priority.ACTIVE_RESEARCH
    for label, invalid in (("label", "P0"), ("zero", 0), ("bool", True), ("none", None)):
        with pytest.raises(TransitionDenied, match="invalid task priority"):
            create(journal, f"bad-{label}", priority=invalid)


def test_claim_next_follows_priority_then_ready_time(tmp_path):
    _, journal = open_journal(tmp_path / "order.sqlite")
    create(journal, "background", priority=Priority.BACKGROUND)
    create(journal, "audit", priority=Priority.INDEPENDENT_AUDIT)
    create(journal, "safety", priority=Priority.SAFETY)
    create(journal, "safety-later", priority=Priority.SAFETY, now=20)

    assert [journal.claim_next("worker", now=25).task_id for _ in range(4)] == [
        "safety",
        "safety-later",
        "audit",
        "background",
    ]
    assert journal.claim_next("worker", now=25) is None


def test_high_priority_cannot_bypass_dependency_or_attempt_gates(tmp_path):
    _, journal = open_journal(tmp_path / "gates.sqlite")
    create(journal, "parent")
    create(journal, "urgent-child", priority=Priority.SAFETY, depends_on=("parent",))
    assert journal.claim_next("worker", now=10).task_id == "parent"
    assert journal.claim_next("worker", now=10) is None

    create(journal, "spent", priority=Priority.SAFETY)
    for moment in (11, 14):
        claimed = journal.claim_next("worker", now=moment)
        assert claimed.task_id == "spent"
        journal.transition(
            "spent", Command(Action.FAIL, claimed.revision, moment, lease=claimed.lease)
        )
    assert journal.load("spent").state is TaskState.FAILED
    assert journal.claim_next("worker", now=20) is None


def test_only_commander_reprioritizes_unfinished_work(tmp_path):
    engine, journal = open_journal(tmp_path / "adjust.sqlite")
    create(journal, "task")
    changed = journal.set_priority("task", Priority.HUMAN_DIRECTIVE, actor=AgentId.A00, now=11)
    assert (changed.priority, changed.revision) == (Priority.HUMAN_DIRECTIVE, 1)

    with pytest.raises(TransitionDenied, match="commander"):
        journal.set_priority("task", Priority.SAFETY, actor=AgentId.A02, now=12)
    with pytest.raises(TransitionDenied, match="invalid task priority"):
        journal.set_priority("task", Priority.SAFETY.value, actor=AgentId.A00, now=12)
    assert event_types(engine) == ["synthetic.task.created", "synthetic.task.priority_changed"]

    journal.transition("task", Command(Action.CANCEL, 1, 12))
    assert journal.load("task").state is TaskState.CANCELLED
    with pytest.raises(TransitionDenied, match="terminal"):
        journal.set_priority("task", Priority.SAFETY, actor=AgentId.A00, now=13)


def test_dedupe_reuses_unfinished_duplicate_and_allows_new_attempt_after_terminal(tmp_path):
    engine, journal = open_journal(tmp_path / "dedupe.sqlite")
    first = create(journal, "attempt-1", dedupe_key="bt:EURUSD:daily")
    duplicate = create(journal, "attempt-2", dedupe_key="bt:EURUSD:daily", priority=Priority.SAFETY)
    assert (duplicate.task_id, duplicate.priority) == (first.task_id, Priority.ACTIVE_RESEARCH)
    assert event_types(engine) == ["synthetic.task.created"]
    with pytest.raises(TransitionDenied):
        journal.load("attempt-2")

    journal.transition("attempt-1", Command(Action.CANCEL, 0, 11))
    replacement = create(journal, "attempt-3", dedupe_key="bt:EURUSD:daily", now=12)
    assert replacement.task_id == "attempt-3"
    assert create(journal, "attempt-4", dedupe_key="bt:EURUSD:daily", now=12).task_id == "attempt-3"
    assert sorted(event_types(engine)) == [
        "synthetic.task.cancel",
        "synthetic.task.created",
        "synthetic.task.created",
    ]
    for label, invalid in (("blank", ""), ("space", "bad key"), ("number", 7)):
        with pytest.raises(TransitionDenied, match="invalid dedupe key"):
            create(journal, f"invalid-{label}", dedupe_key=invalid)


def test_priority_and_dedupe_survive_reopen(tmp_path):
    path = tmp_path / "reopen.sqlite"
    engine, journal = open_journal(path)
    create(journal, "task", priority=Priority.SAFETY, dedupe_key="once")
    journal.set_priority("task", Priority.BACKGROUND, actor=AgentId.A00, now=11)
    engine.dispose()

    engine, reopened = open_journal(path)
    assert reopened.load("task").priority is Priority.BACKGROUND
    assert create(reopened, "duplicate", dedupe_key="once").task_id == "task"
    engine.dispose()
