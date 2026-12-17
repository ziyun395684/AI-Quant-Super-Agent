"""Publish task anomaly notifications into the single public chat room.

The bridge reads durable M04 journal state only: a task that actually reached
``failed`` or whose immutable dependencies are blocked produces one structured
``incident_card`` per task/kind. It never invents an anomaly, sends external
notifications, or changes task state.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from poc.chat.public_chat import (
    ExecutionStatus,
    Importance,
    MessageType,
    PublicChat,
    Reference,
    Sender,
)
from poc.chat.task_receipts import ReceiptSyncRejected, task_link
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import TaskState

_INCIDENT_TABLE = (
    "CREATE TABLE IF NOT EXISTS chat_task_incidents ("
    "task_id TEXT NOT NULL, kind TEXT NOT NULL, revision INTEGER NOT NULL, "
    "message_id TEXT NOT NULL, created_at TEXT NOT NULL, "
    "PRIMARY KEY(task_id, kind))"
)


def _ensure_incident_table(chat: PublicChat) -> None:
    with sqlite3.connect(chat.database) as conn:
        conn.execute(_INCIDENT_TABLE)


def _already_notified(chat: PublicChat, task_id: str, kind: str) -> bool:
    _ensure_incident_table(chat)
    with sqlite3.connect(chat.database) as conn:
        row = conn.execute(
            "SELECT 1 FROM chat_task_incidents WHERE task_id = ? AND kind = ?",
            (task_id, kind),
        ).fetchone()
    return row is not None


def _record_incident(
    chat: PublicChat, task_id: str, kind: str, revision: int, message_id: str, stamp: datetime
) -> None:
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "INSERT INTO chat_task_incidents "
            "(task_id, kind, revision, message_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, kind, revision, message_id, stamp.astimezone(UTC).isoformat()),
        )


def _owner(assignment: dict | None) -> str | None:
    if not isinstance(assignment, dict):
        return None
    agent_id = assignment.get("agent_id")
    if isinstance(agent_id, str) and agent_id in {item.value for item in AgentId}:
        return agent_id
    return None


def _post_incident(
    journal: SyntheticTaskJournal,
    chat: PublicChat,
    task,
    *,
    kind: str,
    stamp: datetime,
) -> dict:
    link = task_link(chat, task.task_id) or {}
    if kind == "failed":
        severity = "high"
        summary = (
            f"任务 {task.task_id} 执行失败（尝试 {task.attempts}/{task.max_attempts}，"
            f"修订 {task.revision}）"
        )
        content = f"异常通知：{summary}，请总指挥复核。"
    else:
        severity = "medium"
        summary = (
            f"任务 {task.task_id} 因依赖异常受阻（当前状态 {task.state.value}，"
            f"修订 {task.revision}）"
        )
        content = f"异常通知：{summary}，需人工或总指挥处理前置失败任务。"
    card: dict[str, str | int] = {
        "severity": severity,
        "summary": summary,
        "task_id": task.task_id,
        "kind": kind,
        "task_state": task.state.value,
        "revision": task.revision,
    }
    if link.get("command_id"):
        card["command_id"] = link["command_id"]
    references = [Reference("task", task.task_id)]
    source_id = link.get("source_message_id")
    if isinstance(source_id, str) and source_id.startswith("MSG-"):
        references.append(Reference("message", source_id))
    owner = _owner(journal.assignment(task.task_id))
    message = chat.post(
        Sender.system(),
        content,
        message_type=MessageType.INCIDENT_CARD,
        mentions=(owner,) if owner is not None else (),
        references=tuple(references),
        card=card,
        importance=Importance.URGENT if kind == "failed" else Importance.IMPORTANT,
        execution_status=ExecutionStatus.FAILED,
        now=stamp,
    )
    _record_incident(chat, task.task_id, kind, task.revision, message["message_id"], stamp)
    return message


def notify_task_anomalies(
    journal: SyntheticTaskJournal,
    chat: PublicChat,
    *,
    now: datetime | None = None,
) -> tuple[dict, ...]:
    """Post one incident card per failed or dependency-blocked task, idempotently."""
    if not isinstance(journal, SyntheticTaskJournal) or not isinstance(chat, PublicChat):
        raise ReceiptSyncRejected("typed journal and public chat required")
    stamp = now if now is not None else datetime.now(UTC)
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ReceiptSyncRejected("timezone-aware timestamp required")
    _ensure_incident_table(chat)
    posted: list[dict] = []
    for task in journal.list_tasks():
        kind: str | None = None
        if task.state is TaskState.FAILED:
            kind = "failed"
        elif (
            task.state
            not in (
                TaskState.SUCCEEDED,
                TaskState.FAILED,
                TaskState.CANCELLED,
            )
            and journal.dependency_status(task.task_id) == "BLOCKED"
        ):
            kind = "dependency_blocked"
        if kind is None or _already_notified(chat, task.task_id, kind):
            continue
        posted.append(_post_incident(journal, chat, task, kind=kind, stamp=stamp))
    return tuple(posted)
