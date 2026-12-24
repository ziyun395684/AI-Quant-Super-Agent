"""Local dashboard gateway: real research counts, invalidation events and the chat API.

The overview only reports what is persisted in the local research SQLite file (frozen
protocols, in-progress attempts) plus the outbox event count as a monotonic revision.
It never fabricates progress or zeros for missing services. The optional chat mount and
the built console make ``scripts/run_dashboard_service.py`` a single loopback origin for
personal use; authentication stays out of scope for phase one (local loopback only).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from poc.chat.public_chat import ChatRejected
from poc.chat.public_chat_service import create_app as create_chat_app
from poc.dashboard.model_config_service import (
    build_model_config_service,
    register_model_config_routes,
)
from poc.memory.synthetic_store import SyntheticMemoryStore
from poc.model_gateway.role_router import RoleModelRouter
from poc.research.local_daily_experiment import RESULT_FORMAT

DEFAULT_POLL_SECONDS = 0.25
_OVERVIEW_PATH = "/api/v1/dashboard/overview"
_RESEARCH_PATH = "/api/v1/dashboard/research"
_MEMORY_PATH = "/api/v1/dashboard/memory"
_DATA_PATH = "/api/v1/dashboard/data"
_ASSETS_PATH = "/api/v1/dashboard/assets"
_AUDIT_PATH = "/api/v1/dashboard/audit"
_REPLAY_PATH = "/api/v1/dashboard/replay"
_RESOURCES_PATH = "/api/v1/dashboard/resources"
_SAFETY_PATH = "/api/v1/dashboard/safety"
_EVALUATION_PATH = "/api/v1/dashboard/evaluation"
_BUDGET_TIERS = ("global_monthly", "global_daily", "project", "task")
_SAFETY_STATUSES = ("STOPPING", "STOPPED", "RECOVERING", "RUNNING")
_SAFETY_MODES = ("AUTONOMOUS", "GUIDED", "APPROVAL")
_EVENTS_PATH = "/api/v1/dashboard/events"
_LOCAL_HUMAN = "HUMAN-LOCAL"


def _overview(database: Path) -> dict[str, int]:
    """Read counts straight from SQLite; a missing file is a valid empty research state."""
    empty = {"revision": 0, "researchProjects": 0, "activeExperiments": 0}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        protocols = (
            conn.execute("SELECT COUNT(*) FROM synthetic_protocols").fetchone()[0]
            if "synthetic_protocols" in tables
            else 0
        )
        attempts = (
            conn.execute("SELECT COUNT(*) FROM synthetic_attempts").fetchone()[0]
            if "synthetic_attempts" in tables
            else 0
        )
        outcomes = (
            conn.execute("SELECT COUNT(*) FROM synthetic_attempt_outcomes").fetchone()[0]
            if "synthetic_attempt_outcomes" in tables
            else 0
        )
        outbox = (
            conn.execute("SELECT COUNT(*) FROM aqs_outbox_events").fetchone()[0]
            if "aqs_outbox_events" in tables
            else 0
        )
    active = max(0, attempts - outcomes)
    # ponytail: revision is the sum of append-only row counts; switch to a dedicated counter/outbox max if a table ever deletes rows.
    return {
        "revision": protocols + attempts + outcomes + outbox,
        "researchProjects": protocols,
        "activeExperiments": active,
    }


def _research(database: Path) -> dict[str, object]:
    """Frozen protocols and their attempts, read-only from the local research ledger."""
    empty: dict[str, object] = {"revision": 0, "protocols": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "synthetic_protocols" not in tables:
            return empty
        outcomes: dict[str, str] = {}
        if "synthetic_attempt_outcomes" in tables:
            outcomes = {
                row[0]: row[1]
                for row in conn.execute("SELECT attempt_id, kind FROM synthetic_attempt_outcomes")
            }
        attempts: dict[str, list[dict[str, str | None]]] = {}
        if "synthetic_attempts" in tables:
            for attempt_id, protocol_id, started_at in conn.execute(
                "SELECT id, protocol_id, started_at FROM synthetic_attempts ORDER BY started_at, id"
            ):
                attempts.setdefault(protocol_id, []).append(
                    {
                        "attemptId": attempt_id,
                        "startedAt": started_at,
                        "outcome": outcomes.get(attempt_id),
                    }
                )
        protocols = [
            {
                "protocolId": protocol_id,
                "frozenAt": frozen_at,
                "attempts": attempts.get(protocol_id, []),
            }
            for protocol_id, frozen_at in conn.execute(
                "SELECT id, frozen_at FROM synthetic_protocols ORDER BY frozen_at, id"
            )
        ]
    return {"revision": _overview(database)["revision"], "protocols": protocols}


def _memory(database: Path) -> dict[str, object]:
    """Verified memories shared with the local human, read-only from the memory ledger."""
    empty: dict[str, object] = {"revision": 0, "memories": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    if "synthetic_memories" not in tables:
        return empty
    records = SyntheticMemoryStore(database).list_visible(
        actor=_LOCAL_HUMAN, as_of=datetime.now(UTC)
    )
    memories = [
        {
            "memoryId": item.memory_id,
            "memoryType": item.memory_type.value,
            "ownerAgent": item.owner_agent,
            "content": item.content,
            "createdAt": item.created_at.isoformat(),
            "confidence": item.confidence,
            "status": item.status.value,
        }
        for item in records
    ]
    return {"revision": _overview(database)["revision"], "memories": memories}


def _data(database: Path) -> dict[str, object]:
    """Frozen PIT snapshots whose stored bytes still match their content ID."""
    empty: dict[str, object] = {"revision": 0, "snapshots": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "synthetic_snapshots" not in tables:
            return empty
        rows = conn.execute("SELECT id, manifest FROM synthetic_snapshots ORDER BY id").fetchall()
    snapshots = []
    for snapshot_id, manifest in rows:
        if type(manifest) is not bytes or hashlib.sha256(manifest).hexdigest() != snapshot_id:
            raise ValueError("snapshot integrity failure")
        try:
            format_id, version, as_of, points = json.loads(manifest)
        except (TypeError, ValueError) as exc:
            raise ValueError("snapshot manifest invalid") from exc
        if (
            format_id != "synthetic-close-snapshot-v1"
            or type(version) is not int
            or version < 1
            or not isinstance(as_of, str)
            or not isinstance(points, list)
        ):
            raise ValueError("snapshot manifest invalid")
        snapshots.append(
            {
                "snapshotId": snapshot_id,
                "datasetVersion": version,
                "asOf": as_of,
                "pointCount": len(points),
            }
        )
    return {"revision": _overview(database)["revision"], "snapshots": snapshots}


def _assets(database: Path) -> dict[str, object]:
    """Synthetic strategy assets and their latest lifecycle state, read-only."""
    empty: dict[str, object] = {"revision": 0, "assets": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "synthetic_assets" not in tables:
            return empty
        assets = [
            {
                "assetId": asset_id,
                "state": state,
                "candidateDigest": candidate_digest,
                "codeDigest": code_digest,
                "reviewId": review_id,
                "updatedAt": updated_at,
            }
            for asset_id, state, candidate_digest, code_digest, review_id, updated_at in conn.execute(
                "SELECT asset_id, state, candidate_digest, code_digest, review_id, updated_at "
                "FROM synthetic_assets ORDER BY updated_at, asset_id"
            )
        ]
    return {"revision": _overview(database)["revision"], "assets": assets}


def _audit(database: Path) -> dict[str, object]:
    """Synthetic review records from the hash-chained journal; broken chains are unavailable."""
    empty: dict[str, object] = {"revision": 0, "reviews": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "synthetic_reviews" not in tables or "synthetic_review_chain" not in tables:
            return empty
        rows = conn.execute(
            "SELECT chain.review_id, reviews.manifest, chain.previous_hash, chain.entry_hash "
            "FROM synthetic_review_chain AS chain "
            "JOIN synthetic_reviews AS reviews ON reviews.review_id = chain.review_id "
            "ORDER BY chain.sequence"
        ).fetchall()
    previous = "0" * 64
    reviews = []
    for review_id, manifest, previous_hash, entry_hash in rows:
        if (
            type(manifest) is not bytes
            or previous_hash != previous
            or hashlib.sha256(bytes.fromhex(previous) + manifest).hexdigest() != entry_hash
        ):
            raise ValueError("review chain integrity failure")
        try:
            record = json.loads(manifest)
        except (TypeError, ValueError) as exc:
            raise ValueError("review manifest invalid") from exc
        if (
            not isinstance(record, dict)
            or record.get("schema") != 1
            or record.get("review_id") != review_id
            or not isinstance(record.get("decision"), str)
            or not isinstance(record.get("reason_code"), str)
            or not isinstance(record.get("created_at"), str)
            or not isinstance(record.get("candidate_id"), str)
            or not isinstance(record.get("reviewer_id"), str)
            or not isinstance(record.get("hard_failures"), list)
        ):
            raise ValueError("review manifest invalid")
        reviews.append(
            {
                "reviewId": review_id,
                "candidateId": record["candidate_id"],
                "reviewerId": record["reviewer_id"],
                "decision": record["decision"],
                "hardFailures": list(record["hard_failures"]),
                "reasonCode": record["reason_code"],
                "createdAt": record["created_at"],
            }
        )
        previous = entry_hash
    return {"revision": _overview(database)["revision"], "reviews": reviews}


def _replay(database: Path) -> dict[str, object]:
    """Synthetic replay accounts and ledger fills; malformed ledger rows are unavailable."""
    empty: dict[str, object] = {"revision": 0, "accounts": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "synthetic_accounts" not in tables:
            return empty
        account_rows = conn.execute(
            "SELECT account_id, initial_cash, cash, realized_pnl "
            "FROM synthetic_accounts ORDER BY account_id"
        ).fetchall()
        entry_rows = []
        if "synthetic_ledger_entries" in tables:
            entry_rows = conn.execute(
                "SELECT account_id, fill_id, instrument, side, quantity, price, fee "
                "FROM synthetic_ledger_entries ORDER BY sequence"
            ).fetchall()
    fills: dict[str, list[dict[str, object]]] = {}
    for account_id, fill_id, instrument, side, quantity, price, fee in entry_rows:
        if (
            not all(
                type(value) is str for value in (account_id, fill_id, instrument, side, price, fee)
            )
            or type(quantity) is not int
            or side not in ("BUY", "SELL")
        ):
            raise ValueError("replay ledger invalid")
        try:
            Decimal(price)
            Decimal(fee)
        except InvalidOperation as exc:
            raise ValueError("replay ledger invalid") from exc
        fills.setdefault(account_id, []).append(
            {
                "fillId": fill_id,
                "instrument": instrument,
                "side": side,
                "quantity": quantity,
                "price": price,
                "fee": fee,
            }
        )
    accounts = []
    for account_id, initial_cash, cash, realized_pnl in account_rows:
        if not all(type(value) is str for value in (account_id, initial_cash, cash, realized_pnl)):
            raise ValueError("replay ledger invalid")
        try:
            for value in (initial_cash, cash, realized_pnl):
                Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("replay ledger invalid") from exc
        accounts.append(
            {
                "accountId": account_id,
                "initialCash": initial_cash,
                "cash": cash,
                "realizedPnl": realized_pnl,
                "fills": fills.get(account_id, []),
            }
        )
    return {"revision": _overview(database)["revision"], "accounts": accounts}


def _resources(database: Path) -> dict[str, object]:
    """Local budget accounts and opened circuits; malformed rows are unavailable."""
    empty: dict[str, object] = {"revision": 0, "accounts": [], "circuits": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "aqs_budget_accounts" not in tables:
            return empty
        account_rows = conn.execute(
            "SELECT tier, scope_key, limit_cents, spent_cents, reserved_cents, version "
            "FROM aqs_budget_accounts ORDER BY tier, scope_key"
        ).fetchall()
        circuit_rows = []
        if "aqs_budget_circuits" in tables:
            circuit_rows = conn.execute(
                "SELECT tier, scope_key, opened_at FROM aqs_budget_circuits ORDER BY tier, scope_key"
            ).fetchall()
    accounts = []
    for tier, scope_key, limit, spent, reserved, version in account_rows:
        if tier not in _BUDGET_TIERS or type(scope_key) is not str or not scope_key:
            raise ValueError("budget ledger invalid")
        if not all(type(value) is int and value >= 0 for value in (limit, spent, reserved)):
            raise ValueError("budget ledger invalid")
        if type(version) is not int or version < 0:
            raise ValueError("budget ledger invalid")
        accounts.append(
            {
                "tier": tier,
                "scopeKey": scope_key,
                "limitCents": limit,
                "spentCents": spent,
                "reservedCents": reserved,
                "version": version,
            }
        )
    circuits = []
    for tier, scope_key, opened_at in circuit_rows:
        if tier not in _BUDGET_TIERS or type(scope_key) is not str or not scope_key:
            raise ValueError("budget circuit invalid")
        if type(opened_at) is not str or not opened_at:
            raise ValueError("budget circuit invalid")
        circuits.append({"tier": tier, "scopeKey": scope_key, "openedAt": opened_at})
    return {"revision": _overview(database)["revision"], "accounts": accounts, "circuits": circuits}


def _safety(database: Path) -> dict[str, object]:
    """Local safety control state, operation mode and recent audit entries (read-only)."""
    empty: dict[str, object] = {"revision": 0, "state": None, "mode": None, "audits": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "safety_control_state" not in tables:
            return empty
        state_row = conn.execute(
            "SELECT status, fencing_token, updated_at, actor, reason "
            "FROM safety_control_state WHERE singleton_id = 'global'"
        ).fetchone()
        mode_row = None
        if "safety_operation_mode" in tables:
            mode_row = conn.execute(
                "SELECT mode, scope, revision, updated_at "
                "FROM safety_operation_mode WHERE singleton_id = 'global'"
            ).fetchone()
        audit_rows = []
        if "safety_control_audit" in tables:
            audit_rows = conn.execute(
                "SELECT audit_id, operation, fencing_token, actor, reason, created_at "
                "FROM safety_control_audit ORDER BY created_at DESC, audit_id DESC LIMIT 50"
            ).fetchall()
    state = None
    if state_row is not None:
        status, fencing_token, updated_at, actor, reason = state_row
        if (
            status not in _SAFETY_STATUSES
            or type(fencing_token) is not int
            or fencing_token < 0
            or type(updated_at) is not str
            or not updated_at
            or type(actor) is not str
            or not actor
            or type(reason) is not str
        ):
            raise ValueError("safety control state invalid")
        state = {
            "status": status,
            "fencingToken": fencing_token,
            "updatedAt": updated_at,
            "actor": actor,
            "reason": reason,
        }
    mode = None
    if mode_row is not None:
        mode_value, scope, version, updated_at = mode_row
        if (
            mode_value not in _SAFETY_MODES
            or type(scope) is not str
            or not scope
            or type(version) is not int
            or version < 0
            or type(updated_at) is not str
            or not updated_at
        ):
            raise ValueError("safety operation mode invalid")
        mode = {
            "mode": mode_value,
            "scope": scope,
            "revision": version,
            "updatedAt": updated_at,
        }
    audits = []
    for audit_id, operation, fencing_token, actor, reason, created_at in audit_rows:
        if (
            type(audit_id) is not str
            or not audit_id
            or type(operation) is not str
            or not operation
            or type(fencing_token) is not int
            or fencing_token < 0
            or type(actor) is not str
            or not actor
            or type(reason) is not str
            or type(created_at) is not str
            or not created_at
        ):
            raise ValueError("safety audit invalid")
        audits.append(
            {
                "auditId": audit_id,
                "operation": operation,
                "fencingToken": fencing_token,
                "actor": actor,
                "reason": reason,
                "createdAt": created_at,
            }
        )
    return {
        "revision": _overview(database)["revision"],
        "state": state,
        "mode": mode,
        "audits": audits,
    }


def _fraction(value: object) -> Fraction:
    if (
        type(value) is not list
        or len(value) != 2
        or any(type(part) is not int for part in value)
        or value[1] == 0
    ):
        raise ValueError("evaluation metric invalid")
    return Fraction(value[0], value[1])


def _evaluation(database: Path) -> dict[str, object]:
    """Completed local experiments with digest-verified metrics, ranked by total return."""
    empty: dict[str, object] = {"revision": 0, "evaluations": []}
    if not database.exists():
        return empty
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        required = {
            "synthetic_attempt_outcomes",
            "synthetic_attempts",
            "synthetic_experiment_evidence",
        }
        if not required <= tables:
            return empty
        rows = conn.execute(
            "SELECT outcomes.attempt_id, attempts.protocol_id, outcomes.detail "
            "FROM synthetic_attempt_outcomes AS outcomes "
            "JOIN synthetic_attempts AS attempts ON attempts.id = outcomes.attempt_id "
            "WHERE outcomes.kind = 'COMPLETED' ORDER BY outcomes.attempt_id"
        ).fetchall()
        payloads = {
            digest: payload
            for digest, payload in conn.execute(
                "SELECT digest, payload FROM synthetic_experiment_evidence"
            )
        }
    evaluations = []
    for attempt_id, protocol_id, digest in rows:
        if type(digest) is not str or type(payloads.get(digest)) is not bytes:
            raise ValueError("evaluation evidence missing")
        payload = payloads[digest]
        if hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("evaluation evidence integrity failure")
        try:
            document = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("evaluation evidence invalid") from exc
        if not isinstance(document, list) or len(document) != 7 or document[0] != RESULT_FORMAT:
            raise ValueError("evaluation evidence invalid")
        _, dataset_version, config, points, total_fees, total_return, max_drawdown = document
        if (
            type(dataset_version) is not int
            or dataset_version < 1
            or type(config) is not list
            or len(config) != 3
            or type(points) is not list
            or not points
            or any(type(point) is not list or len(point) != 8 for point in points)
            or type(points[0][1]) is not str
            or type(points[-1][1]) is not str
            or type(total_fees) is not int
            or total_fees < 0
        ):
            raise ValueError("evaluation evidence invalid")
        evaluations.append(
            {
                "protocolId": protocol_id,
                "attemptId": attempt_id,
                "evidenceDigest": digest,
                "datasetVersion": dataset_version,
                "totalReturn": float(_fraction(total_return)),
                "maxDrawdown": float(_fraction(max_drawdown)),
                "totalFees": total_fees,
                "pointCount": len(points),
                "start": points[0][1],
                "end": points[-1][1],
            }
        )
    evaluations.sort(key=lambda item: (-item["totalReturn"], item["attemptId"]))
    for rank, item in enumerate(evaluations, start=1):
        item["rank"] = rank
    return {"revision": _overview(database)["revision"], "evaluations": evaluations}


_CENTER_READERS = {
    "research": _research,
    "memory": _memory,
    "data": _data,
    "assets": _assets,
    "audit": _audit,
    "replay": _replay,
    "resources": _resources,
    "safety": _safety,
    "evaluation": _evaluation,
}


def _center_digests(database: Path) -> dict[str, str]:
    """Content digests of every center snapshot; an unavailable center hashes its error state."""
    digests: dict[str, str] = {}
    for center, reader in _CENTER_READERS.items():
        try:
            snapshot = reader(database)
        except (ValueError, sqlite3.Error):
            payload: object = {"unavailable": True}
        else:
            payload = {key: value for key, value in snapshot.items() if key != "revision"}
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        digests[center] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return digests


def create_app(
    database: Path | str,
    *,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    chat_database: Path | str | None = None,
    tasks_database: Path | str | None = None,
    dist: Path | str | None = None,
    model_config_database: Path | str | None = None,
    model_secrets_dir: Path | str | None = None,
    tdx_futures_dir: Path | str | None = None,
    stock_csv_dir: Path | str | None = None,
    research_out_dir: Path | str | None = None,
    missions=None,
) -> FastAPI:
    if poll_seconds <= 0:
        raise ValueError("poll_seconds must be positive")
    source = Path(database)

    app = FastAPI(title="AQS Local Console (phase one)")
    app.state.database = source
    app.state.overview = lambda: _overview(source)

    @app.get(_OVERVIEW_PATH)
    def overview() -> dict[str, int]:
        return _overview(source)

    @app.get(_RESEARCH_PATH)
    def research() -> dict[str, object]:
        return _research(source)

    @app.get(_MEMORY_PATH)
    def memory() -> dict[str, object]:
        return _memory(source)

    @app.get(_DATA_PATH)
    def data() -> dict[str, object]:
        try:
            return _data(source)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get(_ASSETS_PATH)
    def assets() -> dict[str, object]:
        return _assets(source)

    @app.get(_AUDIT_PATH)
    def audit() -> dict[str, object]:
        try:
            return _audit(source)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get(_REPLAY_PATH)
    def replay() -> dict[str, object]:
        try:
            return _replay(source)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get(_RESOURCES_PATH)
    def resources() -> dict[str, object]:
        try:
            return _resources(source)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get(_SAFETY_PATH)
    def safety() -> dict[str, object]:
        try:
            return _safety(source)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get(_EVALUATION_PATH)
    def evaluation() -> dict[str, object]:
        try:
            return _evaluation(source)
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    config_source = (
        Path(model_config_database)
        if model_config_database is not None
        else source.parent / "model-config.sqlite3"
    )
    config_service = None
    if missions is None:
        config_service = build_model_config_service(config_source, secrets_dir=model_secrets_dir)
        app.state.model_config = config_service
        register_model_config_routes(app, config_service)
    elif tasks_database is not None:
        raise ValueError("offline chat cannot dispatch tasks")

    if chat_database is not None:
        chat_router = RoleModelRouter(config_service) if tasks_database is not None else None
        chat_app = create_chat_app(
            chat_database,
            poll_seconds=poll_seconds,
            tasks_database=tasks_database,
            research_database=source if tasks_database is not None else None,
            model_router=chat_router,
            tdx_futures_dir=tdx_futures_dir,
            stock_csv_dir=stock_csv_dir,
            research_out_dir=research_out_dir,
        )
        app.include_router(chat_app.router)
        app.state.chat = chat_app.state.chat
        app.state.chat_natural_language = chat_app.state.natural_language

        @app.exception_handler(ChatRejected)
        async def chat_rejected(_request, exc):  # type: ignore[no-untyped-def]
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.websocket(_EVENTS_PATH)
    async def overview_events(socket: WebSocket) -> None:
        await socket.accept()

        async def push() -> None:
            last = -1
            last_centers: dict[str, str] | None = None
            while True:
                try:
                    revision = (await asyncio.to_thread(_overview, source))["revision"]
                    centers = await asyncio.to_thread(_center_digests, source)
                    if revision != last:
                        await socket.send_json(
                            {"type": "overview.invalidated", "revision": revision}
                        )
                        last = revision
                    if last_centers is not None:
                        for center, digest in centers.items():
                            if last_centers.get(center) != digest:
                                await socket.send_json(
                                    {
                                        "type": "center.invalidated",
                                        "center": center,
                                        "digest": digest,
                                    }
                                )
                    last_centers = centers
                except (WebSocketDisconnect, RuntimeError):
                    return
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

    if missions is not None:
        from poc.dashboard.missions import mount_missions

        mount_missions(app, missions)

    if dist is not None:
        dist_path = Path(dist)
        if dist_path.is_dir():
            app.mount("/", StaticFiles(directory=dist_path, html=True), name="console")

    return app
