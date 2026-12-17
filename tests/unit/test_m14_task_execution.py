"""Local verification: worker tick publishes truthful chat receipts and incidents."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from poc.chat.command_gateway import LocalChatCommandGateway
from poc.chat.public_chat import PublicChat, Sender
from poc.chat.public_chat_service import create_app
from poc.chat.task_execution import LocalTaskRunner, TaskExecutionTick
from poc.chat.task_receipts import ReceiptSyncRejected
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import TaskState

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def build(tmp_path: Path, *, failures: frozenset[str] = frozenset()):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    runner = LocalTaskRunner(journal, chat, simulated_failures=failures)
    return chat, journal, runner


def test_runner_posts_success_receipt_once_and_links_source_message(tmp_path: Path) -> None:
    chat, journal, runner = build(tmp_path)
    gateway = LocalChatCommandGateway(journal, chat)
    source = chat.post(Sender.human("HUMAN-LOCAL"), "创建任务 TASK-1 优先级 P4", now=NOW)
    gateway.handle(source, now=NOW, task_now=100)

    tick = runner.tick(task_now=100, now=NOW)

    assert tick.worker.executed == ("TASK-1",)
    assert tick.worker.succeeded == ("TASK-1",)
    assert len(tick.receipts) == 1
    assert tick.notifications == ()
    receipt = next(m for m in chat.messages() if m["message_id"] == tick.receipts[0])
    assert receipt["message_type"] == "control_card"
    assert receipt["execution_status"] == "succeeded"
    assert receipt["mentions"] == ("A05",)
    assert receipt["card"]["task_state"] == "succeeded"
    assert receipt["card"]["result"] == "任务 TASK-1 执行成功（尝试 1/3，修订 2）"
    refs = {(ref["object_type"], ref["object_id"]) for ref in receipt["references"]}
    assert ("task", "TASK-1") in refs
    assert ("message", source["message_id"]) in refs

    before = len(chat.messages())
    again = runner.tick(task_now=101, now=NOW)
    assert again == TaskExecutionTick(worker=again.worker)
    assert again.receipts == () and again.notifications == ()
    assert len(chat.messages()) == before


def test_terminal_failure_posts_receipt_and_incident_once(tmp_path: Path) -> None:
    chat, journal, runner = build(tmp_path, failures=frozenset({"TASK-F"}))
    journal.create("TASK-F", max_attempts=1, lease_duration=60, retry_delay=5, now=100)

    first = runner.tick(task_now=100, now=NOW)

    assert first.worker.failed == ("TASK-F",)
    assert len(first.receipts) == 1
    assert len(first.notifications) == 1
    messages = {m["message_type"]: m for m in chat.messages()}
    assert set(messages) == {"control_card", "incident_card"}
    assert messages["control_card"]["execution_status"] == "failed"
    assert messages["control_card"]["card"]["result"] == "任务 TASK-F 执行失败（尝试 1/1，修订 2）"
    assert messages["incident_card"]["card"]["severity"] == "high"

    before = len(chat.messages())
    second = runner.tick(task_now=101, now=NOW)
    assert second.receipts == () and second.notifications == ()
    assert len(chat.messages()) == before


def test_retry_waits_for_terminal_state_before_publishing(tmp_path: Path) -> None:
    chat, journal, runner = build(tmp_path, failures=frozenset({"TASK-R"}))
    journal.create("TASK-R", max_attempts=2, lease_duration=60, retry_delay=5, now=100)

    first = runner.tick(task_now=100, now=NOW)
    assert first.worker.retried == ("TASK-R",)
    assert first.receipts == () and first.notifications == ()
    assert chat.messages() == []
    assert journal.load("TASK-R").state is TaskState.RETRY_WAIT

    second = runner.tick(task_now=105, now=NOW)
    assert second.worker.failed == ("TASK-R",)
    assert len(second.receipts) == 1
    assert len(second.notifications) == 1
    assert len(chat.messages()) == 2


def test_runner_validation_rejects_bad_types_and_naive_time(tmp_path: Path) -> None:
    chat, journal, runner = build(tmp_path)
    with pytest.raises(ReceiptSyncRejected, match="typed journal"):
        LocalTaskRunner(object(), chat)  # type: ignore[arg-type]
    with pytest.raises(ReceiptSyncRejected, match="typed journal"):
        LocalTaskRunner(journal, object())  # type: ignore[arg-type]
    with pytest.raises(ReceiptSyncRejected, match="timezone-aware"):
        runner.tick(task_now=100, now=datetime(2026, 12, 15, 10, 0))


def test_service_run_endpoint_executes_chat_created_task_and_posts_receipt(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks.sqlite3"
    app = create_app(tmp_path / "chat.sqlite3", poll_seconds=0.02, tasks_database=tasks)
    client = TestClient(app)

    client.post("/api/chat/messages", json={"content": "创建任务 TASK-9 优先级 P2"})
    response = client.post("/api/chat/tasks/run")

    assert response.status_code == 200
    body = response.json()
    assert body["executed"] == ["TASK-9"]
    assert body["succeeded"] == ["TASK-9"]
    assert len(body["receipts"]) == 1
    assert body["notifications"] == []
    messages = client.get("/api/chat/messages").json()["messages"]
    receipts = [
        item
        for item in messages
        if item["message_type"] == "control_card" and item["card"].get("task_state") == "succeeded"
    ]
    assert len(receipts) == 1
    assert receipts[0]["mentions"] == ["A05"]

    again = client.post("/api/chat/tasks/run").json()
    assert again["executed"] == []
    assert again["receipts"] == [] and again["notifications"] == []
    assert again["expired"] == [] and again["quarantined"] == []
    assert (
        client.post("/api/chat/tasks/run", params={"task_now": 100, "max_tasks": 1}).status_code
        == 200
    )

    plain = create_app(tmp_path / "chat-plain.sqlite3", poll_seconds=0.02)
    plain_client = TestClient(plain)
    assert plain_client.post("/api/chat/tasks/run").status_code == 400
