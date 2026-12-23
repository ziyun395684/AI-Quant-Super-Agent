"""Persist synthetic knowledge dependencies with point-in-time invalidation."""

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from graphlib import TopologicalSorter
from hashlib import sha256
from pathlib import Path


class LineageConflict(ValueError):
    """The synthetic record or its upstream dependencies cannot be verified."""


def _ref(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ValueError("invalid synthetic lineage identifier")


def _time(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware lineage time required")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


class SyntheticKnowledgeLineage:
    def __init__(self, database: Path) -> None:
        self._database = database
        with closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS synthetic_knowledge_nodes (
                    id TEXT PRIMARY KEY NOT NULL, available_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_knowledge_edges (
                    node TEXT NOT NULL REFERENCES synthetic_knowledge_nodes(id),
                    source TEXT NOT NULL REFERENCES synthetic_knowledge_nodes(id),
                    PRIMARY KEY (node, source), CHECK (node != source)
                );
                CREATE INDEX IF NOT EXISTS synthetic_knowledge_dependents
                    ON synthetic_knowledge_edges (source, node);
                CREATE TABLE IF NOT EXISTS synthetic_knowledge_invalidations (
                    node TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_knowledge_nodes(id),
                    invalidated_at TEXT NOT NULL, reason_ref TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synthetic_knowledge_expiries (
                    node TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_knowledge_nodes(id),
                    expires_at TEXT NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def register(self, node: str, sources: tuple[str, ...], *, available_at: datetime) -> None:
        _ref(node)
        timestamp = _time(available_at)
        if type(sources) is not tuple or len(sources) > 64:
            raise ValueError("bounded synthetic dependency tuple required")
        for source in sources:
            _ref(source)
        if node in sources or len(sources) != len(set(sources)):
            raise LineageConflict("self-reference or duplicate source")
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _register(conn, node, sources, timestamp)

    def invalidate(self, node: str, reason_ref: str, *, at: datetime) -> None:
        _ref(node)
        _ref(reason_ref)
        timestamp = _time(at)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if self._availability(conn, node) > timestamp:
                raise LineageConflict("invalidation precedes source availability")
            conn.execute(
                "INSERT INTO synthetic_knowledge_invalidations VALUES (?, ?, ?) "
                "ON CONFLICT (node) DO NOTHING",
                (node, timestamp, reason_ref),
            )
            existing = conn.execute(
                "SELECT invalidated_at, reason_ref FROM synthetic_knowledge_invalidations WHERE node = ?",
                (node,),
            ).fetchone()
            if existing != (timestamp, reason_ref):
                raise LineageConflict("existing invalidation differs")
            _block_dependents(conn, node, reason_ref, timestamp)

    def reusable(self, node: str, *, as_of: datetime) -> bool:
        _ref(node)
        timestamp = _time(as_of)
        with closing(self._connect()) as conn:
            return _reusable(conn, node, timestamp)

    def affected(self, node: str, *, as_of: datetime) -> tuple[str, ...]:
        """Find the recorded invalidation's visible downstream dependents."""
        _ref(node)
        timestamp = _time(as_of)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                WITH RECURSIVE downstream(id) AS (
                    SELECT node FROM synthetic_knowledge_invalidations
                    WHERE node = ? AND invalidated_at <= ?
                    UNION
                    SELECT edge.node FROM synthetic_knowledge_edges AS edge
                    JOIN downstream ON downstream.id = edge.source
                )
                SELECT downstream.id FROM downstream JOIN synthetic_knowledge_nodes AS nodes
                ON nodes.id = downstream.id WHERE downstream.id != ? AND nodes.available_at <= ?
                ORDER BY downstream.id
                """,
                (node, timestamp, node, timestamp),
            ).fetchall()
        return tuple(row[0] for row in rows)

    @staticmethod
    def _availability(conn: sqlite3.Connection, node: str) -> str:
        found = conn.execute(
            "SELECT available_at FROM synthetic_knowledge_nodes WHERE id = ?", (node,)
        ).fetchone()
        if found is None:
            raise LineageConflict("unknown synthetic dependency")
        return found[0]


def _register(
    conn: sqlite3.Connection,
    node: str,
    sources: tuple[str, ...],
    timestamp: str,
    *,
    existing_only: bool = False,
) -> None:
    exists = conn.execute(
        "SELECT available_at FROM synthetic_knowledge_nodes WHERE id = ?", (node,)
    ).fetchone()
    if exists is not None:
        previous = conn.execute(
            "SELECT source FROM synthetic_knowledge_edges WHERE node = ? ORDER BY source",
            (node,),
        ).fetchall()
        if exists[0] != timestamp or tuple(row[0] for row in previous) != tuple(sorted(sources)):
            raise LineageConflict("existing synthetic lineage differs")
        return
    if existing_only:
        raise LineageConflict("missing recorded synthetic lineage")
    for source in sources:
        if SyntheticKnowledgeLineage._availability(conn, source) > timestamp:
            raise LineageConflict("dependency was unavailable at the derived node's time")
        if not _reusable(conn, source, timestamp):
            raise LineageConflict("invalidated upstream dependency")
    conn.execute("INSERT INTO synthetic_knowledge_nodes VALUES (?, ?)", (node, timestamp))
    conn.executemany(
        "INSERT INTO synthetic_knowledge_edges VALUES (?, ?)",
        ((node, source) for source in sources),
    )


def _reusable(conn: sqlite3.Connection, node: str, timestamp: str) -> bool:
    row = conn.execute(
        """
        WITH RECURSIVE upstream(id) AS (
            SELECT id FROM synthetic_knowledge_nodes WHERE id = ? AND available_at <= ?
            UNION
            SELECT edge.source FROM synthetic_knowledge_edges AS edge
            JOIN upstream ON upstream.id = edge.node
        )
        SELECT EXISTS (SELECT 1 FROM upstream) AND NOT EXISTS (
            SELECT 1 FROM upstream JOIN synthetic_knowledge_invalidations AS invalid
            ON invalid.node = upstream.id WHERE invalid.invalidated_at <= ?
        ) AND NOT EXISTS (
            SELECT 1 FROM upstream JOIN synthetic_knowledge_expiries AS expiry
            ON expiry.node = upstream.id WHERE expiry.expires_at <= ?
        )
        """,
        (node, timestamp, timestamp, timestamp),
    ).fetchone()
    return bool(row[0])


def research_node(kind: str, key: str) -> str:
    """Namespace local queue identities within the synthetic graph."""
    return "SYNTH-" + kind + "-" + sha256(key.encode()).hexdigest()[:44].upper()


def _parent_nodes(memory_id: str, parents: tuple[str, ...]) -> tuple[str, ...]:
    if (
        type(parents) is not tuple
        or len(parents) > 64
        or any(type(key) is not str or not re.fullmatch(r"KM[0-9A-F]{30}", key) for key in parents)
        or memory_id in parents
        or len(set(parents)) != len(parents)
    ):
        raise LineageConflict("invalid origin dependencies")
    return tuple(research_node("M", key) for key in parents)


def register_origin(
    conn: sqlite3.Connection,
    memory_id: str,
    source: str,
    now: datetime,
    expires_at: datetime,
    parents: tuple[str, ...] = (),
    prior_round: str | None = None,
) -> None:
    if prior_round:
        parents = tuple(dict.fromkeys((*parents, "KM" + prior_round[:30].upper())))
    timestamp = _time(now)
    origin = research_node("S", source)
    _register(conn, origin, _parent_nodes(memory_id, parents), timestamp)
    _register(conn, research_node("M", memory_id), (origin,), timestamp)
    conn.execute(
        "INSERT INTO synthetic_knowledge_expiries VALUES (?,?)",
        (research_node("M", memory_id), _time(expires_at)),
    )


def origin_valid(
    conn: sqlite3.Connection,
    memory_id: str,
    now: datetime,
    source: str,
    *,
    historical: bool = False,
) -> bool:
    """Verify every live edge against the sealed archive, including shared ancestors.

    Unlike historical inspection via reusable(), a revocation is final for live
    consumption even when a caller supplies an earlier execution clock.
    """
    timestamp = _time(now)
    pending = [memory_id]
    private = set()
    graph = {}
    try:
        while pending:
            key = pending.pop()
            if key in graph:
                continue
            row = conn.execute(
                "SELECT content, experiment_digest, source_digest, created_at, status "
                "FROM synthetic_memories WHERE memory_id=?",
                (key,),
            ).fetchone()
            if not row or sha256(row[0].encode()).hexdigest() != row[1]:
                return False
            data = json.loads(row[0])
            if (
                data["memory_id"] != key
                or data["source"] != row[2]
                or (key == memory_id and source != row[2])
                or (
                    key != memory_id
                    and row[4] != "VALID"
                    and not (key in private and row[4] == "PENDING")
                )
                or row[3] > timestamp
                or type(data["parents"]) is not list
            ):
                return False
            parents = tuple(data["parents"])
            # A predecessor is only a same-chain fact. It never grants a shared read.
            if previous := data.get("prior_round"):
                predecessor = "KM" + previous[:30].upper()
                private.add(predecessor)
                parents = tuple(dict.fromkeys((*parents, predecessor)))
            node, origin = research_node("M", key), research_node("S", row[2])
            _register(conn, node, (origin,), row[3], existing_only=True)
            _register(conn, origin, _parent_nodes(key, parents), row[3], existing_only=True)
            expiry = conn.execute(
                "SELECT expires_at FROM synthetic_knowledge_expiries WHERE node=?", (node,)
            ).fetchone()
            if not expiry or expiry[0] != data["expires_at"]:
                return False
            if expiry[0] <= timestamp:
                # Do not let malformed-data handling catch a failed propagation.
                break
            for revoked, at, reason in conn.execute(
                "SELECT node,invalidated_at,reason_ref FROM synthetic_knowledge_invalidations "
                "WHERE node IN (?,?)",
                (origin, node),
            ):
                # A read before the sealed cutoff is historical. Never grant a new
                # derivation or queue operation, or override an explicit revocation.
                if not (
                    historical
                    and revoked == node
                    and timestamp < at == expiry[0]
                    and reason == research_node("R", "EXPIRED")
                ):
                    return False
            graph[key] = parents
            pending.extend(parents)
        else:
            # A repeated ancestor in a diamond is legal. A back edge is not.
            TopologicalSorter(graph).prepare()
            return True
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    invalidate_node(conn, node, "EXPIRED", datetime.fromisoformat(expiry[0]))
    return False


def has_recorded_expiry(conn: sqlite3.Connection, memory_id: str, now: datetime) -> bool:
    """Has live selection recorded a verified cutoff on this exact dependency chain?"""
    if type(memory_id) is not str or not re.fullmatch(r"KM[0-9A-F]{30}", memory_id):
        return False
    return (
        conn.execute(
            """
        WITH RECURSIVE upstream(id) AS (
            SELECT ?
            UNION SELECT e.source FROM synthetic_knowledge_edges e JOIN upstream ON e.node=upstream.id
        )
        SELECT 1 FROM synthetic_knowledge_expiries x
        JOIN synthetic_knowledge_invalidations i ON i.node=x.node
        WHERE x.node IN upstream AND i.invalidated_at=x.expires_at
          AND i.reason_ref=? AND x.expires_at<=? LIMIT 1
        """,
            (research_node("M", memory_id), research_node("R", "EXPIRED"), _time(now)),
        ).fetchone()
        is not None
    )


def propagate_invalidation(
    conn: sqlite3.Connection, memory_id: str, reason: str, now: datetime
) -> None:
    """Run in the same transaction as the memory transition."""
    invalidate_node(conn, research_node("M", memory_id), reason, now)


def invalidate_node(conn: sqlite3.Connection, node: str, reason: str, now: datetime) -> None:
    timestamp = _time(now)
    if SyntheticKnowledgeLineage._availability(conn, node) > timestamp:
        raise LineageConflict("invalidation precedes source availability")
    lookup = "SELECT invalidated_at,reason_ref FROM synthetic_knowledge_invalidations WHERE node=?"
    previous = conn.execute(lookup, (node,)).fetchone()
    if previous is None:
        expected = (timestamp, research_node("R", reason))
        conn.execute(
            "INSERT INTO synthetic_knowledge_invalidations VALUES(?, ?, ?)", (node, *expected)
        )
        if conn.execute(lookup, (node,)).fetchone() != expected:
            raise LineageConflict("missing knowledge invalidation")
    _block_dependents(conn, node, reason, timestamp)


def _block_dependents(conn: sqlite3.Connection, node: str, reason: str, timestamp: str) -> None:
    # T33 packages live in the same graph as reviewed memories. Include the
    # attached research store when the audit authority owns the transaction.
    if conn.execute(
        "SELECT 1 FROM pragma_table_list WHERE name='stock_packages' "
        "AND schema IN ('main','research') AND type='table'"
    ).fetchone():
        pending = conn.execute(
            """
            WITH RECURSIVE affected(id) AS (
                SELECT ?
                UNION SELECT e.node FROM synthetic_knowledge_edges e JOIN affected ON e.source=affected.id
            )
            SELECT package_id FROM stock_packages WHERE node IN affected AND invalidated_at IS NULL
        """,
            (node,),
        ).fetchall()
        for (key,) in pending:
            changed = conn.execute(
                "UPDATE stock_packages SET invalidated_at=?,reason=? "
                "WHERE package_id=? AND invalidated_at IS NULL",
                (timestamp, reason, key),
            )
            if changed.rowcount != 1 or conn.execute(
                "SELECT invalidated_at,reason FROM stock_packages WHERE package_id=?", (key,)
            ).fetchone() != (timestamp, reason):
                raise LineageConflict("missing capability invalidation")
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_candidates'"
    ).fetchone() or (
        # A06 can revoke through an attached, host-bound research database.
        conn.execute("SELECT 1 FROM pragma_database_list WHERE name='research'").fetchone()
        and conn.execute(
            "SELECT 1 FROM main.synthetic_review_scope "
            "JOIN research.synthetic_veto_scope USING(identity) "
            "CROSS JOIN research.sqlite_master WHERE type='table' AND name='research_candidates'"
        ).fetchone()
    ):
        candidates = conn.execute(
            """
            WITH RECURSIVE affected(id) AS (
                SELECT ?
                UNION SELECT e.node FROM synthetic_knowledge_edges e JOIN affected ON e.source=affected.id
            )
            SELECT candidate_id,blocked_at FROM research_candidates WHERE node IN affected
            """,
            (node,),
        ).fetchall()
        for candidate, blocked_at in candidates:
            tasks = conn.execute(
                "SELECT task_id FROM research_queue WHERE candidate_id=? "
                "AND status IN ('PENDING','CLAIMED','EXECUTING')",
                (candidate,),
            ).fetchall()
            if blocked_at is None:
                conn.execute(
                    "UPDATE research_candidates SET blocked_at=?,reason=? WHERE candidate_id=?",
                    (timestamp, reason, candidate),
                )
                if conn.execute(
                    "SELECT blocked_at,reason FROM research_candidates WHERE candidate_id=?",
                    (candidate,),
                ).fetchone() != (timestamp, reason):
                    raise LineageConflict("missing candidate invalidation")
            for (task,) in tasks:
                conn.execute(
                    "UPDATE research_queue SET status='BLOCKED',updated_at=? WHERE task_id=?",
                    (timestamp, task),
                )
                if conn.execute(
                    "SELECT status,updated_at FROM research_queue WHERE task_id=?", (task,)
                ).fetchone() != ("BLOCKED", timestamp):
                    raise LineageConflict("missing queue invalidation")
