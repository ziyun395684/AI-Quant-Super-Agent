"""Local verification of the public chat HTTP/WebSocket gateway (M14 task 1.2 slice)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from poc.chat.public_chat import PublicChat, Sender
from poc.chat.public_chat_service import LOCAL_HUMAN_ID, create_app
from poc.scheduler.agent_roster import AgentId


def build_client(tmp_path: Path) -> tuple[TestClient, PublicChat]:
    app = create_app(tmp_path / "chat.sqlite3", poll_seconds=0.02)
    return TestClient(app), app.state.chat


def test_room_and_members_include_local_human(tmp_path: Path) -> None:
    client, _chat = build_client(tmp_path)

    room = client.get("/api/chat/room")
    assert room.status_code == 200
    assert room.json()["room_id"] == "QUANT-PUBLIC"

    members = client.get("/api/chat/members").json()["members"]
    ids = [member["member_id"] for member in members]
    assert ids == sorted(ids)
    assert LOCAL_HUMAN_ID in ids
    assert {"A00", "A09", "SYSTEM"} <= set(ids)
    local = next(member for member in members if member["member_id"] == LOCAL_HUMAN_ID)
    assert local["sender_type"] == "human"


def test_post_message_uses_server_resolved_sender(tmp_path: Path) -> None:
    client, _chat = build_client(tmp_path)

    response = client.post("/api/chat/messages", json={"content": "大家好，开始研究"})
    assert response.status_code == 200
    message = response.json()
    assert message["sender_id"] == LOCAL_HUMAN_ID
    assert message["sender_type"] == "human"
    assert message["sequence"] == 1
    assert message["message_type"] == "text"

    # 客户端不能自报 Agent 身份：未知字段直接拒绝。
    spoof = client.post("/api/chat/messages", json={"content": "伪造身份", "sender_id": "A00"})
    assert spoof.status_code == 422


def test_card_and_mention_validation(tmp_path: Path) -> None:
    client, _chat = build_client(tmp_path)

    missing_card = client.post(
        "/api/chat/messages",
        json={"content": "实验已完成", "message_type": "experiment_card"},
    )
    assert missing_card.status_code == 400
    assert "structured card" in missing_card.json()["detail"]

    extraneous_card = client.post(
        "/api/chat/messages",
        json={"content": "普通文本", "card": {"experiment_id": "EXP-1"}},
    )
    assert extraneous_card.status_code == 400

    unknown = client.post("/api/chat/messages", json={"content": "找人", "mentions": ["B99"]})
    assert unknown.status_code == 400
    assert "unknown mention target: B99" in unknown.json()["detail"]

    accepted = client.post(
        "/api/chat/messages",
        json={
            "content": "已生成阶段性回测结果，等待样本外验证",
            "message_type": "experiment_card",
            "card": {"experiment_id": "EXP-1", "status": "pending"},
            "mentions": ["A00"],
            "references": [
                {
                    "object_type": "experiment",
                    "object_id": "EXP-1",
                    "strategy_version": "v0.3.2",
                }
            ],
            "importance": "important",
        },
    )
    assert accepted.status_code == 200
    message = accepted.json()
    assert message["mentions"] == ["A00"]
    assert message["card"] == {"experiment_id": "EXP-1", "status": "pending"}
    assert message["references"][0]["object_id"] == "EXP-1"


def test_topics_endpoints_and_not_found(tmp_path: Path) -> None:
    client, chat = build_client(tmp_path)
    chat.create_topic("成本压力验证", project_id="R-001", topic_id="TOPIC-001")

    listed = client.get("/api/chat/topics")
    assert listed.status_code == 200
    assert [item["topic_id"] for item in listed.json()["topics"]] == ["TOPIC-001"]
    assert client.get("/api/chat/topics", params={"status": "discussing"}).json()["topics"]

    detail = client.get("/api/chat/topics/TOPIC-001")
    assert detail.status_code == 200
    assert detail.json()["title"] == "成本压力验证"
    assert client.get("/api/chat/topics/TOPIC-999").status_code == 404

    client.post(
        "/api/chat/messages",
        json={"content": "开始讨论", "topic_id": "TOPIC-001"},
    )
    assert client.get("/api/chat/topics/TOPIC-001").json()["message_count"] == 1


def test_pagination_search_and_read_state(tmp_path: Path) -> None:
    client, chat = build_client(tmp_path)
    chat.create_topic("回测复核", topic_id="TOPIC-001")
    for index in range(3):
        response = client.post(
            "/api/chat/messages",
            json={
                "content": f"消息 {index} 普通文本",
                "topic_id": "TOPIC-001" if index < 2 else None,
            },
        )
        assert response.status_code == 200

    first = client.get("/api/chat/messages", params={"limit": 2}).json()["messages"]
    assert [message["sequence"] for message in first] == [1, 2]
    rest = client.get("/api/chat/messages", params={"after_sequence": 2}).json()["messages"]
    assert [message["sequence"] for message in rest] == [3]
    latest = client.get("/api/chat/messages", params={"latest": "true", "limit": 2}).json()[
        "messages"
    ]
    assert [message["sequence"] for message in latest] == [2, 3]
    earlier = client.get("/api/chat/messages", params={"before_sequence": 2}).json()["messages"]
    assert [message["sequence"] for message in earlier] == [1]
    in_topic = client.get("/api/chat/messages", params={"topic_id": "TOPIC-001"}).json()["messages"]
    assert [message["sequence"] for message in in_topic] == [1, 2]
    assert client.get("/api/chat/messages", params={"limit": 0}).status_code == 422

    chat.post(Sender.agent(AgentId.A02), "回测完成，等待样本外验证")
    unread = client.get("/api/chat/unread").json()
    assert unread["member_id"] == LOCAL_HUMAN_ID
    assert [message["content"] for message in unread["messages"]] == ["回测完成，等待样本外验证"]

    read = client.post("/api/chat/read-state", json={"sequence": 4})
    assert read.status_code == 204
    assert client.get("/api/chat/unread").json()["messages"] == []

    found = client.get("/api/chat/search", params={"keyword": "样本外", "sender_id": "A02"}).json()[
        "messages"
    ]
    assert [message["content"] for message in found] == ["回测完成，等待样本外验证"]
    assert client.get("/api/chat/search", params={"keyword": "   "}).status_code == 400


def test_websocket_streams_outbox_events_and_ready_cursor(tmp_path: Path) -> None:
    client, _chat = build_client(tmp_path)

    with client.websocket_connect("/ws/events") as socket:
        ready = socket.receive_json()
        assert ready["event_type"] == "chat.room.ready"
        assert ready["aggregate_version"] == 0
        assert ready["payload"]["room_id"] == "QUANT-PUBLIC"

        posted = client.post("/api/chat/messages", json={"content": "第一条"}).json()
        event = socket.receive_json()
        assert event["event_type"] == "chat.message.posted"
        assert event["aggregate_version"] == 1
        assert event["payload"]["message_id"] == posted["message_id"]
        assert event["payload"]["sender_id"] == LOCAL_HUMAN_ID

        client.post("/api/chat/messages", json={"content": "第二条"})
        second = socket.receive_json()
        assert second["aggregate_version"] == 2
        assert second["payload"]["sequence"] == 2

    # 重连只收到当前游标，不重放历史；历史由 HTTP 分页读取。
    with client.websocket_connect("/ws/events") as socket:
        ready = socket.receive_json()
        assert ready["event_type"] == "chat.room.ready"
        assert ready["aggregate_version"] == 2
