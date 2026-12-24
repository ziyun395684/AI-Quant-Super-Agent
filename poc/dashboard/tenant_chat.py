"""Tenant-local M14 adapter. Only mount behind the authenticated workspace dispatcher."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from poc.chat.command_gateway import CommandRejected, parse_commands
from poc.chat.public_chat_service import create_app

if TYPE_CHECKING:
    from poc.dashboard.tenant_missions import TenantMissions

_MENTIONS = re.compile(r"^(?:@(?:A[0-9]{2}|all|所有)\s*)+", re.IGNORECASE)


def validate_files(root: Path) -> None:
    from poc.dashboard.workspace_console import _safe

    for name in ("chat.db", "tasks.db", "research.sqlite3"):
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = root / (name + suffix)
            if path.exists() or path.is_symlink():
                try:
                    _safe(path, False)
                except FileNotFoundError:
                    # SQLite can unlink a sidecar during COMMIT. Never ignore a
                    # missing primary or a still-present (even dangling) entry.
                    if suffix:
                        try:
                            path.lstat()
                        except FileNotFoundError:
                            continue
                    raise


class NewTopic(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(min_length=3, max_length=200)
    project_id: str | None = None


def build_chat(
    root: Path,
    owner: str,
    missions: TenantMissions,
    *,
    research_history: Callable[[], str] | None = None,
) -> FastAPI:
    """All identities and paths originate on the host, including the receipt channel."""
    from poc.dashboard.workspace_console import _root, _safe

    root = _root(root)
    if (
        not re.fullmatch("[0-9a-f]{32}", owner)
        or root.parent.name != owner
        or root.name != "research"
        or missions.owner != owner
        or missions.root.parent != root
    ):
        raise ValueError("群聊租户与工作区不匹配")
    _safe(root, True)
    validate_files(root)

    def command(content: str) -> str | None:
        command_text = _MENTIONS.sub("", content.strip()).strip()
        if research_history is not None:
            try:
                draft = parse_commands(command_text)
            except CommandRejected:
                pass
            else:
                if draft.read_query == "experiments":
                    return research_history()
        return missions.command(command_text)

    human = "HUMAN-" + owner.upper()
    app = create_app(
        root / "chat.db",
        human_id=human,
        human_name="本租户用户",
        tasks_database=root / "tasks.db",
        research_database=root / "research.sqlite3",
        workspace_command=command,
    )

    def close() -> None:
        app.state.task_loop.stop()
        app.state.journal.engine.dispose()
        app.state.chat.engine.dispose()

    app.state.close = close
    if any(
        item["sender_type"] == "human" and item["member_id"] != human
        for item in app.state.chat.members()
    ):
        close()
        raise ValueError("群聊成员与租户不匹配")

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, _error):
        return JSONResponse({"detail": "请核对群聊请求格式"}, status_code=422)

    @app.middleware("http")
    async def task_boundary(request: Request, call_next):
        if (
            request.method == "POST"
            and request.url.path.startswith("/api/chat/tasks/")
            and await request.body()
        ):
            try:
                empty = await request.json() == {}
            except (ValueError, RecursionError):
                empty = False
            if not empty:
                return JSONResponse({"detail": "任务控制不接收自定义参数"}, status_code=400)
        return await call_next(request)

    @app.post("/api/chat/topics")
    def start_topic(body: NewTopic):
        return app.state.chat.create_topic(body.title, project_id=body.project_id)

    return app
