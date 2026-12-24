"""Join the existing M12/M14 services behind the local workspace session boundary."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError

from poc.dashboard.missions import _local
from poc.dashboard.model_access import model_service
from poc.dashboard.tenant_chat import build_chat, validate_files
from poc.dashboard.tenant_missions import TenantMissions
from poc.dashboard.workspace_console import _safe, _token, _unique
from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.role_model_config import MODEL_AUDIT_FORMAT
from poc.security.workspace_accounts import AccountError

PREFIX = "/api/workspace/console"
_FORBIDDEN = {
    "tenant",
    "tenantid",
    "user",
    "userid",
    "owner",
    "ownerid",
    "account",
    "accountid",
    "actor",
    "token",
    "workspace",
    "workspaceid",
}
_FAILURES = (ValueError, sqlite3.Error, OSError, SQLAlchemyError)


class _Tenant:
    def __init__(self, folder, user, library):
        from poc.dashboard.tenant_centers import Centers

        self.folder = folder
        self.missions = TenantMissions(folder, user["id"])
        self.centers = Centers(folder, user, library, self.missions)
        self.missions.on_settled = self.centers.settled
        self.chat = None
        self._mutex = threading.Lock()

    def route(self, path):
        # On the first visit chat creates its databases while the dashboard
        # subscribes. Do not inspect a half-initialized SQLite file set.
        with self._mutex:
            validate_files(self.folder)
            if path.startswith("/chat/") or path == "/ws/events":
                if self.chat is None:
                    self.chat = build_chat(
                        self.folder,
                        self.folder.parent.name,
                        self.missions,
                        research_history=self.centers.history,
                    )
                return self.chat, "/api" + path if path.startswith("/chat/") else path
        if path.startswith("/research/missions"):
            return self.missions.app, "/api/v1" + path
        return self.centers.app, path

    def close(self):
        if self.chat:
            self.chat.state.close()
        self.missions.close()


class ConsoleGateway:
    """One private tenant per immutable account id. No public/global fallback."""

    def __init__(self, root: Path, accounts, library):
        self.base = root / "owners"
        self.accounts = accounts
        self.library = library
        self._instances = {}
        self._lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(self, _app):
        try:
            yield
        finally:
            for item in self._instances.values():
                await run_in_threadpool(item.close)
            self._instances.clear()

    def _target(self, user, path):
        owner = user["id"]
        _safe(self.base, True)
        folder = self.base / owner
        folder.mkdir(mode=0o700, exist_ok=True)
        _safe(folder, True)
        research = folder / "research"
        research.mkdir(mode=0o700, exist_ok=True)
        _safe(research, True)
        with self._lock:
            if owner not in self._instances:
                validate_files(research)
                self._instances[owner] = _Tenant(research, user, self.library)
            tenant = self._instances[owner]
        return tenant.route(path)

    async def _dispatch(self, scope, receive, send, token, path):
        user = await run_in_threadpool(self.accounts.resolve, token)
        app, route = await run_in_threadpool(self._target, user, path)
        if not offline() or await run_in_threadpool(self.accounts.resolve, token) != user:
            raise AccountError(401, "会话已失效")
        # Subapps receive no bearer, cookies or account selectors. Recreate only the
        # JSON already checked for size, duplicate fields and non-finite numbers.
        headers = [
            (k, v)
            for k, v in scope["headers"]
            if k.lower() in (b"host", b"origin", b"sec-fetch-site", b"content-type", b"accept")
        ]
        child = dict(
            scope,
            root_path="",
            path=route,
            raw_path=route.encode(),
            headers=headers,
            state={},
            path_params={},
        )
        if scope["type"] == "websocket":
            await self._stream(app, child, receive, send, token, user)
            return
        pending = True
        raw = (
            json.dumps(scope["state"]["payload"], ensure_ascii=False).encode()
            if scope["method"] == "POST"
            else b""
        )
        headers.append((b"content-length", str(len(raw)).encode()))

        async def body():
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": raw, "more_body": False}
            return await receive()

        await app(child, body, send)

    async def _stream(self, app, child, receive, send, token, user):
        pending = True
        closed = False

        async def live():
            try:
                return offline() and await run_in_threadpool(self.accounts.resolve, token) == user
            except (AccountError, *_FAILURES):
                return False

        async def forward(message):
            nonlocal closed
            if closed or message["type"] == "websocket.accept":
                return
            if message["type"] == "websocket.close":
                closed = True
            elif not await live():
                closed = True
                await send({"type": "websocket.close", "code": 4401})
                return
            if not closed or message["type"] == "websocket.close":
                await send(message)

        async def events():
            nonlocal pending
            if pending:
                pending = False
                return {"type": "websocket.connect"}
            return await receive()

        task = asyncio.create_task(app(child, events, forward))
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=1)
                if done:
                    break
                if closed:
                    break
                if not await live():
                    await forward({"type": "websocket.close", "code": 4401})
                    break
            if task.done():
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def __call__(self, scope, receive, send):
        path = scope["path"][len(PREFIX) :]
        if scope["type"] == "websocket":
            ws = WebSocket(scope, receive, send)
            allowed = path in ("/ws/events", "/dashboard/events") or (
                path.startswith("/research/missions/") and path.endswith("/events")
            )
            if not allowed or not offline() or not _local(ws, True) or scope["query_string"]:
                await ws.close(1008)
                return
            await ws.accept()
            try:
                frame = await asyncio.wait_for(ws.receive(), 5)
                if frame["type"] == "websocket.disconnect":
                    return
                raw = frame.get("text", "")
                if len(raw) > 160:
                    raise ValueError
                payload = json.loads(raw, object_pairs_hook=_unique)
                if not isinstance(payload, dict) or payload.keys() != {"token"}:
                    raise ValueError
                await self._dispatch(scope, receive, send, payload["token"], path)
                return
            except WebSocketDisconnect:
                return
            except AccountError:
                code = 4401
            except (TimeoutError, RecursionError, ValueError):
                code = 1008
            except (sqlite3.Error, OSError, SQLAlchemyError):
                code = 1011
            try:
                await ws.close(code)
            except WebSocketDisconnect:
                return
            return

        req = Request(scope)
        if req.method not in ("GET", "POST"):
            raise HTTPException(405)
        keys = (*req.query_params, *getattr(req.state, "payload", {}))
        if any(k.replace("_", "").lower() in _FORBIDDEN for k in keys):
            raise HTTPException(400, "租户只由登录会话确定")
        await self._dispatch(scope, receive, send, _token(req), path)


def attach_console(app: FastAPI, gateway: ConsoleGateway, auth):
    from fastapi import Depends

    identity = Depends(auth)

    @app.get(PREFIX + "/dashboard/model-config/audits")
    def audits(
        request: Request,
        agent_id: str | None = None,
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0),
        user=identity,
    ):
        if set(request.query_params) - {"agent_id", "limit", "offset"}:
            raise HTTPException(400, "仅允许按本人角色和分页查询")
        service = model_service(gateway.base.parent, user)
        return {
            "format": MODEL_AUDIT_FORMAT,
            "audits": service.list_audits(agent_id=agent_id, limit=limit, offset=offset),
            "total": service.count_audits(agent_id=agent_id),
            "limit": limit,
            "offset": offset,
        }

    app.mount(PREFIX, gateway)
