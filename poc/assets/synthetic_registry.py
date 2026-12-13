"""Synthetic strategy asset registry with append-only lifecycle events.

This is a research-workflow fixture only. It never grants production qualification,
enables live trading, or treats a synthetic PASS as a real independent R approval.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing

from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger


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
        self._database = str(database)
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
    def _append_event(conn: sqlite3.Connection, event_id: str, asset_id: str,
                      event_type: str, payload: dict, now: datetime) -> None:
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
        conn.execute(
            "INSERT INTO synthetic_asset_events(event_id, asset_id, event_type, payload, event_digest, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (event_id, asset_id, event_type, body, digest, now.isoformat(timespec="microseconds")),
        )

    def register(self, asset_id: str, candidate_digest: str, code_digest: str,
                 *, event_id: str, now: datetime) -> AssetSnapshot:
        _id(asset_id); _digest(candidate_digest); _digest(code_digest); now = _utc(now)
        payload = {"candidate_digest": candidate_digest, "code_digest": code_digest}
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT candidate_digest, code_digest FROM synthetic_assets WHERE asset_id=?",
                (asset_id,),
            ).fetchone()
            if prior is None:
                conn.execute(
                    "INSERT INTO synthetic_assets(asset_id, candidate_digest, code_digest, state, updated_at) "
                    "VALUES(?, ?, ?, ?, ?)",
                    (asset_id, candidate_digest, code_digest, AssetState.CANDIDATE,
                     now.isoformat(timespec="microseconds")),
                )
            elif prior != (candidate_digest, code_digest):
                raise AssetConflict("asset ID already exists with different candidate/code")
            self._append_event(conn, event_id, asset_id, "REGISTERED", payload, now)
            conn.commit()
        return self.get(asset_id)

    def attach_review(self, asset_id: str, review_id: str, *, event_id: str,
                      now: datetime) -> AssetSnapshot:
        _id(asset_id); _id(review_id); now = _utc(now)
        review = self._reviews.get(review_id)
        if review.decision is not ReviewDecision.PASS:
            raise AssetRejected("only a passing synthetic review can mark an asset reviewed")
        review_manifest = review.manifest()
        review_digest = sha256(review_manifest).hexdigest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT candidate_digest, code_digest, state, review_id, review_digest "
                "FROM synthetic_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is None:
                raise AssetRejected("asset does not exist")
            if row[2] == AssetState.INVALIDATED:
                raise AssetRejected("invalidated asset cannot be reviewed or resurrected")
            if row[2] == AssetState.ARCHIVED:
                raise AssetRejected("archived asset cannot be promoted")
            if row[3] is not None and (row[3], row[4]) != (review_id, review_digest):
                raise AssetConflict("asset is already bound to another review")
            payload = {"review_id": review_id, "review_digest": review_digest}
            self._append_event(conn, event_id, asset_id, "SYNTHETIC_REVIEWED", payload, now)
            conn.execute(
                "UPDATE synthetic_assets SET state=?, review_id=?, review_digest=?, updated_at=? WHERE asset_id=?",
                (AssetState.REVIEWED, review_id, review_digest,
                 now.isoformat(timespec="microseconds"), asset_id),
            )
            conn.commit()
        return self.get(asset_id)

    def invalidate(self, asset_id: str, reason: str, *, event_id: str,
                   now: datetime) -> AssetSnapshot:
        _id(asset_id); _id(event_id); now = _utc(now)
        if not isinstance(reason, str) or re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", reason) is None:
            raise AssetRejected("canonical invalidation reason required")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT state FROM synthetic_assets WHERE asset_id=?", (asset_id,)
            ).fetchone()
            if row is None:
                raise AssetRejected("asset does not exist")
            if row[0] == AssetState.INVALIDATED:
                prior = conn.execute(
                    "SELECT payload FROM synthetic_asset_events WHERE event_id=?", (event_id,)
                ).fetchone()
                if prior is not None and json.loads(prior[0]) == {"reason": reason}:
                    conn.rollback()
                    return self.get(asset_id)
                raise AssetConflict("invalidated asset cannot be rebound")
            self._append_event(conn, event_id, asset_id, "INVALIDATED", {"reason": reason}, now)
            conn.execute(
                "UPDATE synthetic_assets SET state=?, invalidation_reason=?, updated_at=? WHERE asset_id=?",
                (AssetState.INVALIDATED, reason, now.isoformat(timespec="microseconds"), asset_id),
            )
            conn.commit()
        return self.get(asset_id)

    def archive(self, asset_id: str, *, event_id: str, now: datetime) -> AssetSnapshot:
        _id(asset_id); _id(event_id); now = _utc(now)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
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
            asset_id, row[0], row[1], row[2], row[3], row[4], row[5],
            datetime.fromisoformat(row[6]),
        )

    def events(self, asset_id: str) -> tuple[tuple[str, str, str], ...]:
        _id(asset_id)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT event_id, event_type, event_digest FROM synthetic_asset_events "
                "WHERE asset_id=? ORDER BY sequence", (asset_id,)
            ).fetchall()
        return tuple(rows)
