"""Account-local adapter for the original T34 console and T31 process worker.

Mounted only by the authenticated workspace dispatcher. The browser never selects
a filesystem root, actor, credential, instrument, feed, executable or handler.
"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from poc.dashboard.missions import _PATH, mount_missions
from poc.security.authz import Action, Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControlError
from poc.security.mission_control import CommandConflict
from scripts.mission_worker_host import _database, _workspace
from scripts.run_mission_console import _open

# One bounded synthetic compute slot on this machine. STOP closes the local
# transaction gate immediately, regardless of when the worker can acknowledge it.
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aqs-offline-research")
_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_mission_console.py"
_ACTIONS = {"启动研究": "START", "暂停研究": "PAUSE", "恢复研究": "RESUME", "停止研究": "STOP"}
_TERMINAL = {"COMPLETED", "STOPPED", "FAILED"}


class _Register(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["AUTONOMOUS", "GUIDED", "APPROVAL"]
    requestId: str = Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
    rounds: int = Field(default=2, ge=2, le=4, multiple_of=2)


def _drain(directory: Path) -> None:
    keep = ("SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR", "PATH", "SYSTEMDRIVE", "LANG")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(LAB_OFFLINE="1", AQS_PROFILE="LAB_OFFLINE")
    subprocess.run(
        [sys.executable, "-I", "-B", str(_SCRIPT), "--workspace", str(directory), "drain"],
        cwd=_SCRIPT.parents[1],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=100,
        check=True,
        env=env,
    )


class TenantMissions:
    reference = None

    def __init__(self, root: Path, owner: str):
        if (
            not re.fullmatch("[0-9a-f]{32}", owner)
            or root.parent.name != owner
            or root.name != "research"
        ):
            raise ValueError("INVALID_MISSION_OWNER")
        self.root = _workspace(root / "missions")
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.owner = owner
        self.credential = uuid4().hex
        operator = Principal(owner, Role.HUMAN_ADMIN, self.credential)
        self.auth = ServerAuthorizer(lambda key: operator if key == self.credential else None)
        self._lock = threading.RLock()
        self._prompt = None
        self._active = None
        self._batch = None
        self.on_settled = None
        self.app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        with self._db() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS runs (sequence INTEGER PRIMARY KEY, "
                "id TEXT UNIQUE NOT NULL, request TEXT UNIQUE NOT NULL, mode TEXT NOT NULL, "
                "owner TEXT NOT NULL, rounds INTEGER NOT NULL)"
            )

        @self.app.post(_PATH)
        def create(request: _Register):
            return {"id": self._new(request.mode, request.requestId, request.rounds)}

        @self.app.exception_handler(RequestValidationError)
        async def invalid(_request, _error):
            return JSONResponse({"detail": "INVALID_MISSION_REQUEST"}, 422)

        async def unavailable(request, exc):
            return JSONResponse({"detail": "MISSION_UNAVAILABLE"}, 503)

        for error in (OSError, sqlite3.Error, SQLAlchemyError, ValueError, SafetyControlError):
            self.app.add_exception_handler(error, unavailable)
        mount_missions(self.app, self)

    @contextmanager
    def _db(self):
        path = _database(_workspace(self.root) / "registry.db")
        with closing(sqlite3.connect(path)) as conn, conn:
            yield conn

    def ids(self):
        with self._db() as conn:
            result = []
            for mid, owner in conn.execute("SELECT id,owner FROM runs ORDER BY sequence DESC"):
                if owner != self.owner or not re.fullmatch("lab-[0-9a-f]{32}", mid):
                    raise ValueError("INVALID_MISSION_REGISTRY")
                result.append(mid)
            return tuple(result)

    def listing(self):
        return [self.snapshot(mid) for mid in self.ids()]

    def active_root(self):
        ids = self.ids()
        return _workspace(self.root / ids[0]) if ids else None

    def latest(self):
        ids = self.ids()
        return self.detail(ids[0]) if ids else None

    @contextmanager
    def _console(self, mid):
        with self._lock:
            ids = self.ids()
            if mid not in ids:
                raise HTTPException(404, "MISSION_NOT_FOUND")
            current = mid == ids[0]
            path = _workspace(self.root / mid)
            _database(path / "tasks.db", required=True)
            if not current:
                old = _open(path, "viewer", actor=self.owner)
                try:
                    yield old
                finally:
                    old.worker.engine.dispose()
                return
            if self._active is None or self._active[0] != mid:
                self._dispose()
                self._active = mid, _open(path, "operator", actor=self.owner)
            yield self._active[1]

    def _dispose(self):
        self._prompt = None
        if self._active:
            self._active[1].worker.engine.dispose()
            self._active = None

    def close(self):
        with self._lock:
            self.on_settled = None
            self._dispose()

    def _new(self, mode, request, rounds):
        self.auth.require(self.credential, Action.CREATE_RESEARCH_PROJECT)
        with self._lock, self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id, mode, rounds FROM runs WHERE request=? AND owner=?",
                (request, self.owner),
            ).fetchone()
            if existing:
                if existing[1:] != (mode, rounds):
                    raise CommandConflict("REGISTRATION_CONFLICT")
                return existing[0]
            last = self.ids()
            if last:
                view = self.snapshot(last[0])
                if view["state"] not in _TERMINAL or view["control"]["status"] == "STOPPING":
                    raise CommandConflict("ACTIVE_MISSION")
            mid = "lab-" + uuid4().hex
            path = self.root / mid
            instance = _open(
                path, "operator", initialize=True, actor=self.owner, mode=mode, rounds=rounds
            )
            try:
                conn.execute(
                    "INSERT INTO runs(id,request,mode,owner,rounds) VALUES(?,?,?,?,?)",
                    (mid, request, mode, self.owner, rounds),
                )
            finally:
                instance.worker.engine.dispose()
            self._dispose()
            self._batch = None
            return mid

    def snapshot(self, mid):
        with self._console(mid) as console:
            return {**console.snapshot("alpha"), "id": mid}

    def detail(self, mid):
        with self._console(mid) as console:
            result = {**console.detail("alpha"), "id": mid}
            if (
                self._batch
                and self._batch.done()
                and self._batch.exception() is not None
                and result["operator"]
                and result["state"] not in _TERMINAL
            ):
                result["reason"] = "RESTART_REVIEW"
            return result

    def archive(self, mid):
        with self._console(mid) as console:
            return console.worker.service.archive("alpha")

    def apply(self, mid, **args):
        with self._console(mid) as console:
            if self.ids()[0] != mid:
                raise CommandConflict("HISTORICAL_MISSION")
            console.apply("alpha", **args)
            state = console.snapshot("alpha")
            wake = state["control"]["status"] == "STOPPING" or (
                state["queued"] and state["state"] == "WAITING"
            )
            # Coalesce pause/resume bursts before the process takes its slot.
            # A running child may already be releasing its lease, so queue at
            # most one follow-up to process a concurrently confirmed window.
            if wake and (not self._batch or self._batch.running() or self._batch.done()):
                self._batch = _POOL.submit(self._run, mid)

    def _run(self, mid):
        _drain(self.root / mid)
        notify = self.on_settled
        if notify is not None:
            notify(mid)

    def command(self, text: str) -> str | None:
        """Two-step typed command, bound to the exact active snapshot; never infer consent."""
        text = text.strip()
        if (
            text not in _ACTIONS
            and text not in ("查看研究进度", "查询研究进度")
            and not text.startswith("确认研究 ")
        ):
            return None
        with self._lock:
            try:
                view = self.latest()
                if not view:
                    return "请先在研究任务面板新建合成研究。"
                mid = view["id"]
                prefix = f"{mid} · {view['mode']} · "
                if text.startswith("确认研究 "):
                    prompt, self._prompt = self._prompt, None
                    if (
                        not prompt
                        or prompt[:3] != (text, mid, view["version"])
                        or (time.monotonic() >= prompt[3])
                    ):
                        return "研究操作已失效，请重新核对任务。"
                    self.apply(mid, action=prompt[4], version=view["version"], mode=view["mode"])
                    return prefix + "操作已受理，请在研究任务面板核对实际进度和停止回执。"
                if text not in _ACTIONS:
                    return prefix + (
                        f"{view['state']} · 已归档 {view['rounds']} 轮 · {view['reason']}"
                        f" · 控制状态 {view['control']['status']}"
                    )
                action = _ACTIONS[text]
                if action not in view["actions"] or (
                    action == "START" and view["mode"] != "AUTONOMOUS"
                ):
                    return prefix + "请在研究任务面板核对允许的操作、登记方向和审批窗口。"
                code = "确认研究 " + uuid4().hex[:12]
                self._prompt = (code, mid, view["version"], time.monotonic() + 60, action)
                return prefix + f"拟{text}，请在 60 秒内回复「{code}」。"
            except (
                ValueError,
                PermissionError,
                SafetyControlError,
                SQLAlchemyError,
                OSError,
                sqlite3.Error,
            ):
                return "研究操作未确认，请查看研究任务面板。"
