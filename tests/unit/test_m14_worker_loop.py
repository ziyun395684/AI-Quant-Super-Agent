"""Local verification: chat service auto-started worker loop and endpoints."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from poc.chat.public_chat_service import create_app
from poc.scheduler.worker_loop import LocalTaskLoopRejected


def wait_for(predicate, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out waiting for service worker loop")


def test_service_auto_starts_loop_and_publishes_receipt(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks.sqlite3"
    app = create_app(
        tmp_path / "chat.sqlite3",
        poll_seconds=0.02,
        tasks_database=tasks,
        worker_loop_interval=0.02,
    )
    loop = app.state.task_loop
    with TestClient(app) as client:
        initial = client.get("/api/chat/tasks/loop")
        assert initial.status_code == 200
        assert initial.json()["running"] is True

        posted = client.post("/api/chat/messages", json={"content": "创建任务 TASK-LOOP 优先级 P2"})
        assert posted.status_code == 200

        final = wait_for(
            lambda: (
                snapshot
                if (snapshot := client.get("/api/chat/tasks/loop").json())["succeeded"] >= 1
                else None
            )
        )
        assert final["receipts"] == 1
        assert final["notifications"] == 0
        messages = client.get("/api/chat/messages").json()["messages"]
        cards = [
            message
            for message in messages
            if message["message_type"] == "control_card"
            and message["card"].get("task_state") == "succeeded"
        ]
        assert len(cards) == 1
        references = {(ref["object_type"], ref["object_id"]) for ref in cards[0]["references"]}
        assert ("task", "TASK-LOOP") in references
    assert loop.running is False


def test_service_manual_loop_start_stop_endpoints(tmp_path: Path) -> None:
    app = create_app(
        tmp_path / "chat.sqlite3",
        poll_seconds=0.02,
        tasks_database=tmp_path / "tasks.sqlite3",
    )
    with TestClient(app) as client:
        initial = client.get("/api/chat/tasks/loop")
        assert initial.status_code == 200
        assert initial.json()["running"] is False

        started = client.post("/api/chat/tasks/loop/start")
        assert started.status_code == 200
        assert started.json()["started"] is True
        assert started.json()["running"] is True
        again = client.post("/api/chat/tasks/loop/start")
        assert again.status_code == 409
        assert "already running" in again.json()["detail"]

        stopped = client.post("/api/chat/tasks/loop/stop")
        assert stopped.status_code == 200
        assert stopped.json()["stopped"] is True
        assert stopped.json()["running"] is False
        assert client.post("/api/chat/tasks/loop/stop").json()["stopped"] is False


def test_service_without_tasks_database_rejects_loop_calls(tmp_path: Path) -> None:
    app = create_app(tmp_path / "chat.sqlite3", poll_seconds=0.02)
    with TestClient(app) as client:
        assert client.get("/api/chat/tasks/loop").status_code == 400
        assert client.post("/api/chat/tasks/loop/start").status_code == 400
        assert client.post("/api/chat/tasks/loop/stop").status_code == 400
    with pytest.raises(ValueError, match="requires tasks_database"):
        create_app(tmp_path / "chat2.sqlite3", worker_loop_interval=0.02)
    with pytest.raises(LocalTaskLoopRejected, match="positive finite"):
        create_app(
            tmp_path / "chat3.sqlite3",
            tasks_database=tmp_path / "tasks3.sqlite3",
            worker_loop_interval=0,
        )
