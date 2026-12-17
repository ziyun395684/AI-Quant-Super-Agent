"""Local verification: failed or blocked M04 tasks notify the M14 public room once."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.chat.public_chat import PublicChat
from poc.chat.task_notifications import notify_task_anomalies
from poc.chat.task_receipts import ReceiptSyncRejected
from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def build(tmp_path: Path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    return chat, journal, SyntheticAgentDispatcher(journal)


def fail_task(
    journal: SyntheticTaskJournal, dispatcher: SyntheticAgentDispatcher, task_id: str
) -> None:
    journal.create(task_id, max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    dispatch = dispatcher.claim(task_id, WorkType.BACKTEST, revision=0, now=101)
    dispatcher.fail(dispatch, now=102)


def test_failed_task_posts_high_severity_incident_once(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    fail_task(journal, dispatcher, "TASK-F")

    posted = notify_task_anomalies(journal, chat, now=NOW)

    assert len(posted) == 1
    message = posted[0]
    assert message["sender_id"] == "SYSTEM"
    assert message["message_type"] == "incident_card"
    assert message["importance"] == "urgent"
    assert message["execution_status"] == "failed"
    assert message["mentions"] == ("A05",)
    assert message["card"] == {
        "kind": "failed",
        "revision": 2,
        "severity": "high",
        "summary": "任务 TASK-F 执行失败（尝试 1/1，修订 2）",
        "task_id": "TASK-F",
        "task_state": "failed",
    }
    assert "异常通知" in message["content"]

    assert notify_task_anomalies(journal, chat, now=NOW) == ()
    assert len(chat.messages()) == 1


def test_failed_parent_notifies_blocked_dependent_separately(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    journal.create("TASK-P", max_attempts=1, lease_duration=60, retry_delay=5, now=100)
    journal.create(
        "TASK-C",
        max_attempts=2,
        lease_duration=60,
        retry_delay=5,
        now=100,
        depends_on=("TASK-P",),
    )
    dispatch = dispatcher.claim("TASK-P", WorkType.BACKTEST, revision=0, now=101)
    dispatcher.fail(dispatch, now=102)

    posted = notify_task_anomalies(journal, chat, now=NOW)

    by_task = {item["card"]["task_id"]: item for item in posted}
    assert set(by_task) == {"TASK-P", "TASK-C"}
    blocked = by_task["TASK-C"]
    assert blocked["card"]["kind"] == "dependency_blocked"
    assert blocked["card"]["severity"] == "medium"
    assert blocked["card"]["task_state"] == "ready"
    assert "依赖异常受阻" in blocked["card"]["summary"]


def test_healthy_and_cancelled_tasks_do_not_notify(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    journal.create("TASK-OK", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
    dispatch = dispatcher.claim("TASK-OK", WorkType.BACKTEST, revision=0, now=101)
    dispatcher.succeed(dispatch, "b" * 64, now=102)
    journal.create("TASK-X", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
    journal.transition("TASK-X", Command(Action.CANCEL, 0, 110))

    assert notify_task_anomalies(journal, chat, now=NOW) == ()
    assert chat.messages() == []


def test_notification_is_idempotent_after_reopen(tmp_path: Path) -> None:
    chat, journal, dispatcher = build(tmp_path)
    fail_task(journal, dispatcher, "TASK-F")
    assert len(notify_task_anomalies(journal, chat, now=NOW)) == 1

    reopened_chat = PublicChat(tmp_path / "chat.sqlite3")
    reopened_journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    assert notify_task_anomalies(reopened_journal, reopened_chat, now=NOW) == ()
    assert len(reopened_chat.messages()) == 1


def test_invalid_inputs_rejected(tmp_path: Path) -> None:
    chat, journal, _dispatcher = build(tmp_path)
    with pytest.raises(ReceiptSyncRejected, match="typed journal"):
        notify_task_anomalies(object(), chat, now=NOW)  # type: ignore[arg-type]
    with pytest.raises(ReceiptSyncRejected, match="timezone-aware"):
        notify_task_anomalies(journal, chat, now=datetime(2026, 12, 15, 10, 0))
