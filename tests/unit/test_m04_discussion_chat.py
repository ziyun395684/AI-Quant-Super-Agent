"""Local verification: a concluded M04 discussion publishes to the M14 public room once."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from poc.chat.public_chat import MessageType, PublicChat, Sender
from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.discussion import DiscussionRejected, SyntheticDiscussion
from poc.scheduler.discussion_chat import publish_conclusion

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
PARTICIPANTS = frozenset({AgentId.A00, AgentId.A01, AgentId.A02, AgentId.A05})


def build(tmp_path):
    discussion = SyntheticDiscussion(tmp_path / "discussion.sqlite3")
    chat = PublicChat(tmp_path / "chat.sqlite3")
    return discussion, chat


def open_session(discussion):
    return discussion.open_session(
        "Momentum factor in A-share daily closes",
        "Decide whether the hypothesis deserves a pre-registered experiment",
        "A conclusion or an explicit retained disagreement is recorded",
        PARTICIPANTS,
        now=NOW,
    )


def conclude(discussion, session_id, *, work_type=None):
    discussion.statement(session_id, AgentId.A02, "Daily momentum shows a stable spread")
    discussion.close_round(session_id)
    return discussion.conclude(
        session_id,
        coordinator=AgentId.A00,
        conclusion="Run a pre-registered walk-forward experiment on daily momentum.",
        work_type=work_type,
        now=NOW,
    )


def test_concluded_discussion_publishes_task_card_once(tmp_path):
    discussion, chat = build(tmp_path)
    session = open_session(discussion)
    result = conclude(discussion, session["session_id"], work_type=WorkType.BACKTEST)
    task = result["task"]

    message = publish_conclusion(discussion, chat, session["session_id"], now=NOW)

    assert message["sender_id"] == "A00"
    assert message["message_type"] is MessageType.TASK_CARD
    assert message["card"] == {
        "task_id": task["task_id"],
        "owner": task["owner_agent_id"],
        "status": "pending",
    }
    assert message["mentions"] == ("A00", "A01", "A02", "A05")
    assert {(ref["object_type"], ref["object_id"]) for ref in message["references"]} == {
        ("discussion", session["session_id"]),
        ("task", task["task_id"]),
    }

    again = publish_conclusion(discussion, chat, session["session_id"], now=NOW)
    assert again["message_id"] == message["message_id"]
    assert len(chat.messages()) == 1
    assert any(d["message_id"] == message["message_id"] for d in chat.deliveries("A02"))


def test_conclusion_without_task_is_text_with_discussion_reference(tmp_path):
    discussion, chat = build(tmp_path)
    session = open_session(discussion)
    conclude(discussion, session["session_id"])

    message = publish_conclusion(discussion, chat, session["session_id"], now=NOW)

    assert message["message_type"] is MessageType.TEXT
    assert message["card"] is None
    assert message["references"] == (
        {
            "object_type": "discussion",
            "object_id": session["session_id"],
            "strategy_version": None,
        },
    )


def test_open_or_unknown_discussion_cannot_be_published(tmp_path):
    discussion, chat = build(tmp_path)
    session = open_session(discussion)
    with pytest.raises(DiscussionRejected, match="concluded discussion"):
        publish_conclusion(discussion, chat, session["session_id"], now=NOW)
    with pytest.raises(DiscussionRejected, match="unknown discussion"):
        publish_conclusion(discussion, chat, "discussion-missing", now=NOW)


def test_messages_latest_and_before_pagination(tmp_path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    sender = Sender.agent(AgentId.A01)
    for index in range(5):
        chat.post(sender, f"message {index}", now=NOW)
    with pytest.raises(Exception, match="latest"):
        chat.messages(latest=True, after_sequence=0)
    with pytest.raises(Exception, match="cannot be combined"):
        chat.messages(after_sequence=0, before_sequence=3)
    latest = chat.messages(limit=2, latest=True)
    assert [m["sequence"] for m in latest] == [4, 5]
    earlier = chat.messages(limit=2, before_sequence=4)
    assert [m["sequence"] for m in earlier] == [2, 3]
    assert chat.message(latest[0]["message_id"])["content"] == "message 3"
