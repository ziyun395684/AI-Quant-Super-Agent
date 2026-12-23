"""Recoverable M10→M11 synthetic invalidation propagation through an outbox.

The bridge is a local fixture coordinator. It records propagation intent before applying
cross-module invalidation, so a crash can be resumed idempotently. It is not a distributed
transaction or a substitute for production event-bus delivery guarantees.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.memory.synthetic_store import SyntheticMemoryStore
from poc.research.synthetic_knowledge_lineage import (
    SyntheticKnowledgeLineage,
    _register,
    _reusable,
    _time,
    invalidate_node,
    research_node,
)

if TYPE_CHECKING:
    from poc.memory.synthetic_store import ReviewedMemory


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
        self._database = Path(database).resolve()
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
        # A veto can see only the research store bound by M10. The audit ledger
        # itself can be separate. Recheck relative M11 paths before each use.
        if (
            Path(self._assets._database) != self._database
            or Path(self._memories._database).resolve() != self._database
        ):
            raise PropagationRejected("assets, memories and links require one research database")
        return sqlite3.connect(self._database, timeout=10, isolation_level=None)

    def link(self, asset_id: str, memory_id: str, *, as_of: datetime) -> None:
        _id(asset_id)
        _memory_id(memory_id)
        if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
            raise PropagationRejected("timezone-aware link validation time required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self._assets.get(asset_id).state in (AssetState.INVALIDATED, AssetState.ARCHIVED):
                raise PropagationRejected("cannot link memory to an inactive asset")
            self._memories.get(memory_id, actor="A02", as_of=as_of.astimezone(UTC))
            if conn.execute(
                "SELECT 1 FROM synthetic_invalidation_outbox WHERE asset_id=?", (asset_id,)
            ).fetchone():
                raise PropagationRejected("asset invalidation already requested")
            conn.execute(
                "INSERT INTO synthetic_asset_memory_links(asset_id, memory_id) VALUES(?, ?) "
                "ON CONFLICT(asset_id, memory_id) DO NOTHING",
                (asset_id, memory_id),
            )
            conn.commit()

    def enqueue_invalidation(
        self, asset_id: str, reason: str, *, event_id: str, at: datetime
    ) -> None:
        """Persist the intent only; a later drain completes the asset and memory effects."""
        _id(asset_id)
        _id(event_id)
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
                if conn.execute(
                    "SELECT 1 FROM synthetic_invalidation_outbox WHERE asset_id=?", (asset_id,)
                ).fetchone():
                    raise PropagationRejected("asset already has an invalidation event")
                conn.execute(
                    "INSERT INTO synthetic_invalidation_outbox(event_id, asset_id, reason, at, status) "
                    "VALUES(?, ?, ?, ?, 'PENDING')",
                    (event_id, *expected),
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
                    "WHERE event_id=? AND status='PENDING'",
                    (event_id,),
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
                reason_digest = (
                    __import__("hashlib")
                    .sha256(f"{asset_id}:{reason}:{current_event}".encode())
                    .hexdigest()
                )
                self._memories.invalidate(
                    memory_id,
                    reason_digest=reason_digest,
                    at=at,
                    event_id="INV_"
                    + __import__("hashlib")
                    .sha256(f"{current_event}:{memory_id}".encode())
                    .hexdigest()[:24]
                    .upper(),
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


class ResearchQueue:
    """LAB queue. The action must not write to the memory database.

    Commit a single-use execution reservation before taking the final write
    lock. Crashed reservations remain EXECUTING, never automatically retried.
    """

    def __init__(self, database: Path, memory: ReviewedMemory) -> None:
        self.database = Path(database).resolve()
        if self.database != Path(memory.database).resolve():
            raise PropagationRejected("queue requires the reviewed memory database")
        self.memory = memory
        SyntheticKnowledgeLineage(self.database)
        with closing(self._connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS research_candidates (
                    candidate_id TEXT PRIMARY KEY, node TEXT UNIQUE NOT NULL,
                    memory_ids TEXT NOT NULL, actor TEXT NOT NULL, scope TEXT NOT NULL,
                    research_at TEXT NOT NULL, created_at TEXT NOT NULL, blocked_at TEXT, reason TEXT
                );
                CREATE TABLE IF NOT EXISTS research_queue (
                    task_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES research_candidates,
                    status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, failure TEXT
                );
            """)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database, timeout=10)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def invalidate(self, memory_id: str, *, reason: str, now: datetime) -> None:
        self.memory.invalidate(memory_id, reason=reason, now=now)

    def invalidate_source(self, source: str, *, reason: str, now: datetime) -> None:
        if not isinstance(reason, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", reason):
            raise PropagationRejected("invalid source correction reason")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            invalidate_node(conn, research_node("S", source), reason, now)

    def state(self, task_id: str) -> str:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT status FROM research_queue WHERE task_id=?", (task_id,)
            ).fetchone()
        if row is None:
            raise PropagationRejected("unknown task")
        return row[0]

    def candidate_state(self, candidate_id: str) -> str:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT blocked_at FROM research_candidates WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
        if row is None:
            raise PropagationRejected("unknown candidate")
        return "BLOCKED" if row[0] else "ACTIVE"

    def _require(self, conn, memory_ids, actor, scope, research_at, now):
        for key in memory_ids:
            try:
                self.memory.require(
                    key, actor=actor, scope=scope, research_at=research_at, now=now, connection=conn
                )
            except ValueError as exc:
                raise PropagationRejected("reviewed dependency unavailable") from exc

    def _require_sync(self, conn: sqlite3.Connection) -> None:
        """Check the committed research-side binding under the queue write lock."""
        from poc.research.audit_invalidation import dispatch_ready

        tables = {
            name
            for (name,) in conn.execute(
                "SELECT name FROM main.sqlite_master WHERE type='table' "
                "AND name IN ('synthetic_veto_scope','synthetic_veto_subjects')"
            )
        }
        if not tables:
            return  # A standalone queue has never been bound to a review ledger.
        columns = conn.execute("PRAGMA main.table_info(synthetic_veto_scope)")
        try:
            if (
                len(tables) == 2
                and "reconciled_identity_v1" in {row[1] for row in columns}
                and dispatch_ready(conn, self.database)
            ):
                return
        except sqlite3.Error as exc:
            raise PropagationRejected("rebind unavailable audit database") from exc
        raise PropagationRejected("rebind research database before dispatch")

    def enqueue(
        self,
        *,
        task_id: str,
        candidate_id: str,
        memory_ids: tuple[str, ...],
        scope: str,
        research_at: datetime,
        now: datetime,
        actor: str = "A00",
    ) -> None:
        timestamp = _time(now)
        if (
            type(memory_ids) is not tuple
            or not 1 <= len(memory_ids) <= 64
            or not all(
                type(key) is str and 0 < len(key.strip()) <= 256
                for key in (task_id, candidate_id, *memory_ids)
            )
            or len(set(memory_ids)) != len(memory_ids)
        ):
            raise PropagationRejected("bounded, distinct dependencies required")
        candidate = research_node("C", candidate_id)
        binding = (candidate, json.dumps(sorted(memory_ids)), actor, scope, _time(research_at))
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_sync(conn)
            self._require(conn, memory_ids, actor, scope, research_at, now)
            prior = conn.execute(
                "SELECT node,memory_ids,actor,scope,research_at,created_at,blocked_at "
                "FROM research_candidates WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            if prior and (prior[:5] != binding or prior[6] or prior[5] > timestamp):
                raise PropagationRejected("candidate unavailable or binding changed")
            if not prior:
                conn.execute(
                    "INSERT INTO research_candidates VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                    (candidate_id, *binding, timestamp),
                )
            sources = tuple(research_node("M", key) for key in memory_ids)
            _register(
                conn,
                candidate,
                sources,
                prior[5] if prior else timestamp,
                existing_only=bool(prior),
            )
            old = conn.execute(
                "SELECT candidate_id,created_at FROM research_queue WHERE task_id=?", (task_id,)
            ).fetchone()
            if old and (old[0] != candidate_id or old[1] > timestamp):
                raise PropagationRejected("task binding changed")
            _register(
                conn,
                research_node("T", task_id),
                (candidate,),
                old[1] if old else timestamp,
                existing_only=bool(old),
            )
            if not old:
                conn.execute(
                    "INSERT INTO research_queue VALUES(?,?,'PENDING',?,?,NULL)",
                    (task_id, candidate_id, timestamp, timestamp),
                )

    def _advance(self, conn, task_id, now, expected, status):
        timestamp = _time(now)
        conn.execute("BEGIN IMMEDIATE")
        # Check both sides of the execution reservation. A pending migration
        # is temporary and must not permanently invalidate unrelated work.
        self._require_sync(conn)
        row = conn.execute(
            """
            SELECT q.status,q.created_at,q.updated_at,c.candidate_id,c.created_at,c.memory_ids,
                   c.actor,c.scope,c.research_at,c.blocked_at
            FROM research_queue q JOIN research_candidates c USING(candidate_id) WHERE task_id=?
        """,
            (task_id,),
        ).fetchone()
        if not row or row[0] != expected or row[2] > timestamp:
            raise PropagationRejected("task unavailable or stale clock")
        _, created, _, candidate_id, derived, keys, actor, scope, research_at, blocked = row
        candidate = research_node("C", candidate_id)
        task = research_node("T", task_id)
        memory_ids = json.loads(keys)
        try:
            sources = tuple(research_node("M", key) for key in memory_ids)
            _register(conn, candidate, sources, derived, existing_only=True)
            _register(conn, task, (candidate,), created, existing_only=True)
            for node in sources:
                expired = conn.execute(
                    "SELECT expires_at FROM synthetic_knowledge_expiries "
                    "WHERE node=? AND expires_at<=?",
                    (node, timestamp),
                ).fetchone()
                if expired:
                    invalidate_node(conn, node, "EXPIRED", datetime.fromisoformat(expired[0]))
            self._require(conn, memory_ids, actor, scope, datetime.fromisoformat(research_at), now)
            if blocked or not memory_ids or not _reusable(conn, task, timestamp):
                raise PropagationRejected("inactive task dependency")
        except ValueError as exc:
            invalidate_node(conn, candidate, "DEPENDENCY_REJECTED", now)
            conn.commit()
            raise PropagationRejected("task dependency rejected") from exc
        conn.execute(
            "UPDATE research_queue SET status=?, updated_at=? WHERE task_id=?",
            (status, timestamp, task_id),
        )

    def claim(self, task_id: str, *, now: datetime) -> None:
        with closing(self._connect()) as conn, conn:
            self._advance(conn, task_id, now, "PENDING", "CLAIMED")

    def execute(self, task_id: str, *, now: datetime, action: Callable[[], object]) -> object:
        with closing(self._connect()) as conn, conn:
            self._advance(conn, task_id, now, "CLAIMED", "EXECUTING")
            conn.commit()
            # Re-read after the commit gap and exclude concurrent revocation until return.
            self._advance(conn, task_id, now, "EXECUTING", "EXECUTING")
            try:
                result = action()
            except BaseException as exc:
                conn.execute(
                    "UPDATE research_queue SET status='FAILED', failure=? WHERE task_id=?",
                    (type(exc).__name__, task_id),
                )
                conn.commit()
                raise
            conn.execute("UPDATE research_queue SET status='DONE' WHERE task_id=?", (task_id,))
            return result
