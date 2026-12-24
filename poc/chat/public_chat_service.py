"""Local FastAPI gateway for the single public chat room (M14 task 1.2 local slice).

The gateway never trusts a client-declared sender: HTTP writes and reads are
bound to the local human member resolved by the host. Agent messages are
written by backend components through ``PublicChat`` directly, and every
committed message is streamed to WebSocket clients from the durable outbox.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import (
    BackgroundTasks,
    FastAPI,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import create_engine, select

from poc.chat.command_gateway import (
    CommandRejected,
    LocalChatCommandGateway,
    parse_commands,
)
from poc.chat.instrument_resolver import InstrumentResolver
from poc.chat.natural_language import LocalNaturalLanguageChat
from poc.chat.public_chat import (
    MAX_CONTENT,
    MAX_LIMIT,
    ROOM_ID,
    ChatRejected,
    ExecutionStatus,
    Importance,
    MessageType,
    PublicChat,
    Reference,
    Sender,
    TopicStatus,
)
from poc.chat.research_executor import LocalResearchExecutor
from poc.chat.task_execution import LocalTaskRunner
from poc.chat.task_notifications import notify_task_anomalies
from poc.chat.task_receipts import sync_task_receipts
from poc.events.store import outbox
from poc.model_gateway.role_router import RoleModelRouter
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.worker_loop import LocalTaskLoop, LocalTaskLoopRejected

LOCAL_HUMAN_ID = "HUMAN-LOCAL"
LOCAL_HUMAN_NAME = "本地用户"
DEFAULT_POLL_SECONDS = 0.25
_AGGREGATE_ID = f"chat-room:{ROOM_ID}"


class ReferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_type: str
    object_id: str
    strategy_version: str | None = None


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=MAX_CONTENT)
    message_type: MessageType = MessageType.TEXT
    mentions: list[str] = Field(default_factory=list, max_length=32)
    references: list[ReferenceIn] = Field(default_factory=list, max_length=32)
    topic_id: str | None = None
    project_id: str | None = None
    card: dict[str, Any] | None = None
    importance: Importance = Importance.NORMAL
    execution_status: ExecutionStatus | None = None
    model_call_id: str | None = None


class ReadStateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sequence: int = Field(ge=0)


def _latest_version(chat: PublicChat) -> int:
    with chat.engine.connect() as conn:
        value = conn.execute(
            select(outbox.c.aggregate_version)
            .where(outbox.c.aggregate_id == _AGGREGATE_ID)
            .order_by(outbox.c.aggregate_version.desc())
            .limit(1)
        ).scalar_one_or_none()
    return value or 0


def _events_after(chat: PublicChat, cursor: int) -> list[dict[str, Any]]:
    with chat.engine.connect() as conn:
        rows = conn.execute(
            select(
                outbox.c.event_id,
                outbox.c.event_type,
                outbox.c.aggregate_id,
                outbox.c.aggregate_version,
                outbox.c.payload,
                outbox.c.created_at,
            )
            .where(outbox.c.aggregate_id == _AGGREGATE_ID, outbox.c.aggregate_version > cursor)
            .order_by(outbox.c.aggregate_version)
            .limit(MAX_LIMIT)
        ).all()
    return [
        {
            "event_id": row.event_id,
            "event_type": row.event_type,
            "aggregate_id": row.aggregate_id,
            "aggregate_version": row.aggregate_version,
            "created_at": row.created_at.isoformat(),
            "payload": row.payload,
        }
        for row in rows
    ]


def create_app(
    database: Path | str,
    *,
    human_id: str = LOCAL_HUMAN_ID,
    human_name: str = LOCAL_HUMAN_NAME,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    tasks_database: Path | str | None = None,
    research_database: Path | str | None = None,
    worker_work_type: WorkType = WorkType.BACKTEST,
    worker_loop_interval: float | None = None,
    model_router: RoleModelRouter | None = None,
    tdx_futures_dir: Path | str | None = None,
    stock_csv_dir: Path | str | None = None,
    research_out_dir: Path | str | None = None,
    workspace_command: Callable[[str], str | None] | None = None,
) -> FastAPI:
    workspace = workspace_command is not None
    if workspace and (
        not callable(workspace_command)
        or tasks_database is None
        or any(
            option is not None
            for option in (
                model_router,
                worker_loop_interval,
                tdx_futures_dir,
                stock_csv_dir,
                research_out_dir,
            )
        )
    ):
        raise ValueError("workspace chat only accepts isolated synthetic tasks")
    if poll_seconds <= 0:
        raise ValueError("poll_seconds must be positive")
    if worker_loop_interval is not None and tasks_database is None:
        raise ValueError("worker_loop_interval requires tasks_database")
    if model_router is not None and not isinstance(model_router, RoleModelRouter):
        raise ValueError("model_router must be a RoleModelRouter")
    chat_path = Path(database)
    chat = PublicChat(chat_path)
    chat.join_human(human_id, human_name)
    gateway: LocalChatCommandGateway | None = None
    journal: SyntheticTaskJournal | None = None
    runner: LocalTaskRunner | None = None
    task_loop: LocalTaskLoop | None = None
    natural_language: LocalNaturalLanguageChat | None = None
    research_executor: LocalResearchExecutor | None = None
    if tasks_database is not None:
        data_root = chat_path.resolve().parent
        futures_dir = (
            Path(tdx_futures_dir)
            if tdx_futures_dir is not None
            else data_root / "tdx-futures" / "lday"
        )
        csv_dir = Path(stock_csv_dir) if stock_csv_dir is not None else data_root / "stocks"
        out_dir = (
            Path(research_out_dir) if research_out_dir is not None else data_root / "chat-research"
        )
        register_database = (
            Path(research_database)
            if research_database is not None
            else data_root / "research.sqlite3"
        )
        journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{Path(tasks_database)}"))
        journal.initialize()
        gateway = LocalChatCommandGateway(journal, chat, research_database=research_database)
        if not workspace:
            research_executor = LocalResearchExecutor(
                tdx_futures_dir=futures_dir,
                stock_csv_dir=csv_dir,
                register_database=register_database,
                out_dir=out_dir,
            )
        runner = LocalTaskRunner(
            journal,
            chat,
            work_type=worker_work_type,
            request_executor=research_executor.execute if research_executor else None,
        )
        if model_router is not None:
            natural_language = LocalNaturalLanguageChat(
                chat,
                journal,
                model_router,
                InstrumentResolver(tdx_futures_dir=futures_dir, stock_csv_dir=csv_dir),
                runner,
            )
        task_loop = LocalTaskLoop(
            runner,
            interval_seconds=5.0 if worker_loop_interval is None else worker_loop_interval,
            max_background_ticks=12 if workspace else None,
        )

    auto_loop = worker_loop_interval is not None and task_loop is not None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_loop and task_loop is not None:
            task_loop.start()
        try:
            yield
        finally:
            if auto_loop and task_loop is not None:
                task_loop.stop()

    app = FastAPI(
        title="AQS Public Chat (local)",
        lifespan=lifespan if auto_loop else None,
        openapi_url=None if workspace else "/openapi.json",
        redirect_slashes=not workspace,
    )
    app.state.chat = chat
    app.state.human_id = human_id
    app.state.gateway = gateway
    app.state.journal = journal
    app.state.task_runner = runner
    app.state.task_loop = task_loop
    app.state.natural_language = natural_language
    app.state.research_executor = research_executor

    @app.exception_handler(ChatRejected)
    async def chat_rejected(_request: Request, exc: ChatRejected) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get("/api/chat/room")
    def room() -> dict:
        return chat.room()

    @app.get("/api/chat/members")
    def members() -> dict:
        return {"members": chat.members()}

    @app.get("/api/chat/messages")
    def messages(
        limit: int = Query(100, ge=1, le=MAX_LIMIT),
        after_sequence: int | None = Query(None, ge=0),
        before_sequence: int | None = Query(None, ge=0),
        latest: bool = False,
        topic_id: str | None = None,
    ) -> dict:
        return {
            "messages": chat.messages(
                limit=limit,
                after_sequence=after_sequence,
                before_sequence=before_sequence,
                latest=latest,
                topic_id=topic_id,
            )
        }

    def _handle_natural_language(message: dict) -> None:
        if natural_language is None:
            return
        try:
            natural_language.handle(message)
        except Exception as exc:  # noqa: BLE001 - keep chat responsive and report failure
            try:
                chat.post(
                    Sender.system(),
                    f"自然语言处理失败：{type(exc).__name__}: {exc}"[:500],
                    message_type=MessageType.CONTROL_CARD,
                    references=(Reference("message", message["message_id"]),),
                    card={"command_id": "PLAN-ERROR", "result": "自然语言处理异常"},
                    importance=Importance.IMPORTANT,
                    execution_status=ExecutionStatus.FAILED,
                )
            except Exception:  # noqa: BLE001, S110 - best-effort failure notice
                pass

    @app.post("/api/chat/messages")
    def post_message(body: MessageIn, background_tasks: BackgroundTasks) -> dict:
        if workspace and (
            body.message_type is not MessageType.TEXT
            or body.card is not None
            or body.execution_status is not None
            or body.model_call_id is not None
        ):
            raise ChatRejected("仅服务端可提交研究卡片、回执和调用记录")
        message = chat.post(
            Sender.human(human_id),
            body.content,
            message_type=body.message_type,
            mentions=tuple(body.mentions),
            references=tuple(
                Reference(ref.object_type, ref.object_id, ref.strategy_version)
                for ref in body.references
            ),
            topic_id=body.topic_id,
            project_id=body.project_id,
            card=body.card,
            importance=body.importance,
            execution_status=body.execution_status,
            model_call_id=body.model_call_id,
        )
        if body.message_type is MessageType.TEXT:
            if workspace_command is not None:
                # The tenant's controller resolves the exact scope and confirms mutations.
                status = None
                try:
                    result = workspace_command(message["content"])
                except (ValueError, RuntimeError, OSError, HTTPException):
                    result = "未取得研究任务回执，请在研究任务中核对状态。"
                    status = ExecutionStatus.FAILED
                if result is not None:
                    chat.post(
                        Sender.system(),
                        result[:1200],
                        message_type=MessageType.CONTROL_CARD,
                        references=(Reference("message", message["message_id"]),),
                        topic_id=message["topic_id"],
                        card={"command_id": message["message_id"], "result": result[:500]},
                        execution_status=status,
                    )
                    return message
                try:
                    parse_commands(message["content"])
                except CommandRejected:
                    # Ordinary conversation never starts an implicit model request.
                    return message
            if gateway is not None and natural_language is not None:
                try:
                    parse_commands(body.content)
                except CommandRejected:
                    background_tasks.add_task(_handle_natural_language, message)
                else:
                    gateway.handle(message)
            elif gateway is not None:
                gateway.handle(message)
            elif natural_language is not None:
                background_tasks.add_task(_handle_natural_language, message)
        return message

    @app.get("/api/chat/tasks/loop")
    def task_loop_status() -> dict:
        if task_loop is None:
            raise HTTPException(status_code=400, detail="tasks_database is not configured")
        return task_loop.status().as_dict()

    @app.post("/api/chat/tasks/loop/start")
    def start_task_loop() -> dict:
        if task_loop is None:
            raise HTTPException(status_code=400, detail="tasks_database is not configured")
        try:
            started = task_loop.start()
        except LocalTaskLoopRejected as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"started": started, **task_loop.status().as_dict()}

    @app.post("/api/chat/tasks/loop/stop")
    def stop_task_loop() -> dict:
        if task_loop is None:
            raise HTTPException(status_code=400, detail="tasks_database is not configured")
        try:
            stopped = task_loop.stop()
        except LocalTaskLoopRejected as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"stopped": stopped, **task_loop.status().as_dict()}

    @app.post("/api/chat/tasks/run")
    def run_local_task_tick(
        task_now: int | None = Query(None, ge=0),
        max_tasks: int = Query(5, ge=1, le=50),
    ) -> dict:
        if runner is None:
            raise HTTPException(status_code=400, detail="tasks_database is not configured")
        if workspace and task_now is not None:
            raise ChatRejected("工作台时间由服务端提供")
        stamp = int(time.time()) if task_now is None else task_now
        return runner.tick(task_now=stamp, max_tasks=max_tasks).as_dict()

    @app.post("/api/chat/tasks/sync")
    def sync_terminal_tasks() -> dict:
        if journal is None:
            raise HTTPException(status_code=400, detail="tasks_database is not configured")
        receipts = sync_task_receipts(journal, chat)
        notifications = notify_task_anomalies(journal, chat)
        return {
            "receipts": [message["message_id"] for message in receipts],
            "notifications": [message["message_id"] for message in notifications],
        }

    @app.get("/api/chat/topics")
    def topics(project_id: str | None = None, status: TopicStatus | None = None) -> dict:
        return {"topics": chat.topics(project_id=project_id, status=status)}

    @app.get("/api/chat/topics/{topic_id}")
    def topic(topic_id: str) -> dict:
        for item in chat.topics():
            if item["topic_id"] == topic_id:
                return item
        raise HTTPException(status_code=404, detail="unknown topic")

    @app.get("/api/chat/search")
    def search(
        keyword: str | None = None,
        sender_id: str | None = None,
        mention_of: str | None = None,
        project_id: str | None = None,
        strategy_version: str | None = None,
        experiment_id: str | None = None,
        message_type: MessageType | None = None,
        topic_id: str | None = None,
        execution_status: ExecutionStatus | None = None,
        importance: Importance | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = Query(MAX_LIMIT, ge=1, le=MAX_LIMIT),
    ) -> dict:
        return {
            "messages": chat.search(
                keyword=keyword,
                sender_id=sender_id,
                mention_of=mention_of,
                project_id=project_id,
                strategy_version=strategy_version,
                experiment_id=experiment_id,
                message_type=message_type,
                topic_id=topic_id,
                execution_status=execution_status,
                importance=importance,
                since=since,
                until=until,
                limit=limit,
            )
        }

    @app.get("/api/chat/unread")
    def unread(limit: int = Query(MAX_LIMIT, ge=1, le=MAX_LIMIT)) -> dict:
        return {"member_id": human_id, "messages": chat.unread(human_id, limit=limit)}

    @app.post("/api/chat/read-state", status_code=204)
    def read_state(body: ReadStateIn) -> None:
        if workspace and body.sequence > _latest_version(chat):
            raise ChatRejected("消息序号超过当前群聊范围")
        chat.mark_read(human_id, body.sequence)

    @app.websocket("/ws/events")
    async def events(socket: WebSocket) -> None:
        await socket.accept()
        cursor = await asyncio.to_thread(_latest_version, chat)
        await socket.send_json(
            {
                "event_type": "chat.room.ready",
                "aggregate_id": _AGGREGATE_ID,
                "aggregate_version": cursor,
                "payload": {"room_id": ROOM_ID},
            }
        )

        # ponytail: 轮询本地 outbox 实现跨进程事件转发；多客户端高频场景改为数据库通知。
        async def push() -> None:
            nonlocal cursor
            while True:
                found = await asyncio.to_thread(_events_after, chat, cursor)
                for event in found:
                    await socket.send_json(event)
                    cursor = event["aggregate_version"]
                await asyncio.sleep(poll_seconds)

        pusher = asyncio.create_task(push())
        try:
            while True:
                await socket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            pusher.cancel()
            await asyncio.gather(pusher, return_exceptions=True)

    return app
