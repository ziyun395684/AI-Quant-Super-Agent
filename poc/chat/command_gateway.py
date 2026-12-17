"""Deterministic chat management commands over the local task journal.

A host-verified human message can contain one or more typed operations separated
by ``；``/``;``/newline. Everything is parsed before any operation runs, each
operation is checked against the host scope callback, and every outcome is
written back to the public chat as a signed system control card. Free-form
commands and real approval backends stay out of scope; a local approval inbox
(``submit``/``approve``/``reject`` chat commands) gates bound management
commands, while terminal task receipts, anomaly notifications and periodic
reports are published by their dedicated local journal bridges.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from poc.chat.approval_inbox import (
    describe_approval,
    record_execution,
    resolve_approval,
    submit_approval,
)
from poc.chat.periodic_report import day_period, post_periodic_report
from poc.chat.public_chat import (
    ExecutionStatus,
    MessageType,
    PublicChat,
    Reference,
    Sender,
)
from poc.chat.task_receipts import record_task_link
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import Priority, TaskState, TransitionDenied

_PRIORITY_NAMES = {
    "p0": Priority.SAFETY,
    "p1": Priority.REALTIME_MONITOR,
    "p2": Priority.HUMAN_DIRECTIVE,
    "p3": Priority.INDEPENDENT_AUDIT,
    "p4": Priority.ACTIVE_RESEARCH,
    "p5": Priority.NEW_OPPORTUNITY,
    "p6": Priority.BACKGROUND,
    "安全": Priority.SAFETY,
    "实时模拟": Priority.REALTIME_MONITOR,
    "实时监控": Priority.REALTIME_MONITOR,
    "人工指定": Priority.HUMAN_DIRECTIVE,
    "独立审计": Priority.INDEPENDENT_AUDIT,
    "进行中研发": Priority.ACTIVE_RESEARCH,
    "新机会": Priority.NEW_OPPORTUNITY,
    "后台优化": Priority.BACKGROUND,
}
_TASK = r"[A-Za-z0-9_.:-]{1,64}"
_SPLIT = re.compile(r"[；;\n]+")
_LEADING_MENTION = re.compile(r"^(?:@(?:A\d\d|all|所有|HUMAN-[A-Z0-9-]{1,32})\s*)+")
_CREATE = re.compile(rf"^创建任务\s+({_TASK})(?:\s+优先级\s+(\S+))?$")
_ADJUST = re.compile(rf"^调整任务\s+({_TASK})\s+优先级\s+(\S+)$")
_PAUSE = re.compile(rf"^暂停任务\s+({_TASK})$")
_RESUME = re.compile(rf"^恢复任务\s+({_TASK})$")
_CANCEL_TASK = re.compile(rf"^取消任务\s+({_TASK})$")
_QUERY = re.compile(rf"^查询任务\s+({_TASK})$")
_BULK = re.compile(r"(所有|全部)任务|任务(所有|全部)")
_BULK_ACTION = re.compile(r"^(暂停|查询|调整)(所有|全部)任务(?:\s+优先级\s+(\S+))?$")
_CONFIRM = re.compile(r"^确认命令\s+(CMD-[A-Z0-9]{1,24})$")
_CANCEL = re.compile(r"^取消命令\s+(CMD-[A-Z0-9]{1,24})$")
_READ_PROGRESS = re.compile(r"^(?:查询|查看)(?:研发)?进度$")
_READ_EXPERIMENTS = re.compile(r"^(?:查询|查看)(?:历史)?实验$|^查看策略(?:及历史实验)?$")
_READ_REPORT = re.compile(r"^(?:(?:查看|查询|生成)(?:定期|研发)?报告|(?:定期|研发)报告)$")
_APPROVAL_ID = r"APV-[A-Z0-9]{1,24}"
_SUBMIT_APPROVAL = re.compile(r"^提交审批\s+(.+)$")
_APPROVE_APPROVAL = re.compile(rf"^批准审批\s+({_APPROVAL_ID})(?:\s+(.+))?$")
_REJECT_APPROVAL = re.compile(rf"^拒绝审批\s+({_APPROVAL_ID})(?:\s+(.+))?$")
_VIEW_APPROVAL = re.compile(rf"^(?:查看|查询)审批\s+({_APPROVAL_ID})$")
_BULK_KINDS = {"暂停": "pause_task", "查询": "query_task", "调整": "set_priority"}
_MAX_CARD_TEXT = 500


class CommandRejected(ValueError):
    """A chat message is not a supported, unambiguous management command."""


@dataclass(frozen=True, slots=True)
class CommandOperation:
    operation_id: str
    kind: str
    risk: str
    task_id: str
    priority: Priority | None = None


@dataclass(frozen=True, slots=True)
class CommandDraft:
    command_id: str
    operations: tuple[CommandOperation, ...]
    requires_confirmation: bool = False
    reason: str = ""
    bulk_kind: str | None = None
    bulk_priority: Priority | None = None
    confirm_id: str | None = None
    cancel_id: str | None = None
    read_query: str | None = None
    approval_submit: str | None = None
    approval_decide: tuple[str, str, str] | None = None
    approval_view: str | None = None


def _priority(raw: str) -> Priority:
    value = _PRIORITY_NAMES.get(raw.strip().lower())
    if value is None:
        raise CommandRejected(f"unknown priority: {raw}")
    return value


def _new_command_id() -> str:
    return f"CMD-{uuid4().hex[:12].upper()}"


def parse_commands(content: str) -> CommandDraft:
    if type(content) is not str:
        raise CommandRejected("command content must be text")
    command_id = _new_command_id()
    segments = [
        _LEADING_MENTION.sub("", segment).strip()
        for segment in _SPLIT.split(content)
        if segment.strip()
    ]
    if not segments:
        raise CommandRejected("empty command")
    if len(segments) == 1:
        match = _CONFIRM.fullmatch(segments[0])
        if match is not None:
            return CommandDraft(command_id, (), confirm_id=match[1])
        match = _CANCEL.fullmatch(segments[0])
        if match is not None:
            return CommandDraft(command_id, (), cancel_id=match[1])
        match = _SUBMIT_APPROVAL.fullmatch(segments[0])
        if match is not None:
            action = match[1].strip()
            if len(action) > 200:
                raise CommandRejected("approval action is too long")
            try:
                inner = parse_commands(action)
            except CommandRejected as exc:
                raise CommandRejected(f"approval action is not a valid command: {exc}") from exc
            if (
                inner.approval_submit is not None
                or inner.approval_decide is not None
                or inner.approval_view is not None
                or inner.confirm_id is not None
                or inner.cancel_id is not None
            ):
                raise CommandRejected("approval commands cannot be nested or re-confirmed")
            if inner.requires_confirmation or not inner.operations:
                raise CommandRejected(
                    "approval action must be a direct executable management command"
                )
            return CommandDraft(command_id, (), approval_submit=action)
        match = _APPROVE_APPROVAL.fullmatch(segments[0])
        if match is not None:
            return CommandDraft(
                command_id,
                (),
                approval_decide=(match[1], "approved", (match[2] or "").strip()),
            )
        match = _REJECT_APPROVAL.fullmatch(segments[0])
        if match is not None:
            return CommandDraft(
                command_id,
                (),
                approval_decide=(match[1], "rejected", (match[2] or "").strip()),
            )
        match = _VIEW_APPROVAL.fullmatch(segments[0])
        if match is not None:
            return CommandDraft(command_id, (), approval_view=match[1])
        if _READ_PROGRESS.fullmatch(segments[0]) is not None:
            return CommandDraft(command_id, (), read_query="progress")
        if _READ_EXPERIMENTS.fullmatch(segments[0]) is not None:
            return CommandDraft(command_id, (), read_query="experiments")
        if _READ_REPORT.fullmatch(segments[0]) is not None:
            return CommandDraft(command_id, (), read_query="report")
        match = _BULK_ACTION.fullmatch(segments[0])
        if match is not None:
            bulk_kind = _BULK_KINDS[match[1]]
            priority = None
            if bulk_kind == "set_priority":
                if match[3] is None:
                    raise CommandRejected("bulk adjust requires a priority")
                priority = _priority(match[3])
            return CommandDraft(
                command_id,
                (),
                requires_confirmation=True,
                reason="bulk commands require human confirmation",
                bulk_kind=bulk_kind,
                bulk_priority=priority,
            )
    if _BULK.search(content):
        return CommandDraft(
            command_id,
            (),
            requires_confirmation=True,
            reason="bulk commands require human confirmation",
        )
    operations = []
    for index, segment in enumerate(segments, 1):
        operation_id = f"{command_id}-{index}"
        match = _CREATE.fullmatch(segment)
        if match is not None:
            priority = _priority(match[2]) if match[2] else Priority.ACTIVE_RESEARCH
            operations.append(
                CommandOperation(operation_id, "create_task", "CMD-L1", match[1], priority)
            )
            continue
        match = _ADJUST.fullmatch(segment)
        if match is not None:
            operations.append(
                CommandOperation(
                    operation_id, "set_priority", "CMD-L1", match[1], _priority(match[2])
                )
            )
            continue
        match = _PAUSE.fullmatch(segment)
        if match is not None:
            operations.append(CommandOperation(operation_id, "pause_task", "CMD-L1", match[1]))
            continue
        match = _RESUME.fullmatch(segment)
        if match is not None:
            operations.append(CommandOperation(operation_id, "resume_task", "CMD-L1", match[1]))
            continue
        match = _CANCEL_TASK.fullmatch(segment)
        if match is not None:
            operations.append(CommandOperation(operation_id, "cancel_task", "CMD-L1", match[1]))
            continue
        match = _QUERY.fullmatch(segment)
        if match is not None:
            operations.append(CommandOperation(operation_id, "query_task", "CMD-L0", match[1]))
            continue
        raise CommandRejected(f"unsupported command: {segment[:64]}")
    return CommandDraft(command_id, tuple(operations))


class LocalChatCommandGateway:
    """Parse human chat commands and execute them against the local task journal."""

    def __init__(
        self,
        journal: SyntheticTaskJournal,
        chat: PublicChat,
        *,
        can_view: Callable[[str], bool] | None = None,
        research_database: Path | str | None = None,
    ) -> None:
        self._journal = journal
        self._chat = chat
        self._can_view = can_view or (lambda _task_id: True)
        self._research_database = Path(research_database) if research_database is not None else None
        with sqlite3.connect(self._chat.database) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chat_pending_commands ("
                "command_id TEXT PRIMARY KEY, bulk_kind TEXT NOT NULL, priority TEXT, "
                "source_message_id TEXT, created_at TEXT NOT NULL, status TEXT NOT NULL, "
                "resolved_at TEXT)"
            )

    def handle(
        self,
        message: dict,
        *,
        now: datetime | None = None,
        task_now: int | None = None,
    ) -> tuple[dict, ...]:
        if type(message) is not dict or message.get("sender_type") != "human":
            raise CommandRejected("only a human chat message can carry a management command")
        content = message.get("content")
        source_id = message.get("message_id")
        try:
            draft = parse_commands(content)
        except CommandRejected as exc:
            return (
                self._post(
                    f"解析失败：{exc}",
                    "管理指令无法解析",
                    status=ExecutionStatus.FAILED,
                    command_id=_new_command_id(),
                    source_id=source_id,
                    now=now,
                ),
            )
        if task_now is None:
            task_now = int(now.timestamp()) if now is not None else int(time.time())
        actor = message.get("sender_id")
        if type(actor) is not str or not actor.strip():
            raise CommandRejected("human chat message is missing a sender identity")
        if draft.approval_submit is not None:
            _request, card = submit_approval(
                self._chat,
                action=draft.approval_submit,
                requester=actor,
                source_message_id=source_id if type(source_id) is str else None,
                now=now,
            )
            return (card,)
        if draft.approval_decide is not None:
            return self._decide_approval(
                draft,
                source_id=source_id,
                actor=actor,
                task_now=task_now,
                now=now,
            )
        if draft.approval_view is not None:
            detail = describe_approval(self._chat, draft.approval_view)
            if detail is None:
                return (
                    self._post(
                        f"未找到审批 {draft.approval_view}",
                        "审批查询失败",
                        status=ExecutionStatus.FAILED,
                        command_id=draft.command_id,
                        source_id=source_id,
                        now=now,
                    ),
                )
            return (
                self._post(
                    detail,
                    f"审批详情：{detail}",
                    status=ExecutionStatus.SUCCEEDED,
                    command_id=draft.command_id,
                    operation_id=f"{draft.command_id}-1",
                    risk="CMD-L0",
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("approval", draft.approval_view),),
                ),
            )
        if draft.confirm_id is not None:
            return self._resolve_pending(
                draft.confirm_id,
                cancel=False,
                source_id=source_id,
                task_now=task_now,
                now=now,
            )
        if draft.cancel_id is not None:
            return self._resolve_pending(
                draft.cancel_id,
                cancel=True,
                source_id=source_id,
                task_now=task_now,
                now=now,
            )
        if draft.read_query == "report":
            stamp = now if now is not None else datetime.now(UTC)
            since, until = day_period(stamp)
            report_message = post_periodic_report(
                self._journal,
                self._chat,
                since=since,
                until=until,
                now=stamp,
            )
            detail = (
                f"已生成定期报告（UTC {since.date().isoformat()}），"
                f"消息 {report_message['message_id']}"
            )
            return (
                self._post(
                    detail,
                    f"定期报告：{detail}",
                    status=ExecutionStatus.SUCCEEDED,
                    command_id=draft.command_id,
                    operation_id=f"{draft.command_id}-1",
                    risk="CMD-L0",
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("message", report_message["message_id"]),),
                ),
            )
        if draft.read_query is not None:
            detail = self._read_query(draft.read_query)
            return (
                self._post(
                    detail,
                    f"查询结果：{detail}",
                    status=ExecutionStatus.SUCCEEDED,
                    command_id=draft.command_id,
                    operation_id=f"{draft.command_id}-1",
                    risk="CMD-L0",
                    source_id=source_id,
                    now=now,
                ),
            )
        if draft.requires_confirmation:
            if draft.bulk_kind is not None:
                timestamp = (now or datetime.now(UTC)).isoformat()
                with sqlite3.connect(self._chat.database) as conn:
                    conn.execute(
                        "INSERT INTO chat_pending_commands "
                        "(command_id, bulk_kind, priority, source_message_id, created_at, status) "
                        "VALUES (?, ?, ?, ?, ?, 'pending')",
                        (
                            draft.command_id,
                            draft.bulk_kind,
                            draft.bulk_priority.name if draft.bulk_priority else None,
                            source_id if type(source_id) is str else None,
                            timestamp,
                        ),
                    )
                detail = (
                    f"需要人工确认：{draft.reason}；发送 确认命令 {draft.command_id} 执行，"
                    f"或 取消命令 {draft.command_id} 取消"
                )
            else:
                detail = f"需要人工确认：{draft.reason}"
            return (
                self._post(
                    detail,
                    "管理指令等待确认",
                    status=ExecutionStatus.PENDING,
                    command_id=draft.command_id,
                    source_id=source_id,
                    now=now,
                ),
            )
        posted = []
        for operation in draft.operations:
            succeeded, detail = self._execute(operation, task_now)
            if succeeded and operation.kind == "create_task":
                record_task_link(
                    self._chat,
                    operation.task_id,
                    command_id=draft.command_id,
                    operation_id=operation.operation_id,
                    source_message_id=source_id if type(source_id) is str else None,
                    now=now,
                )
            posted.append(
                self._post(
                    detail,
                    f"指令 {operation.operation_id}：{detail}",
                    status=ExecutionStatus.SUCCEEDED if succeeded else ExecutionStatus.FAILED,
                    command_id=draft.command_id,
                    operation_id=operation.operation_id,
                    risk=operation.risk,
                    task_id=operation.task_id,
                    source_id=source_id,
                    now=now,
                )
            )
        return tuple(posted)

    def _decide_approval(
        self,
        draft: CommandDraft,
        *,
        source_id: object,
        actor: str,
        task_now: int,
        now: datetime | None,
    ) -> tuple[dict, ...]:
        assert draft.approval_decide is not None
        approval_id, decision, note = draft.approval_decide
        outcome, request, card = resolve_approval(
            self._chat,
            approval_id,
            decision=decision,
            actor=actor,
            note=note,
            source_message_id=source_id if type(source_id) is str else None,
            now=now,
        )
        if outcome == "missing":
            return (
                self._post(
                    f"未找到审批 {approval_id}",
                    "审批操作失败",
                    status=ExecutionStatus.FAILED,
                    command_id=draft.command_id,
                    source_id=source_id,
                    now=now,
                ),
            )
        if outcome in ("conflict", "expired"):
            posted: list[dict] = []
            if card is not None:
                posted.append(card)
            state = request.status if request is not None else "unknown"
            detail = (
                f"审批 {approval_id} 已过期"
                if outcome == "expired"
                else f"审批 {approval_id} 已处理（{state}）"
            )
            posted.append(
                self._post(
                    detail,
                    "审批操作失败",
                    status=ExecutionStatus.FAILED,
                    command_id=draft.command_id,
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("approval", approval_id),),
                )
            )
            return tuple(posted)
        assert request is not None and card is not None
        if outcome == "rejected":
            return (
                card,
                self._post(
                    f"已拒绝审批 {approval_id}，未执行操作",
                    "审批已拒绝",
                    status=ExecutionStatus.SUCCEEDED,
                    command_id=draft.command_id,
                    operation_id=f"{draft.command_id}-reject",
                    risk="CMD-L1",
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("approval", approval_id),),
                ),
            )
        try:
            inner = parse_commands(request.action)
        except CommandRejected as exc:
            record_execution(self._chat, approval_id, succeeded=False)
            return (
                card,
                self._post(
                    f"审批 {approval_id} 绑定的指令无法执行：{exc}",
                    "审批执行失败",
                    status=ExecutionStatus.FAILED,
                    command_id=draft.command_id,
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("approval", approval_id),),
                ),
            )
        if (
            inner.confirm_id is not None
            or inner.cancel_id is not None
            or inner.approval_submit is not None
            or inner.approval_decide is not None
            or inner.approval_view is not None
            or inner.requires_confirmation
            or not inner.operations
        ):
            record_execution(self._chat, approval_id, succeeded=False)
            return (
                card,
                self._post(
                    f"审批 {approval_id} 绑定的指令不是可直接执行的受支持指令",
                    "审批执行失败",
                    status=ExecutionStatus.FAILED,
                    command_id=draft.command_id,
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("approval", approval_id),),
                ),
            )
        posted = [card]
        all_succeeded = True
        for operation in inner.operations:
            succeeded, detail = self._execute(operation, task_now)
            all_succeeded = all_succeeded and succeeded
            if succeeded and operation.kind == "create_task":
                record_task_link(
                    self._chat,
                    operation.task_id,
                    command_id=approval_id,
                    operation_id=operation.operation_id,
                    source_message_id=request.source_message_id,
                    now=now,
                )
            posted.append(
                self._post(
                    detail,
                    f"审批 {approval_id} 执行：{detail}",
                    status=ExecutionStatus.SUCCEEDED if succeeded else ExecutionStatus.FAILED,
                    command_id=draft.command_id,
                    operation_id=operation.operation_id,
                    risk=operation.risk,
                    task_id=operation.task_id,
                    source_id=source_id,
                    now=now,
                    extra_references=(Reference("approval", approval_id),),
                )
            )
        record_execution(self._chat, approval_id, succeeded=all_succeeded)
        return tuple(posted)

    def _resolve_pending(
        self,
        command_id: str,
        *,
        cancel: bool,
        source_id: object,
        task_now: int,
        now: datetime | None,
    ) -> tuple[dict, ...]:
        with sqlite3.connect(self._chat.database) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM chat_pending_commands WHERE command_id = ?", (command_id,)
            ).fetchone()
        if row is None:
            return (
                self._post(
                    f"未找到待确认命令 {command_id}",
                    "管理指令确认失败",
                    status=ExecutionStatus.FAILED,
                    command_id=command_id,
                    source_id=source_id,
                    now=now,
                ),
            )
        if row["status"] != "pending":
            return (
                self._post(
                    f"命令 {command_id} 已处理（{row['status']}）",
                    "管理指令确认失败",
                    status=ExecutionStatus.FAILED,
                    command_id=command_id,
                    source_id=source_id,
                    now=now,
                ),
            )
        resolved_at = (now or datetime.now(UTC)).isoformat()
        with sqlite3.connect(self._chat.database) as conn:
            updated = conn.execute(
                "UPDATE chat_pending_commands SET status = ?, resolved_at = ? "
                "WHERE command_id = ? AND status = 'pending'",
                ("cancelled" if cancel else "executed", resolved_at, command_id),
            ).rowcount
        if updated != 1:
            return (
                self._post(
                    f"命令 {command_id} 已处理",
                    "管理指令确认失败",
                    status=ExecutionStatus.FAILED,
                    command_id=command_id,
                    source_id=source_id,
                    now=now,
                ),
            )
        if cancel:
            return (
                self._post(
                    f"已取消命令 {command_id}，未执行任何操作",
                    "管理指令已取消",
                    status=ExecutionStatus.SUCCEEDED,
                    command_id=command_id,
                    operation_id=f"{command_id}-cancel",
                    risk="CMD-L1",
                    source_id=source_id,
                    now=now,
                ),
            )
        kind = row["bulk_kind"]
        priority = Priority[row["priority"]] if row["priority"] else None
        operations: list[CommandOperation] = []
        for task in self._journal.list_tasks():
            if self._can_view(task.task_id) is not True:
                continue
            index = len(operations) + 1
            if kind == "set_priority":
                if task.priority is priority:
                    continue
                operations.append(
                    CommandOperation(
                        f"{command_id}-{index}", "set_priority", "CMD-L1", task.task_id, priority
                    )
                )
            elif kind == "pause_task":
                operations.append(
                    CommandOperation(f"{command_id}-{index}", "pause_task", "CMD-L1", task.task_id)
                )
            elif kind == "query_task":
                operations.append(
                    CommandOperation(f"{command_id}-{index}", "query_task", "CMD-L0", task.task_id)
                )
            else:
                raise CommandRejected(f"unsupported bulk kind: {kind}")
        if not operations:
            return (
                self._post(
                    f"命令 {command_id} 没有可操作的任务",
                    "管理指令已确认",
                    status=ExecutionStatus.SUCCEEDED,
                    command_id=command_id,
                    source_id=source_id,
                    now=now,
                ),
            )
        posted = []
        for operation in operations:
            succeeded, detail = self._execute(operation, task_now)
            posted.append(
                self._post(
                    detail,
                    f"指令 {operation.operation_id}：{detail}",
                    status=ExecutionStatus.SUCCEEDED if succeeded else ExecutionStatus.FAILED,
                    command_id=command_id,
                    operation_id=operation.operation_id,
                    risk=operation.risk,
                    task_id=operation.task_id,
                    source_id=source_id,
                    now=now,
                )
            )
        return tuple(posted)

    def _read_query(self, kind: str) -> str:
        if kind == "progress":
            counts = {state.value: 0 for state in TaskState}
            total = 0
            for task in self._journal.list_tasks():
                if self._can_view(task.task_id) is not True:
                    continue
                total += 1
                counts[task.state.value] += 1
            task_line = (
                f"任务 {total} 个（ready {counts['ready']}，running {counts['running']}，"
                f"retry_wait {counts['retry_wait']}，paused {counts['paused']}，"
                f"succeeded {counts['succeeded']}，failed {counts['failed']}，"
                f"cancelled {counts['cancelled']}）"
            )
            return f"{task_line}；{self._experiment_summary()}"
        if kind == "experiments":
            path = self._research_database
            if path is None:
                return "未配置本地实验登记库。"
            if not path.exists():
                return "尚无已冻结实验。"
            register = SyntheticExperimentRegister(path)
            protocol_ids = register.protocol_ids()
            if not protocol_ids:
                return "尚无已冻结实验。"
            lines = []
            for protocol_id in protocol_ids:
                protocol = register.protocol(protocol_id)
                attempts = register.attempts(protocol_id)
                lines.append(
                    f"{protocol_id}（策略 {protocol.strategy_ref}）：尝试 {len(attempts)} 次"
                )
                for record in attempts:
                    outcome = "未结束" if record.outcome is None else record.outcome.kind.value
                    lines.append(f"  {record.attempt_id}：{outcome}")
            return "\n".join(lines)
        raise CommandRejected(f"unsupported read query: {kind}")

    def _experiment_summary(self) -> str:
        path = self._research_database
        if path is None:
            return "实验登记库：未配置"
        if not path.exists():
            return "实验登记库：尚无已冻结协议"
        register = SyntheticExperimentRegister(path)
        protocol_ids = register.protocol_ids()
        if not protocol_ids:
            return "实验登记库：尚无已冻结协议"
        outcomes = [
            record.outcome
            for protocol_id in protocol_ids
            for record in register.attempts(protocol_id)
        ]
        completed = sum(1 for item in outcomes if item and item.kind is OutcomeKind.COMPLETED)
        failed = sum(1 for item in outcomes if item and item.kind is OutcomeKind.FAILED)
        cancelled = sum(1 for item in outcomes if item and item.kind is OutcomeKind.CANCELLED)
        unfinished = sum(1 for item in outcomes if item is None)
        return (
            f"已冻结协议 {len(protocol_ids)} 个，尝试 {len(outcomes)} 次"
            f"（完成 {completed}，失败 {failed}，取消 {cancelled}，未结束 {unfinished}）"
        )

    def _execute(self, operation: CommandOperation, task_now: int) -> tuple[bool, str]:
        task_id = operation.task_id
        if self._can_view(task_id) is not True:
            return False, f"拒绝：无权操作任务 {task_id}"
        try:
            if operation.kind == "create_task":
                assert operation.priority is not None
                task = self._journal.create(
                    task_id,
                    max_attempts=3,
                    lease_duration=60,
                    retry_delay=5,
                    now=task_now,
                    priority=operation.priority,
                )
                return True, f"已创建任务 {task.task_id}（优先级 {task.priority.name}）"
            if operation.kind == "set_priority":
                assert operation.priority is not None
                task = self._journal.set_priority(
                    task_id, operation.priority, actor=AgentId.A00, now=task_now
                )
                return True, f"已将任务 {task_id} 优先级调整为 {task.priority.name}"
            if operation.kind == "pause_task":
                current = self._journal.load(task_id)
                task = self._journal.transition(
                    task_id,
                    Command(action=Action.PAUSE, revision=current.revision, now=task_now),
                )
                return True, f"已暂停任务 {task.task_id}"
            if operation.kind == "resume_task":
                current = self._journal.load(task_id)
                task = self._journal.transition(
                    task_id,
                    Command(action=Action.RESUME, revision=current.revision, now=task_now),
                )
                return True, f"已恢复任务 {task.task_id}"
            if operation.kind == "cancel_task":
                current = self._journal.load(task_id)
                task = self._journal.transition(
                    task_id,
                    Command(action=Action.CANCEL, revision=current.revision, now=task_now),
                )
                return True, f"已取消任务 {task.task_id}"
            if operation.kind == "query_task":
                task = self._journal.load(task_id)
                summary = (
                    f"任务 {task_id}：状态 {task.state.value}，"
                    f"优先级 {task.priority.name}，修订 {task.revision}"
                )
                return True, summary
        except TransitionDenied as exc:
            return False, f"失败：{exc}"
        raise CommandRejected(f"unsupported operation: {operation.kind}")

    def _post(
        self,
        result: str,
        content: str,
        *,
        status: ExecutionStatus,
        command_id: str,
        task_id: str | None = None,
        operation_id: str | None = None,
        risk: str | None = None,
        source_id: str | None = None,
        now: datetime | None = None,
        extra_references: tuple[Reference, ...] = (),
    ) -> dict:
        card: dict[str, str] = {
            "command_id": command_id,
            "result": result[:_MAX_CARD_TEXT],
        }
        if operation_id is not None:
            card["operation_id"] = operation_id
        if risk is not None:
            card["risk"] = risk
        references = []
        if task_id is not None:
            references.append(Reference("task", task_id))
        if type(source_id) is str and source_id.startswith("MSG-"):
            references.append(Reference("message", source_id))
        references.extend(extra_references)
        return self._chat.post(
            Sender.system(),
            content[:1200],
            message_type=MessageType.CONTROL_CARD,
            references=tuple(references),
            card=card,
            execution_status=status,
            now=now,
        )
