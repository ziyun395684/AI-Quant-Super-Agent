"""Workspace user intent for a single, fixed A02 synthetic check. No model secrets."""

from __future__ import annotations

import re
import time
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, HTTPException, Request

from poc.dashboard.model_access import _balance, _effective, _month, _origin, _row
from poc.dashboard.workspace_library import Library, _audit
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_registration import require

MAX_FEN = 7
TTL = 600
ACTIVE = ("QUEUED", "RUNNING")
FINISHED = ("VALID_ROLE", "INVALID_ROLE", "UNKNOWN", "BLOCKED")


def _validate(db, job):
    row = _row(db, job["owner"])
    require(all(row[k] == job[k] for k in ("owner", "version", "origin", "binding")))
    require(row["state"] == "INSTALLED" and row["monthFen"] > 0)
    require(0 <= time.time() - job["issued"] < TTL and job["limitFen"] == MAX_FEN)


def claim(root, ticket):
    """One committed claim, before any provisioning. Never resume on worker loss."""
    require(type(ticket) is str and re.fullmatch("[a-f0-9]{32}", ticket))
    with Library(root / "library.sqlite3").transaction() as db:
        row = db.execute("SELECT * FROM workspace_a02 WHERE ticket=?", (ticket,)).fetchone()
        require(row and row["state"] == "QUEUED")
        job = dict(row)
        _validate(db, job)
        db.execute("UPDATE workspace_a02 SET state='RUNNING' WHERE ticket=?", (ticket,))
        return {**job, "state": "RUNNING"}


def ensure_current(root, job):
    with Library(root / "library.sqlite3").transaction() as db:
        row = db.execute("SELECT * FROM workspace_a02 WHERE ticket=?", (job["ticket"],)).fetchone()
        require(row and dict(row) == job and job["state"] == "RUNNING")
        _validate(db, job)
        require(_origin(root, job["owner"]) == job["origin"])


def _work(root, library, verifier, ticket):
    state = "BLOCKED"
    try:
        result = verifier(root, ticket)
        if result in FINISHED:
            state = result
    except Exception:  # noqa: BLE001 - No operator errors or account data in web logs.
        state = "BLOCKED"
    with library.transaction() as db:
        db.execute(
            """UPDATE workspace_a02 SET state=CASE WHEN state='RUNNING' THEN ? ELSE 'BLOCKED' END
            WHERE ticket=? AND state IN ('RUNNING','QUEUED')""",
            (state, ticket),
        )


def routes(app, path, root, library, auth, verifier):
    identity = Depends(auth)

    @app.get(path)
    def status(request: Request, user=identity):
        if request.query_params:
            raise HTTPException(400)
        with library.transaction() as db:
            owner = user["id"]
            version = _row(db, owner)["version"]
            row = db.execute(
                "SELECT state,issued FROM workspace_a02 WHERE owner=? AND version=?",
                (owner, version),
            ).fetchone()
            state = row["state"] if row else "IDLE"
            if state in ACTIVE and time.time() - row["issued"] > TTL + 60:
                state = "BLOCKED"
            return {
                "enabled": verifier is not None,
                "state": state,
                "limitFen": MAX_FEN,
                "version": version,
            }

    @app.post(path, status_code=202)
    def verify(request: Request, background: BackgroundTasks, user=identity):
        if verifier is None:
            raise HTTPException(403)
        data = request.state.payload
        if (
            request.query_params
            or set(data) != {"version", "revision", "purpose", "limitFen"}
            or data["purpose"] != "A02_SYNTHETIC"
            or data["limitFen"] != MAX_FEN
            or any(type(data[k]) is not int for k in ("version", "revision", "limitFen"))
        ):
            raise HTTPException(400)
        owner = user["id"]
        from poc.model_gateway.x02_custody import origin_digest
        from scripts.t12_workspace_precheck import account_binding

        with library.transaction() as db:
            row = _row(db, owner)
            meta = account_binding(root, owner)
            if (
                not meta
                or data["revision"] != meta["revision"]
                or row["version"] != data["version"]
                or not row["binding"]
                or _effective(row, origin_digest(meta)) != "INSTALLED"
            ):
                raise HTTPException(409)
            if db.execute(
                """SELECT 1 FROM workspace_a02 WHERE owner=? AND
                (version=? OR (state IN ('QUEUED','RUNNING') AND issued>?))""",
                (owner, row["version"], time.time() - TTL - 60),
            ).fetchone():
                raise HTTPException(409)
            try:
                require(
                    _balance(db, owner, row["monthFen"], _month(), functional=True)["remainingFen"]
                    > 0
                )
            except CallRejected:
                raise HTTPException(409) from None
            ticket = uuid4().hex
            db.execute(
                "INSERT INTO workspace_a02 VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    ticket,
                    owner,
                    row["version"],
                    meta["revision"],
                    row["origin"],
                    row["binding"],
                    int(time.time()),
                    MAX_FEN,
                    "QUEUED",
                ),
            )
            _audit(db, user, "授权一次 A02 合成验证（最多 7 分）", user["username"])
        background.add_task(_work, root, library, verifier, ticket)
        return {"state": "QUEUED"}
