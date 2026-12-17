"""Bridge concluded research discussions into the single public chat room.

M04 records the conclusion and an optional task draft; this module publishes it
to the M14 public room exactly once, as a coordinator message that references
the discussion and (when present) the structured task.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from poc.chat.public_chat import (
    MessageType,
    PublicChat,
    Reference,
    Sender,
    messages_t,
    references_t,
)
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.discussion import DiscussionRejected, DiscussionStatus, SyntheticDiscussion


def _task_row(discussion: SyntheticDiscussion, session_id: str):
    with discussion.engine.connect() as conn:
        return conn.exec_driver_sql(
            "SELECT task_id,owner_agent_id FROM m04_discussion_tasks WHERE session_id=?",
            (session_id,),
        ).first()


def _published(chat: PublicChat, object_type: str, object_id: str) -> dict | None:
    with chat.engine.connect() as conn:
        existing = conn.execute(
            select(messages_t.c.message_id)
            .join(references_t, references_t.c.message_id == messages_t.c.message_id)
            .where(
                references_t.c.object_type == object_type,
                references_t.c.object_id == object_id,
            )
            .order_by(messages_t.c.sequence)
            .limit(1)
        ).first()
    return chat.message(existing[0]) if existing is not None else None


def publish_conclusion(
    discussion: SyntheticDiscussion,
    chat: PublicChat,
    session_id: str,
    *,
    now: datetime | None = None,
) -> dict:
    """Publish a concluded discussion to the room as the coordinator, idempotently."""
    session = discussion.load(session_id)
    if session["status"] is not DiscussionStatus.CONCLUDED:
        raise DiscussionRejected("only a concluded discussion can be published to chat")
    mentions = tuple(sorted(str(agent) for agent in session["participants"]))
    references = [Reference("discussion", session_id)]
    row = _task_row(discussion, session_id)
    if row is not None:
        task_id, owner = row[0], row[1]
        existing = _published(chat, "task", task_id)
        if existing is not None:
            return existing
        references.append(Reference("task", task_id))
        return chat.post(
            Sender.agent(AgentId.A00),
            session["conclusion"],
            message_type=MessageType.TASK_CARD,
            mentions=mentions,
            references=tuple(references),
            card={"task_id": task_id, "owner": owner, "status": "pending"},
            now=now,
        )
    existing = _published(chat, "discussion", session_id)
    if existing is not None:
        return existing
    return chat.post(
        Sender.agent(AgentId.A00),
        session["conclusion"],
        message_type=MessageType.TEXT,
        mentions=mentions,
        references=tuple(references),
        now=now,
    )
