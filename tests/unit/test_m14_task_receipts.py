"""Local verification: terminal M04 task outcomes become truthful M14 chat receipts."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from poc.chat.command_gateway import LocalChatCommandGateway
from poc.chat.public_chat import PublicChat, Sender
from poc.chat.public_chat_service import create_app
from poc.chat.task_notifications import notify_task_anomalies
from poc.chat.task_receipts import (
    ReceiptSyncRejected,
    record_task_link,
    sync_task_receipts,
)
from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
DIGEST = "a" * 64


def build(tmp_path: Path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    return chat, journal, SyntheticAgentDispatcher(journal)


def test_chat_created_task_receipt_links_source_message_and_agent(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    gateway = LocalChatCommandGateway(journal, chat)
    source = chat.post(Sender.human("HUMAN-LOCAL"), "创建任务 TASK-1 优先级 P4", now=NOW)
    gateway.handle(source, now=NOW, task_now=100)
    dispatch = dispatcher.claim("TASK-1", WorkType.BACKTEST, revision=0, now=101)
    dispatcher.succeed(dispatch, DIGEST, now=102)

    posted = sync_task_receipts(journal, chat, now=NOW)

    assert len(posted) == 1
    assert posted[0]["sender_id"] == "SYSTEM"
    assert posted[0]["message_type"] == "control_card"
    assert posted[0]["execution_status"] == "succeeded"
    assert posted[0]["mentions"] == ("A05",)
    card = posted[0]["card"]
    assert card["task_id"] == "TASK-1"
    assert card["task_state"] == "succeeded"
    assert card["attempts"] == 1
    assert card["max_attempts"] == 3
    assert card["result"] == "任务 TASK-1 执行成功（尝试 1/3，修订 2）"
    refs = {(ref["object_type"], ref["object_id"]) for ref in posted[0]["references"]}
    assert ("task", "TASK-1") in refs
    assert ("message", source["message_id"]) in refs


def test_failed_terminal_task_receipt_is_urgent_and_failed(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    journal.create("TASK-F", max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    dispatch = dispatcher.claim("TASK-F", WorkType.BACKTEST, revision=0, now=101)
    dispatcher.fail(dispatch, now=102)

    posted = sync_task_receipts(journal, chat, now=NOW)

    assert len(posted) == 1
    assert posted[0]["execution_status"] == "failed"
    assert posted[0]["importance"] == "important"
    assert posted[0]["card"]["result"] == "任务 TASK-F 执行失败（尝试 1/1，修订 2）"
    assert posted[0]["card"]["command_id"] == "EXEC-TASK-F"
    refs = [(ref["object_type"], ref["object_id"]) for ref in posted[0]["references"]]
    assert refs == [("task", "TASK-F")]


def test_non_terminal_tasks_produce_no_receipt(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    journal.create("TASK-R", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
    dispatch = dispatcher.claim("TASK-R", WorkType.BACKTEST, revision=0, now=101)
    dispatcher.fail(dispatch, now=102)
    journal.create("TASK-READY", max_attempts=2, lease_duration=60, retry_delay=5, now=100)

    assert journal.load("TASK-R").state.value == "retry_wait"
    assert sync_task_receipts(journal, chat, now=NOW) == ()
    assert chat.messages() == []


def test_receipt_sync_is_idempotent_across_reopen(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    journal.create("TASK-1", max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    dispatch = dispatcher.claim("TASK-1", WorkType.BACKTEST, revision=0, now=101)
    dispatcher.succeed(dispatch, DIGEST, now=102)
    assert len(sync_task_receipts(journal, chat, now=NOW)) == 1

    reopened_journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    reopened_chat = PublicChat(tmp_path / "chat.sqlite3")
    assert sync_task_receipts(reopened_journal, reopened_chat, now=NOW) == ()
    assert len(reopened_chat.messages()) == 1


def test_link_validation_and_typed_inputs(tmp_path: Path) -> None:
    chat, journal, _dispatcher = build(tmp_path)
    with pytest.raises(ReceiptSyncRejected, match="task id"):
        record_task_link(chat, "bad id")
    with pytest.raises(ReceiptSyncRejected, match="command_id"):
        record_task_link(chat, "TASK-1", command_id="")
    with pytest.raises(ReceiptSyncRejected, match="typed journal"):
        sync_task_receipts(object(), chat, now=NOW)  # type: ignore[arg-type]
    with pytest.raises(ReceiptSyncRejected, match="timezone-aware"):
        sync_task_receipts(journal, chat, now=datetime(2026, 12, 15, 10, 0))


def test_service_sync_endpoint_posts_receipt_and_incident_once(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks.sqlite3"
    app = create_app(tmp_path / "chat.sqlite3", poll_seconds=0.02, tasks_database=tasks)
    client = TestClient(app)

    assert client.post("/api/chat/tasks/sync").json() == {"receipts": [], "notifications": []}
    client.post("/api/chat/messages", json={"content": "创建任务 TASK-9 优先级 P2"})
    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{tasks}"))
    dispatcher = SyntheticAgentDispatcher(journal)
    clock = journal.load("TASK-9").updated_at
    for _ in range(3):
        current = journal.load("TASK-9")
        dispatch = dispatcher.claim(
            "TASK-9", WorkType.BACKTEST, revision=current.revision, now=clock + 10
        )
        clock += 10
        dispatcher.fail(dispatch, now=clock + 1)
        clock += 1

    first = client.post("/api/chat/tasks/sync").json()
    assert len(first["receipts"]) == 1
    assert len(first["notifications"]) == 1
    messages = client.get("/api/chat/messages").json()["messages"]
    receipt = next(m for m in messages if m["message_id"] == first["receipts"][0])
    assert receipt["message_type"] == "control_card"
    assert receipt["card"]["task_state"] == "failed"
    incident = next(m for m in messages if m["message_id"] == first["notifications"][0])
    assert incident["message_type"] == "incident_card"

    second = client.post("/api/chat/tasks/sync").json()
    assert second == {"receipts": [], "notifications": []}
    assert notify_task_anomalies(journal, app.state.chat) == ()
