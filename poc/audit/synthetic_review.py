"""Append-only synthetic audit decision records; not an independent security boundary.

This deterministic fixture accepts evidence references only. It never reads blind data,
executes strategy code, grants research qualification, or replaces an isolated auditor.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path


class ReviewRejected(ValueError):
    """The review submission is invalid or conflicts with an existing record."""


class ReviewIntegrityError(RuntimeError):
    """The local synthetic review hash chain is inconsistent."""


class ReviewDecision(StrEnum):
    PASS = "PASS"
    REJECT = "REJECT"
    INCONCLUSIVE = "INCONCLUSIVE"


def _id(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ReviewRejected("synthetic review identifier required")


def _digest(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ReviewRejected("SHA-256 evidence digest required")


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ReviewRejected("timezone-aware review timestamp required")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    review_id: str
    candidate_id: str
    reviewer_id: str
    submission_digest: str
    evidence_digest: str
    decision: ReviewDecision
    hard_failures: tuple[str, ...]
    reason_code: str
    created_at: datetime

    def __post_init__(self) -> None:
        for value in (self.review_id, self.candidate_id, self.reviewer_id):
            _id(value)
        _digest(self.submission_digest)
        _digest(self.evidence_digest)
        if type(self.decision) is not ReviewDecision:
            raise ReviewRejected("typed review decision required")
        failures = tuple(self.hard_failures)
        if any(
            not isinstance(item, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", item)
            for item in failures
        ):
            raise ReviewRejected("hard failure reason codes must be canonical")
        if len(set(failures)) != len(failures):
            raise ReviewRejected("duplicate hard failure reason")
        if self.decision is ReviewDecision.PASS and failures:
            raise ReviewRejected("a passing review cannot contain hard failures")
        if self.decision is ReviewDecision.REJECT and not failures:
            raise ReviewRejected("rejection requires at least one hard failure")
        if self.decision is ReviewDecision.INCONCLUSIVE and failures:
            raise ReviewRejected("inconclusive review cannot contain hard failures")
        if (
            not isinstance(self.reason_code, str)
            or re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", self.reason_code) is None
        ):
            raise ReviewRejected("canonical review reason code required")
        object.__setattr__(self, "hard_failures", tuple(sorted(failures)))
        object.__setattr__(self, "created_at", _utc(self.created_at))

    def manifest(self) -> bytes:
        return json.dumps(
            {
                "schema": 1,
                "review_id": self.review_id,
                "candidate_id": self.candidate_id,
                "reviewer_id": self.reviewer_id,
                "submission_digest": self.submission_digest,
                "evidence_digest": self.evidence_digest,
                "decision": self.decision.value,
                "hard_failures": self.hard_failures,
                "reason_code": self.reason_code,
                "created_at": self.created_at.isoformat(timespec="microseconds"),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")


class SyntheticReviewLedger:
    """SQLite append-only hash-chained synthetic review journal."""

    GENESIS = "0" * 64

    def __init__(self, database: Path) -> None:
        self._database = str(database)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_reviews ("
                "review_id TEXT PRIMARY KEY, manifest BLOB NOT NULL, entry_hash TEXT NOT NULL UNIQUE)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_review_chain ("
                "sequence INTEGER PRIMARY KEY AUTOINCREMENT, review_id TEXT NOT NULL UNIQUE, "
                "previous_hash TEXT NOT NULL, entry_hash TEXT NOT NULL UNIQUE, "
                "FOREIGN KEY(review_id) REFERENCES synthetic_reviews(review_id))"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def append(self, record: ReviewRecord) -> str:
        if type(record) is not ReviewRecord:
            raise ReviewRejected("typed synthetic review record required")
        manifest = record.manifest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._verify_conn(conn)
            prior = conn.execute(
                "SELECT manifest, entry_hash FROM synthetic_reviews WHERE review_id=?",
                (record.review_id,),
            ).fetchone()
            if prior is not None:
                conn.rollback()
                if prior[0] == manifest:
                    return prior[1]
                raise ReviewRejected("review ID already exists with different content")
            if record.decision is ReviewDecision.PASS:
                if record.candidate_id.startswith(("SYNTH-LAB-", "SYNTH-FUTURES-")):
                    raise ReviewRejected("LAB nonblind review cannot pass independent audit")
                veto = conn.execute(
                    "SELECT 1 FROM synthetic_reviews WHERE "
                    "json_extract(manifest, '$.candidate_id')=? AND "
                    "json_extract(manifest, '$.submission_digest')=? AND "
                    "json_extract(manifest, '$.decision')='REJECT' LIMIT 1",
                    (record.candidate_id, record.submission_digest),
                ).fetchone()
                if veto:
                    raise ReviewRejected("immutable submission has an audit veto")
            previous = conn.execute(
                "SELECT entry_hash FROM synthetic_review_chain ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous_hash = self.GENESIS if previous is None else previous[0]
            entry_hash = sha256(bytes.fromhex(previous_hash) + manifest).hexdigest()
            conn.execute(
                "INSERT INTO synthetic_reviews(review_id, manifest, entry_hash) VALUES(?, ?, ?)",
                (record.review_id, manifest, entry_hash),
            )
            conn.execute(
                "INSERT INTO synthetic_review_chain(review_id, previous_hash, entry_hash) VALUES(?, ?, ?)",
                (record.review_id, previous_hash, entry_hash),
            )
            conn.commit()
        return entry_hash

    def get(self, review_id: str) -> ReviewRecord:
        _id(review_id)
        with closing(self._connect()) as conn:
            self._verify_conn(conn)
            row = conn.execute(
                "SELECT manifest FROM synthetic_reviews WHERE review_id=?", (review_id,)
            ).fetchone()
        if row is None:
            raise KeyError(review_id)
        data = json.loads(row[0])
        return ReviewRecord(
            review_id=data["review_id"],
            candidate_id=data["candidate_id"],
            reviewer_id=data["reviewer_id"],
            submission_digest=data["submission_digest"],
            evidence_digest=data["evidence_digest"],
            decision=ReviewDecision(data["decision"]),
            hard_failures=tuple(data["hard_failures"]),
            reason_code=data["reason_code"],
            created_at=datetime.fromisoformat(data["created_at"]),
        )

    def has_veto(self, record: ReviewRecord) -> bool:
        with closing(self._connect()) as conn:
            self._verify_conn(conn)
            return (
                conn.execute(
                    "SELECT 1 FROM synthetic_reviews WHERE "
                    "json_extract(manifest, '$.candidate_id')=? AND "
                    "json_extract(manifest, '$.submission_digest')=? AND "
                    "json_extract(manifest, '$.decision')='REJECT' LIMIT 1",
                    (record.candidate_id, record.submission_digest),
                ).fetchone()
                is not None
            )

    def verify(self) -> int:
        with closing(self._connect()) as conn:
            return self._verify_conn(conn)

    @classmethod
    def _verify_conn(cls, conn: sqlite3.Connection) -> int:
        rows = conn.execute(
            "SELECT c.sequence, c.review_id, c.previous_hash, c.entry_hash, r.manifest, r.entry_hash "
            "FROM synthetic_review_chain c JOIN synthetic_reviews r USING(review_id) "
            "ORDER BY c.sequence"
        ).fetchall()
        previous = cls.GENESIS
        for expected, (sequence, review_id, prior, entry_hash, manifest, stored_hash) in enumerate(
            rows, 1
        ):
            if sequence != expected or prior != previous:
                raise ReviewIntegrityError(
                    "synthetic review chain sequence or predecessor mismatch"
                )
            if (
                stored_hash != entry_hash
                or sha256(bytes.fromhex(previous) + manifest).hexdigest() != entry_hash
            ):
                raise ReviewIntegrityError("synthetic review entry hash mismatch")
            data = json.loads(manifest)
            if (
                data.get("review_id") != review_id
                or json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
                != manifest
            ):
                raise ReviewIntegrityError("synthetic review manifest is noncanonical")
            previous = entry_hash
        count = conn.execute("SELECT COUNT(*) FROM synthetic_reviews").fetchone()[0]
        if count != len(rows):
            raise ReviewIntegrityError("orphan review records detected")
        return len(rows)
