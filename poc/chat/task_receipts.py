"""Synchronise terminal task outcomes into the single public chat room.

M04 owns the durable task journal; this bridge publishes one chat receipt for
each task that actually reached ``succeeded`` or ``failed`` in that journal.
It does not run workers, invoke models, or fabricate an outcome: if no task
reached a terminal state, no receipt is posted.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from poc.chat.public_chat import (
    ExecutionStatus,
    Importance,
    MessageType,
    PublicChat,
    Reference,
    Sender,
)
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_result
from poc.scheduler.task_state import TaskState

_TASK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_TERMINAL = {TaskState.SUCCEEDED, TaskState.FAILED}


class ReceiptSyncRejected(ValueError):
    """The journal/chat state cannot be reconciled into a truthful receipt."""


def _chat_path(chat: PublicChat) -> str:
    return Path(chat.database).as_posix()


def _ensure_tables(chat: PublicChat) -> None:
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chat_task_links ("
            "task_id TEXT PRIMARY KEY, command_id TEXT, operation_id TEXT, "
            "source_message_id TEXT, created_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chat_task_receipts ("
            "task_id TEXT PRIMARY KEY, state TEXT NOT NULL, revision INTEGER NOT NULL, "
            "message_id TEXT NOT NULL, created_at TEXT NOT NULL)"
        )


def record_task_link(
    chat: PublicChat,
    task_id: str,
    *,
    command_id: str | None = None,
    operation_id: str | None = None,
    source_message_id: str | None = None,
    now: datetime | None = None,
) -> None:
    """Remember which human command message created a task, without changing task state."""
    if not isinstance(task_id, str) or _TASK_ID.fullmatch(task_id) is None:
        raise ReceiptSyncRejected("invalid task id")
    for name, value in (
        ("command_id", command_id),
        ("operation_id", operation_id),
        ("source_message_id", source_message_id),
    ):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ReceiptSyncRejected(f"invalid {name}")
    stamp = now if now is not None else datetime.now(UTC)
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ReceiptSyncRejected("timezone-aware timestamp required")
    _ensure_tables(chat)
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "INSERT INTO chat_task_links "
            "(task_id, command_id, operation_id, source_message_id, created_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(task_id) DO UPDATE SET "
            "command_id = COALESCE(excluded.command_id, chat_task_links.command_id), "
            "operation_id = COALESCE(excluded.operation_id, chat_task_links.operation_id), "
            "source_message_id = COALESCE("
            "excluded.source_message_id, chat_task_links.source_message_id)",
            (
                task_id,
                command_id,
                operation_id,
                source_message_id,
                stamp.astimezone(UTC).isoformat(),
            ),
        )


def task_link(chat: PublicChat, task_id: str) -> dict | None:
    _ensure_tables(chat)
    with sqlite3.connect(chat.database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT command_id, operation_id, source_message_id FROM chat_task_links "
            "WHERE task_id = ?",
            (task_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def _recorded_receipt(chat: PublicChat, task_id: str) -> str | None:
    _ensure_tables(chat)
    with sqlite3.connect(chat.database) as conn:
        row = conn.execute(
            "SELECT state FROM chat_task_receipts WHERE task_id = ?", (task_id,)
        ).fetchone()
    return row[0] if row is not None else None


def _owner(assignment: dict | None) -> str | None:
    if not isinstance(assignment, dict):
        return None
    agent_id = assignment.get("agent_id")
    if isinstance(agent_id, str) and agent_id in {item.value for item in AgentId}:
        return agent_id
    return None


def sync_task_receipts(
    journal: SyntheticTaskJournal,
    chat: PublicChat,
    *,
    now: datetime | None = None,
) -> tuple[dict, ...]:
    """Post at most one receipt per terminal task, idempotently across restarts."""
    if not isinstance(journal, SyntheticTaskJournal) or not isinstance(chat, PublicChat):
        raise ReceiptSyncRejected("typed journal and public chat required")
    stamp = now if now is not None else datetime.now(UTC)
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ReceiptSyncRejected("timezone-aware timestamp required")
    _ensure_tables(chat)
    posted: list[dict] = []
    for task in journal.list_tasks():
        if task.state not in _TERMINAL:
            continue
        prior = _recorded_receipt(chat, task.task_id)
        if prior is not None:
            if prior != task.state.value:
                raise ReceiptSyncRejected(
                    f"recorded receipt for {task.task_id} disagrees with terminal state"
                )
            continue
        link = task_link(chat, task.task_id) or {}
        command_id = link.get("command_id") or f"EXEC-{task.task_id}"
        succeeded = task.state is TaskState.SUCCEEDED
        label = "成功" if succeeded else "失败"
        result = (
            f"任务 {task.task_id} 执行{label}"
            f"（尝试 {task.attempts}/{task.max_attempts}，修订 {task.revision}）"
        )
        card: dict[str, str | int] = {
            "command_id": command_id,
            "result": result,
            "task_id": task.task_id,
            "task_state": task.state.value,
            "attempts": task.attempts,
            "max_attempts": task.max_attempts,
            "revision": task.revision,
        }
        content = result
        outcome = load_task_result(journal, task.task_id)
        if outcome is not None:
            content = f"{result}：{outcome.summary}"
            card["result_summary"] = outcome.summary
            if outcome.report_path is not None:
                card["report_path"] = outcome.report_path
            if outcome.evidence_digest is not None:
                card["evidence_digest"] = outcome.evidence_digest
        if link.get("operation_id"):
            card["operation_id"] = link["operation_id"]
        references = [Reference("task", task.task_id)]
        source_id = link.get("source_message_id")
        if isinstance(source_id, str) and source_id.startswith("MSG-"):
            references.append(Reference("message", source_id))
        owner = _owner(journal.assignment(task.task_id))
        message = chat.post(
            Sender.system(),
            content,
            message_type=MessageType.CONTROL_CARD,
            mentions=(owner,) if owner is not None else (),
            references=tuple(references),
            card=card,
            importance=Importance.IMPORTANT if not succeeded else Importance.NORMAL,
            execution_status=ExecutionStatus.SUCCEEDED if succeeded else ExecutionStatus.FAILED,
            now=stamp,
        )
        with sqlite3.connect(chat.database) as conn:
            conn.execute(
                "INSERT INTO chat_task_receipts "
                "(task_id, state, revision, message_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    task.task_id,
                    task.state.value,
                    task.revision,
                    message["message_id"],
                    stamp.astimezone(UTC).isoformat(),
                ),
            )
        posted.append(message)
    return tuple(posted)
