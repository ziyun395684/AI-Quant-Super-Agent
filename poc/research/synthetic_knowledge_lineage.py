"""Persist synthetic knowledge dependencies with point-in-time invalidation."""

import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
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
            exists = conn.execute(
                "SELECT available_at FROM synthetic_knowledge_nodes WHERE id = ?", (node,)
            ).fetchone()
            if exists is not None:
                previous = conn.execute(
                    "SELECT source FROM synthetic_knowledge_edges WHERE node = ? ORDER BY source",
                    (node,),
                ).fetchall()
                if exists != (timestamp,) or tuple(row[0] for row in previous) != tuple(
                    sorted(sources)
                ):
                    raise LineageConflict("existing synthetic lineage differs")
                return
            for source in sources:
                if self._availability(conn, source) > timestamp:
                    raise LineageConflict("dependency was unavailable at the derived node's time")
            conn.execute("INSERT INTO synthetic_knowledge_nodes VALUES (?, ?)", (node, timestamp))
            conn.executemany(
                "INSERT INTO synthetic_knowledge_edges VALUES (?, ?)",
                ((node, source) for source in sources),
            )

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

    def reusable(self, node: str, *, as_of: datetime) -> bool:
        _ref(node)
        timestamp = _time(as_of)
        with closing(self._connect()) as conn:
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
                )
                """,
                (node, timestamp, timestamp),
            ).fetchone()
        return bool(row[0])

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
