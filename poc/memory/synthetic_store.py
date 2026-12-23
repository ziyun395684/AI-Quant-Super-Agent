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

from poc.research.synthetic_knowledge_lineage import (
    SyntheticKnowledgeLineage,
    origin_valid,
    propagate_invalidation,
    register_origin,
)

_ROLES = frozenset(f"A0{i}" for i in range(10))
_DASHBOARD_READER = "HUMAN-LOCAL"


def _single_clock(memory_id: str) -> None:
    if re.fullmatch(r"KM[0-9A-F]{30}", memory_id):
        raise MemoryRejected("reviewed memory requires both clocks")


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


def _creation_digest(
    memory_id,
    kind,
    owner,
    visibility,
    content_digest,
    source,
    experiment_digest,
    created_at,
    confidence,
):
    payload = {
        "memory_id": memory_id,
        "memory_type": kind,
        "owner_agent": owner,
        "visibility": visibility,
        "content_digest": content_digest,
        "source_digest": source,
        "experiment_digest": experiment_digest,
        "created_at": created_at,
        "confidence": float(confidence),
        "status": MemoryStatus.PENDING.value,
    }
    return _hash(json.dumps(payload, sort_keys=True, separators=(",", ":")))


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

            # Legacy co-located reviews can predate the first memory or queue.
            # Bind and project that history before accepting the first source.
            local_reviews = conn.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='synthetic_reviews'"
            ).fetchone()
        if local_reviews:
            from poc.audit.synthetic_review import SyntheticReviewLedger

            SyntheticReviewLedger(database, research_database=database)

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
        digest = _creation_digest(
            memory_id,
            memory_type.value,
            owner_agent,
            visibility.value,
            _hash(content),
            source_digest,
            experiment_digest,
            _stamp(timestamp),
            confidence,
        )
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
            if (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_veto_subjects'"
                ).fetchone()
                and conn.execute(
                    "SELECT 1 FROM synthetic_veto_subjects WHERE subject IN (?,?)",
                    (source_digest, experiment_digest),
                ).fetchone()
            ):
                raise MemoryRejected("audit veto prevents reusing this source")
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
        _single_clock(memory_id)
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
        _single_clock(memory_id)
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
        _single_clock(memory_id)
        if actor not in _ROLES and actor != _DASHBOARD_READER:
            raise MemoryRejected("unassigned role")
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
        if actor == _DASHBOARD_READER and visibility is not MemoryVisibility.SHARED:
            raise MemoryRejected("dashboard can only read shared memories")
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
        _single_clock(memory_id)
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


_RESEARCH = {"COST", "SAMPLE", "SIGNAL", "EXECUTION", "REGIME", "NO_FILL", "SUCCESS"}
_ARCHIVE = {
    "CANCELLED",
    "INTERRUPTED",
    "INFRASTRUCTURE",
    "BUDGET",
    "A09_REJECTED",
    "RISK_REJECTED",
    "NO_OPPORTUNITY",
    "STRATEGY_REJECTED",
}
_CAUSES = {
    MemoryType.EXPERIMENT: _RESEARCH | _ARCHIVE,
    MemoryType.STRATEGY: _RESEARCH,
    MemoryType.MARKET: _RESEARCH,
    MemoryType.WORK: {"CHECKPOINT"},
    MemoryType.ENGINEERING: {"INFRASTRUCTURE"},
    MemoryType.HUMAN_DECISION: {"RESTRICTION", "APPROVAL"},
}


def _stamp(value: datetime) -> str:
    return _utc(value, "memory clock").isoformat(timespec="microseconds")


def _bounded(value: str, limit: int = 160) -> str:
    if type(value) is not str or not value.strip() or not value.isprintable() or len(value) > limit:
        raise MemoryRejected("bounded printable summary value required")
    return value


def _hash(value: str) -> str:
    return sha256(value.encode()).hexdigest()


