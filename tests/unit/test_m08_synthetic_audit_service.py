from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.audit.synthetic_review_service import (
    AuditCoordinationRejected, SyntheticAuditCoordinator,
)
from poc.research.synthetic_admission import Gate, GateEvidence, Finding
from poc.security.synthetic_audit_submission import SubmissionArtifacts, SyntheticAuditSubmissions
from poc.security.synthetic_blind_exposure import (
    ExposureKind, SyntheticBlindExposure, SyntheticBlindWindow,
)

NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
VERSION = sha256(b"version").hexdigest()
REPLAY = sha256(b"replay-plan").hexdigest()
ARTIFACTS = SubmissionArtifacts(b"code", b"{}", b"[]", b"protocol")
WINDOW = SyntheticBlindWindow("SYNTH-TEST-SERIES", NOW.date(), (NOW + timedelta(days=10)).date())


def evidence(*, g7=REPLAY, finding=Finding.PASS, expiry=10):
    return tuple(
        GateEvidence(
            gate=gate, finding=finding, version=VERSION,
            artifact=(g7 if gate is Gate.G7_A else sha256(gate.value.encode()).hexdigest()),
            observed_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(days=expiry),
        )
        for gate in (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G5, Gate.G6, Gate.G7_A)
    )


def setup(tmp_path):
    db = tmp_path / "audit.sqlite"
    submissions = SyntheticAuditSubmissions(db)
    submissions.freeze("SYNTH-SUBMISSION", "SYNTH-CANDIDATE", ARTIFACTS)
    exposure = SyntheticBlindExposure(db)
    reviews = SyntheticReviewLedger(db)
    service = SyntheticAuditCoordinator(db, submissions, exposure, reviews)
    return service, exposure, reviews


def call(service, **overrides):
    args = dict(
        review_id="SYNTH-REVIEW", candidate_id="SYNTH-CANDIDATE",
        reviewer_id="SYNTH-REVIEWER", submission_id="SYNTH-SUBMISSION",
        artifacts=ARTIFACTS, evidence=evidence(), replay_digest=REPLAY,
        lineage_id="SYNTH-LINEAGE", blind_windows=(WINDOW,), now=NOW,
    )
    args.update(overrides)
    return service.review(**args)


def test_matching_submission_and_gates_record_pass_without_qualification(tmp_path):
    service, _, reviews = setup(tmp_path)
    record = call(service)
    assert record.decision is ReviewDecision.PASS
    assert record.hard_failures == ()
    assert reviews.get(record.review_id) == record


def test_g7_replay_digest_mismatch_is_rejected(tmp_path):
    service, _, _ = setup(tmp_path)
    with pytest.raises(AuditCoordinationRejected, match="G7-A"):
        call(service, replay_digest=sha256(b"other").hexdigest())


def test_missing_gate_is_rejected(tmp_path):
    service, _, _ = setup(tmp_path)
    with pytest.raises(AuditCoordinationRejected, match="G1"):
        call(service, evidence=evidence()[:-1])


def test_nonpassing_gate_is_inconclusive(tmp_path):
    service, _, reviews = setup(tmp_path)
    record = call(service, evidence=evidence(finding=Finding.FAIL))
    assert record.decision is ReviewDecision.INCONCLUSIVE
    assert reviews.verify() == 1


def test_expired_gate_is_inconclusive(tmp_path):
    service, _, _ = setup(tmp_path)
    expired = tuple(
        GateEvidence(
            gate=item.gate, finding=item.finding, version=item.version,
            artifact=item.artifact, observed_at=NOW - timedelta(days=3),
            expires_at=NOW - timedelta(days=1),
        )
        for item in evidence()
    )
    record = call(service, evidence=expired)
    assert record.decision is ReviewDecision.INCONCLUSIVE


def test_blind_overlap_rejects_candidate(tmp_path):
    service, exposures, _ = setup(tmp_path)
    exposures.record(
        "SYNTH-EXPOSURE", "SYNTH-LINEAGE",
        SyntheticBlindWindow("SYNTH-TEST-SERIES", NOW.date(), (NOW + timedelta(days=2)).date()),
        ExposureKind.DATA_SEEN,
    )
    record = call(service)
    assert record.decision is ReviewDecision.REJECT
    assert record.hard_failures == ("BLIND_SAMPLE_EXPOSED",)


def test_changed_candidate_artifacts_are_rejected(tmp_path):
    service, _, _ = setup(tmp_path)
    changed = SubmissionArtifacts(b"changed code", b"{}", b"[]", b"protocol")
    with pytest.raises(AuditCoordinationRejected, match="submission"):
        call(service, artifacts=changed)


def test_review_is_not_a_research_qualification(tmp_path):
    service, _, _ = setup(tmp_path)
    record = call(service)
    assert not hasattr(record, "qualification")
    assert not hasattr(record, "admission_status")
