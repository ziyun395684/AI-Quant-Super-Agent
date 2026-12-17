"""Deterministic periodic research report posted to the single public chat room.

The report is derived only from durable M04 task journal snapshots for an
explicit UTC time window. It does not call a model or invent activity; repeated
posts for the same window are idempotent.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from poc.chat.public_chat import (
    Importance,
    MessageType,
    PublicChat,
    Reference,
    Sender,
)
from poc.chat.task_receipts import ReceiptSyncRejected
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import TaskState

_STATES = tuple(TaskState)


def _utc(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ReceiptSyncRejected(f"timezone-aware {name} required")
    return value.astimezone(UTC)


def _window(since: datetime, until: datetime) -> tuple[datetime, datetime]:
    start = _utc(since, "period start")
    end = _utc(until, "period end")
    if end <= start:
        raise ReceiptSyncRejected("period end must be after period start")
    return start, end


def day_period(now: datetime) -> tuple[datetime, datetime]:
    """Return the UTC calendar-day window containing ``now``."""
    stamp = _utc(now, "report time")
    start = stamp.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def periodic_report_key(since: datetime, until: datetime) -> str:
    start, end = _window(since, until)
    return f"{start:%Y%m%dT%H%M%SZ}-{end:%Y%m%dT%H%M%SZ}"


def build_periodic_report(
    journal: SyntheticTaskJournal,
    *,
    since: datetime,
    until: datetime,
) -> dict:
    """Summarise task state at report time and task updates inside the window."""
    if not isinstance(journal, SyntheticTaskJournal):
        raise ReceiptSyncRejected("typed task journal required")
    start, end = _window(since, until)
    start_epoch = int(start.timestamp())
    end_epoch = int(end.timestamp())
    tasks = journal.list_tasks()
    counts = {state.value: 0 for state in _STATES}
    updated = {state.value: 0 for state in _STATES}
    failed_in_window: list[str] = []
    for task in tasks:
        counts[task.state.value] += 1
        if start_epoch <= task.updated_at < end_epoch:
            updated[task.state.value] += 1
            if task.state is TaskState.FAILED:
                failed_in_window.append(task.task_id)
    active_states = (
        TaskState.READY.value,
        TaskState.RUNNING.value,
        TaskState.RETRY_WAIT.value,
        TaskState.PAUSED.value,
    )
    return {
        "period_key": periodic_report_key(start, end),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "total_tasks": len(tasks),
        "state_counts": counts,
        "active_tasks": sum(counts[state] for state in active_states),
        "updated_tasks": sum(updated.values()),
        "updated_counts": updated,
        "failed_in_window": tuple(sorted(failed_in_window)),
    }


def render_periodic_report(report: dict) -> str:
    counts = report["state_counts"]
    updated = report["updated_counts"]
    lines = [
        f"定期研发报告（UTC {report['period_start']} ~ {report['period_end']}）",
        (
            f"任务总数 {report['total_tasks']}；活跃 {report['active_tasks']}"
            f"（ready {counts['ready']}、running {counts['running']}、"
            f"retry_wait {counts['retry_wait']}、paused {counts['paused']}）"
        ),
        (
            f"终态累计：成功 {counts['succeeded']}、失败 {counts['failed']}、"
            f"取消 {counts['cancelled']}"
        ),
        (
            f"本周期更新 {report['updated_tasks']} 个任务：成功 {updated['succeeded']}、"
            f"失败 {updated['failed']}、取消 {updated['cancelled']}"
        ),
    ]
    failed = report["failed_in_window"]
    if failed:
        shown = "、".join(failed[:10])
        suffix = " 等" if len(failed) > 10 else ""
        lines.append(f"本周期失败任务：{shown}{suffix}")
    else:
        lines.append("本周期失败任务：无")
    return "\n".join(lines)


def _ensure_report_table(chat: PublicChat) -> None:
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chat_periodic_reports ("
            "period_key TEXT PRIMARY KEY, message_id TEXT NOT NULL, created_at TEXT NOT NULL)"
        )


def post_periodic_report(
    journal: SyntheticTaskJournal,
    chat: PublicChat,
    *,
    since: datetime,
    until: datetime,
    now: datetime | None = None,
) -> dict:
    """Post the report once per window and return the stored chat message."""
    if not isinstance(journal, SyntheticTaskJournal) or not isinstance(chat, PublicChat):
        raise ReceiptSyncRejected("typed journal and public chat required")
    stamp = _utc(now if now is not None else datetime.now(UTC), "post time")
    report = build_periodic_report(journal, since=since, until=until)
    _ensure_report_table(chat)
    with sqlite3.connect(chat.database) as conn:
        row = conn.execute(
            "SELECT message_id FROM chat_periodic_reports WHERE period_key = ?",
            (report["period_key"],),
        ).fetchone()
    if row is not None:
        try:
            return chat.message(row[0])
        except Exception as exc:
            raise ReceiptSyncRejected("stored periodic report message is missing") from exc
    message = chat.post(
        Sender.agent(AgentId.A00),
        render_periodic_report(report),
        message_type=MessageType.TEXT,
        references=(Reference("report", report["period_key"]),),
        importance=Importance.IMPORTANT,
        now=stamp,
    )
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "INSERT INTO chat_periodic_reports (period_key, message_id, created_at) "
            "VALUES (?, ?, ?)",
            (report["period_key"], message["message_id"], stamp.isoformat()),
        )
    return message
