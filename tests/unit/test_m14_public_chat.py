"""Local verification of the single public group chat core (M14 / CHAT core)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from poc.chat.public_chat import (
    ROOM_ID,
    ChatRejected,
    ExecutionStatus,
    Importance,
    MessageType,
    PublicChat,
    Reference,
    Sender,
    SenderType,
    TopicStatus,
)
from poc.events.store import outbox
from poc.scheduler.agent_roster import AgentId

NOW = datetime(2026, 12, 15, 1, 0, tzinfo=UTC)


@pytest.fixture()
def chat(tmp_path):
    store = PublicChat(tmp_path / "chat.sqlite3")
    yield store
    store.engine.dispose()


def test_room_seeds_ten_agents_and_human_must_join_first(chat):
    room = chat.room()
    assert room["room_id"] == ROOM_ID
    member_ids = {member["member_id"] for member in chat.members()}
    assert {agent.value for agent in AgentId} <= member_ids
    assert "SYSTEM" in member_ids

    human = Sender.human("HUMAN-001")
    with pytest.raises(ChatRejected, match="server-verified sender"):
        chat.post("A00", "someone said something", now=NOW)  # type: ignore[arg-type]
    with pytest.raises(ChatRejected, match="unknown chat member"):
        chat.post(human, "hello team", now=NOW)
    assert chat.join_human("HUMAN-001", "Owner", now=NOW)["display_name"] == "Owner"
    chat.join_human("HUMAN-001", "Renamed", now=NOW)
    posted = chat.post(human, "hello team", now=NOW)
    assert posted["sender_id"] == "HUMAN-001"
    assert posted["sender_type"] is SenderType.HUMAN
    assert posted["sequence"] == 1
    assert [m["display_name"] for m in chat.members() if m["member_id"] == "HUMAN-001"] == ["Owner"]


def test_post_persists_mentions_references_card_and_search_filters(chat):
    chat.join_human("HUMAN-001", "Owner", now=NOW)
    topic = chat.create_topic("Momentum strategy research", project_id="R-001", now=NOW)
    message = chat.post(
        Sender.agent(AgentId.A05),
        "@A00 已生成阶段性回测结果，等待样本外验证。",
        message_type=MessageType.EXPERIMENT_CARD,
        card={"experiment_id": "EXP-085", "status": "evaluated"},
        mentions=("A02",),
        references=(Reference("experiment", "EXP-085", "v0.3.2"),),
        topic_id=topic["topic_id"],
        project_id="R-001",
        importance=Importance.IMPORTANT,
        execution_status=ExecutionStatus.SUCCEEDED,
        now=NOW + timedelta(minutes=1),
    )
    assert message["mentions"] == ("A00", "A02")
    assert message["card"] == {"experiment_id": "EXP-085", "status": "evaluated"}
    assert message["references"] == (
        {"object_type": "experiment", "object_id": "EXP-085", "strategy_version": "v0.3.2"},
    )
    assert message["topic_id"] == "TOPIC-001"
    assert message["message_type"] is MessageType.EXPERIMENT_CARD
    assert [item["message_id"] for item in chat.deliveries(AgentId.A00)] == [message["message_id"]]
    assert [item["message_id"] for item in chat.deliveries(AgentId.A02)] == [message["message_id"]]
    assert chat.deliveries(AgentId.A05) == []

    assert chat.search(keyword="样本外")[0]["message_id"] == message["message_id"]
    assert chat.search(sender_id=AgentId.A05)[0]["message_id"] == message["message_id"]
    assert chat.search(mention_of=AgentId.A02)[0]["message_id"] == message["message_id"]
    assert (
        chat.search(project_id="R-001", topic_id="TOPIC-001")[0]["message_id"]
        == message["message_id"]
    )
    assert chat.search(strategy_version="v0.3.2")[0]["message_id"] == message["message_id"]
    assert chat.search(experiment_id="EXP-085")[0]["message_id"] == message["message_id"]
    assert chat.search(message_type="experiment_card")[0]["message_id"] == message["message_id"]
    assert chat.search(importance=Importance.IMPORTANT)[0]["message_id"] == message["message_id"]
    assert (
        chat.search(execution_status=ExecutionStatus.SUCCEEDED)[0]["message_id"]
        == message["message_id"]
    )
    assert chat.search(keyword="不存在的关键词") == []
    with pytest.raises(ChatRejected, match="invalid message type"):
        chat.search(message_type="bogus")


def test_structured_card_rules_are_enforced(chat):
    agent = Sender.agent(AgentId.A02)
    with pytest.raises(ChatRejected, match="cannot carry a structured card"):
        chat.post(agent, "plain text", card={"x": 1}, now=NOW)
    with pytest.raises(ChatRejected, match="require a structured card"):
        chat.post(agent, "task update", message_type=MessageType.TASK_CARD, now=NOW)
    with pytest.raises(ChatRejected, match="card field owner is required"):
        chat.post(
            agent,
            "task update",
            message_type=MessageType.TASK_CARD,
            card={"task_id": "TASK-086", "status": "running"},
            now=NOW,
        )
    with pytest.raises(ChatRejected, match="card values must be scalar"):
        chat.post(
            agent,
            "bad card",
            message_type=MessageType.TASK_CARD,
            card={"task_id": "TASK-086", "owner": ["A05"], "status": "running"},
            now=NOW,
        )
    with pytest.raises(ChatRejected, match="typed message type"):
        chat.post(agent, "x", message_type="text", now=NOW)  # type: ignore[arg-type]


def test_mention_all_expands_to_agents_and_skips_sender(chat):
    chat.join_human("HUMAN-001", "Owner", now=NOW)
    message = chat.post(Sender.human("HUMAN-001"), "@所有 请各Agent汇报当前进展", now=NOW)
    mentions = set(message["mentions"])
    assert mentions == {agent.value for agent in AgentId}
    assert len(chat.deliveries("HUMAN-001")) == 0
    assert sum(len(chat.deliveries(agent.value)) for agent in AgentId) == 10

    chat.post(
        Sender.agent(AgentId.A01),
        "扫描结果",
        mentions=("ALL",),
        now=NOW + timedelta(minutes=1),
    )
    deliveries = {
        agent.value: [
            item["message_id"] for item in chat.deliveries(agent.value, undelivered_only=False)
        ]
        for agent in AgentId
    }
    assert len(deliveries["A00"]) == 2
    assert message["message_id"] in deliveries["A01"]
    assert len(deliveries["A01"]) == 1
    assert sum(len(items) for items in deliveries.values()) == 19
    with pytest.raises(ChatRejected, match="unknown mention target"):
        chat.post(Sender.agent(AgentId.A02), "请 @A99 看一下", now=NOW)
    with pytest.raises(ChatRejected, match="unknown mention target"):
        chat.post(Sender.agent(AgentId.A02), "hello", mentions=("A99",), now=NOW)


def test_topics_track_message_counts_and_lifecycle(chat):
    topic = chat.create_topic("A股分钟数据质量", project_id="R-003", now=NOW)
    assert topic["topic_id"] == "TOPIC-001"
    assert topic["status"] is TopicStatus.DISCUSSING
    assert topic["message_count"] == 0
    chat.post(
        Sender.agent(AgentId.A03),
        "数据质量检查完成",
        topic_id=topic["topic_id"],
        now=NOW,
    )
    linked = chat.topics()[0]
    assert linked["message_count"] == 1
    updated = chat.set_topic_status(
        topic["topic_id"], TopicStatus.CONCLUDED, now=NOW + timedelta(minutes=1)
    )
    assert updated["status"] is TopicStatus.CONCLUDED
    assert chat.topics(status=TopicStatus.CONCLUDED)[0]["topic_id"] == "TOPIC-001"
    assert chat.topics(status=TopicStatus.DISCUSSING) == []
    with pytest.raises(ChatRejected, match="unknown topic"):
        chat.post(Sender.agent(AgentId.A03), "orphan", topic_id="TOPIC-999", now=NOW)
    with pytest.raises(ChatRejected, match="unknown topic"):
        chat.set_topic_status("TOPIC-999", TopicStatus.CLOSED, now=NOW)


def test_read_state_and_delivery_acknowledgement(chat):
    chat.post(Sender.agent(AgentId.A05), "first", mentions=("A02",), now=NOW)
    second = chat.post(Sender.agent(AgentId.A05), "second", mentions=("A02",), now=NOW)
    assert [item["sequence"] for item in chat.unread(AgentId.A02)] == [1, 2]
    chat.mark_read(AgentId.A02, 1, now=NOW)
    assert [item["sequence"] for item in chat.unread(AgentId.A02)] == [2]
    chat.acknowledge_delivery(AgentId.A02, second["message_id"], now=NOW)
    with pytest.raises(ChatRejected, match="no undelivered matching message"):
        chat.acknowledge_delivery(AgentId.A02, second["message_id"], now=NOW)
    remaining = chat.deliveries(AgentId.A02)
    assert [item["sequence"] for item in remaining] == [1]
    with pytest.raises(ChatRejected, match="unknown chat member"):
        chat.mark_read("HUMAN-999", 1, now=NOW)


def test_outbox_events_and_restart_persistence(tmp_path):
    path = tmp_path / "chat.sqlite3"
    chat = PublicChat(path)
    topic = chat.create_topic("Persistent room", now=NOW)
    first = chat.post(Sender.agent(AgentId.A00), "one", topic_id=topic["topic_id"], now=NOW)
    second = chat.post(Sender.agent(AgentId.A00), "two", now=NOW + timedelta(minutes=1))
    with chat.engine.connect() as conn:
        events = conn.execute(
            select(outbox.c.aggregate_version, outbox.c.event_type, outbox.c.payload)
            .where(outbox.c.aggregate_id == f"chat-room:{ROOM_ID}")
            .order_by(outbox.c.aggregate_version)
        ).all()
    assert [row.aggregate_version for row in events] == [1, 2]
    assert {row.event_type for row in events} == {"chat.message.posted"}
    assert events[0].payload["message_id"] == first["message_id"]
    assert events[1].payload["sequence"] == 2
    chat.engine.dispose()

    reopened = PublicChat(path)
    messages = reopened.messages()
    assert [item["message_id"] for item in messages] == [first["message_id"], second["message_id"]]
    third = reopened.post(Sender.agent(AgentId.A00), "three", now=NOW + timedelta(minutes=2))
    assert third["sequence"] == 3
    assert reopened.topics()[0]["message_count"] == 1
    reopened.engine.dispose()


def test_search_time_window_and_pagination(chat):
    first = chat.post(Sender.agent(AgentId.A01), "early signal", now=NOW)
    second = chat.post(Sender.agent(AgentId.A01), "late signal", now=NOW + timedelta(hours=2))
    later = chat.post(Sender.agent(AgentId.A01), "after cutoff", now=NOW + timedelta(hours=5))
    window = chat.search(since=NOW + timedelta(hours=1), until=NOW + timedelta(hours=3))
    assert [item["message_id"] for item in window] == [second["message_id"]]
    assert [item["message_id"] for item in chat.messages(limit=2)] == [
        first["message_id"],
        second["message_id"],
    ]
    assert chat.messages(after_sequence=2)[0]["message_id"] == later["message_id"]
    assert chat.search(keyword="signal", limit=1)[0]["message_id"] == first["message_id"]
    with pytest.raises(ChatRejected, match="timezone-aware"):
        chat.search(since=datetime(2026, 12, 15, 1, 0))
