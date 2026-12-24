"""Tenant chat behind the workspace session dispatcher, synthetic only."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from poc.dashboard.tenant_chat import build_chat
from poc.dashboard.tenant_missions import TenantMissions
from poc.scheduler.worker_loop import LocalTaskLoop


class Missions:
    def __init__(self, root, owner):
        self.owner = owner
        self.root = root / "missions"
        self.received = []

    def command(self, text):
        self.received.append(text)
        if text == "查看研究进度":
            return "合成研究待审批"
        if text == "暂停研究":
            raise ValueError("private diagnostic")
        return None


@contextmanager
def tenant(tmp_path, owner="a" * 32):
    root = tmp_path / "owners" / owner / "research"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    missions = Missions(root, owner)
    app = build_chat(root, owner, missions, research_history=lambda: "研究记录" + owner)
    try:
        with TestClient(app) as client:
            yield client, missions
    finally:
        app.state.close()


def post(client, content, **extra):
    response = client.post("/api/chat/messages", json={"content": content, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def read(client, path="messages", **params):
    return client.get("/api/chat/" + path, params=params).json()["messages"]


def test_two_tenants_have_private_identity_stream_history_topics_and_receipts(tmp_path):
    with tenant(tmp_path) as (a, am), tenant(tmp_path, "b" * 32) as (b, bm):
        assert a.get("/openapi.json").status_code == 404
        assert a.get("/docs").status_code == 404
        members = a.get("/api/chat/members").json()["members"]
        assert [m["member_id"] for m in members if m["sender_type"] == "human"] == [
            "HUMAN-" + "A" * 32
        ]
        assert len([m for m in members if m["sender_type"] == "agent"]) == 10
        topic = a.post("/api/chat/topics", json={"title": "租户甲的讨论"}).json()["topic_id"]
        assert b.get("/api/chat/topics/" + topic).status_code == 404
        with b.websocket_connect("/ws/events") as ws:
            assert ws.receive_json()["aggregate_version"] == 0
            msg = post(a, "@A02 甲的想法", topic_id=topic)
            assert msg["sender_id"] == "HUMAN-" + "A" * 32
            assert msg["mentions"] == ["A02"]
            assert read(a, "search", keyword="甲的想法") == [msg]
            assert read(a, topic_id=topic) == [msg]
            assert read(b, "search", keyword="甲的想法") == []
            assert read(b) == []
            own = post(b, "乙的讨论")
            event = ws.receive_json()
            assert event["payload"]["message_id"] == own["message_id"]
            assert event["aggregate_version"] == 1
        cmd = post(a, "@A00 查看研究进度")
        (reply,) = read(a, "unread")
        assert am.received[-1] == "查看研究进度" and bm.received == ["乙的讨论"]
        assert reply["sender_type"] == "system" and reply["message_type"] == "control_card"
        assert reply["card"]["result"] == "合成研究待审批"
        assert reply["references"][0]["object_id"] == cmd["message_id"]
        assert read(b, "unread") == []
        post(b, "@A02 查看历史实验")
        assert read(b)[-1]["card"]["result"] == "研究记录" + "b" * 32
        assert "研究记录" not in str(read(a))
        assert (
            a.post("/api/chat/read-state", json={"sequence": reply["sequence"]}).status_code == 204
        )
        assert read(a, "unread") == []
        assert a.post("/api/chat/read-state", json={"sequence": 9999}).status_code == 400
        assert len(read(a, before_sequence=reply["sequence"])) == 2
        post(a, "暂停研究")
        (failed,) = read(a, "unread")
        assert failed["execution_status"] == "failed" and "private diagnostic" not in str(failed)
        assert len(read(b)) == 3
    with tenant(tmp_path) as (a, _):
        assert read(a, "unread") == [failed]
        assert read(a, topic_id=topic) == [msg]


def test_no_sender_or_status_spoofing_or_model_access(tmp_path):
    with tenant(tmp_path) as (a, missions):
        for extra in (
            {"tenant_id": "other"},
            {"sender_id": "A00"},
            {"sender_type": "system"},
            {"message_type": "control_card", "card": {"command_id": "foo", "result": "done"}},
            {"execution_status": "succeeded"},
            {"model_call_id": "foo"},
        ):
            result = a.post("/api/chat/messages", json={"content": "暂停研究", **extra})
            assert result.status_code in (400, 422)
        assert not read(a) and not missions.received
        assert a.app.state.natural_language is a.app.state.research_executor is None
        assert a.post("/api/chat/tasks/run?task_now=0", json={}).status_code == 400
        assert a.post("/api/chat/tasks/loop/start", json={"owner": "other"}).status_code == 400
        assert not a.app.state.task_loop.running
        assert (
            a.post(
                "/api/chat/messages", json={"content": "bad", "mentions": ["HUMAN-LOCAL"]}
            ).status_code
            == 400
        )
        assert not read(a)


def test_concurrent_tabs_preserve_message_sequence(tmp_path):
    with tenant(tmp_path) as (client, _), ThreadPoolExecutor(max_workers=4) as pool:
        sent = list(pool.map(lambda i: post(client, f"讨论 {i}"), range(12)))
        messages = read(client)
        assert sorted(sent, key=lambda m: m["sequence"]) == messages
        assert [m["sequence"] for m in messages] == list(range(1, 13))


def test_commands_approval_tasks_and_receipt_not_shared(tmp_path):
    with tenant(tmp_path) as (a, _), tenant(tmp_path, "b" * 32) as (b, _):
        post(a, "提交审批 创建任务 item")
        apv = read(a)[-1]["card"]["approval_id"]
        post(b, f"查看审批 {apv}")
        assert read(b)[-1]["execution_status"] == "failed"
        post(a, f"批准审批 {apv}")
        assert a.app.state.journal.load("item").task_id == "item"
        assert b.post("/api/chat/tasks/run", json={}).json()["succeeded"] == []
        assert a.post("/api/chat/tasks/run", json={}).json()["succeeded"] == ["item"]
        assert a.post("/api/chat/tasks/sync", json={}).json()["receipts"] == []
        assert "item" not in str(read(b))
        post(b, "创建任务 item")
        assert b.post("/api/chat/tasks/run", json={}).json()["succeeded"] == ["item"]
        post(b, "查看研发进度")
        assert read(b)[-1]["execution_status"] == "succeeded"
        assert a.post("/api/chat/tasks/loop/start", json={}).json()["started"]
        assert not b.get("/api/chat/tasks/loop").json()["running"]
        assert a.post("/api/chat/tasks/loop/stop", json={}).json()["stopped"]


def test_automatic_loop_bound_and_shutdown(tmp_path):
    with tenant(tmp_path) as (a, _):
        loop = LocalTaskLoop(a.app.state.task_runner, max_background_ticks=2, interval_seconds=0.01)
        loop.start()
        deadline = time.monotonic() + 3
        while loop.running and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not loop.running and loop.status().ticks == 2
        service_loop = a.app.state.task_loop
        service_loop.start()
    assert not service_loop.running


def test_reject_unbound_paths_and_links(tmp_path):
    with tenant(tmp_path) as (a, _):
        post(a, "私有内容")
    root = tmp_path / "owners" / ("a" * 32) / "research"
    with pytest.raises(ValueError):
        build_chat(root, "b" * 32, Missions(root, "b" * 32))
    other = tmp_path / "owners" / ("b" * 32) / "research"
    other.mkdir(parents=True, mode=0o700)
    (other / "chat.db").hardlink_to(root / "chat.db")
    with pytest.raises(ValueError):
        build_chat(other, "b" * 32, Missions(other, "b" * 32))


def test_real_mission_command_binding_and_single_use_confirmation(tmp_path):
    uid = "c" * 32
    root = tmp_path / "owners" / uid / "research"
    root.mkdir(mode=0o700, parents=True)
    with pytest.raises(ValueError):
        build_chat(root, uid, Missions(root, "e" * 32))
    missions = TenantMissions(root, uid)
    chat = build_chat(root, uid, missions)
    try:
        origin = "http://127.0.0.1:8788"
        with (
            TestClient(
                missions.app,
                base_url=origin,
                headers={"origin": origin},
                client=("127.0.0.1", 50110),
            ) as panel,
            TestClient(chat) as messages,
        ):
            url = "/api/v1/research/missions"
            mid = panel.post(url, json={"mode": "GUIDED", "requestId": str(uuid4())}).json()["id"]
            post(messages, "@A00 查看研究进度")
            assert mid in read(messages)[-1]["content"]
            post(messages, "暂停研究")
            confirmation = re.search(r"确认研究 [0-9a-f]{12}", read(messages)[-1]["content"])[0]
            assert panel.get(f"{url}/{mid}").json()["state"] == "WAITING"
            post(messages, confirmation)
            assert panel.get(f"{url}/{mid}").json()["state"] == "PAUSED"
            post(messages, confirmation)
            assert "失效" in read(messages)[-1]["content"]
    finally:
        chat.state.close()
        missions.close()
