"""Local research plan generation and linked M04 task dependencies."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.memory.synthetic_store import MemoryType, MemoryVisibility, SyntheticMemoryStore
from poc.research.local_research_plan import (
    ResearchPlanRejected,
    build_local_research_plan,
    create_local_research_plan,
    prior_research_memories,
    render_local_research_plan,
    render_prior_research,
)
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import TaskState

ROOT = Path(__file__).resolve().parents[2]
NOW = 1_000


def _journal(path: Path) -> SyntheticTaskJournal:
    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{path}"))
    journal.initialize()
    return journal


def test_build_plan_is_deterministic_and_chained():
    plan = build_local_research_plan("  动量  策略 ")
    assert plan.topic == "动量 策略"
    assert [step.task_id for step in plan.steps] == [
        f"RESEARCH-{plan.topic_key}-{stage}"
        for stage in (
            "data",
            "protocol",
            "backtest",
            "walk-forward",
            "robustness",
            "report",
            "review",
        )
    ]
    assert plan.steps[0].depends_on == ()
    for previous, step in zip(plan.steps, plan.steps[1:], strict=False):
        assert step.depends_on == (previous.task_id,)
    assert plan.steps[0].work_type is WorkType.DATA_RESEARCH
    assert plan.steps[-1].work_type is WorkType.INDEPENDENT_AUDIT
    assert build_local_research_plan("动量 策略") == plan
    assert "研究计划：动量 策略" in render_local_research_plan(plan)


@pytest.mark.parametrize("topic", ["", "   ", "x" * 121, 5, "动量\x01策略"])
def test_build_plan_rejects_invalid_topic(topic):
    with pytest.raises(ResearchPlanRejected):
        build_local_research_plan(topic)


def test_create_plan_writes_linked_tasks(tmp_path):
    journal = _journal(tmp_path / "tasks.sqlite3")
    tasks = create_local_research_plan(journal, "local momentum", now=NOW)
    assert len(tasks) == 7
    assert all(task.state is TaskState.READY for task in tasks)
    assert journal.dependency_status(tasks[0].task_id) == "READY"
    assert journal.dependency_status(tasks[1].task_id) == "WAITING"
    claimed = journal.claim_next("A00", now=NOW)
    assert claimed is not None and claimed.task_id == tasks[0].task_id
    second = journal.transition(
        claimed.task_id,
        Command(Action.SUCCEED, claimed.revision, NOW, lease=claimed.lease, digest="a" * 64),
    )
    assert second.state is TaskState.SUCCEEDED
    assert journal.dependency_status(tasks[1].task_id) == "READY"
    next_task = journal.claim_next("A00", now=NOW)
    assert next_task is not None and next_task.task_id == tasks[1].task_id


def test_create_plan_is_idempotent(tmp_path):
    journal = _journal(tmp_path / "tasks.sqlite3")
    first = create_local_research_plan(journal, "local momentum", now=NOW)
    second = create_local_research_plan(journal, "LOCAL momentum", now=NOW + 5)
    assert [t.task_id for t in first] == [t.task_id for t in second]
    assert len(journal.list_tasks()) == 7


def test_plan_respects_existing_seed_dependency(tmp_path):
    journal = _journal(tmp_path / "tasks.sqlite3")
    journal.create(
        "SEED",
        max_attempts=1,
        lease_duration=10,
        retry_delay=1,
        now=NOW,
    )
    claimed = journal.claim_next("A00", now=NOW)
    assert claimed is not None
    journal.transition(
        claimed.task_id,
        Command(Action.SUCCEED, claimed.revision, NOW, lease=claimed.lease, digest="b" * 64),
    )
    tasks = create_local_research_plan(journal, "seeded", now=NOW, depends_on=("SEED",))
    assert journal.dependency_status(tasks[0].task_id) == "READY"
    journal.create(
        "BLOCKED-SEED",
        max_attempts=1,
        lease_duration=10,
        retry_delay=1,
        now=NOW,
    )
    blocked = create_local_research_plan(journal, "blocked", now=NOW, depends_on=("BLOCKED-SEED",))
    assert journal.dependency_status(blocked[0].task_id) == "WAITING"


def test_cli_creates_and_reuses_plan(tmp_path):
    database = tmp_path / "tasks.sqlite3"
    command = [
        sys.executable,
        str(ROOT / "scripts" / "run_local_plan.py"),
        "--database",
        str(database),
        "--topic",
        "本地动量策略",
        "--now",
        "1000",
    ]
    first = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=True)
    assert "研究计划：本地动量策略" in first.stdout
    assert "任务数：7" in first.stdout
    second = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=True)
    assert "任务数：7" in second.stdout
    journal = _journal(database)
    assert len(journal.list_tasks()) == 7


def test_prior_research_memories_without_database_returns_empty(tmp_path):
    missing = tmp_path / "missing-memory.sqlite3"
    assert prior_research_memories(missing, "本地动量策略") == ()
    assert not missing.exists()
    assert render_prior_research(()) == "相关历史研究：无"


def test_prior_research_memories_returns_only_verified_experiments(tmp_path):
    database = tmp_path / "memory.sqlite3"
    store = SyntheticMemoryStore(database)
    created = datetime(2026, 1, 1, tzinfo=UTC)
    record = store.add(
        "MEM-TOPIC-1",
        MemoryType.EXPERIMENT,
        "A00",
        MemoryVisibility.SHARED,
        "本地研究实验 PROTO/ATT：本地动量策略 收益 1.20%",
        "a" * 64,
        experiment_digest="b" * 64,
        created_at=created,
        confidence=0.5,
        event_id="EVT-TOPIC-1",
    )
    assert prior_research_memories(database, "本地动量策略", as_of=created) == ()
    store.verify(
        "MEM-TOPIC-1",
        reviewer_agent="A06",
        verified_at=created,
        accepted=True,
        event_id="VFY-TOPIC-1",
    )
    store.add(
        "MEM-TOPIC-2",
        MemoryType.MARKET,
        "A00",
        MemoryVisibility.SHARED,
        "市场记录 本地动量策略",
        "c" * 64,
        experiment_digest=None,
        created_at=created,
        confidence=0.5,
        event_id="EVT-TOPIC-2",
    )
    found = prior_research_memories(database, "本地动量策略", as_of=created)
    assert [item.memory_id for item in found] == [record.memory_id]
    assert "MEM-TOPIC-1" in render_prior_research(found)


def test_cli_prints_prior_research_when_memory_database_given(tmp_path):
    database = tmp_path / "tasks.sqlite3"
    memory = tmp_path / "memory.sqlite3"
    command = [
        sys.executable,
        str(ROOT / "scripts" / "run_local_plan.py"),
        "--database",
        str(database),
        "--topic",
        "本地动量策略",
        "--now",
        "1000",
        "--memory-database",
        str(memory),
    ]
    first = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=True)
    assert "相关历史研究：无" in first.stdout
    assert not memory.exists()
    store = SyntheticMemoryStore(memory)
    created = datetime.now(UTC) - timedelta(minutes=1)
    store.add(
        "MEM-TOPIC-9",
        MemoryType.EXPERIMENT,
        "A00",
        MemoryVisibility.SHARED,
        "本地研究实验 PROTO/ATT：本地动量策略 收益 2.00%",
        "d" * 64,
        experiment_digest="e" * 64,
        created_at=created,
        confidence=0.5,
        event_id="EVT-TOPIC-9",
    )
    store.verify(
        "MEM-TOPIC-9",
        reviewer_agent="A06",
        verified_at=created,
        accepted=True,
        event_id="VFY-TOPIC-9",
    )
    second = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=True)
    assert "相关历史研究（1）" in second.stdout
    assert "MEM-TOPIC-9" in second.stdout
