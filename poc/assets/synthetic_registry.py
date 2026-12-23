"""Synthetic strategy asset registry with append-only lifecycle events.

This is a research-workflow fixture only. It never grants production qualification,
enables live trading, or treats a synthetic PASS as a real independent R approval.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.research.stock_evidence import stock_store


class AssetRejected(ValueError):
    """The requested asset transition is not supported."""


class AssetConflict(AssetRejected):
    """An immutable asset/event identity was reused with different content."""


class AssetState:
    CANDIDATE = "CANDIDATE"
    REVIEWED = "SYNTHETIC_REVIEWED"
    ARCHIVED = "ARCHIVED"
    INVALIDATED = "INVALIDATED"


def _id(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise AssetRejected("synthetic asset identifier required")


def _digest(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise AssetRejected("SHA-256 digest required")


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise AssetRejected("timezone-aware event timestamp required")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class AssetSnapshot:
    asset_id: str
    candidate_digest: str
    code_digest: str
    state: str
    review_id: str | None
    review_digest: str | None
    invalidation_reason: str | None
    updated_at: datetime


class SyntheticAssetRegistry:
    """Append-only synthetic candidate lifecycle with review and invalidation binding."""

    def __init__(self, database: Path, reviews: SyntheticReviewLedger) -> None:
        reviews.bind_research(database)
        self._database = str(Path(database).resolve())
        self._reviews = reviews
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_assets ("
                "asset_id TEXT PRIMARY KEY, candidate_digest TEXT NOT NULL, code_digest TEXT NOT NULL, "
                "state TEXT NOT NULL, review_id TEXT, review_digest TEXT, "
                "invalidation_reason TEXT, updated_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_asset_events ("
                "sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, "
                "asset_id TEXT NOT NULL, event_type TEXT NOT NULL, payload BLOB NOT NULL, "
                "event_digest TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, "
                "FOREIGN KEY(asset_id) REFERENCES synthetic_assets(asset_id))"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @staticmethod
    def _append_event(
        conn: sqlite3.Connection,
        event_id: str,
        asset_id: str,
        event_type: str,
        payload: dict,
        now: datetime,
    ) -> None:
        _id(event_id)
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
        digest = sha256(body).hexdigest()
        prior = conn.execute(
            "SELECT asset_id, event_type, payload, event_digest FROM synthetic_asset_events WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if prior is not None:
            if prior != (asset_id, event_type, body, digest):
                raise AssetConflict("asset event ID already exists with different content")
            return
        written = conn.execute(
            "INSERT INTO synthetic_asset_events(event_id, asset_id, event_type, payload, event_digest, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (event_id, asset_id, event_type, body, digest, now.isoformat(timespec="microseconds")),
        )
        if written.rowcount != 1 or conn.execute(
            "SELECT asset_id,event_type,payload,event_digest FROM synthetic_asset_events WHERE event_id=?",
            (event_id,),
        ).fetchone() != (asset_id, event_type, body, digest):
            raise AssetConflict("asset event write incomplete")

    def register(
        self,
        asset_id: str,
        candidate_digest: str,
        code_digest: str,
        *,
        event_id: str,
        now: datetime,
    ) -> AssetSnapshot:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if stock_store(conn):
                raise AssetRejected("test stock scope is sealed")
            self._register_locked(conn, asset_id, candidate_digest, code_digest, event_id, now)
            conn.commit()
        return self.get(asset_id)

    def _register_locked(self, conn, asset_id, candidate_digest, code_digest, event_id, now):
        _id(asset_id)
        _digest(candidate_digest)
        _digest(code_digest)
        now = _utc(now)
        payload = {"candidate_digest": candidate_digest, "code_digest": code_digest}
        prior = conn.execute(
            "SELECT candidate_digest, code_digest FROM synthetic_assets WHERE asset_id=?",
            (asset_id,),
        ).fetchone()
        if prior is None:
            if conn.execute(
                "SELECT 1 FROM synthetic_veto_subjects WHERE subject IN (?, ?)",
                (asset_id, candidate_digest),
            ).fetchone():
                raise AssetRejected("cannot register an asset with an audit veto")
            conn.execute(
                "INSERT INTO synthetic_assets(asset_id, candidate_digest, code_digest, state, updated_at) "
                "VALUES(?, ?, ?, ?, ?)",
                (
                    asset_id,
                    candidate_digest,
                    code_digest,
                    AssetState.CANDIDATE,
                    now.isoformat(timespec="microseconds"),
                ),
            )
        elif prior != (candidate_digest, code_digest):
            raise AssetConflict("asset ID already exists with different candidate/code")
        self._append_event(conn, event_id, asset_id, "REGISTERED", payload, now)

    def attach_review(
        self, asset_id: str, review_id: str, *, event_id: str, now: datetime
    ) -> AssetSnapshot:
        _id(asset_id)
        _id(review_id)
        now = _utc(now)
        review = self._reviews.get(review_id)
        review_manifest = review.manifest()
        review_digest = sha256(review_manifest).hexdigest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if stock_store(conn) or review.reason_code == "STOCK_TEST_AUTHORITY":
                raise AssetRejected("stock assets require an atomic independent R decision")
            if review.decision is not ReviewDecision.PASS or self._reviews.has_veto(review):
                raise AssetRejected(
                    "only a passing synthetic review without a veto can mark an asset reviewed"
                )
            row = conn.execute(
                "SELECT candidate_digest, code_digest, state, review_id, review_digest "
                "FROM synthetic_assets WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
            if row is None:
                raise AssetRejected("asset does not exist")
            if (
                row[2] == AssetState.INVALIDATED
                or conn.execute(
                    "SELECT 1 FROM synthetic_veto_subjects WHERE subject IN (?, ?)",
                    (asset_id, row[0]),
                ).fetchone()
            ):
                raise AssetRejected("invalidated asset cannot be reviewed or resurrected")
            if row[2] == AssetState.ARCHIVED:
                raise AssetRejected("archived asset cannot be promoted")
            if row[3] is not None and (row[3], row[4]) != (review_id, review_digest):
                raise AssetConflict("asset is already bound to another review")
            self._attach_locked(conn, asset_id, review_id, review_digest, event_id, now)
            conn.commit()
        return self.get(asset_id)

    def invalidate(
        self, asset_id: str, reason: str, *, event_id: str, now: datetime
    ) -> AssetSnapshot:
        _id(asset_id)
        _id(event_id)
        now = _utc(now)
        if not isinstance(reason, str) or re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", reason) is None:
            raise AssetRejected("canonical invalidation reason required")
        with self._reviews.research_transaction(self._database) as conn:
            row = conn.execute(
                "SELECT state FROM synthetic_assets WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
            if row is None:
                raise AssetRejected("asset does not exist")
            if row[0] == AssetState.INVALIDATED:
                prior = conn.execute(
                    "SELECT payload FROM synthetic_asset_events WHERE event_id=? AND asset_id=?",
                    (event_id, asset_id),
                ).fetchone()
                if prior is not None and json.loads(prior[0]) == {"reason": reason}:
                    conn.rollback()
                    return self.get(asset_id)
                raise AssetConflict("invalidated asset cannot be rebound")
            self._invalidate_locked(conn, asset_id, reason, event_id, now)
        return self.get(asset_id)

    def _attach_locked(self, conn, asset_id, review_id, review_digest, event_id, now):
        payload = {"review_id": review_id, "review_digest": review_digest}
        self._append_event(conn, event_id, asset_id, "SYNTHETIC_REVIEWED", payload, now)
        written = conn.execute(
            "UPDATE synthetic_assets SET state=?, review_id=?, review_digest=?, updated_at=? WHERE asset_id=?",
            (
                AssetState.REVIEWED,
                review_id,
                review_digest,
                now.isoformat(timespec="microseconds"),
                asset_id,
            ),
        )

        if written.rowcount != 1 or conn.execute(
            "SELECT state,review_id,review_digest,updated_at FROM synthetic_assets WHERE asset_id=?",
            (asset_id,),
        ).fetchone() != (
            AssetState.REVIEWED,
            review_id,
            review_digest,
            now.isoformat(timespec="microseconds"),
        ):
            raise AssetConflict("asset review write incomplete")

    def _invalidate_locked(self, conn, asset_id, reason, event_id, now):
        self._append_event(conn, event_id, asset_id, "INVALIDATED", {"reason": reason}, now)
        written = conn.execute(
            "UPDATE synthetic_assets SET state=?, invalidation_reason=?, updated_at=? WHERE asset_id=?",
            (AssetState.INVALIDATED, reason, now.isoformat(timespec="microseconds"), asset_id),
        )
        if written.rowcount != 1 or conn.execute(
            "SELECT state,invalidation_reason,updated_at FROM synthetic_assets WHERE asset_id=?",
            (asset_id,),
        ).fetchone() != (AssetState.INVALIDATED, reason, now.isoformat(timespec="microseconds")):
            raise AssetConflict("asset withdrawal write incomplete")
        from poc.research.audit_invalidation import withdraw_asset

        withdraw_asset(conn, asset_id, reason, event_id, now)

    def archive(self, asset_id: str, *, event_id: str, now: datetime) -> AssetSnapshot:
        _id(asset_id)
        _id(event_id)
        now = _utc(now)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if stock_store(conn):
                raise AssetRejected("use a stock withdrawal, not a generic archive")
            row = conn.execute(
                "SELECT state FROM synthetic_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is None:
                raise AssetRejected("asset does not exist")
            if row[0] == AssetState.INVALIDATED:
                raise AssetRejected("invalidated asset cannot be archived as a valid candidate")
            self._append_event(conn, event_id, asset_id, "ARCHIVED", {}, now)
            conn.execute(
                "UPDATE synthetic_assets SET state=?, updated_at=? WHERE asset_id=?",
                (AssetState.ARCHIVED, now.isoformat(timespec="microseconds"), asset_id),
            )
            conn.commit()
        return self.get(asset_id)

    def get(self, asset_id: str) -> AssetSnapshot:
        _id(asset_id)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT candidate_digest, code_digest, state, review_id, review_digest, "
                "invalidation_reason, updated_at FROM synthetic_assets WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
        if row is None:
            raise KeyError(asset_id)
        return AssetSnapshot(
            asset_id,
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
            row[5],
            datetime.fromisoformat(row[6]),
        )

    @staticmethod
    def _alias_event(asset_id: str, origin: str, reason: str) -> tuple[str, dict]:
        digest = sha256(f"{origin}:{asset_id}".encode()).hexdigest()[:24].upper()
        return "SYNTH-ALIAS-" + digest, {"reason": reason, "origin": origin, "asset_id": asset_id}

    def _valid_withdrawal(self, asset_id: str, event_id: str, payload: dict) -> bool:
        if not isinstance(payload, dict):
            return False
        reason = payload.get("reason")
        if not isinstance(reason, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", reason):
            return False
        if set(payload) == {"reason"}:
            return True
        if payload == {"reason": "AUDIT_VETO", "event_id": event_id}:
            return event_id.startswith("SYNTH-VETO-")
        origin = payload.get("origin")
        if not isinstance(origin, str) or self._alias_event(asset_id, origin, reason) != (
            event_id,
            payload,
        ):
            return False
        # A derived M10 event must still point to its original withdrawal.
        body = json.dumps({"reason": reason}, separators=(",", ":")).encode("ascii")
        with closing(self._connect()) as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM synthetic_asset_events WHERE event_id=? AND asset_id<>? "
                    "AND event_type='INVALIDATED' AND payload=? AND event_digest=?",
                    (origin, asset_id, body, sha256(body).hexdigest()),
                ).fetchone()
                is not None
            )

    def verify_events(self, asset_id: str) -> tuple[tuple[str, str, str], ...]:
        """Verify stored lifecycle event digests and their projection to current state."""
        _id(asset_id)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT event_id,event_type,payload,event_digest FROM synthetic_asset_events "
                "WHERE asset_id=? ORDER BY sequence",
                (asset_id,),
            ).fetchall()
            asset = conn.execute(
                "SELECT candidate_digest,code_digest,state,review_id,review_digest,"
                "invalidation_reason FROM synthetic_assets WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
        if asset is None or not rows:
            raise AssetRejected("asset lifecycle evidence is missing")
        projection = [None, None, AssetState.CANDIDATE, None, None, None]
        result = []
        for event_id, event_type, raw, digest in rows:
            if type(raw) is not bytes or sha256(raw).hexdigest() != digest:
                raise AssetConflict("asset lifecycle event digest mismatch")
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError) as exc:
                raise AssetConflict("asset lifecycle payload is invalid") from exc
            if event_type == "REGISTERED":
                if projection[0] is not None or set(payload) != {"candidate_digest", "code_digest"}:
                    raise AssetConflict("invalid asset registration history")
                projection[0], projection[1] = payload["candidate_digest"], payload["code_digest"]
            elif event_type == "SYNTHETIC_REVIEWED":
                if projection[0] is None or projection[2] in (
                    AssetState.INVALIDATED,
                    AssetState.ARCHIVED,
                ):
                    raise AssetConflict("invalid review event ordering")
                if set(payload) != {"review_id", "review_digest"}:
                    raise AssetConflict("invalid review event payload")
                if projection[3] is not None and (projection[3], projection[4]) != (
                    payload["review_id"],
                    payload["review_digest"],
                ):
                    raise AssetConflict("review binding changed in event history")
                projection[2], projection[3], projection[4] = (
                    AssetState.REVIEWED,
                    payload["review_id"],
                    payload["review_digest"],
                )
            elif event_type == "INVALIDATED":
                if (
                    projection[0] is None
                    or projection[2] == AssetState.INVALIDATED
                    or not self._valid_withdrawal(asset_id, event_id, payload)
                ):
                    raise AssetConflict("invalid invalidation event ordering")
                projection[2], projection[5] = AssetState.INVALIDATED, payload["reason"]
            elif event_type == "ARCHIVED":
                if (
                    projection[0] is None
                    or projection[2] in (AssetState.INVALIDATED, AssetState.ARCHIVED)
                    or payload
                ):
                    raise AssetConflict("invalid archive event ordering")
                projection[2] = AssetState.ARCHIVED
            else:
                raise AssetConflict("unknown asset lifecycle event")
            result.append((event_id, event_type, digest))
        if tuple(projection) != tuple(asset):
            raise AssetConflict("asset state differs from lifecycle evidence")
        return tuple(result)

    def events(self, asset_id: str) -> tuple[tuple[str, str, str], ...]:
        _id(asset_id)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT event_id, event_type, event_digest FROM synthetic_asset_events "
                "WHERE asset_id=? ORDER BY sequence",
                (asset_id,),
            ).fetchall()
        return tuple(rows)