class ReviewedMemory:
    """A09 summaries in the existing synthetic store. Only A06 can release research."""

    def __init__(self, database: Path) -> None:
        self.database = database
        self.store = SyntheticMemoryStore(database)
        SyntheticKnowledgeLineage(database)
        with closing(self.store._connect()) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS reviewed_memory_decisions ("
                "memory_id TEXT, actor TEXT, scope TEXT, research_at TEXT, evaluated_at TEXT, reason TEXT)"
            )

    def publish(
        self,
        *,
        source: str,
        kind: MemoryType,
        scope: str,
        topic: str,
        cause: str,
        start: datetime,
        end: datetime,
        visible_at: datetime,
        now: datetime,
        expires_at: datetime,
        counterexample: str,
        retest: str,
        versions: tuple[str, ...],
        owner: str = "A09",
        readers: tuple[str, ...] = ("A00",),
        domain: str = "LAB_OFFLINE",
        consumed_oos: bool = False,
        cost: int = 0,
        market: str = "STOCK",
        prohibited: str = "DO_NOT_REUSE_WINDOW",
        regime: str | None = None,
        logic: str | None = None,
        parents: tuple[str, ...] = (),
        parent_cutoff: datetime | None = None,
        prior_round: str | None = None,
    ) -> str:
        _digest(source)
        if owner != "A09" or domain != "LAB_OFFLINE" or market != "STOCK":
            raise MemoryRejected("A09 offline stock archive required")
        if type(kind) is not MemoryType or _bounded(cause) not in _CAUSES[kind]:
            raise MemoryRejected("incompatible memory cause")
        if kind in (MemoryType.MARKET, MemoryType.STRATEGY) and not regime:
            raise MemoryRejected("market regime required")
        if kind is MemoryType.STRATEGY and not logic:
            raise MemoryRejected("strategy logic required")
        if type(consumed_oos) is not bool or type(cost) is not int or not 0 <= cost < 2**63:
            raise MemoryRejected("invalid OOS or cost metadata")
        if (
            type(readers) is not tuple
            or len(readers) > 10
            or any(_bounded(x) not in _ROLES for x in readers)
        ):
            raise MemoryRejected("invalid readers")
        if type(versions) is not tuple or not 1 <= len(versions) <= 8:
            raise MemoryRejected("dependency versions required")
        if not _stamp(start) <= _stamp(end) <= _stamp(visible_at) or _stamp(now) >= _stamp(
            expires_at
        ):
            raise MemoryRejected("invalid memory interval")
        key = "KM" + source[:30].upper()
        cutoff = _stamp(start if parent_cutoff is None else parent_cutoff)
        if prior_round is not None:
            _digest(prior_round)
        if (
            type(parents) is not tuple
            or len(parents) > 64
            or any(type(p) is not str or not re.fullmatch(r"KM[0-9A-F]{30}", p) for p in parents)
            or len(set(parents)) != len(parents)
            or key in parents
            or ((parents or prior_round) and not _stamp(start) <= cutoff <= _stamp(end))
        ):
            raise MemoryRejected("invalid parent references or cutoff")
        data = {
            "memory_id": key,
            "source": source,
            "kind": kind.value,
            "owner": owner,
            "market": market,
            "regime": _bounded(regime) if regime is not None else None,
            "logic": _bounded(logic) if logic is not None else None,
            "scope": _bounded(scope),
            "topic": _bounded(topic),
            "cause": cause,
            "start": _stamp(start),
            "end": _stamp(end),
            "visible_at": _stamp(visible_at),
            "expires_at": _stamp(expires_at),
            "counterexample": _bounded(counterexample),
            "retest": _bounded(retest),
            "versions": [_bounded(v, 128) for v in versions],
            "prohibited": _bounded(prohibited),
            "consumed_oos": consumed_oos,
            "cost": cost,
            "readers": sorted(set(readers)) if cause in _RESEARCH else [],
            "parents": list(parents) if cause in _RESEARCH else [],
            "parent_cutoff": cutoff if parents or prior_round else None,
            "prior_round": prior_round if cause in _RESEARCH else None,
            # An interruption remains auditable even when an input has been revoked.
            "attempted_parents": list(parents) if cause not in _RESEARCH else [],
        }
        content = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT 1 FROM synthetic_memories WHERE memory_id=?",
                (key,),
            ).fetchone()
            if prior:
                old = self._record(conn, key)[0]
                # A retry must not renew the original lease.
                if old != dict(data, expires_at=old["expires_at"]):
                    raise MemoryRejected("conflicting source")
                return key
            if data["prior_round"]:
                prior_key = "KM" + prior_round[:30].upper()
                prior, _, published, _, state = self._record(conn, prior_key)
                if (
                    state not in ("PENDING", "VALID")
                    or prior["scope"] != scope
                    or prior["source"] != prior_round
                    or prior["kind"] != "EXPERIMENT"
                    or prior["visible_at"] >= cutoff
                    or not self._usable_origin(conn, prior, published, now)
                ):
                    raise MemoryRejected("invalid predecessor round")
            for parent in data["parents"]:
                self.require(
                    parent,
                    actor="A00",
                    scope=scope,
                    research_at=datetime.fromisoformat(cutoff),
                    now=now,
                    connection=conn,
                )
            self.store.add(
                key,
                kind,
                owner,
                MemoryVisibility.PRIVATE,
                content,
                source,
                experiment_digest=_hash(content),
                created_at=now,
                confidence=0.5,
                event_id="CP" + key[2:],
                connection=conn,
            )
            register_origin(
                conn,
                key,
                source,
                now,
                expires_at,
                parents=tuple(data["parents"]),
                prior_round=data["prior_round"],
            )
        return key

    @staticmethod
    def _record(conn: sqlite3.Connection, key: str) -> tuple:
        if type(key) is not str or not re.fullmatch(r"KM[0-9A-F]{30}", key):
            raise MemoryRejected("invalid reviewed memory identifier")
        row = conn.execute(
            "SELECT content, experiment_digest, source_digest, created_at, verified_at, status, memory_type, owner_agent "
            "FROM synthetic_memories WHERE memory_id=? AND visibility='PRIVATE' AND confidence=0.5",
            (key,),
        ).fetchone()
        if not row or _hash(row[0]) != row[1]:
            raise MemoryRejected("missing or corrupt memory")
        expected = _creation_digest(
            key, row[6], row[7], "PRIVATE", row[1], row[2], row[1], row[3], 0.5
        )
        if not conn.execute(
            "SELECT 1 FROM synthetic_memory_events WHERE memory_id=? AND event_type='CREATED' "
            "AND created_at=? AND payload_digest=?",
            (key, row[3], expected),
        ).fetchone():
            raise MemoryRejected("creation evidence changed")
        data = json.loads(row[0])
        if (
            key != data["memory_id"]
            or row[2] != data["source"]
            or row[6] != data["kind"]
            or row[7] != "A09"
        ):
            raise MemoryRejected("memory binding changed")
        if row[5] == "VALID" and (
            not row[4]
            or not conn.execute(
                "SELECT 1 FROM synthetic_memory_events WHERE memory_id=? AND event_type='A06_REVIEW' "
                "AND created_at=? AND payload_digest=?",
                (key, row[4], _hash(row[1] + row[3] + row[4])),
            ).fetchone()
        ):
            raise MemoryRejected("review evidence changed")
        return data, row[1], row[3], row[4], row[5]

    def _usable_origin(self, conn, data, created, now, *, historical=False):
        """Recheck each ancestor's original A00 authorization as well as live graph state."""
        if not origin_valid(conn, data["memory_id"], now, data["source"], historical=historical):
            return False
        stack = [(data, created)]
        checked = {}
        while stack:
            child, used_at = stack.pop()
            cutoff = child["parent_cutoff"]
            if (child["parents"] or child.get("prior_round")) and (
                not cutoff or not child["start"] <= cutoff <= child["end"]
            ):
                return False
            if previous := child.get("prior_round"):
                prior_key = "KM" + previous[:30].upper()
                if prior_key not in checked:
                    try:
                        checked[prior_key] = self._record(conn, prior_key)
                    except MemoryRejected:
                        return False
                    stack.append((checked[prior_key][0], checked[prior_key][2]))
                prior, _, published, _, state = checked[prior_key]
                if (
                    state not in ("PENDING", "VALID")
                    or prior["kind"] != "EXPERIMENT"
                    or prior["source"] != previous
                    or prior["scope"] != child["scope"]
                    or not published <= used_at < prior["expires_at"]
                    or prior["visible_at"] >= cutoff
                ):
                    return False
            for key in child["parents"]:
                if key not in checked:
                    try:
                        checked[key] = self._record(conn, key)
                    except MemoryRejected:
                        return False
                    stack.append((checked[key][0], checked[key][2]))
                parent, _, published, approved, status = checked[key]
                if (
                    status != "VALID"
                    or "A00" not in parent["readers"]
                    or parent["scope"] != child["scope"]
                    or not published <= approved <= used_at < parent["expires_at"]
                    or cutoff < parent["visible_at"]
                    or (parent["consumed_oos"] and cutoff <= parent["end"])
                ):
                    return False
        return True

    def private_fact(
        self,
        memory_id: str,
        *,
        actor: str,
        scope: str,
        source: str,
        research_at: datetime,
        now: datetime,
        checkpoint: str | None = None,
        domain: str = "LAB_OFFLINE",
    ) -> dict:
        """Original-chain receipt only. Raw work context and approvals never enter the receipt."""
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN")
            data, _, created, _, status = self._record(conn, memory_id)
            if (
                domain != "LAB_OFFLINE"
                or actor != data["owner"]
                or scope != data["scope"]
                or source != data["source"]
                or status not in ("PENDING", "VALID")
                or not created <= _stamp(now) < data["expires_at"]
                or _stamp(research_at) < data["visible_at"]
                or (data["consumed_oos"] and _stamp(research_at) <= data["end"])
                or (data["kind"] == MemoryType.WORK and checkpoint != data["topic"])
                or not self._usable_origin(conn, data, created, now)
            ):
                raise MemoryRejected("private fact unavailable")
            return {
                k: data[k]
                for k in ("memory_id", "source", "kind", "cause", "versions", "start", "end")
            }

    def approve(self, memory_id: str, *, reviewer: str = "A06", now: datetime) -> None:
        at = _stamp(now)
        if reviewer != "A06":
            raise MemoryRejected("independent A06 reviewer required")
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            data, digest, created, verified, status = self._record(conn, memory_id)
            if (
                not data["readers"]
                or data["cause"] not in _RESEARCH
                or status not in ("PENDING", "VALID")
                or not (verified or created) <= at < data["expires_at"]
                or not self._usable_origin(conn, data, created, now)
            ):
                raise MemoryRejected("not eligible for review")
            if status == "VALID":
                return
            conn.execute(
                "UPDATE synthetic_memories SET status='VALID',verified_at=?,revision=revision+1 WHERE memory_id=?",
                (at, memory_id),
            )
            conn.execute(
                "INSERT INTO synthetic_memory_events(event_id,memory_id,event_type,payload_digest,created_at) "
                "VALUES(?,?,'A06_REVIEW',?,?)",
                ("AP" + memory_id[2:], memory_id, _hash(digest + created + at), at),
            )

    def invalidate(self, memory_id: str, *, reason: str, now: datetime) -> None:
        at = _stamp(now)
        _bounded(reason, 64)
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _, _, created, verified, status = self._record(conn, memory_id)
            if at < (verified or created):
                raise MemoryRejected("invalidation before creation or review")
            if status == "INVALID":
                return
            conn.execute(
                "UPDATE synthetic_memories SET status='INVALID',invalidated_at=?,revision=revision+1 WHERE memory_id=?",
                (at, memory_id),
            )
            conn.execute(
                "INSERT INTO synthetic_memory_events(event_id,memory_id,event_type,payload_digest,created_at) "
                "VALUES(?,?,'INVALIDATED',?,?)",
                ("IP" + memory_id[2:], memory_id, _hash(reason), at),
            )
            propagate_invalidation(conn, memory_id, reason, now)

    def search(
        self,
        *,
        actor: str,
        scope: str,
        topic: str,
        research_at: datetime,
        now: datetime,
        limit: int = 3,
        domain: str = "LAB_OFFLINE",
    ) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 10:
            raise MemoryRejected("bounded limit required")
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            ids = [
                row[0]
                for row in conn.execute(
                    "SELECT memory_id FROM synthetic_memories WHERE length(memory_id)=32 AND substr(memory_id,1,2)='KM'"
                )
            ]
            return self._select(
                conn,
                ids,
                actor,
                scope,
                research_at,
                now,
                domain,
                _bounded(topic),
                limit,
                historical=True,
            )

    def require(
        self,
        memory_id: str,
        *,
        actor: str,
        scope: str,
        research_at: datetime,
        now: datetime,
        domain: str = "LAB_OFFLINE",
        connection: sqlite3.Connection | None = None,
    ) -> dict:
        if connection is not None:
            path = connection.execute(
                "SELECT file FROM pragma_database_list WHERE name='main'"
            ).fetchone()
            if (
                not connection.in_transaction
                or not path
                or not path[0]
                or not self.database.samefile(path[0])
            ):
                raise MemoryRejected("matching memory transaction required")
        with (
            closing(self.store._connect())
            if connection is None
            else nullcontext(connection) as conn
        ):
            if connection is None:
                conn.execute("BEGIN IMMEDIATE")
            result = self._select(
                conn,
                [_bounded(memory_id, 32)],
                actor,
                scope,
                research_at,
                now,
                domain,
                None,
                1,
                historical=connection is None,
            )
            if connection is None:
                conn.commit()
        if not result:
            raise MemoryRejected("memory unavailable")
        return result[0]

    def _select(
        self, conn, ids, actor, scope, research_at, now, domain, topic, limit, *, historical
    ):
        research, at = _stamp(research_at), _stamp(now)
        _bounded(actor, 32)
        _bounded(scope)
        decisions = {}
        eligible = []
        for key in ids:
            if domain != "LAB_OFFLINE":
                decisions[key] = "DOMAIN"
                continue
            try:
                data, _, created, verified, status = self._record(conn, key)
            except MemoryRejected:
                decisions[key] = "MISSING_OR_CORRUPT"
                continue
            if actor not in data["readers"]:
                decisions[key] = "ROLE"
            elif data["scope"] != scope:
                decisions[key] = "SCOPE"
            elif status != "VALID" or not verified or not created <= verified <= at:
                decisions[key] = "NOT_REVIEWED_OR_INVALID"
            elif at >= data["expires_at"]:
                propagate_invalidation(
                    conn, key, "EXPIRED", datetime.fromisoformat(data["expires_at"])
                )
                decisions[key] = "EXPIRED"
            elif research < data["visible_at"] or (
                data["consumed_oos"] and research <= data["end"]
            ):
                decisions[key] = "FUTURE_OR_REUSED_OOS"
            elif not self._usable_origin(conn, data, created, now, historical=historical):
                decisions[key] = "SOURCE_OR_REVIEW"
            elif topic is not None and data["topic"] != topic:
                decisions[key] = "UNRELATED"
            else:
                del data["readers"]
                eligible.append(data)
        eligible.sort(key=lambda item: (item["cost"], item["memory_id"]))
        eligible.sort(key=lambda item: item["expires_at"], reverse=True)
        selected = []
        seen = set()
        for item in eligible:
            key = item["memory_id"]
            identity = (item["kind"], item["cause"], item["counterexample"], item["retest"])
            if identity in seen:
                decisions[key] = "DUPLICATE"
            elif len(selected) == limit:
                decisions[key] = "LIMIT"
            else:
                seen.add(identity)
                selected.append(item)
                decisions[key] = "SELECTED"
        conn.executemany(
            "INSERT INTO reviewed_memory_decisions VALUES(?,?,?,?,?,?)",
            ((key, actor, scope, research, at, reason) for key, reason in decisions.items()),
        )
        return selected
