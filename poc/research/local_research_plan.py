"""Deterministic local research plan: turn a topic into linked M04 task-journal tasks.

Mechanism only: plan generation never executes workers or grants permissions; each
step still requires a host-issued claim and succeeds only after the previous step.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from poc.memory.local_research_memory import search_local_memories
from poc.memory.synthetic_store import MemoryRecord, MemoryType
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import Priority, Task

_PLAN_DEDUPE_PREFIX = "research-plan"


class ResearchPlanRejected(ValueError):
    """The research plan cannot be generated from the supplied input."""


@dataclass(frozen=True)
class ResearchPlanStep:
    task_id: str
    title: str
    work_type: WorkType
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class LocalResearchPlan:
    topic: str
    topic_key: str
    steps: tuple[ResearchPlanStep, ...]


_STAGES = (
    ("data", "冻结本地数据快照", WorkType.DATA_RESEARCH),
    ("protocol", "冻结研究假设与实验协议", WorkType.HYPOTHESIS),
    ("backtest", "登记并运行本地收盘回测", WorkType.BACKTEST),
    ("walk-forward", "运行样本外 walk-forward 评估", WorkType.BACKTEST),
    ("robustness", "运行稳健性与费用压力重跑", WorkType.BACKTEST),
    ("report", "汇总研究报告与结果对比", WorkType.ASSET_KNOWLEDGE),
    ("review", "整理独立复核与准入材料", WorkType.INDEPENDENT_AUDIT),
)


def _clean_topic(topic: str) -> str:
    if not isinstance(topic, str):
        raise ResearchPlanRejected("topic must be a string")
    if any(ord(ch) < 32 for ch in topic):
        raise ResearchPlanRejected("topic must not contain control characters")
    cleaned = " ".join(topic.split())
    if not cleaned or len(cleaned) > 120:
        raise ResearchPlanRejected("topic must be 1..120 characters")
    return cleaned


def build_local_research_plan(topic: str) -> LocalResearchPlan:
    cleaned = _clean_topic(topic)
    topic_key = sha256(cleaned.casefold().encode("utf-8")).hexdigest()[:12].upper()
    steps: list[ResearchPlanStep] = []
    previous: tuple[str, ...] = ()
    for stage, title, work_type in _STAGES:
        task_id = f"RESEARCH-{topic_key}-{stage}"
        steps.append(ResearchPlanStep(task_id, title, work_type, previous))
        previous = (task_id,)
    return LocalResearchPlan(cleaned, topic_key, tuple(steps))


def create_local_research_plan(
    journal: SyntheticTaskJournal,
    topic: str,
    *,
    now: int,
    priority: Priority = Priority.ACTIVE_RESEARCH,
    max_attempts: int = 1,
    lease_duration: int = 300,
    retry_delay: int = 30,
    depends_on: tuple[str, ...] = (),
) -> tuple[Task, ...]:
    """Create the linked plan tasks once; existing task ids are reused, never duplicated."""
    if type(now) is not int or now < 0:
        raise ResearchPlanRejected("invalid plan time")
    if type(depends_on) is not tuple or any(
        not isinstance(parent, str) or not parent for parent in depends_on
    ):
        raise ResearchPlanRejected("invalid plan dependencies")
    plan = build_local_research_plan(topic)
    existing = {task.task_id: task for task in journal.list_tasks()}
    tasks: list[Task] = []
    for index, step in enumerate(plan.steps):
        if step.task_id in existing:
            tasks.append(existing[step.task_id])
            continue
        parents = step.depends_on + (depends_on if index == 0 else ())
        task = journal.create(
            step.task_id,
            max_attempts=max_attempts,
            lease_duration=lease_duration,
            retry_delay=retry_delay,
            now=now,
            depends_on=parents,
            priority=priority,
            dedupe_key=f"{_PLAN_DEDUPE_PREFIX}:{plan.topic_key}:{index}",
        )
        tasks.append(task)
    return tuple(tasks)


def render_local_research_plan(plan: LocalResearchPlan) -> str:
    lines = [f"研究计划：{plan.topic}（{plan.topic_key}）"]
    for step in plan.steps:
        deps = "、".join(step.depends_on) if step.depends_on else "无"
        lines.append(f"- {step.task_id} [{step.work_type.value}] {step.title}；依赖：{deps}")
    return "\n".join(lines)


def prior_research_memories(
    memory_database: Path,
    topic: str,
    *,
    actor: str = "A00",
    as_of: datetime | None = None,
    limit: int = 5,
) -> tuple[MemoryRecord, ...]:
    """AUT-003 local slice: recall validated experiment memories before planning; no file → no history."""
    cleaned = _clean_topic(topic)
    if not memory_database.exists():
        return ()
    return search_local_memories(
        memory_database,
        query=cleaned,
        actor=actor,
        as_of=as_of,
        memory_type=MemoryType.EXPERIMENT,
        limit=limit,
    )


def render_prior_research(records: Sequence[MemoryRecord]) -> str:
    if not records:
        return "相关历史研究：无"
    lines = [f"相关历史研究（{len(records)}）："]
    for record in records:
        lines.append(f"- {record.memory_id}：{record.content}")
    return "\n".join(lines)
