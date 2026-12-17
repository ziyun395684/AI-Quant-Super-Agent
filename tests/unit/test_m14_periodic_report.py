"""Local verification: deterministic periodic research report and chat command."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.chat.command_gateway import CommandRejected, LocalChatCommandGateway, parse_commands
from poc.chat.periodic_report import (
    build_periodic_report,
    day_period,
    post_periodic_report,
    render_periodic_report,
)
from poc.chat.public_chat import PublicChat, Sender
from poc.chat.task_receipts import ReceiptSyncRejected
from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
DAY_START, DAY_END = day_period(NOW)


def build(tmp_path: Path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    return chat, journal, SyntheticAgentDispatcher(journal)


def epoch(value: datetime) -> int:
    return int(value.timestamp())


def test_day_period_and_report_counts_are_deterministic(tmp_path: Path) -> None:
    _chat, journal, dispatcher = build(tmp_path)
    day = epoch(DAY_START)
    journal.create("TASK-1", max_attempts=2, lease_duration=60, retry_delay=5, now=day)
    dispatch = dispatcher.claim("TASK-1", WorkType.BACKTEST, revision=0, now=day + 1)
    dispatcher.succeed(dispatch, "a" * 64, now=day + 2)
    journal.create("TASK-2", max_attempts=1, lease_duration=60, retry_delay=5, now=day)
    dispatch = dispatcher.claim("TASK-2", WorkType.BACKTEST, revision=0, now=day + 1)
    dispatcher.fail(dispatch, now=day + 3)
    journal.create("TASK-3", max_attempts=2, lease_duration=60, retry_delay=5, now=day)

    report = build_periodic_report(journal, since=DAY_START, until=DAY_END)

    assert DAY_START == datetime(2026, 12, 15, tzinfo=UTC)
    assert DAY_END - DAY_START == timedelta(days=1)
    assert report["period_key"] == "20261215T000000Z-20261216T000000Z"
    assert report["total_tasks"] == 3
    assert report["active_tasks"] == 1
    assert report["state_counts"] == {
        "ready": 1,
        "running": 0,
        "retry_wait": 0,
        "paused": 0,
        "succeeded": 1,
        "failed": 1,
        "cancelled": 0,
    }
    assert report["updated_tasks"] == 3
    assert report["failed_in_window"] == ("TASK-2",)
    text = render_periodic_report(report)
    assert "定期研发报告" in text
    assert "任务总数 3；活跃 1" in text
    assert "本周期更新 3 个任务：成功 1、失败 1、取消 0" in text
    assert "本周期失败任务：TASK-2" in text
    assert build_periodic_report(journal, since=DAY_START, until=DAY_END) == report


def test_tasks_outside_window_are_not_counted_as_updated(tmp_path: Path) -> None:
    _chat, journal, _dispatcher = build(tmp_path)
    journal.create("TASK-OLD", max_attempts=2, lease_duration=60, retry_delay=5, now=100)
    report = build_periodic_report(journal, since=DAY_START, until=DAY_END)
    assert report["total_tasks"] == 1
    assert report["active_tasks"] == 1
    assert report["updated_tasks"] == 0
    assert "本周期失败任务：无" in render_periodic_report(report)


def test_post_periodic_report_is_idempotent_per_window(tmp_path: Path) -> None:
    chat, journal, _dispatcher = build(tmp_path)
    journal.create("TASK-1", max_attempts=2, lease_duration=60, retry_delay=5, now=epoch(DAY_START))

    first = post_periodic_report(journal, chat, since=DAY_START, until=DAY_END, now=NOW)
    second = post_periodic_report(journal, chat, since=DAY_START, until=DAY_END, now=NOW)

    assert first["message_id"] == second["message_id"]
    assert first["sender_id"] == "A00"
    assert first["message_type"] == "text"
    assert first["references"] == (
        {
            "object_type": "report",
            "object_id": "20261215T000000Z-20261216T000000Z",
            "strategy_version": None,
        },
    )
    assert "任务总数 1" in first["content"]
    assert len(chat.messages()) == 1


def test_chat_report_command_posts_report_and_control_receipt(tmp_path: Path) -> None:
    chat, journal, _dispatcher = build(tmp_path)
    journal.create("TASK-1", max_attempts=2, lease_duration=60, retry_delay=5, now=epoch(DAY_START))
    gateway = LocalChatCommandGateway(journal, chat)

    assert parse_commands("生成定期报告").read_query == "report"
    assert parse_commands("查看报告").read_query == "report"
    assert parse_commands("定期报告").read_query == "report"
    with pytest.raises(CommandRejected, match="unsupported command"):
        parse_commands("报告")

    source = chat.post(Sender.human("HUMAN-LOCAL"), "生成定期报告", now=NOW)
    posted = gateway.handle(source, now=NOW, task_now=epoch(NOW))

    assert len(posted) == 1
    card = posted[0]
    assert card["message_type"] == "control_card"
    assert card["execution_status"] == "succeeded"
    assert card["card"]["risk"] == "CMD-L0"
    assert "已生成定期报告（UTC 2026-12-15）" in card["card"]["result"]
    messages = chat.messages()
    reports = [m for m in messages if m["message_type"] == "text" and m["sender_id"] == "A00"]
    assert len(reports) == 1
    assert "任务总数 1" in reports[0]["content"]
    refs = {(ref["object_type"], ref["object_id"]) for ref in card["references"]}
    assert ("message", reports[0]["message_id"]) in refs

    again = gateway.handle(
        chat.post(Sender.human("HUMAN-LOCAL"), "查看报告", now=NOW),
        now=NOW,
        task_now=epoch(NOW),
    )
    assert "已生成定期报告" in again[0]["card"]["result"]
    assert len([m for m in chat.messages() if m["sender_id"] == "A00"]) == 1


def test_invalid_report_inputs_rejected(tmp_path: Path) -> None:
    chat, journal, _dispatcher = build(tmp_path)
    with pytest.raises(ReceiptSyncRejected, match="timezone-aware"):
        build_periodic_report(journal, since=datetime(2026, 12, 15), until=DAY_END)
    with pytest.raises(ReceiptSyncRejected, match="after"):
        build_periodic_report(journal, since=DAY_END, until=DAY_START)
    with pytest.raises(ReceiptSyncRejected, match="typed task journal"):
        build_periodic_report(object(), since=DAY_START, until=DAY_END)  # type: ignore[arg-type]
    with pytest.raises(ReceiptSyncRejected, match="timezone-aware"):
        post_periodic_report(
            journal, chat, since=DAY_START, until=DAY_END, now=datetime(2026, 12, 15, 10, 0)
        )
    assert AgentId.A00.value == "A00"
