"""Natural-language public chat entry for local research tasks.

A human text message that is not a deterministic management command is handed
to the A00 role model for strict typed planning. Only a validated research
plan may create one ordinary M04 task with a persisted request; the local
worker executes it through the existing journal, and truthful receipts are
published by the existing receipt synchroniser. A model failure or invalid
plan never creates a task.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from poc.chat.instrument_resolver import InstrumentResolution, InstrumentResolver
from poc.chat.nl_planner import PlanRejected, plan_chat_message
from poc.chat.public_chat import (
    ExecutionStatus,
    Importance,
    MessageType,
    PublicChat,
    Reference,
    Sender,
)
from poc.chat.task_execution import LocalTaskRunner
from poc.chat.task_receipts import ReceiptSyncRejected, record_task_link
from poc.model_gateway.role_router import RoleCallFailed, RoleCallRejected, RoleModelRouter
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import TaskRequestRejected, save_task_request
from poc.scheduler.task_state import Priority, TransitionDenied

_MAX_CARD_TEXT = 500
_MAX_CONTENT = 1200


class NaturalLanguageChatRejected(ValueError):
    """The chat message or natural-language handler inputs are invalid."""


def _aware(now: datetime | None) -> datetime:
    stamp = now if now is not None else datetime.now(UTC)
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise NaturalLanguageChatRejected("timezone-aware timestamp required")
    return stamp.astimezone(UTC)


def _source_reference(source_id: object) -> tuple[Reference, ...]:
    if isinstance(source_id, str) and source_id.startswith("MSG-"):
        return (Reference("message", source_id),)
    return ()


class LocalNaturalLanguageChat:
    """Plan one human message with A00 and execute a validated research request."""

    def __init__(
        self,
        chat: PublicChat,
        journal: SyntheticTaskJournal,
        router: RoleModelRouter,
        resolver: InstrumentResolver,
        runner: LocalTaskRunner,
    ) -> None:
        if not isinstance(chat, PublicChat) or not isinstance(journal, SyntheticTaskJournal):
            raise NaturalLanguageChatRejected("typed chat and task journal required")
        if not isinstance(router, RoleModelRouter):
            raise NaturalLanguageChatRejected("typed role model router required")
        if not isinstance(resolver, InstrumentResolver):
            raise NaturalLanguageChatRejected("typed instrument resolver required")
        if not isinstance(runner, LocalTaskRunner):
            raise NaturalLanguageChatRejected("typed local task runner required")
        self._chat = chat
        self._journal = journal
        self._router = router
        self._resolver = resolver
        self._runner = runner

    def _failure(
        self,
        detail: str,
        *,
        command_id: str,
        source_id: object,
        stamp: datetime,
    ) -> dict:
        result = detail[:_MAX_CARD_TEXT]
        card = {"command_id": command_id, "result": result}
        return self._chat.post(
            Sender.system(),
            result[:_MAX_CONTENT],
            message_type=MessageType.CONTROL_CARD,
            references=_source_reference(source_id),
            card=card,
            importance=Importance.IMPORTANT,
            execution_status=ExecutionStatus.FAILED,
            now=stamp,
        )

    def _ask_clarification(
        self,
        resolution: InstrumentResolution,
        *,
        source_id: object,
        stamp: datetime,
    ) -> dict:
        parts = [resolution.issue or "无法确定要研究的品种。"]
        if resolution.candidates:
            parts.append("可选：" + "、".join(resolution.candidates[:12]))
        parts.append("请直接说出品种名称或代码，例如“研究螺纹钢主力”或“研究 600000”。")
        text = " ".join(parts)
        return self._chat.post(
            Sender.agent(AgentId.A00),
            text[:_MAX_CONTENT],
            references=_source_reference(source_id),
            now=stamp,
        )

    def handle(
        self,
        message: dict,
        *,
        now: datetime | None = None,
        task_now: int | None = None,
    ) -> tuple[dict, ...]:
        """Plan and execute one human text message; return directly posted chat messages."""
        if type(message) is not dict or message.get("sender_type") != "human":
            raise NaturalLanguageChatRejected(
                "only a human chat message can enter natural-language planning"
            )
        content = message.get("content")
        actor = message.get("sender_id")
        source_id = message.get("message_id")
        if not isinstance(content, str) or not content.strip():
            raise NaturalLanguageChatRejected("human chat message has no text content")
        if not isinstance(actor, str) or not actor.strip():
            raise NaturalLanguageChatRejected("human chat message is missing a sender identity")
        stamp = _aware(now)
        plan_id = f"PLAN-{uuid4().hex[:12].upper()}"
        try:
            plan = plan_chat_message(content, self._router, actor=actor)
        except RoleCallRejected as exc:
            return (
                self._failure(
                    f"A00 无法规划：{exc}",
                    command_id=plan_id,
                    source_id=source_id,
                    stamp=stamp,
                ),
            )
        except RoleCallFailed as exc:
            return (
                self._failure(
                    f"A00 模型调用失败：{exc}",
                    command_id=plan_id,
                    source_id=source_id,
                    stamp=stamp,
                ),
            )
        except PlanRejected as exc:
            return (
                self._failure(
                    f"A00 规划输出不合法：{exc}",
                    command_id=plan_id,
                    source_id=source_id,
                    stamp=stamp,
                ),
            )
        if plan.action == "none":
            return ()
        assert plan.market is not None and plan.instrument is not None
        resolution = self._resolver.resolve(plan.market, plan.instrument)
        if resolution.resolved is None:
            return (self._ask_clarification(resolution, source_id=source_id, stamp=stamp),)
        resolved = resolution.resolved
        task_id = f"RESEARCH-{uuid4().hex[:8].upper()}"
        stamp_task = task_now if task_now is not None else int(stamp.timestamp())
        source_message = source_id if isinstance(source_id, str) else None
        try:
            self._journal.create(
                task_id,
                max_attempts=1,
                lease_duration=60,
                retry_delay=5,
                now=stamp_task,
                priority=Priority.HUMAN_DIRECTIVE,
            )
            save_task_request(
                self._journal,
                task_id,
                kind="research",
                payload={
                    "market": resolved.market,
                    "instrument": resolved.input_text,
                    "contract": resolved.contract,
                },
                source_message_id=source_message,
                now=stamp,
            )
            record_task_link(
                self._chat,
                task_id,
                command_id=plan_id,
                operation_id=f"{plan_id}-1",
                source_message_id=source_message,
                now=stamp,
            )
        except (TransitionDenied, TaskRequestRejected, ReceiptSyncRejected) as exc:
            return (
                self._failure(
                    f"任务创建失败：{exc}",
                    command_id=plan_id,
                    source_id=source_id,
                    stamp=stamp,
                ),
            )
        references = (Reference("task", task_id), *_source_reference(source_id))
        ack = self._chat.post(
            Sender.agent(AgentId.A00),
            f"已识别研究请求：{resolved.display_name}；已创建任务 {task_id}，"
            "正在执行本地日线研究并生成报告。",
            references=references,
            now=stamp,
        )
        self._runner.tick(task_now=stamp_task, now=stamp)
        return (ack,)
