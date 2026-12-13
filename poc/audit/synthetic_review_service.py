"""Synthetic audit orchestration over frozen submission, evidence and replay proof.

This local G-A coordinator records a review decision only. It does not expose blind data,
authenticate a real reviewer, grant a research qualification, or replace an independent service.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json

from poc.audit.synthetic_review import (
    ReviewDecision, ReviewRecord, SyntheticReviewLedger,
)
from poc.research.synthetic_admission import Gate, GateEvidence, Finding, _index
from poc.security.synthetic_audit_submission import (
    SubmissionArtifacts, SyntheticAuditSubmissions,
)
from poc.security.synthetic_blind_exposure import (
    ExposureKind, SyntheticBlindExposure, SyntheticBlindWindow,
)


class AuditCoordinationRejected(ValueError):
    """The submitted synthetic review cannot be bound to the frozen evidence."""


class SyntheticAuditCoordinator:
    """Bind a synthetic audit decision to a frozen submission and G1–G7-A evidence."""

    REQUIRED = (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G5, Gate.G6, Gate.G7_A)

    def __init__(
        self,
        database: Path,
        submissions: SyntheticAuditSubmissions,
        exposures: SyntheticBlindExposure,
        reviews: SyntheticReviewLedger,
    ) -> None:
        self._database = database
        self._submissions = submissions
        self._exposures = exposures
        self._reviews = reviews

    def review(
        self,
        *,
        review_id: str,
        candidate_id: str,
        reviewer_id: str,
        submission_id: str,
        artifacts: SubmissionArtifacts,
        evidence: tuple[GateEvidence, ...],
        replay_digest: str,
        lineage_id: str,
        blind_windows: tuple[SyntheticBlindWindow, ...],
        now: datetime,
    ) -> ReviewRecord:
        if not isinstance(replay_digest, str) or len(replay_digest) != 64:
            raise AuditCoordinationRejected("G7-A replay digest required")
        try:
            submission_digest = self._submissions.verify(
                submission_id, candidate_id, artifacts
            )
        except (ValueError, LookupError) as exc:
            raise AuditCoordinationRejected("frozen candidate submission mismatch") from exc

        try:
            indexed = _index(evidence)
        except (ValueError, TypeError) as exc:
            raise AuditCoordinationRejected("invalid gate evidence bundle") from exc
        if set(indexed) != set(self.REQUIRED):
            raise AuditCoordinationRejected("G1–G6 and G7-A evidence required")
        versions = {record.version for record in indexed.values()}
        if len(versions) != 1:
            raise AuditCoordinationRejected("gate evidence versions differ")
        version = next(iter(versions))
        if indexed[Gate.G7_A].artifact != replay_digest:
            raise AuditCoordinationRejected("G7-A evidence does not bind the completed replay")
        if indexed[Gate.G3].artifact == "0" * 64:
            raise AuditCoordinationRejected("G3 cannot reference an empty experiment result")
        evidence_payload = [
            [
                gate.value, indexed[gate].finding.value, indexed[gate].version,
                indexed[gate].artifact,
                indexed[gate].observed_at.isoformat(timespec="microseconds"),
                indexed[gate].expires_at.isoformat(timespec="microseconds"),
            ]
            for gate in self.REQUIRED
        ]
        evidence_digest = sha256(
            json.dumps(evidence_payload, separators=(",", ":")).encode("ascii")
        ).hexdigest()

        exposed = any(
            self._exposures.recorded_overlap(lineage_id, window)
            for window in blind_windows
        )
        stale = any(
            record.finding is not Finding.PASS
            or not record.observed_at <= now < record.expires_at
            for record in indexed.values()
        )
        if exposed:
            decision = ReviewDecision.REJECT
            failures = ("BLIND_SAMPLE_EXPOSED",)
            reason = "BLIND_SAMPLE_EXPOSED"
        elif stale:
            decision = ReviewDecision.INCONCLUSIVE
            failures = ()
            reason = "GATE_EVIDENCE_NOT_PASSING_OR_CURRENT"
        else:
            decision = ReviewDecision.PASS
            failures = ()
            reason = "SYNTHETIC_GATES_PASS"
        record = ReviewRecord(
            review_id=review_id,
            candidate_id=candidate_id,
            reviewer_id=reviewer_id,
            submission_digest=submission_digest,
            evidence_digest=evidence_digest,
            decision=decision,
            hard_failures=failures,
            reason_code=reason,
            created_at=now,
        )
        self._reviews.append(record)
        return record
