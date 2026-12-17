"""Local approval inbox bridged to the single public chat room.

This is a mechanism-only local slice of the M14 approval entry: a human can
submit a bounded management command for approval, the request is stored in a
SQLite ledger and announced as a ``SYSTEM`` ``approval_card``, and another
human message can approve or reject it. Approval executes the bound command
through the existing local chat command gateway; rejection never executes it.
Real identity providers, external approval backends and blind-test isolation
stay out of scope and remain open in M14-V.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from poc.chat.public_chat import (
    ExecutionStatus,
    MessageType,
    PublicChat,
    Reference,
    Sender,
)

_MAX_ACTION = 200
_DEFAULT_TTL = timedelta(hours=24)


class ApprovalInboxRejected(ValueError):
    """An approval request or decision is not valid for the local ledger."""


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    approval_id: str
    action: str
    requester: str
    status: str
    source_message_id: str | None
    created_at: str
    expires_at: str
    decided_at: str | None
    decided_by: str | None
    decision_note: str | None
    execution_status: str


def _ensure_tables(database: Path | str) -> None:
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chat_approval_requests ("
            "approval_id TEXT PRIMARY KEY, action TEXT NOT NULL, requester TEXT NOT NULL, "
            "status TEXT NOT NULL, source_message_id TEXT, created_at TEXT NOT NULL, "
            "expires_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT, decision_note TEXT, "
            "execution_status TEXT NOT NULL DEFAULT 'NOT_STARTED')"
        )


def _row_to_request(row: sqlite3.Row) -> ApprovalRequest:
    return ApprovalRequest(
        approval_id=row["approval_id"],
        action=row["action"],
        requester=row["requester"],
        status=row["status"],
        source_message_id=row["source_message_id"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        decided_at=row["decided_at"],
        decided_by=row["decided_by"],
        decision_note=row["decision_note"],
        execution_status=row["execution_status"],
    )


def _stamp(moment: datetime) -> str:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ApprovalInboxRejected("timezone-aware timestamp required")
    return moment.astimezone(UTC).isoformat()


def _approval_refs(approval_id: str, source_id: str | None) -> tuple[Reference, ...]:
    refs = [Reference("approval", approval_id)]
    if type(source_id) is str and source_id.startswith("MSG-"):
        refs.append(Reference("message", source_id))
    return tuple(refs)


def _post_approval_card(
    chat: PublicChat,
    *,
    approval_id: str,
    status: str,
    action: str,
    requester: str,
    content: str,
    execution_status: ExecutionStatus,
    source_id: str | None,
    note: str | None = None,
    now: datetime | None,
) -> dict:
    card = {
        "approval_id": approval_id,
        "status": status,
        "action": action[:_MAX_ACTION],
        "requester": requester[:64],
    }
    if note:
        card["note"] = note[:200]
    return chat.post(
        Sender.system(),
        content[:1200],
        message_type=MessageType.APPROVAL_CARD,
        references=_approval_refs(approval_id, source_id),
        card=card,
        execution_status=execution_status,
        now=now,
    )


def submit_approval(
    chat: PublicChat,
    *,
    action: str,
    requester: str,
    source_message_id: str | None = None,
    now: datetime | None = None,
    ttl: timedelta = _DEFAULT_TTL,
) -> tuple[ApprovalRequest, dict]:
    """Persist a PENDING approval request and announce it as an approval card."""
    if type(action) is not str or not action.strip() or len(action) > _MAX_ACTION:
        raise ApprovalInboxRejected("approval action must be a bounded non-empty command")
    if type(requester) is not str or not requester.strip():
        raise ApprovalInboxRejected("approval requester is required")
    stamp = now if now is not None else datetime.now(UTC)
    if not isinstance(ttl, timedelta) or ttl <= timedelta(0):
        raise ApprovalInboxRejected("approval ttl must be positive")
    created = _stamp(stamp)
    expires = _stamp(stamp + ttl)
    database = chat.database
    _ensure_tables(database)
    approval_id = f"APV-{uuid4().hex[:12].upper()}"
    action_text = action.strip()
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO chat_approval_requests "
            "(approval_id, action, requester, status, source_message_id, created_at, "
            "expires_at) VALUES (?, ?, ?, 'pending', ?, ?, ?)",
            (
                approval_id,
                action_text,
                requester,
                source_message_id if type(source_message_id) is str else None,
                created,
                expires,
            ),
        )
    request = ApprovalRequest(
        approval_id=approval_id,
        action=action_text,
        requester=requester,
        status="pending",
        source_message_id=source_message_id if type(source_message_id) is str else None,
        created_at=created,
        expires_at=expires,
        decided_at=None,
        decided_by=None,
        decision_note=None,
        execution_status="NOT_STARTED",
    )
    message = _post_approval_card(
        chat,
        approval_id=approval_id,
        status="pending",
        action=action_text,
        requester=requester,
        content=f"审批申请 {approval_id}：{action_text}（发送 批准审批 {approval_id} 或 拒绝审批 {approval_id}）",
        execution_status=ExecutionStatus.PENDING,
        source_id=source_message_id,
        now=now,
    )
    return request, message


def resolve_approval(
    chat: PublicChat,
    approval_id: str,
    *,
    decision: str,
    actor: str,
    note: str = "",
    source_message_id: str | None = None,
    now: datetime | None = None,
) -> tuple[str, ApprovalRequest | None, dict | None]:
    """Atomically approve or reject a pending local approval request.

    Returns ``(outcome, request, posted_card)`` where outcome is one of
    ``approved``, ``rejected``, ``expired``, ``conflict`` or ``missing``.
    Only the first decision on a pending, unexpired request changes the row.
    """
    if decision not in ("approved", "rejected"):
        raise ApprovalInboxRejected("unsupported approval decision")
    if type(actor) is not str or not actor.strip():
        raise ApprovalInboxRejected("approval decision actor is required")
    stamp = now if now is not None else datetime.now(UTC)
    moment_iso = _stamp(stamp)
    database = chat.database
    _ensure_tables(database)
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM chat_approval_requests WHERE approval_id = ?", (approval_id,)
        ).fetchone()
    if row is None:
        return "missing", None, None
    request = _row_to_request(row)
    if request.status != "pending":
        return "conflict", request, None
    note_text = note.strip()[:200] if type(note) is str else ""
    expiry = datetime.fromisoformat(request.expires_at)
    if expiry <= stamp.astimezone(UTC):
        with sqlite3.connect(database) as conn:
            conn.execute(
                "UPDATE chat_approval_requests SET status = 'expired', decided_at = ?, "
                "decided_by = ?, decision_note = ? WHERE approval_id = ? AND status = 'pending'",
                (moment_iso, actor, note_text or None, approval_id),
            )
        expired = _load_request(database, approval_id)
        card = _post_approval_card(
            chat,
            approval_id=approval_id,
            status="expired",
            action=request.action,
            requester=request.requester,
            content=f"审批 {approval_id} 已过期，未执行操作",
            execution_status=ExecutionStatus.FAILED,
            source_id=source_message_id,
            now=now,
        )
        return "expired", expired, card
    with sqlite3.connect(database) as conn:
        updated = conn.execute(
            "UPDATE chat_approval_requests SET status = ?, decided_at = ?, decided_by = ?, "
            "decision_note = ?, execution_status = ? "
            "WHERE approval_id = ? AND status = 'pending'",
            (
                decision,
                moment_iso,
                actor,
                note_text or None,
                "RUNNING" if decision == "approved" else "NOT_STARTED",
                approval_id,
            ),
        ).rowcount
    if updated != 1:
        return "conflict", _load_request(database, approval_id), None
    resolved = _load_request(database, approval_id)
    label = "批准" if decision == "approved" else "拒绝"
    card = _post_approval_card(
        chat,
        approval_id=approval_id,
        status=decision,
        action=request.action,
        requester=request.requester,
        content=f"审批 {approval_id} 已{label}：{request.action}",
        execution_status=ExecutionStatus.SUCCEEDED,
        source_id=source_message_id,
        note=note_text or None,
        now=now,
    )
    return decision, resolved, card


def _load_request(database: Path | str, approval_id: str) -> ApprovalRequest | None:
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM chat_approval_requests WHERE approval_id = ?", (approval_id,)
        ).fetchone()
    return _row_to_request(row) if row is not None else None


def record_execution(
    chat: PublicChat,
    approval_id: str,
    *,
    succeeded: bool,
    message_id: str | None = None,
) -> None:
    """Record the local execution outcome of an already-approved request."""
    _ensure_tables(chat.database)
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "UPDATE chat_approval_requests SET execution_status = ? "
            "WHERE approval_id = ? AND status = 'approved'",
            ("SUCCEEDED" if succeeded else "FAILED", approval_id),
        )


def describe_approval(chat: PublicChat, approval_id: str) -> str | None:
    """Return a deterministic one-line description, or None when unknown."""
    _ensure_tables(chat.database)
    request = _load_request(chat.database, approval_id)
    if request is None:
        return None
    parts = [
        (
            f"审批 {request.approval_id}：状态 {request.status}，指令 {request.action}，"
            f"申请者 {request.requester}，过期时间 {request.expires_at}"
        )
    ]
    if request.decided_by is not None:
        parts.append(f"决定者 {request.decided_by}（{request.decided_at}）")
    if request.decision_note:
        parts.append(f"备注 {request.decision_note}")
    parts.append(f"执行 {request.execution_status}")
    return "；".join(parts)
