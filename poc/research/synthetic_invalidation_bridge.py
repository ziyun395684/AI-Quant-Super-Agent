"""Recoverable M10→M11 synthetic invalidation propagation through an outbox.

The bridge is a local fixture coordinator. It records propagation intent before applying
cross-module invalidation, so a crash can be resumed idempotently. It is not a distributed
transaction or a substitute for production event-bus delivery guarantees.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
import re
import sqlite3
from contextlib import closing

from poc.assets.synthetic_registry import SyntheticAssetRegistry, AssetState
from poc.memory.synthetic_store import SyntheticMemoryStore


class PropagationRejected(ValueError):
    """Invalid asset-memory dependency or propagation request."""


def _id(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise PropagationRejected("synthetic asset/event identifier required")


def _memory_id(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[A-Z][A-Z0-9_-]{1,31}", value) is None:
        raise PropagationRejected("valid memory identifier required")


class SyntheticInvalidationBridge:
    """Persist asset→memory links and retryable invalidation outbox records."""

    def __init__(
        self,
        database: Path,
        assets: SyntheticAssetRegistry,
        memories: SyntheticMemoryStore,
    ) -> None:
        self._database = str(database)
        self._assets = assets
        self._memories = memories
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_asset_memory_links ("
                "asset_id TEXT NOT NULL, memory_id TEXT NOT NULL, "
                "PRIMARY KEY(asset_id, memory_id))"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_invalidation_outbox ("
                "event_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL, reason TEXT NOT NULL, "
                "at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('PENDING','DONE')))"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._database, timeout=10, isolation_level=None)

    def link(self, asset_id: str, memory_id: str, *, as_of: datetime) -> None:
        _id(asset_id); _memory_id(memory_id)
        if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
            raise PropagationRejected("timezone-aware link validation time required")
        asset = self._assets.get(asset_id)
        memory = self._memories.get(memory_id, actor="A02", as_of=as_of.astimezone(UTC))
        if asset.state in (AssetState.INVALIDATED, AssetState.ARCHIVED):
            raise PropagationRejected("cannot link memory to an inactive asset")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM synthetic_invalidation_outbox WHERE asset_id=?", (asset_id,)).fetchone():
                raise PropagationRejected("asset invalidation already requested")
            conn.execute(
                "INSERT INTO synthetic_asset_memory_links(asset_id, memory_id) VALUES(?, ?) "
                "ON CONFLICT(asset_id, memory_id) DO NOTHING", (asset_id, memory_id)
            )
            conn.commit()

    def enqueue_invalidation(
        self, asset_id: str, reason: str, *, event_id: str, at: datetime
    ) -> None:
        """Persist the intent only; a later drain completes the asset and memory effects."""
        _id(asset_id); _id(event_id)
        if not isinstance(reason, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", reason):
            raise PropagationRejected("canonical invalidation reason required")
        if not isinstance(at, datetime) or at.utcoffset() is None:
            raise PropagationRejected("timezone-aware invalidation time required")
        timestamp = at.astimezone(UTC).isoformat(timespec="microseconds")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT asset_id, reason, at FROM synthetic_invalidation_outbox WHERE event_id=?",
                (event_id,),
            ).fetchone()
            expected = (asset_id, reason, timestamp)
            if prior is not None and prior != expected:
                raise PropagationRejected("invalidation event ID conflict")
            if prior is None:
                if conn.execute("SELECT 1 FROM synthetic_invalidation_outbox WHERE asset_id=?", (asset_id,)).fetchone():
                    raise PropagationRejected("asset already has an invalidation event")
                conn.execute(
                    "INSERT INTO synthetic_invalidation_outbox(event_id, asset_id, reason, at, status) "
                    "VALUES(?, ?, ?, ?, 'PENDING')", (event_id, *expected)
                )
            conn.commit()

    def request_invalidation(
        self, asset_id: str, reason: str, *, event_id: str, at: datetime
    ) -> int:
        # The durable outbox intent exists before either module is mutated.
        self.enqueue_invalidation(asset_id, reason, event_id=event_id, at=at)
        return self.drain(event_id=event_id)

    def drain(self, *, event_id: str | None = None) -> int:
        with closing(self._connect()) as conn:
            if event_id is None:
                rows = conn.execute(
                    "SELECT event_id, asset_id, reason, at FROM synthetic_invalidation_outbox "
                    "WHERE status='PENDING' ORDER BY at, event_id"
                ).fetchall()
            else:
                _id(event_id)
                rows = conn.execute(
                    "SELECT event_id, asset_id, reason, at FROM synthetic_invalidation_outbox "
                    "WHERE event_id=? AND status='PENDING'", (event_id,)
                ).fetchall()
        completed = 0
        for current_event, asset_id, reason, timestamp in rows:
            from datetime import datetime as _datetime
            at = _datetime.fromisoformat(timestamp)
            self._assets.invalidate(asset_id, reason, event_id=current_event, now=at)
            with closing(self._connect()) as conn:
                memory_ids = conn.execute(
                    "SELECT memory_id FROM synthetic_asset_memory_links WHERE asset_id=? ORDER BY memory_id",
                    (asset_id,),
                ).fetchall()
            for (memory_id,) in memory_ids:
                reason_digest = __import__("hashlib").sha256(
                    f"{asset_id}:{reason}:{current_event}".encode()
                ).hexdigest()
                self._memories.invalidate(
                    memory_id, reason_digest=reason_digest, at=at,
                    event_id="INV_" + __import__("hashlib").sha256(
                    f"{current_event}:{memory_id}".encode()
                ).hexdigest()[:24].upper(),
                )
            with closing(self._connect()) as conn, conn:
                result = conn.execute(
                    "UPDATE synthetic_invalidation_outbox SET status='DONE' WHERE event_id=? AND status='PENDING'",
                    (current_event,),
                )
            completed += result.rowcount
        return completed

    def pending(self) -> int:
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM synthetic_invalidation_outbox WHERE status='PENDING'"
            ).fetchone()[0]
