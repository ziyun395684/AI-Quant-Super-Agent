"""Same-origin local Mission views. Never dispatch research in an HTTP request."""

import asyncio
import re

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from poc.events.store import outbox
from poc.security.authz import Action
from poc.security.control import SafetyControlError
from poc.security.mission_control import CommandConflict, MissionControl

_PATH = "/api/v1/research/missions"


def _evidence(entry):
    a = entry["archive"]
    hypothesis = a["hypothesis"] or {}
    trial = a["evaluation"] or {}
    return {
        "round": a["round_no"],
        "digest": entry["digest"],
        "previous": a["previous_archive_digest"],
        "source": a["pool_ref"],
        "cutoff": a["window"]["cutoff"],
        "hypothesis": hypothesis.get("mechanism"),
        "falsifier": hypothesis.get("falsifier"),
        "prediction": hypothesis.get("prediction"),
        "key": a.get("hypothesis_key"),
        "attempt": trial.get("attempt_id"),
        "ledger": trial.get("ledger_digest"),
        "protocol": (a["protocol"] or {}).get("protocol_id"),
        "decision": (a["decision"] or {}).get("action"),
        "result": a["terminal_status"],
        "reason": a["reason"],
        "benchmark": a["benchmark_ref"],
    }


class MissionConsole(MissionControl):
    reference = None

    def ids(self):
        return tuple(self.worker.projects)

    def listing(self):
        return [self.snapshot(mid) for mid in self.ids()]

    def snapshot(self, mid):
        with self.worker.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            return self.inspect(conn, mid)[1]

    def detail(self, mid):
        for _ in range(3):
            view = self._read(mid)
            if view is not None:
                return view
        raise CommandConflict("SNAPSHOT_CHANGED")

    def _read(self, mid):
        worker = self.worker
        with worker.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            doc, view = self.inspect(conn, mid)
            rows = conn.execute(
                select(outbox)
                .where(outbox.c.aggregate_id == "mission-worker:" + mid)
                .order_by(outbox.c.aggregate_version)
            )
            events = [
                {
                    "id": r.event_id,
                    "revision": r.aggregate_version,
                    "state": r.payload["state"],
                    "reason": r.payload["reason"],
                    "rounds": r.payload["rounds"],
                }
                for r in rows
            ]
        if [event["revision"] for event in events] != list(range(1, doc["revision"] + 1)):
            raise CommandConflict("EVENT_GAP")
        report = worker.service.archive(mid)
        if self.snapshot(mid) != view:
            return None
        rounds = doc["rounds"]
        archives = report["archives"][:rounds]
        if (
            len(archives) != rounds
            or (rounds and archives[-1]["digest"] != doc["archive"])
            or any(
                a["archive"]["mission_id"] != mid
                or not a["archive"]["worker_bound"]
                or a["archive"]["pool_ref"] != view["direction"]
                for a in archives
            )
        ):
            raise CommandConflict("ARCHIVE_MISMATCH")
        evidence = [_evidence(entry) for entry in archives]
        spec = worker.projects[mid][0]
        budget = {
            "requests": doc["requests"],
            "requestLimit": doc["policy"]["request_limit"],
            "compute": doc["compute"],
            "computeLimit": min(doc["policy"]["compute_limit"], spec.limits.max_compute_runs),
            "cost": report["usage"]["cost_minor"],
            "deadline": doc["deadline"],
            "roundLimit": spec.limits.rounds,
        }
        return dict(
            **view,
            events=events,
            evidence=evidence,
            rounds=rounds,
            budget=budget,
            decision=evidence[-1]["decision"] if rounds else None,
            mechanism="ARCHIVED" if rounds else "NOT_ARCHIVED",
            run=spec.model_source,
            market=spec.data_kind,
            value="UNPROVEN",
            qualification="INELIGIBLE",
        )


class RequestAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: str
    version: str
    mode: str
    direction: str | None = None
    proposal: str | None = None


def _local(request, write):
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    return (
        request.client
        and request.client.host == "127.0.0.1"
        and re.fullmatch(r"127\.0\.0\.1(:[0-9]{1,5})?", host)
        and (origin == "http://" + host or (not write and not origin))
        and request.headers.get("sec-fetch-site") not in ("cross-site", "same-site")
    )


def mount_missions(app, console):
    app.state.missions = console

    @app.middleware("http")
    async def local(request, call_next):
        if not _local(request, request.method not in ("GET", "HEAD")):
            return JSONResponse({"detail": "LOCAL_ORIGIN_REQUIRED"}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def require(mid=None):
        console.auth.require(console.credential, Action.VIEW_AUTHORIZED_PROGRESS)
        if mid is not None and mid not in console.ids():
            raise HTTPException(404, "MISSION_NOT_FOUND")

    @app.exception_handler(PermissionError)
    async def forbidden(request, exc):
        return JSONResponse({"detail": "PERMISSION_DENIED"}, 403)

    @app.exception_handler(CommandConflict)
    async def stale(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.get("/api/v1/research/stock-reference")
    def reference():
        require()
        if not console.reference:
            raise HTTPException(404, "NO_REFERENCE")
        try:
            report = console.reference()
            return {
                "id": report["mission_id"],
                "rounds": [
                    {
                        "round": r["round_no"],
                        "graph": r["graph_digest"],
                        "method": r["method"],
                        "decision": r["decision"]["action"],
                        "reason": r["reason"],
                    }
                    for r in report["rounds"]
                ],
            }
        except (ValueError, OSError, KeyError, SafetyControlError) as exc:
            raise HTTPException(503, "REFERENCE_UNAVAILABLE") from exc

    @app.get(_PATH)
    def listing():
        require()
        return {"missions": console.listing()}

    @app.get(_PATH + "/{mid}")
    def mission(mid: str):
        require(mid)
        return console.detail(mid)

    @app.post(_PATH + "/{mid}/actions")
    def action(mid: str, body: RequestAction):
        require(mid)
        try:
            console.apply(mid, **body.model_dump())
        except CommandConflict:
            raise
        except (ValueError, SafetyControlError) as exc:
            raise HTTPException(409, "CONTROL_REJECTED") from exc
        return console.detail(mid)

    @app.websocket(_PATH + "/{mid}/events")
    async def updates(socket: WebSocket, mid: str):
        # Notification only. On reconnect the client always fetches the complete journal.
        if not _local(socket, True) or mid not in await run_in_threadpool(console.ids):
            await socket.close(code=1008)
            return
        await socket.accept()
        try:
            last = None
            while True:
                current = await run_in_threadpool(console.snapshot, mid)
                if last != current:
                    await socket.send_json({"version": current["version"]})
                    last = current
                try:
                    await asyncio.wait_for(socket.receive_text(), timeout=0.8)
                    await socket.close(code=1008)
                    return
                except TimeoutError:
                    continue
        except WebSocketDisconnect:
            return
        except (PermissionError, ValueError, SafetyControlError):
            await socket.close(code=1008)
