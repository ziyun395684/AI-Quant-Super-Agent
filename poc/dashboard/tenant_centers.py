"""Read-only M12 projections. Joins happen inside one authenticated account."""

import asyncio
import hashlib
import json
import sqlite3
from contextlib import closing

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from poc.dashboard import overview_service as old
from poc.dashboard.model_access import _balance, _month, _row
from poc.dashboard.tenant_projection import mission_result
from poc.security.control import SafetyControlError
from poc.security.mission_control import CommandConflict
from scripts.mission_worker_host import _database

_LISTS = {
    "research": ("protocols", "protocolId"),
    "memory": ("memories", "memoryId"),
    "data": ("snapshots", "snapshotId"),
    "assets": ("assets", "assetId"),
    "audit": ("reviews", "reviewId"),
    "replay": ("accounts", "accountId"),
    "evaluation": ("evaluations", "attemptId"),
}
_ERRORS = (
    ValueError,
    TypeError,
    KeyError,
    sqlite3.Error,
    SQLAlchemyError,
    SafetyControlError,
    OSError,
    CommandConflict,
)


class Centers:
    def __init__(self, folder, user, library, missions):
        self.user = user
        self.library = library
        self.missions = missions
        self.db = folder / "research.sqlite3"
        self.app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)

        async def unavailable(request, exc):
            return JSONResponse({"detail": "研究记录无法核对"}, 503)

        for error in _ERRORS:
            self.app.add_exception_handler(error, unavailable)
        self.app.get("/dashboard/{center}")(self.read)
        self.app.get("/research/stock-reference")(self.reference)
        self.app.websocket("/dashboard/events")(self.events)

    def reference(self):
        for view in self.library.research_views(self.user).values():
            if "reference" in view:
                return view["reference"]
        raise HTTPException(404, "NO_REFERENCE")

    def settled(self, mid):
        if self.missions.detail(mid)["state"] not in ("COMPLETED", "STOPPED", "FAILED"):
            return
        result = mission_result(self.missions, mid)
        if result["versions"]:
            self.library.archive(self.user, result, run=mid)

    def history(self):
        protocols = self.read("research")["protocols"]
        recent = "、".join(row["protocolId"] for row in protocols[:5])
        return f"本租户已登记 {len(protocols)} 个实验协议。" + (
            "最近记录：" + recent if recent else ""
        )

    def _budget(self):
        result = old._resources(self.db)
        owner = self.user["id"]
        with closing(sqlite3.connect(self.library.database)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            row = _row(db, owner)
            usage = _balance(db, owner, row["monthFen"], _month())
        if usage["usedFen"] is None:
            raise ValueError("待核用量")
        if row["version"]:
            result["accounts"].append(
                {
                    "tier": "personal_monthly",
                    "scopeKey": usage["month"],
                    "limitCents": row["monthFen"],
                    "spentCents": usage["usedFen"],
                    "reservedCents": usage["heldFen"],
                    "version": row["version"],
                }
            )
        return result

    def _sources(self):
        views = self.library.research_views(self.user)
        for mid in self.missions.ids():
            if mid in views:
                continue
            status = self.missions.snapshot(mid)
            if status["state"] in ("COMPLETED", "FAILED", "STOPPED"):
                self.settled(mid)
                recovered = self.library.research_views(self.user)
                if mid in recovered:
                    views[mid] = recovered[mid]
            elif status["state"] != "RUNNING":
                views[mid] = mission_result(self.missions, mid)["views"]
            else:
                path = _database(self.missions.root / mid / "tasks.db", required=True)
                views[mid] = {"protocols": old._research(path)["protocols"]}
        return views

    def _overview(self):
        results = old._overview(self.db)
        views = self.library.research_views(self.user)
        for mid in self.missions.ids():
            data = old._overview(_database(self.missions.root / mid / "tasks.db", required=True))
            for field in data:
                results[field] += data[field]
        for run, view in views.items():
            if not run.startswith("lab-"):
                results["researchProjects"] += len(view["protocols"])
            results["revision"] += 1
        return results

    def read(self, center: str):
        if center == "overview":
            return self._overview()
        if center == "resources":
            return self._budget()
        if center == "safety":
            root = self.missions.active_root()
            return old._safety(_database(root / "tasks.db", required=True) if root else self.db)
        if center not in _LISTS:
            raise HTTPException(404, "中心不存在")
        key, identity = _LISTS[center]
        result = old._CENTER_READERS[center](self.db)
        views = self._sources()
        for run, view in views.items():
            for row in view.get(key, ()):
                # Fixture-local ids may recur across independent runs. Never merge by label.
                item = {**row, identity: run + "/" + row[identity]}
                if center == "research":
                    item["attempts"] = [
                        {**trial, "attemptId": run + "/" + trial["attemptId"]}
                        for trial in row["attempts"]
                    ]
                if center == "evaluation":
                    item["protocolId"] = run + "/" + row["protocolId"]
                if center == "assets" and row["reviewId"]:
                    item["reviewId"] = run + "/" + row["reviewId"]
                result[key].append(item)
        result["revision"] += len(views)
        if center == "evaluation":
            result[key].sort(key=lambda row: (-row["totalReturn"], row["attemptId"]))
            for rank, row in enumerate(result[key], 1):
                row["rank"] = rank
        return result

    def _marker(self):
        overview = self._overview()
        root = self.missions.active_root()
        try:
            control = old._safety(_database(root / "tasks.db", required=True) if root else self.db)
        except _ERRORS:
            control = {"unavailable": True}
        try:
            budget = self._budget()
        except _ERRORS:
            budget = {"unavailable": True}
        signature = json.dumps([overview, control, budget], sort_keys=True)
        return overview["revision"], hashlib.sha256(signature.encode()).hexdigest()

    async def events(self, socket: WebSocket):
        await socket.accept()
        last = None
        try:
            while True:
                current = await asyncio.to_thread(self._marker)
                if current != last:
                    await socket.send_json({"type": "overview.invalidated", "revision": current[0]})
                    for name in old._CENTER_READERS:
                        await socket.send_json(
                            {"type": "center.invalidated", "center": name, "digest": current[1]}
                        )
                    last = current
                try:
                    if (await asyncio.wait_for(socket.receive(), 1.0))[
                        "type"
                    ] == "websocket.disconnect":
                        return
                    await socket.close(1008)
                    return
                except TimeoutError:
                    pass
        except WebSocketDisconnect:
            return
        except _ERRORS:
            await socket.close(1011)
