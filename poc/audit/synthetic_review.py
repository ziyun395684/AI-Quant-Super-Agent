"""Append-only synthetic audit decision records; not an independent security boundary.

This deterministic fixture accepts evidence references only. It never reads blind data,
executes strategy code, grants research qualification, or replaces an isolated auditor.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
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

    def __init__(self, database: Path, *, research_database: Path | None = None) -> None:
        self._database = str(Path(database).resolve())
        self._research = Path(self._database)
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

            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_review_reports ("
                "review_id TEXT PRIMARY KEY REFERENCES synthetic_reviews, report BLOB NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_review_scope ("
                "id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL)"
            )
            # A bound ledger needs both authorities to migrate. Creating an
            # empty projection on a detached first read would revive old R.
            bound = conn.execute("SELECT 1 FROM synthetic_review_scope").fetchone()
            if not bound:
                self._create_projection(conn)
            # M11 can share the ledger without M10. Older M10-only stores
            # also retain a local veto scope that _begin will authenticate.
            if (
                research_database is None
                and conn.execute(
                    "SELECT 1 FROM main.sqlite_master WHERE type='table' "
                    "AND (name='synthetic_memories' OR (name='synthetic_veto_scope' AND NOT EXISTS "
                    "(SELECT 1 FROM main.sqlite_master WHERE name='synthetic_review_revocations')))"
                ).fetchone()
            ):
                research_database = Path(self._database)
        if research_database is not None:
            self.bind_research(research_database)

    @staticmethod
    def _create_projection(conn):
        # Keep the source of a revocation with the audit journal. Readers
        # of a split store never open a path supplied by an audit record.
        # An M10 withdrawal has an event but no fabricated REJECT record.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS main.synthetic_review_revocations ("
            "subject TEXT PRIMARY KEY, event_id TEXT NOT NULL, "
            "review_id TEXT REFERENCES synthetic_reviews(review_id))"
        )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None, uri=True)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _begin(self, conn, research: Path, *, bind=False) -> bool:
        """Lock both stores before checking authority. Never open paths from a review."""
        identity = sha256(repr((self._database, str(research))).encode()).hexdigest()
        split = research != Path(self._database)
        if split:
            # Check before ATTACH so an invalid rebinding cannot even create a
            # new file. Repeat under both locks to exclude a concurrent binder.
            known = conn.execute("SELECT identity FROM synthetic_review_scope").fetchone()
            if known and known != (identity,):
                raise ReviewRejected("research authority changed")
            if research.exists() and research.samefile(self._database):
                raise ReviewRejected("audit and research path alias")
            mode = "rwc" if bind and not known else "rw"
            conn.execute("ATTACH DATABASE ? AS research", (research.as_uri() + "?mode=" + mode,))
        conn.execute("BEGIN IMMEDIATE")
        prior = conn.execute("SELECT identity FROM synthetic_review_scope").fetchone()
        if prior is None and not bind:
            return False
        if prior and prior != (identity,):
            raise ReviewRejected("research authority changed or missing on reopen")
        if (
            split
            and conn.execute(
                "SELECT 1 FROM main.sqlite_master WHERE name IN ("
                "'synthetic_memories','synthetic_assets','synthetic_veto_scope',"
                "'synthetic_veto_subjects','synthetic_memory_events','synthetic_asset_events',"
                "'synthetic_asset_memory_links','research_queue','research_candidates',"
                "'synthetic_knowledge_nodes','synthetic_knowledge_edges','synthetic_knowledge_invalidations')"
            ).fetchone()
        ):
            raise ReviewRejected("ambiguous research authority")
        schema = "research" if split else "main"
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {schema}.synthetic_veto_scope ("
            "id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL)"
        )
        other = conn.execute("SELECT identity FROM synthetic_veto_scope").fetchone()
        if prior != other:
            raise ReviewRejected("research store belongs to a different audit authority")
        if not prior:
            conn.execute("INSERT INTO synthetic_review_scope VALUES(1, ?)", (identity,))
            conn.execute("INSERT INTO synthetic_veto_scope(id,identity) VALUES(1, ?)", (identity,))
            conn.execute(
                f"CREATE TABLE {schema}.synthetic_veto_subjects ("
                "subject TEXT PRIMARY KEY, review_id TEXT NOT NULL)"
            )
        return prior is None

    def bind_research(self, database: Path) -> None:
        """Pin the trusted M10/M11 database. Apply any veto predating the binding."""
        from poc.research.audit_invalidation import remember_binding, restore_revocations

        research = Path(database).resolve()
        with closing(self._connect()) as conn, conn:
            self._begin(conn, research, bind=True)
            self._verify_conn(conn)
            self._create_projection(conn)
            restore_revocations(conn)
        remember_binding(research, Path(self._database))
        self._research = research

    @contextmanager
    def research_transaction(self, database: str):
        """Use the same lock order as review publication for M10 withdrawals."""
        if Path(database) != self._research:
            raise ReviewRejected("research authority changed")
        with closing(self._connect()) as conn, conn:
            self._begin(conn, self._research)
            self._verify_conn(conn)
            yield conn

    @staticmethod
    def _entry(previous: str, manifest: bytes, report: bytes | None) -> str:
        # Old reference-only entries retain their digest. A report-backed
        # entry cannot be downgraded to one by deleting the report.
        suffix = b"" if report is None else b"\\0report:" + sha256(report).digest()
        return sha256(bytes.fromhex(previous) + manifest + suffix).hexdigest()

    @staticmethod
    def related_subjects(conn, roots: set[str], assets=()) -> set[str]:
        """Follow immutable submissions, candidate identities and review bindings."""
        edges = defaultdict(set)

        def link(left, right):
            edges[left].add(right)
            edges[right].add(left)

        reviews = {}
        for key, manifest in conn.execute("SELECT review_id,manifest FROM synthetic_reviews"):
            data = json.loads(manifest)
            link(data["candidate_id"], data["submission_digest"])
            reviews[key] = (data["candidate_id"], manifest)
        for asset, digest, review_id, review_digest, *_ in assets:
            link(asset, digest)
            if review_id is not None:
                if (
                    review_id not in reviews
                    or sha256(reviews[review_id][1]).hexdigest() != review_digest
                ):
                    raise ReviewIntegrityError("asset review binding is inconsistent")
                link(asset, reviews[review_id][0])
        subjects = set(roots)
        pending = list(subjects)
        while pending:
            new = edges[pending.pop()] - subjects
            subjects.update(new)
            pending.extend(new)
        return subjects

    @classmethod
    def _veto(cls, conn, record):
        # Include aliases even for review-only ledgers predating M10. The
        # projection adds the evidence reachable through the bound asset store.
        if not conn.execute(
            "SELECT 1 FROM main.sqlite_master WHERE type='table' "
            "AND name='synthetic_review_revocations'"
        ).fetchone():
            raise ReviewIntegrityError("missing revocation projection; rebind research database")
        subjects = cls.related_subjects(conn, {record.candidate_id, record.submission_digest})
        return conn.execute(
            """WITH subjects(subject) AS (SELECT value FROM json_each(?)),
            causes(review_id) AS (
                SELECT review_id FROM synthetic_reviews
                WHERE json_extract(manifest, '$.decision')='REJECT'
                AND json_extract(manifest, '$.candidate_id') IN subjects
                UNION SELECT review_id FROM synthetic_review_revocations JOIN subjects USING(subject)
            )
            SELECT r.manifest FROM causes LEFT JOIN synthetic_reviews r USING(review_id)
            ORDER BY r.rowid DESC LIMIT 1""",
            (json.dumps(sorted(subjects)),),
        ).fetchone()

    def append(self, record: ReviewRecord, *, report: bytes | None = None) -> str:
        if type(record) is not ReviewRecord:
            raise ReviewRejected("typed synthetic review record required")
        if report is not None and (
            type(report) is not bytes
            or not report
            or sha256(report).hexdigest() != record.evidence_digest
        ):
            raise ReviewRejected("review report does not match frozen evidence")
        manifest = record.manifest()
        with closing(self._connect()) as conn:
            self._begin(conn, self._research)
            self._verify_conn(conn)
            prior_veto = (
                self._veto(conn, record) if record.decision is not ReviewDecision.REJECT else None
            )
            nonblind = record.candidate_id.startswith(("SYNTH-LAB-", "SYNTH-FUTURES-"))
            restriction = "LAB nonblind review cannot pass independent audit"
            if record.decision is ReviewDecision.PASS and prior_veto:
                reason = "immutable submission has an audit veto"
                raise ReviewRejected(f"{reason}. {restriction}" if nonblind else reason)
            prior = conn.execute(
                "SELECT manifest, entry_hash, report FROM synthetic_reviews "
                "LEFT JOIN synthetic_review_reports USING(review_id) WHERE review_id=?",
                (record.review_id,),
            ).fetchone()
            if prior is not None:
                conn.rollback()
                if prior[0] == manifest and prior[2] == report:
                    return prior[1]
                raise ReviewRejected("review ID already exists with different content")
            if prior_veto and prior_veto[0] is None:
                raise ReviewRejected("immutable submission has an asset withdrawal veto")
            if record.decision is ReviewDecision.PASS and nonblind:
                raise ReviewRejected(restriction)
            previous = conn.execute(
                "SELECT entry_hash FROM synthetic_review_chain ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous_hash = self.GENESIS if previous is None else previous[0]
            entry_hash = self._entry(previous_hash, manifest, report)
            conn.execute(
                "INSERT INTO synthetic_reviews(review_id, manifest, entry_hash) VALUES(?, ?, ?)",
                (record.review_id, manifest, entry_hash),
            )
            conn.execute(
                "INSERT INTO synthetic_review_chain(review_id, previous_hash, entry_hash) VALUES(?, ?, ?)",
                (record.review_id, previous_hash, entry_hash),
            )
            if report is not None:
                conn.execute(
                    "INSERT INTO synthetic_review_reports VALUES(?, ?)",
                    (record.review_id, report),
                )
            if (record.decision is ReviewDecision.REJECT or prior_veto) and conn.execute(
                "SELECT 1 FROM synthetic_review_scope"
            ).fetchone():
                from poc.research.audit_invalidation import apply_veto

                # A later inconclusive report can connect a new alias to a veto.
                apply_veto(conn, self._decode(prior_veto[0]) if prior_veto else record)
            conn.commit()
        return entry_hash

    def report(self, review_id: str) -> bytes:
        _id(review_id)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            self._verify_conn(conn)
            row = conn.execute(
                "SELECT report FROM synthetic_review_reports WHERE review_id=?", (review_id,)
            ).fetchone()
        if row is None:
            raise KeyError(review_id)
        return row[0]

    def get(self, review_id: str) -> ReviewRecord:
        _id(review_id)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            self._verify_conn(conn)
            row = conn.execute(
                "SELECT manifest FROM synthetic_reviews WHERE review_id=?", (review_id,)
            ).fetchone()
        if row is None:
            raise KeyError(review_id)
        return self._decode(row[0])

    @staticmethod
    def _decode(manifest) -> ReviewRecord:
        data = json.loads(manifest)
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

    def _revocation(self, record: ReviewRecord):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            self._verify_conn(conn)
            return self._veto(conn, record)

    def veto(self, record: ReviewRecord) -> ReviewRecord | None:
        """Return only a real rejection. An M10 withdrawal has no audit verdict."""
        row = self._revocation(record)
        return self._decode(row[0]) if row and row[0] else None

    def has_veto(self, record: ReviewRecord) -> bool:
        return self._revocation(record) is not None

    def verify(self) -> int:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            return self._verify_conn(conn)

    @classmethod
    def _verify_conn(cls, conn: sqlite3.Connection) -> int:
        rows = conn.execute(
            "SELECT c.sequence, c.review_id, c.previous_hash, c.entry_hash, r.manifest, r.entry_hash, p.report "
            "FROM synthetic_review_chain c JOIN synthetic_reviews r USING(review_id) "
            "LEFT JOIN synthetic_review_reports p USING(review_id) ORDER BY c.sequence"
        ).fetchall()
        previous = cls.GENESIS
        for expected, (
            sequence,
            review_id,
            prior,
            entry_hash,
            manifest,
            stored_hash,
            report,
        ) in enumerate(rows, 1):
            if sequence != expected or prior != previous:
                raise ReviewIntegrityError(
                    "synthetic review chain sequence or predecessor mismatch"
                )
            if (
                stored_hash != entry_hash
                or (report is not None and type(report) is not bytes)
                or cls._entry(previous, manifest, report) != entry_hash
            ):
                raise ReviewIntegrityError("synthetic review entry hash mismatch")
            data = json.loads(manifest)
            if (
                data.get("review_id") != review_id
                or (report is not None and sha256(report).hexdigest() != data["evidence_digest"])
                or json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
                != manifest
            ):
                raise ReviewIntegrityError("synthetic review manifest is noncanonical")
            previous = entry_hash
        count = conn.execute("SELECT COUNT(*) FROM synthetic_reviews").fetchone()[0]
        last = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='synthetic_review_chain'"
        ).fetchone()
        if (
            count != len(rows)
            or (last or (0,))[0] != count
            or conn.execute("SELECT COUNT(*) FROM synthetic_review_reports").fetchone()[0]
            != sum(row[-1] is not None for row in rows)
        ):
            raise ReviewIntegrityError("missing or orphan review records detected")
        return len(rows)
