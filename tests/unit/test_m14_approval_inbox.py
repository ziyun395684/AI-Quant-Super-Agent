"""Local verification: approval inbox command flow inside the public chat."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from poc.chat.approval_inbox import describe_approval, submit_approval
from poc.chat.command_gateway import CommandRejected, LocalChatCommandGateway, parse_commands
from poc.chat.public_chat import PublicChat, Sender
from poc.chat.public_chat_service import create_app
from poc.scheduler.task_journal import SyntheticTaskJournal

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def build(tmp_path: Path):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    gateway = LocalChatCommandGateway(journal, chat)
    return chat, journal, gateway


def human(chat: PublicChat, content: str, now: datetime = NOW) -> dict:
    return chat.post(Sender.human("HUMAN-LOCAL"), content, now=now)


def task_ids(journal: SyntheticTaskJournal) -> list[str]:
    return [task.task_id for task in journal.list_tasks()]


def refs(message: dict) -> set[tuple[str, str]]:
    return {(item["object_type"], item["object_id"]) for item in message["references"]}


def test_submit_posts_pending_approval_card_without_executing(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "提交审批 创建任务 TASK-APP 优先级 P5")

    posted = gateway.handle(source, now=NOW)
    assert len(posted) == 1
    message = posted[0]
    assert message["sender_id"] == "SYSTEM"
    assert message["message_type"] == "approval_card"
    assert message["execution_status"] == "pending"
    approval_id = message["card"]["approval_id"]
    assert approval_id.startswith("APV-")
    assert message["card"]["status"] == "pending"
    assert message["card"]["action"] == "创建任务 TASK-APP 优先级 P5"
    assert message["card"]["requester"] == "HUMAN-LOCAL"
    assert ("approval", approval_id) in refs(message)
    assert ("message", source["message_id"]) in refs(message)
    assert task_ids(journal) == []
    assert "状态 pending" in describe_approval(chat, approval_id)


def test_approve_executes_bound_command_once_and_links_source_message(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "提交审批 创建任务 TASK-APP 优先级 P5")
    approval_id = gateway.handle(source, now=NOW)[0]["card"]["approval_id"]

    decision = human(chat, f"批准审批 {approval_id}", NOW + timedelta(minutes=1))
    posted = gateway.handle(decision, now=NOW + timedelta(minutes=1))
    assert [item["message_type"] for item in posted] == ["approval_card", "control_card"]
    assert posted[0]["card"]["status"] == "approved"
    assert posted[1]["execution_status"] == "succeeded"
    assert "已创建任务 TASK-APP" in posted[1]["card"]["result"]
    assert ("approval", approval_id) in refs(posted[1])
    assert ("task", "TASK-APP") in refs(posted[1])
    assert journal.load("TASK-APP").priority.name == "NEW_OPPORTUNITY"
    with sqlite3.connect(chat.database) as conn:
        row = conn.execute(
            "SELECT command_id, source_message_id FROM chat_task_links WHERE task_id = ?",
            ("TASK-APP",),
        ).fetchone()
    assert row == (approval_id, source["message_id"])
    assert "执行 SUCCEEDED" in describe_approval(chat, approval_id)

    repeat = human(chat, f"批准审批 {approval_id}", NOW + timedelta(minutes=2))
    again = gateway.handle(repeat, now=NOW + timedelta(minutes=2))
    assert len(again) == 1
    assert again[0]["message_type"] == "control_card"
    assert again[0]["execution_status"] == "failed"
    assert "已处理（approved）" in again[0]["card"]["result"]
    assert task_ids(journal) == ["TASK-APP"]


def test_reject_never_executes_and_blocks_later_approval(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "提交审批 创建任务 TASK-REJ 优先级 P5")
    approval_id = gateway.handle(source, now=NOW)[0]["card"]["approval_id"]

    decision = human(chat, f"拒绝审批 {approval_id} 不同意见", NOW + timedelta(minutes=1))
    posted = gateway.handle(decision, now=NOW + timedelta(minutes=1))
    assert [item["message_type"] for item in posted] == ["approval_card", "control_card"]
    assert posted[0]["card"]["status"] == "rejected"
    assert posted[0]["card"]["note"] == "不同意见"
    assert posted[1]["execution_status"] == "succeeded"
    assert "已拒绝审批" in posted[1]["card"]["result"]
    assert task_ids(journal) == []

    late = human(chat, f"批准审批 {approval_id}", NOW + timedelta(minutes=2))
    blocked = gateway.handle(late, now=NOW + timedelta(minutes=2))
    assert len(blocked) == 1
    assert blocked[0]["execution_status"] == "failed"
    assert "已处理（rejected）" in blocked[0]["card"]["result"]
    assert task_ids(journal) == []


def test_view_and_missing_approval_commands(tmp_path: Path) -> None:
    chat, _journal, gateway = build(tmp_path)

    source = human(chat, "提交审批 创建任务 TASK-VIEW 优先级 P5")
    approval_id = gateway.handle(source, now=NOW)[0]["card"]["approval_id"]
    view = human(chat, f"查看审批 {approval_id}")
    viewed = gateway.handle(view, now=NOW)
    assert len(viewed) == 1
    assert viewed[0]["execution_status"] == "succeeded"
    assert f"审批 {approval_id}：状态 pending" in viewed[0]["card"]["result"]
    assert ("approval", approval_id) in refs(viewed[0])

    missing = human(chat, "查看审批 APV-DOESNOTEXIST")
    result = gateway.handle(missing, now=NOW)
    assert result[0]["execution_status"] == "failed"
    assert "未找到审批" in result[0]["card"]["result"]

    missing_decide = human(chat, "批准审批 APV-DOESNOTEXIST")
    denied = gateway.handle(missing_decide, now=NOW)
    assert denied[0]["execution_status"] == "failed"
    assert "未找到审批" in denied[0]["card"]["result"]


def test_expired_approval_is_marked_expired_and_never_executes(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "提交审批 创建任务 TASK-EXP 优先级 P5")
    approval_id = gateway.handle(source, now=NOW)[0]["card"]["approval_id"]

    late = human(chat, f"批准审批 {approval_id}", NOW + timedelta(hours=25))
    posted = gateway.handle(late, now=NOW + timedelta(hours=25))
    assert [item["message_type"] for item in posted] == ["approval_card", "control_card"]
    assert posted[0]["card"]["status"] == "expired"
    assert posted[0]["execution_status"] == "failed"
    assert posted[1]["execution_status"] == "failed"
    assert "已过期" in posted[1]["card"]["result"]
    assert task_ids(journal) == []
    assert "状态 expired" in describe_approval(chat, approval_id)


@pytest.mark.parametrize(
    "content",
    [
        "提交审批",
        "提交审批 确认命令 CMD-ABC",
        "提交审批 取消命令 CMD-ABC",
        "提交审批 提交审批 创建任务 TASK-X",
        "提交审批 批准审批 APV-ABC",
        "提交审批 暂停所有任务",
        "提交审批 查看进度",
        "提交审批 瞎说一通",
    ],
)
def test_submit_rejects_non_direct_nested_or_bulk_actions(content: str) -> None:
    with pytest.raises(CommandRejected):
        parse_commands(content)


def test_parse_approval_commands() -> None:
    submit = parse_commands("提交审批 创建任务 TASK-A 优先级 P5")
    assert submit.approval_submit == "创建任务 TASK-A 优先级 P5"
    approve = parse_commands("批准审批 APV-ABC123")
    assert approve.approval_decide == ("APV-ABC123", "approved", "")
    reject = parse_commands("拒绝审批 APV-ABC123 不同意")
    assert reject.approval_decide == ("APV-ABC123", "rejected", "不同意")
    view = parse_commands("查看审批 APV-ABC123")
    assert view.approval_view == "APV-ABC123"


def test_failed_bound_execution_records_failure_without_changing_tasks(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "提交审批 调整任务 TASK-NOPE 优先级 P1")
    approval_id = gateway.handle(source, now=NOW)[0]["card"]["approval_id"]

    decision = human(chat, f"批准审批 {approval_id}", NOW + timedelta(minutes=1))
    posted = gateway.handle(decision, now=NOW + timedelta(minutes=1))
    assert posted[1]["execution_status"] == "failed"
    assert "失败" in posted[1]["card"]["result"]
    assert task_ids(journal) == []
    assert "执行 FAILED" in describe_approval(chat, approval_id)


def test_tampered_bound_action_is_refused_at_decision_time(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "提交审批 创建任务 TASK-T 优先级 P5")
    approval_id = gateway.handle(source, now=NOW)[0]["card"]["approval_id"]
    with sqlite3.connect(chat.database) as conn:
        conn.execute(
            "UPDATE chat_approval_requests SET action = ? WHERE approval_id = ?",
            ("确认命令 CMD-NOPE", approval_id),
        )

    decision = human(chat, f"批准审批 {approval_id}", NOW + timedelta(minutes=1))
    posted = gateway.handle(decision, now=NOW + timedelta(minutes=1))
    assert posted[1]["execution_status"] == "failed"
    assert "绑定的指令" in posted[1]["card"]["result"]
    assert task_ids(journal) == []
    assert "执行 FAILED" in describe_approval(chat, approval_id)


def test_submit_approval_helper_validates_inputs(tmp_path: Path) -> None:
    chat, _journal, _gateway = build(tmp_path)
    for kwargs in (
        {"action": "", "requester": "HUMAN-LOCAL"},
        {"action": "创建任务 X", "requester": "HUMAN-LOCAL", "ttl": timedelta(seconds=0)},
        {
            "action": "创建任务 X",
            "requester": "HUMAN-LOCAL",
            "now": datetime(2026, 12, 15, 10, 0),
        },
    ):
        with pytest.raises(ValueError):
            submit_approval(chat, **kwargs)


def test_service_message_endpoint_runs_approval_flow(tmp_path: Path) -> None:
    app = create_app(
        tmp_path / "chat.sqlite3",
        poll_seconds=0.02,
        tasks_database=tmp_path / "tasks.sqlite3",
    )
    client = TestClient(app)

    client.post("/api/chat/messages", json={"content": "提交审批 创建任务 TASK-SVC 优先级 P5"})
    messages = client.get("/api/chat/messages").json()["messages"]
    approval = next(m for m in messages if m["message_type"] == "approval_card")
    approval_id = approval["card"]["approval_id"]
    assert approval["execution_status"] == "pending"

    client.post("/api/chat/messages", json={"content": f"批准审批 {approval_id}"})
    messages = client.get("/api/chat/messages").json()["messages"]
    assert any(
        m["message_type"] == "approval_card" and m["card"]["status"] == "approved" for m in messages
    )
    assert any(
        m["message_type"] == "control_card" and "已创建任务 TASK-SVC" in m["card"]["result"]
        for m in messages
    )
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    assert journal.load("TASK-SVC").state.value == "ready"
