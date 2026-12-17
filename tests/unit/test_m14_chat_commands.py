"""Local verification of deterministic chat management commands (M14 task 1.3 slice)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.chat.command_gateway import (
    CommandRejected,
    LocalChatCommandGateway,
    parse_commands,
)
from poc.chat.public_chat import PublicChat, Sender
from poc.chat.public_chat_service import create_app
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import Priority, TaskState, TransitionDenied

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=100)
PROTOCOL = "SYNTH-CHAT-1"


def build(tmp_path: Path, *, can_view=None, research_database=None):
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    gateway = LocalChatCommandGateway(
        journal, chat, can_view=can_view, research_database=research_database
    )
    return chat, journal, gateway


def research_database(tmp_path: Path) -> Path:
    csv = tmp_path / "600000.csv"
    csv.write_text(HEADER + ROWS, encoding="utf-8")
    database = tmp_path / "register.sqlite3"
    run_registered_local_experiment(
        csv,
        register_path=database,
        protocol_id=PROTOCOL,
        attempt_id="SYNTH-ATTEMPT-1",
        config=CONFIG,
    )
    return database


def new_task(journal: SyntheticTaskJournal, task_id: str) -> None:
    journal.create(
        task_id,
        max_attempts=3,
        lease_duration=60,
        retry_delay=5,
        now=100,
    )


def human(chat: PublicChat, content: str) -> dict:
    return chat.post(Sender.human("HUMAN-LOCAL"), content, now=NOW)


def last_message(chat: PublicChat) -> dict:
    return chat.messages(latest=True, limit=1)[0]


def test_create_and_adjust_post_system_control_cards(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "创建任务 TASK-1 优先级 独立审计")

    posted = gateway.handle(source, now=NOW, task_now=100)
    assert len(posted) == 1
    task = journal.load("TASK-1")
    assert task.state is TaskState.READY
    assert task.priority is Priority.INDEPENDENT_AUDIT

    card = last_message(chat)
    assert card["sender_id"] == "SYSTEM"
    assert card["message_type"] == "control_card"
    assert card["execution_status"] == "succeeded"
    assert card["card"]["command_id"].startswith("CMD-")
    assert card["card"]["operation_id"].endswith("-1")
    assert card["card"]["risk"] == "CMD-L1"
    assert "已创建任务 TASK-1" in card["card"]["result"]
    refs = {(ref["object_type"], ref["object_id"]) for ref in card["references"]}
    assert ("task", "TASK-1") in refs
    assert ("message", source["message_id"]) in refs

    adjust = human(chat, "@A00 调整任务 TASK-1 优先级 P6")
    gateway.handle(adjust, now=NOW, task_now=101)
    assert journal.load("TASK-1").priority is Priority.BACKGROUND
    assert "优先级调整为 BACKGROUND" in last_message(chat)["card"]["result"]


def test_pause_and_query_compound_commands(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    new_task(journal, "TASK-2")
    source = human(chat, "暂停任务 TASK-2；查询任务 TASK-2")

    posted = gateway.handle(source, now=NOW, task_now=120)

    assert len(posted) == 2
    assert journal.load("TASK-2").state is TaskState.PAUSED
    assert [item["execution_status"] for item in posted] == ["succeeded", "succeeded"]
    query_card = posted[1]["card"]
    assert query_card["risk"] == "CMD-L0"
    assert "状态 paused" in query_card["result"]


def test_invalid_compound_command_executes_nothing(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    source = human(chat, "创建任务 TASK-X 优先级 P4；删除任务 TASK-Y")

    posted = gateway.handle(source, now=NOW, task_now=100)

    assert len(posted) == 1
    assert posted[0]["execution_status"] == "failed"
    assert "解析失败" in posted[0]["card"]["result"]
    with pytest.raises(TransitionDenied):
        journal.load("TASK-X")
    assert "unsupported command" in posted[0]["card"]["result"]


def test_invalid_priority_and_scope_denial_do_not_mutate(tmp_path: Path) -> None:
    def can_view(task_id: str) -> bool:
        return task_id != "TASK-DENIED"

    chat, journal, gateway = build(tmp_path, can_view=can_view)

    bad = gateway.handle(human(chat, "创建任务 TASK-3 优先级 P9"), now=NOW, task_now=100)
    assert bad[0]["execution_status"] == "failed"
    assert "unknown priority: P9" in bad[0]["card"]["result"]

    denied = gateway.handle(human(chat, "创建任务 TASK-DENIED 优先级 P4"), now=NOW, task_now=100)
    assert denied[0]["execution_status"] == "failed"
    assert denied[0]["card"]["result"].startswith("拒绝")
    for task_id in ("TASK-3", "TASK-DENIED"):
        with pytest.raises(TransitionDenied):
            journal.load(task_id)

    new_task(journal, "TASK-4")
    missing = gateway.handle(human(chat, "暂停任务 TASK-404"), now=NOW, task_now=100)
    assert missing[0]["execution_status"] == "failed"
    assert missing[0]["card"]["result"].startswith("失败")


def test_bulk_command_waits_for_human_confirmation(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    new_task(journal, "TASK-5")

    draft = parse_commands("暂停所有任务")
    assert draft.requires_confirmation
    assert draft.operations == ()

    posted = gateway.handle(human(chat, "暂停所有任务"), now=NOW, task_now=100)
    assert posted[0]["execution_status"] == "pending"
    assert "需要人工确认" in posted[0]["card"]["result"]
    assert journal.load("TASK-5").state is TaskState.READY


def test_bulk_confirmation_executes_expanded_receipts(tmp_path: Path) -> None:
    def can_view(task_id: str) -> bool:
        return task_id != "TASK-HIDDEN"

    chat, journal, gateway = build(tmp_path, can_view=can_view)
    new_task(journal, "TASK-A")
    new_task(journal, "TASK-B")
    new_task(journal, "TASK-HIDDEN")

    pending = gateway.handle(human(chat, "暂停所有任务"), now=NOW, task_now=100)
    assert pending[0]["execution_status"] == "pending"
    command_id = pending[0]["card"]["command_id"]
    assert f"确认命令 {command_id}" in pending[0]["card"]["result"]
    assert journal.load("TASK-A").state is TaskState.READY

    confirm = gateway.handle(human(chat, f"确认命令 {command_id}"), now=NOW, task_now=101)

    assert len(confirm) == 2
    assert all(card["execution_status"] == "succeeded" for card in confirm)
    assert [card["card"]["command_id"] for card in confirm] == [command_id, command_id]
    assert [card["card"]["operation_id"] for card in confirm] == [
        f"{command_id}-1",
        f"{command_id}-2",
    ]
    assert [
        ref["object_id"]
        for card in confirm
        for ref in card["references"]
        if ref["object_type"] == "task"
    ] == ["TASK-A", "TASK-B"]
    assert journal.load("TASK-A").state is TaskState.PAUSED
    assert journal.load("TASK-B").state is TaskState.PAUSED
    assert journal.load("TASK-HIDDEN").state is TaskState.READY


def test_bulk_cancel_and_replay_rejection(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    new_task(journal, "TASK-C")
    pending = gateway.handle(human(chat, "暂停所有任务"), now=NOW, task_now=100)
    command_id = pending[0]["card"]["command_id"]

    cancelled = gateway.handle(human(chat, f"取消命令 {command_id}"), now=NOW, task_now=101)
    assert cancelled[0]["execution_status"] == "succeeded"
    assert "已取消" in cancelled[0]["card"]["result"]
    assert journal.load("TASK-C").state is TaskState.READY

    replay = gateway.handle(human(chat, f"确认命令 {command_id}"), now=NOW, task_now=102)
    assert replay[0]["execution_status"] == "failed"
    assert "已处理" in replay[0]["card"]["result"]
    assert journal.load("TASK-C").state is TaskState.READY

    unknown = gateway.handle(human(chat, "确认命令 CMD-000000000000"), now=NOW, task_now=103)
    assert unknown[0]["execution_status"] == "failed"
    assert "未找到" in unknown[0]["card"]["result"]


def test_bulk_priority_adjust_confirmation_and_query(tmp_path: Path) -> None:
    chat, journal, gateway = build(tmp_path)
    new_task(journal, "TASK-D")
    new_task(journal, "TASK-E")
    journal.set_priority("TASK-D", Priority.BACKGROUND, actor=AgentId.A00, now=100)
    with pytest.raises(CommandRejected):
        parse_commands("调整所有任务")

    pending = gateway.handle(human(chat, "调整所有任务 优先级 P1"), now=NOW, task_now=100)
    command_id = pending[0]["card"]["command_id"]
    receipts = gateway.handle(human(chat, f"确认命令 {command_id}"), now=NOW, task_now=101)

    assert len(receipts) == 2
    assert all(card["card"]["risk"] == "CMD-L1" for card in receipts)
    assert journal.load("TASK-D").priority is Priority.REALTIME_MONITOR
    assert journal.load("TASK-E").priority is Priority.REALTIME_MONITOR

    query_pending = gateway.handle(human(chat, "查询全部任务"), now=NOW, task_now=102)
    query_id = query_pending[0]["card"]["command_id"]
    query_receipts = gateway.handle(human(chat, f"确认命令 {query_id}"), now=NOW, task_now=103)
    assert len(query_receipts) == 2
    assert all(card["card"]["risk"] == "CMD-L0" for card in query_receipts)
    assert all("状态 ready" in card["card"]["result"] for card in query_receipts)
    assert all(card["execution_status"] == "succeeded" for card in query_receipts)


def test_resume_and_cancel_task_commands(tmp_path: Path) -> None:
    def can_view(task_id: str) -> bool:
        return task_id != "TASK-DENIED"

    chat, journal, gateway = build(tmp_path, can_view=can_view)
    new_task(journal, "TASK-7")
    new_task(journal, "TASK-DENIED")

    paused = gateway.handle(human(chat, "暂停任务 TASK-7；恢复任务 TASK-7"), now=NOW, task_now=110)
    assert [card["execution_status"] for card in paused] == ["succeeded", "succeeded"]
    assert journal.load("TASK-7").state is TaskState.READY
    assert "已恢复任务 TASK-7" in paused[1]["card"]["result"]

    cancelled = gateway.handle(human(chat, "取消任务 TASK-7"), now=NOW, task_now=120)
    assert cancelled[0]["execution_status"] == "succeeded"
    assert journal.load("TASK-7").state is TaskState.CANCELLED
    assert "已取消任务 TASK-7" in cancelled[0]["card"]["result"]

    terminal = gateway.handle(human(chat, "取消任务 TASK-7"), now=NOW, task_now=130)
    assert terminal[0]["execution_status"] == "failed"
    assert "terminal task cannot be cancelled" in terminal[0]["card"]["result"]

    denied = gateway.handle(human(chat, "取消任务 TASK-DENIED"), now=NOW, task_now=140)
    assert denied[0]["execution_status"] == "failed"
    assert denied[0]["card"]["result"].startswith("拒绝")
    assert journal.load("TASK-DENIED").state is TaskState.READY


def test_agent_messages_cannot_issue_commands(tmp_path: Path) -> None:
    chat, _journal, gateway = build(tmp_path)

    message = chat.post(Sender.agent(AgentId.A00), "创建任务 TASK-6 优先级 P4", now=NOW)
    with pytest.raises(CommandRejected):
        gateway.handle(message, now=NOW, task_now=100)


def test_service_executes_commands_when_tasks_database_is_configured(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks.sqlite3"
    app = create_app(
        tmp_path / "chat.sqlite3",
        poll_seconds=0.02,
        tasks_database=tasks,
    )
    client = TestClient(app)

    response = client.post("/api/chat/messages", json={"content": "创建任务 TASK-9 优先级 P2"})
    assert response.status_code == 200
    assert response.json()["sender_id"] == "HUMAN-LOCAL"

    messages = client.get("/api/chat/messages").json()["messages"]
    cards = [item for item in messages if item["message_type"] == "control_card"]
    assert len(cards) == 1
    assert cards[0]["execution_status"] == "succeeded"
    assert "已创建任务 TASK-9" in cards[0]["card"]["result"]

    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{tasks}"))
    task = journal.load("TASK-9")
    assert task.priority is Priority.HUMAN_DIRECTIVE

    plain = create_app(tmp_path / "chat-plain.sqlite3", poll_seconds=0.02)
    assert plain.state.gateway is None
    client_plain = TestClient(plain)
    client_plain.post("/api/chat/messages", json={"content": "创建任务 TASK-10 优先级 P4"})
    plain_messages = client_plain.get("/api/chat/messages").json()["messages"]
    assert [item["message_type"] for item in plain_messages] == ["text"]


def test_progress_query_counts_scoped_tasks_and_experiments(tmp_path: Path) -> None:
    research = research_database(tmp_path)

    def can_view(task_id: str) -> bool:
        return task_id != "TASK-HIDDEN"

    chat, journal, gateway = build(tmp_path, can_view=can_view, research_database=research)
    new_task(journal, "TASK-1")
    new_task(journal, "TASK-2")
    new_task(journal, "TASK-HIDDEN")

    posted = gateway.handle(human(chat, "查询进度"), now=NOW, task_now=100)

    assert len(posted) == 1
    assert posted[0]["execution_status"] == "succeeded"
    card = posted[0]["card"]
    assert card["risk"] == "CMD-L0"
    assert "任务 2 个（ready 2" in card["result"]
    assert "已冻结协议 1 个，尝试 1 次（完成 1，失败 0，取消 0，未结束 0）" in card["result"]


def test_experiment_query_lists_protocol_and_attempt_outcomes(tmp_path: Path) -> None:
    research = research_database(tmp_path)
    register = SyntheticExperimentRegister(research)
    protocol = register.protocol(PROTOCOL)
    register.claim_start("SYNTH-ATTEMPT-FAIL", PROTOCOL, started_at=protocol.frozen_at)
    register.finish(
        "SYNTH-ATTEMPT-FAIL",
        AttemptOutcome(protocol.frozen_at, OutcomeKind.FAILED, StopReason.INVALID_INPUT),
    )
    register.claim_start("SYNTH-ATTEMPT-OPEN", PROTOCOL, started_at=protocol.frozen_at)
    chat, _journal, gateway = build(tmp_path, research_database=research)

    posted = gateway.handle(human(chat, "查看策略及历史实验"), now=NOW, task_now=100)

    result = posted[0]["card"]["result"]
    assert f"{PROTOCOL}（策略 {protocol.strategy_ref}）：尝试 3 次" in result
    assert "SYNTH-ATTEMPT-1：COMPLETED" in result
    assert "SYNTH-ATTEMPT-FAIL：FAILED" in result
    assert "SYNTH-ATTEMPT-OPEN：未结束" in result

    (tmp_path / "plain").mkdir()
    chat_plain, _journal_plain, gateway_plain = build(tmp_path / "plain")
    plain = gateway_plain.handle(human(chat_plain, "查看实验"), now=NOW, task_now=100)
    assert plain[0]["card"]["result"] == "未配置本地实验登记库。"

    missing = tmp_path / "missing.sqlite3"
    (tmp_path / "missing").mkdir()
    chat_missing, _journal_missing, gateway_missing = build(
        tmp_path / "missing", research_database=missing
    )
    absent = gateway_missing.handle(human(chat_missing, "查看实验"), now=NOW, task_now=100)
    assert absent[0]["card"]["result"] == "尚无已冻结实验。"
    assert not missing.exists()


def test_service_exposes_readonly_research_query(tmp_path: Path) -> None:
    research = research_database(tmp_path)
    tasks = tmp_path / "tasks.sqlite3"
    app = create_app(
        tmp_path / "chat.sqlite3",
        poll_seconds=0.02,
        tasks_database=tasks,
        research_database=research,
    )
    client = TestClient(app)

    response = client.post("/api/chat/messages", json={"content": "查询进度"})
    assert response.status_code == 200
    messages = client.get("/api/chat/messages").json()["messages"]
    cards = [item for item in messages if item["message_type"] == "control_card"]
    assert len(cards) == 1
    assert cards[0]["execution_status"] == "succeeded"
    assert "任务 0 个" in cards[0]["card"]["result"]
    assert "已冻结协议 1 个，尝试 1 次（完成 1" in cards[0]["card"]["result"]
