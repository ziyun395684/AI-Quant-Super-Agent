"""Synthetic six-class memory store with point-in-time and agent-scope controls.

The store is a deterministic local fixture. It is not a production identity provider,
vector database, or substitute for server-side authorization.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path


class MemoryType(StrEnum):
    WORK = "WORK"
    EXPERIMENT = "EXPERIMENT"
    MARKET = "MARKET"
    STRATEGY = "STRATEGY"
    ENGINEERING = "ENGINEERING"
    HUMAN_DECISION = "HUMAN_DECISION"


class MemoryVisibility(StrEnum):
    SHARED = "SHARED"
    PRIVATE = "PRIVATE"
    RESTRICTED = "RESTRICTED"


class MemoryStatus(StrEnum):
    PENDING = "PENDING"
    VALID = "VALID"
    REVIEW = "REVIEW"
    INVALID = "INVALID"
    ARCHIVED = "ARCHIVED"


class MemoryRejected(ValueError):
    """A memory record or requested access violates the fixture policy."""


def _id(value: str, label: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[A-Z][A-Z0-9_-]{1,31}", value) is None:
        raise MemoryRejected(f"invalid {label}")


def _utc(value: datetime, label: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise MemoryRejected(f"{label} must be timezone-aware")
    return value.astimezone(UTC)


def _digest(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise MemoryRejected("source and experiment references must be SHA-256 digests")


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    memory_id: str
    memory_type: MemoryType
    owner_agent: str
    visibility: MemoryVisibility
    content: str
    source_digest: str
    experiment_digest: str | None
    created_at: datetime
    confidence: float
    status: MemoryStatus


class SyntheticMemoryStore:
    """Append-only memory records with explicit visibility and temporal filtering."""

    def __init__(self, database: Path) -> None:
        self._database = str(database)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_memories ("
                "memory_id TEXT PRIMARY KEY, memory_type TEXT NOT NULL, owner_agent TEXT NOT NULL, "
                "visibility TEXT NOT NULL, content TEXT NOT NULL, source_digest TEXT NOT NULL, "
                "experiment_digest TEXT, created_at TEXT NOT NULL, confidence REAL NOT NULL, "
                "status TEXT NOT NULL, verified_at TEXT, invalidated_at TEXT, revision INTEGER NOT NULL DEFAULT 1)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_memory_events ("
                "sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, "
                "memory_id TEXT NOT NULL, event_type TEXT NOT NULL, payload_digest TEXT NOT NULL, "
                "created_at TEXT NOT NULL, FOREIGN KEY(memory_id) REFERENCES synthetic_memories(memory_id))"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def add(
        self,
        memory_id: str,
        memory_type: MemoryType,
        owner_agent: str,
        visibility: MemoryVisibility,
        content: str,
        source_digest: str,
        *,
        experiment_digest: str | None,
        created_at: datetime,
        confidence: float,
        event_id: str,
        connection: sqlite3.Connection | None = None,
    ) -> MemoryRecord:
        _id(memory_id, "memory ID")
        _id(owner_agent, "owner agent")
        _id(event_id, "event ID")
        if type(memory_type) is not MemoryType or type(visibility) is not MemoryVisibility:
            raise MemoryRejected("typed memory class and visibility required")
        if not isinstance(content, str) or not 1 <= len(content.encode("utf-8")) <= 8192:
            raise MemoryRejected("memory content must be 1 byte to 8 KiB")
        _digest(source_digest)
        if experiment_digest is not None:
            _digest(experiment_digest)
        timestamp = _utc(created_at, "created_at")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (float, int))
            or not 0 <= confidence <= 1
        ):
            raise MemoryRejected("confidence must be between zero and one")
        status = MemoryStatus.PENDING
        payload = {
            "memory_id": memory_id,
            "memory_type": memory_type.value,
            "owner_agent": owner_agent,
            "visibility": visibility.value,
            "content_digest": sha256(content.encode()).hexdigest(),
            "source_digest": source_digest,
            "experiment_digest": experiment_digest,
            "created_at": timestamp.isoformat(timespec="microseconds"),
            "confidence": float(confidence),
            "status": status.value,
        }
        digest = sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if connection is not None:
            main = connection.execute(
                "SELECT file FROM pragma_database_list WHERE name='main'"
            ).fetchone()
            if (
                not connection.in_transaction
                or not main
                or not main[0]
                or not Path(self._database).samefile(main[0])
            ):
                raise MemoryRejected("caller transaction must use the memory database")
        with closing(self._connect()) if connection is None else nullcontext(connection) as conn:
            if connection is None:
                conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT memory_type, owner_agent, visibility, content, source_digest, experiment_digest, "
                "created_at, confidence FROM synthetic_memories WHERE memory_id=?",
                (memory_id,),
            ).fetchone()
            expected = (
                memory_type.value,
                owner_agent,
                visibility.value,
                content,
                source_digest,
                experiment_digest,
                timestamp.isoformat(timespec="microseconds"),
                float(confidence),
            )
            if prior is not None:
                if prior != expected:
                    raise MemoryRejected("memory ID already exists with different content")
                return MemoryRecord(
                    memory_id,
                    memory_type,
                    owner_agent,
                    visibility,
                    content,
                    source_digest,
                    experiment_digest,
                    timestamp,
                    float(confidence),
                    MemoryStatus.PENDING,
                )
            conn.execute(
                "INSERT INTO synthetic_memories(memory_id, memory_type, owner_agent, visibility, "
                "content, source_digest, experiment_digest, created_at, confidence, status) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    memory_id,
                    memory_type.value,
                    owner_agent,
                    visibility.value,
                    content,
                    source_digest,
                    experiment_digest,
                    timestamp.isoformat(timespec="microseconds"),
                    float(confidence),
                    status.value,
                ),
            )
            conn.execute(
                "INSERT INTO synthetic_memory_events(event_id, memory_id, event_type, payload_digest, created_at) "
                "VALUES(?, ?, 'CREATED', ?, ?)",
                (event_id, memory_id, digest, timestamp.isoformat(timespec="microseconds")),
            )
            if connection is None:
                conn.commit()
        return MemoryRecord(
            memory_id,
            memory_type,
            owner_agent,
            visibility,
            content,
            source_digest,
            experiment_digest,
            timestamp,
            float(confidence),
            MemoryStatus.PENDING,
        )

    def verify(
        self,
        memory_id: str,
        *,
        reviewer_agent: str,
        verified_at: datetime,
        accepted: bool,
        event_id: str,
    ) -> MemoryRecord:
        _id(memory_id, "memory ID")
        _id(reviewer_agent, "reviewer agent")
        _id(event_id, "event ID")
        if reviewer_agent != "A06":
            raise MemoryRejected("independent fixture reviewer required")
        if type(accepted) is not bool:
            raise MemoryRejected("explicit boolean review decision required")
        timestamp = _utc(verified_at, "verified_at")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, created_at, verified_at FROM synthetic_memories WHERE memory_id=?",
                (memory_id,),
            ).fetchone()
            if row is None:
                raise KeyError(memory_id)
            if row[0] in (MemoryStatus.INVALID.value, MemoryStatus.ARCHIVED.value):
                raise MemoryRejected("invalid or archived memory cannot be revalidated")
            if timestamp.isoformat(timespec="microseconds") < row[1]:
                raise MemoryRejected("verification cannot precede memory creation")
            if row[2] is not None and timestamp.isoformat(timespec="microseconds") < row[2]:
                raise MemoryRejected("verification clock moved backwards")
            status = MemoryStatus.VALID if accepted else MemoryStatus.REVIEW
            payload = {
                "status": status.value,
                "reviewer": reviewer_agent,
                "verified_at": timestamp.isoformat(timespec="microseconds"),
            }
            digest = sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            prior = conn.execute(
                "SELECT payload_digest, memory_id FROM synthetic_memory_events WHERE event_id=?",
                (event_id,),
            ).fetchone()
            if prior is not None:
                if prior != (digest, memory_id):
                    raise MemoryRejected("memory event ID conflict")
                conn.rollback()
                stored = conn.execute(
                    "SELECT memory_id, memory_type, owner_agent, visibility, content, source_digest, "
                    "experiment_digest, created_at, confidence, status FROM synthetic_memories "
                    "WHERE memory_id=?",
                    (memory_id,),
                ).fetchone()
                return MemoryRecord(
                    stored[0],
                    MemoryType(stored[1]),
                    stored[2],
                    MemoryVisibility(stored[3]),
                    stored[4],
                    stored[5],
                    stored[6],
                    datetime.fromisoformat(stored[7]),
                    stored[8],
                    MemoryStatus(stored[9]),
                )
            conn.execute(
                "UPDATE synthetic_memories SET status=?, verified_at=?, revision=revision+1 WHERE memory_id=?",
                (status.value, timestamp.isoformat(timespec="microseconds"), memory_id),
            )
            conn.execute(
                "INSERT INTO synthetic_memory_events(event_id, memory_id, event_type, payload_digest, created_at) "
                "VALUES(?, ?, 'VERIFIED', ?, ?)",
                (event_id, memory_id, digest, timestamp.isoformat(timespec="microseconds")),
            )
            conn.commit()
        with closing(self._connect()) as conn:
            stored = conn.execute(
                "SELECT memory_id, memory_type, owner_agent, visibility, content, source_digest, "
                "experiment_digest, created_at, confidence, status FROM synthetic_memories "
                "WHERE memory_id=?",
                (memory_id,),
            ).fetchone()
        return MemoryRecord(
            stored[0],
            MemoryType(stored[1]),
            stored[2],
            MemoryVisibility(stored[3]),
            stored[4],
            stored[5],
            stored[6],
            datetime.fromisoformat(stored[7]),
            stored[8],
            MemoryStatus(stored[9]),
        )

    def invalidate(
        self, memory_id: str, *, reason_digest: str, at: datetime, event_id: str
    ) -> None:
        _id(memory_id, "memory ID")
        _id(event_id, "event ID")
        _digest(reason_digest)
        timestamp = _utc(at, "invalidation time")
        payload = {
            "reason_digest": reason_digest,
            "at": timestamp.isoformat(timespec="microseconds"),
        }
        digest = sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT created_at, status, invalidated_at, verified_at FROM synthetic_memories WHERE memory_id=?",
                (memory_id,),
            ).fetchone()
            if row is None:
                raise KeyError(memory_id)
            if timestamp.isoformat(timespec="microseconds") < row[0]:
                raise MemoryRejected("invalidation cannot precede memory creation")
            prior = conn.execute(
                "SELECT payload_digest, memory_id FROM synthetic_memory_events WHERE event_id=?",
                (event_id,),
            ).fetchone()
            if prior is not None:
                if prior != (digest, memory_id):
                    raise MemoryRejected("memory event ID conflict")
                conn.rollback()
                return
            if row[1] == MemoryStatus.INVALID.value:
                raise MemoryRejected("memory already invalidated")
            if row[3] is not None and timestamp.isoformat(timespec="microseconds") < row[3]:
                raise MemoryRejected("invalidation cannot precede verification")
            conn.execute(
                "UPDATE synthetic_memories SET status='INVALID', invalidated_at=?, "
                "revision=revision+1 WHERE memory_id=?",
                (timestamp.isoformat(timespec="microseconds"), memory_id),
            )
            conn.execute(
                "INSERT INTO synthetic_memory_events(event_id, memory_id, event_type, payload_digest, created_at) "
                "VALUES(?, ?, 'INVALIDATED', ?, ?)",
                (event_id, memory_id, digest, timestamp.isoformat(timespec="microseconds")),
            )
            conn.commit()

    def get(self, memory_id: str, *, actor: str, as_of: datetime) -> MemoryRecord:
        _id(memory_id, "memory ID")
        _id(actor, "actor")
        timestamp = _utc(as_of, "as_of")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT memory_id, memory_type, owner_agent, visibility, content, source_digest, "
                "experiment_digest, created_at, confidence, status, verified_at, invalidated_at "
                "FROM synthetic_memories WHERE memory_id=? AND created_at<=?",
                (memory_id, timestamp.isoformat(timespec="microseconds")),
            ).fetchone()
        if row is None:
            raise KeyError(memory_id)
        visibility = MemoryVisibility(row[3])
        if visibility is MemoryVisibility.PRIVATE and actor != row[2]:
            raise MemoryRejected("private agent memory access denied")
        if visibility is MemoryVisibility.RESTRICTED and actor != "A06":
            raise MemoryRejected("restricted audit memory access denied")
        effective_status = row[9]
        if row[9] == MemoryStatus.INVALID.value:
            if row[11] is None:
                raise MemoryRejected("invalid memory lacks an invalidation timestamp")
            if timestamp.isoformat(timespec="microseconds") < row[11]:
                effective_status = MemoryStatus.VALID.value
        # Reconstruct the review decision at the cutoff, not INVALID's assumed prior state.
        if row[9] == MemoryStatus.INVALID.value and effective_status == MemoryStatus.VALID.value:
            with closing(self._connect()) as conn:
                review = conn.execute(
                    "SELECT payload_digest, created_at FROM synthetic_memory_events "
                    "WHERE memory_id=? AND event_type='VERIFIED' AND created_at<=? "
                    "ORDER BY created_at DESC, sequence DESC LIMIT 1",
                    (memory_id, timestamp.isoformat(timespec="microseconds")),
                ).fetchone()
            if review is None:
                raise MemoryRejected("memory verification is unavailable at this time")
            expected = sha256(
                json.dumps(
                    {
                        "status": "VALID",
                        "reviewer": "A06",
                        "verified_at": review[1],
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            if review[0] != expected:
                raise MemoryRejected("only verified valid memories can be retrieved")
        elif effective_status != MemoryStatus.VALID.value:
            raise MemoryRejected("only verified valid memories can be retrieved")
        elif row[10] is None or row[10] > timestamp.isoformat(timespec="microseconds"):
            raise MemoryRejected("memory verification is unavailable at this time")
        return MemoryRecord(
            row[0],
            MemoryType(row[1]),
            row[2],
            visibility,
            row[4],
            row[5],
            row[6],
            datetime.fromisoformat(row[7]),
            row[8],
            MemoryStatus(effective_status),
        )

    def private_experiment_created_at(
        self, memory_id: str, *, actor: str, source_digest: str, as_of: datetime
    ) -> datetime:
        """Exact private archive handoff, not a verified-memory search or promotion."""
        _id(memory_id, "memory ID")
        _id(actor, "actor")
        _digest(source_digest)
        timestamp = _utc(as_of, "as_of")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT owner_agent, visibility, memory_type, status, content, source_digest, created_at "
                "FROM synthetic_memories WHERE memory_id=?",
                (memory_id,),
            ).fetchone()
        if (
            row is None
            or row[:3] != (actor, "PRIVATE", "EXPERIMENT")
            or row[3] not in ("PENDING", "VALID")
            or row[5] != source_digest
            or sha256(row[4].encode()).hexdigest() != source_digest
            or row[6] > timestamp.isoformat(timespec="microseconds")
        ):
            raise MemoryRejected("private experiment feedback unavailable or invalid")
        return datetime.fromisoformat(row[6])

    def list_visible(
        self, *, actor: str, as_of: datetime, memory_type: MemoryType | None = None
    ) -> tuple[MemoryRecord, ...]:
        _id(actor, "actor")
        timestamp = _utc(as_of, "as_of")
        with closing(self._connect()) as conn:
            ids = conn.execute(
                "SELECT memory_id FROM synthetic_memories WHERE created_at<=? ORDER BY created_at, memory_id",
                (timestamp.isoformat(timespec="microseconds"),),
            ).fetchall()
        visible = []
        for (memory_id,) in ids:
            try:
                item = self.get(memory_id, actor=actor, as_of=timestamp)
            except MemoryRejected:
                continue
            if memory_type is None or item.memory_type is memory_type:
                visible.append(item)
        return tuple(visible)

    def search_visible(
        self,
        *,
        actor: str,
        as_of: datetime,
        query: str,
        memory_type: MemoryType | None = None,
        limit: int = 50,
        visibility: MemoryVisibility | None = None,
    ) -> tuple[MemoryRecord, ...]:
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise MemoryRejected("search query must be 1 to 200 characters")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise MemoryRejected("search limit must be between 1 and 500")
        if memory_type is not None and type(memory_type) is not MemoryType:
            raise MemoryRejected("typed memory class required")
        if visibility is not None and type(visibility) is not MemoryVisibility:
            raise MemoryRejected("typed memory visibility required")
        needle = query.strip().casefold()
        records = self.list_visible(actor=actor, as_of=as_of, memory_type=memory_type)
        return tuple(
            record
            for record in records
            if (visibility is None or record.visibility is visibility)
            and (needle in record.content.casefold() or needle in record.memory_id.casefold())
        )[:limit]
