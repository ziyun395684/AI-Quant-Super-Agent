"""Local synthetic independent-R admission authority with append-only journal.

This G-A slice lets an audit coordinator's passing review become a persisted R evidence
record only when it binds the exact current G1-G6/G7-A bundle. Rejections (including
vetoes, stale evidence and non-passing reviews) are recorded as zero-qualified outcomes
instead of raising away the decision. It does not authenticate a reviewer, grant a formal
research qualification or replace an independent deployment.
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

from poc.audit.synthetic_review import (
    ReviewDecision,
    ReviewIntegrityError,
    ReviewRecord,
    ReviewRejected,
    SyntheticReviewLedger,
)
from poc.research.synthetic_admission import (
    Finding,
    Gate,
    GateEvidence,
    prerequisite_digest,
)

REQUIRED = tuple(gate for gate in Gate if gate is not Gate.R)


class AdmissionRejected(ValueError):
    """The R admission request is structurally invalid or conflicts with existing history."""


class AdmissionIntegrityError(RuntimeError):
    """The local synthetic R admission hash chain is inconsistent."""


def _id(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"RADM-[A-Z0-9-]{1,48}", value) is None:
        raise AdmissionRejected("synthetic R admission identifier required")


def _digest(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise AdmissionRejected("SHA-256 evidence digest required")


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise AdmissionRejected("timezone-aware admission timestamp required")
    return value.astimezone(UTC)


def _evidence_manifest(evidence: GateEvidence) -> dict[str, object]:
    return {
        "gate": evidence.gate.value,
        "finding": evidence.finding.value,
        "version": evidence.version,
        "artifact": evidence.artifact,
        "observed_at": evidence.observed_at.isoformat(timespec="microseconds"),
        "expires_at": evidence.expires_at.isoformat(timespec="microseconds"),
        "prerequisites": evidence.prerequisites,
    }


def _evidence_from_manifest(data: dict[str, object]) -> GateEvidence:
    return GateEvidence(
        gate=Gate(data["gate"]),
        finding=Finding(data["finding"]),
        version=data["version"],
        artifact=data["artifact"],
        observed_at=datetime.fromisoformat(data["observed_at"]),
        expires_at=datetime.fromisoformat(data["expires_at"]),
        prerequisites=data["prerequisites"],
    )


@dataclass(frozen=True, slots=True)
class RAdmissionRecord:
    admission_id: str
    version: str
    review_id: str
    finding: Finding
    reason_code: str
    prerequisite_digest: str | None
    r_evidence: GateEvidence | None
    created_at: datetime

    def __post_init__(self) -> None:
        _id(self.admission_id)
        _digest(self.version)
        if (
            not isinstance(self.review_id, str)
            or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", self.review_id) is None
        ):
            raise AdmissionRejected("synthetic review identifier required")
        if type(self.finding) is not Finding:
            raise AdmissionRejected("typed admission finding required")
        if (
            not isinstance(self.reason_code, str)
            or re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", self.reason_code) is None
        ):
            raise AdmissionRejected("canonical admission reason code required")
        if self.prerequisite_digest is not None:
            _digest(self.prerequisite_digest)
        if self.finding is Finding.PASS:
            if type(self.r_evidence) is not GateEvidence or self.r_evidence.gate is not Gate.R:
                raise AdmissionRejected("passing admission requires R evidence")
            if self.r_evidence.finding is not Finding.PASS:
                raise AdmissionRejected("passing admission requires passing R evidence")
            if self.prerequisite_digest is None:
                raise AdmissionRejected("passing admission requires prerequisite digest")
        elif self.r_evidence is not None:
            raise AdmissionRejected("only a passing admission may carry R evidence")
        object.__setattr__(self, "created_at", _utc(self.created_at))

    def manifest(self) -> bytes:
        return json.dumps(
            {
                "schema": 1,
                "admission_id": self.admission_id,
                "version": self.version,
                "review_id": self.review_id,
                "finding": self.finding.value,
                "reason_code": self.reason_code,
                "prerequisite_digest": self.prerequisite_digest,
                "r_evidence": (
                    None if self.r_evidence is None else _evidence_manifest(self.r_evidence)
                ),
                "created_at": self.created_at.isoformat(timespec="microseconds"),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")


class SyntheticRAdmissionAuthority:
    """Issue and journal independent-R decisions over a verified review ledger."""

    GENESIS = "0" * 64

    def __init__(self, database: Path, reviews: SyntheticReviewLedger) -> None:
        self._database = str(database)
        self._reviews = reviews
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_r_admissions ("
                "admission_id TEXT PRIMARY KEY, manifest BLOB NOT NULL, "
                "entry_hash TEXT NOT NULL UNIQUE)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_r_admission_chain ("
                "sequence INTEGER PRIMARY KEY AUTOINCREMENT, admission_id TEXT NOT NULL UNIQUE, "
                "previous_hash TEXT NOT NULL, entry_hash TEXT NOT NULL UNIQUE, "
                "FOREIGN KEY(admission_id) REFERENCES synthetic_r_admissions(admission_id))"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def admit(
        self,
        *,
        admission_id: str,
        review_id: str,
        version: str,
        prerequisites: tuple[GateEvidence, ...],
        now: datetime,
    ) -> RAdmissionRecord:
        _id(admission_id)
        _digest(version)
        checked_at = _utc(now)
        if type(prerequisites) is not tuple or any(
            type(record) is not GateEvidence for record in prerequisites
        ):
            raise AdmissionRejected("typed prerequisite evidence tuple required")

        reason, digest = self._evaluate_prerequisites(version, prerequisites, checked_at)
        r_evidence: GateEvidence | None = None
        if reason is None:
            reason, r_evidence = self._evaluate_review(
                review_id, version, prerequisites, digest, checked_at
            )
        if r_evidence is not None:
            record = RAdmissionRecord(
                admission_id=admission_id,
                version=version,
                review_id=review_id,
                finding=Finding.PASS,
                reason_code="SYNTHETIC_R_PASS",
                prerequisite_digest=digest,
                r_evidence=r_evidence,
                created_at=checked_at,
            )
        else:
            record = RAdmissionRecord(
                admission_id=admission_id,
                version=version,
                review_id=review_id,
                finding=Finding.FAIL,
                reason_code=reason or "ADMISSION_NOT_PASSING",
                prerequisite_digest=digest,
                r_evidence=None,
                created_at=checked_at,
            )
        return self._append(record)

    @staticmethod
    def _evaluate_prerequisites(
        version: str, prerequisites: tuple[GateEvidence, ...], now: datetime
    ) -> tuple[str | None, str | None]:
        if any(record.finding is Finding.VETO for record in prerequisites):
            return "PREREQUISITE_VETO", None
        if any(record.gate is Gate.R for record in prerequisites):
            return "PREREQUISITE_CONTAINS_R", None
        indexed: dict[Gate, GateEvidence] = {}
        for record in prerequisites:
            if record.gate in indexed:
                return "PREREQUISITE_DUPLICATE", None
            indexed[record.gate] = record
        if set(indexed) != set(REQUIRED):
            return "INCOMPLETE_PREREQUISITES", None
        digest = prerequisite_digest(prerequisites)
        if any(record.finding is not Finding.PASS for record in prerequisites):
            return "PREREQUISITE_NOT_PASSING", digest
        if any(record.version != version for record in prerequisites):
            return "FROZEN_VERSION_MISMATCH", digest
        if any(not record.observed_at <= now < record.expires_at for record in prerequisites):
            return "PREREQUISITE_NOT_CURRENT", digest
        return None, digest

    def _evaluate_review(
        self,
        review_id: str,
        version: str,
        prerequisites: tuple[GateEvidence, ...],
        digest: str,
        now: datetime,
    ) -> tuple[str | None, GateEvidence | None]:
        try:
            review: ReviewRecord = self._reviews.get(review_id)
            if review.decision is ReviewDecision.PASS and self._reviews.has_veto(review):
                return "REVIEW_VETO", None
        except KeyError:
            return "REVIEW_MISSING", None
        except ReviewRejected as exc:
            raise AdmissionRejected("invalid synthetic review identifier") from exc
        except ReviewIntegrityError as exc:
            raise AdmissionIntegrityError("synthetic review chain is inconsistent") from exc
        if review.decision is not ReviewDecision.PASS:
            return "REVIEW_NOT_PASS", None
        if review.evidence_digest != digest:
            return "REVIEW_DOES_NOT_BIND_PREREQUISITES", None
        if review.created_at > now:
            return "REVIEW_IN_FUTURE", None
        if review.created_at < max(record.observed_at for record in prerequisites):
            return "REVIEW_PRECEDES_EVIDENCE", None
        evidence = GateEvidence(
            gate=Gate.R,
            finding=Finding.PASS,
            version=version,
            artifact=sha256(review.manifest()).hexdigest(),
            observed_at=now,
            expires_at=min(record.expires_at for record in prerequisites),
            prerequisites=digest,
        )
        return None, evidence

    def _append(self, record: RAdmissionRecord) -> RAdmissionRecord:
        if type(record) is not RAdmissionRecord:
            raise AdmissionRejected("typed synthetic R admission record required")
        manifest = record.manifest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_conn(conn)
                prior = conn.execute(
                    "SELECT manifest, entry_hash FROM synthetic_r_admissions WHERE admission_id=?",
                    (record.admission_id,),
                ).fetchone()
                if prior is not None:
                    conn.rollback()
                    if prior[0] == manifest:
                        return record
                    raise AdmissionRejected("admission ID already exists with different content")
                previous = conn.execute(
                    "SELECT entry_hash FROM synthetic_r_admission_chain "
                    "ORDER BY sequence DESC LIMIT 1"
                ).fetchone()
                previous_hash = self.GENESIS if previous is None else previous[0]
                entry_hash = sha256(bytes.fromhex(previous_hash) + manifest).hexdigest()
                conn.execute(
                    "INSERT INTO synthetic_r_admissions(admission_id, manifest, entry_hash) "
                    "VALUES(?, ?, ?)",
                    (record.admission_id, manifest, entry_hash),
                )
                conn.execute(
                    "INSERT INTO synthetic_r_admission_chain("
                    "admission_id, previous_hash, entry_hash) VALUES(?, ?, ?)",
                    (record.admission_id, previous_hash, entry_hash),
                )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return record

    def get(self, admission_id: str) -> RAdmissionRecord:
        _id(admission_id)
        with closing(self._connect()) as conn:
            self._verify_conn(conn)
            row = conn.execute(
                "SELECT manifest FROM synthetic_r_admissions WHERE admission_id=?",
                (admission_id,),
            ).fetchone()
        if row is None:
            raise KeyError(admission_id)
        return self._decode(json.loads(row[0]))

    @staticmethod
    def _decode(data: dict[str, object]) -> RAdmissionRecord:
        return RAdmissionRecord(
            admission_id=data["admission_id"],
            version=data["version"],
            review_id=data["review_id"],
            finding=Finding(data["finding"]),
            reason_code=data["reason_code"],
            prerequisite_digest=data["prerequisite_digest"],
            r_evidence=(
                None if data["r_evidence"] is None else _evidence_from_manifest(data["r_evidence"])
            ),
            created_at=datetime.fromisoformat(data["created_at"]),
        )

    def pass_for_review(self, review_id: str) -> RAdmissionRecord | None:
        """Return only a currently usable pass. Historical records remain available via get."""
        if (
            not isinstance(review_id, str)
            or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", review_id) is None
        ):
            raise AdmissionRejected("synthetic review identifier required")
        with closing(self._connect()) as conn:
            self._verify_conn(conn)
            rows = conn.execute(
                "SELECT manifest FROM synthetic_r_admissions ORDER BY admission_id"
            ).fetchall()
        matches: list[RAdmissionRecord] = []
        for (manifest,) in rows:
            data = json.loads(manifest)
            if data["review_id"] == review_id and data["finding"] == Finding.PASS.value:
                matches.append(self._decode(data))
        if len(matches) > 1:
            raise AdmissionIntegrityError("multiple passing R admissions for one review")
        if matches and self._reviews.has_veto(self._reviews.get(review_id)):
            return None
        return matches[0] if matches else None

    def verify(self) -> int:
        with closing(self._connect()) as conn:
            return self._verify_conn(conn)

    @classmethod
    def _verify_conn(cls, conn: sqlite3.Connection) -> int:
        rows = conn.execute(
            "SELECT c.sequence, c.admission_id, c.previous_hash, c.entry_hash, "
            "a.manifest, a.entry_hash FROM synthetic_r_admission_chain c "
            "JOIN synthetic_r_admissions a USING(admission_id) ORDER BY c.sequence"
        ).fetchall()
        previous = cls.GENESIS
        for expected, (
            sequence,
            admission_id,
            prior,
            entry_hash,
            manifest,
            stored_hash,
        ) in enumerate(rows, 1):
            if sequence != expected or prior != previous:
                raise AdmissionIntegrityError("admission chain sequence or predecessor mismatch")
            if (
                stored_hash != entry_hash
                or sha256(bytes.fromhex(previous) + manifest).hexdigest() != entry_hash
            ):
                raise AdmissionIntegrityError("admission entry hash mismatch")
            data = json.loads(manifest)
            canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
            if data.get("admission_id") != admission_id or canonical != manifest:
                raise AdmissionIntegrityError("admission manifest is noncanonical")
            previous = entry_hash
        count = conn.execute("SELECT COUNT(*) FROM synthetic_r_admissions").fetchone()[0]
        if count != len(rows):
            raise AdmissionIntegrityError("orphan admission records detected")
        return len(rows)
