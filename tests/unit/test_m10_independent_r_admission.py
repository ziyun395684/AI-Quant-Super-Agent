import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import (
    ReviewDecision,
    ReviewRecord,
    SyntheticReviewLedger,
)
from poc.research.synthetic_admission import (
    Finding,
    Gate,
    GateEvidence,
    check_research_evidence,
    prerequisite_digest,
)
from poc.research.synthetic_r_admission import (
    AdmissionIntegrityError,
    AdmissionRejected,
    SyntheticRAdmissionAuthority,
)

VERSION = "a" * 64
T0 = datetime(2026, 1, 2, tzinfo=UTC)
T1 = T0 + timedelta(days=1)
T2 = T1 + timedelta(days=1)
NOW = T1 + timedelta(hours=1)
GATES = tuple(
    GateEvidence(g, Finding.PASS, VERSION, "b" * 64, T0, T2) for g in Gate if g is not Gate.R
)
DIGEST = prerequisite_digest(GATES)


def _append_review(
    ledger: SyntheticReviewLedger,
    *,
    review_id: str = "SYNTH-REV-1",
    decision: ReviewDecision = ReviewDecision.PASS,
    evidence_digest: str = DIGEST,
    created_at: datetime = T1,
    hard_failures: tuple[str, ...] = (),
    reason_code: str = "SYNTHETIC_GATES_PASS",
) -> ReviewRecord:
    record = ReviewRecord(
        review_id=review_id,
        candidate_id="SYNTH-CAND-1",
        reviewer_id="SYNTH-REVIEWER-1",
        submission_digest="b" * 64,
        evidence_digest=evidence_digest,
        decision=decision,
        hard_failures=hard_failures,
        reason_code=reason_code,
        created_at=created_at,
    )
    ledger.append(record)
    return record


def _authority(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    reviews = SyntheticReviewLedger(tmp_path / "reviews.db")
    return reviews, SyntheticRAdmissionAuthority(tmp_path / "admissions.db", reviews)


def test_later_veto_blocks_old_pass_and_new_review_id(tmp_path):
    from poc.audit.synthetic_review import ReviewRejected

    reviews, authority = _authority(tmp_path)
    passing = _append_review(reviews)
    _append_review(
        reviews,
        review_id="SYNTH-VETO",
        decision=ReviewDecision.REJECT,
        hard_failures=("LOOKAHEAD",),
    )
    with pytest.raises(ReviewRejected, match="audit veto"):
        _append_review(reviews, review_id="SYNTH-NEW-PASS")
    denied = authority.admit(
        admission_id="RADM-VETO",
        review_id=passing.review_id,
        version=VERSION,
        prerequisites=GATES,
        now=NOW,
    )
    assert denied.reason_code == "REVIEW_VETO" and denied.r_evidence is None


def test_passing_independent_review_issues_bound_r_evidence(tmp_path):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews)
    record = authority.admit(
        admission_id="RADM-1",
        review_id=review.review_id,
        version=VERSION,
        prerequisites=GATES,
        now=NOW,
    )
    assert record.finding is Finding.PASS
    assert record.reason_code == "SYNTHETIC_R_PASS"
    assert record.prerequisite_digest == DIGEST
    r_evidence = record.r_evidence
    assert r_evidence is not None
    assert r_evidence.gate is Gate.R
    assert r_evidence.prerequisites == DIGEST
    assert r_evidence.artifact == sha256(review.manifest()).hexdigest()
    assert r_evidence.observed_at == NOW
    assert r_evidence.expires_at == T2
    assert check_research_evidence(VERSION, (*GATES, r_evidence), now=NOW) == DIGEST
    assert authority.get("RADM-1") == record
    assert authority.verify() == 1


@pytest.mark.parametrize(
    ("prerequisites", "now", "reason"),
    [
        ((replace(GATES[0], finding=Finding.VETO), *GATES[1:]), NOW, "PREREQUISITE_VETO"),
        ((replace(GATES[0], finding=Finding.FAIL), *GATES[1:]), NOW, "PREREQUISITE_NOT_PASSING"),
        (
            (replace(GATES[0], finding=Finding.INVALIDATED), *GATES[1:]),
            NOW,
            "PREREQUISITE_NOT_PASSING",
        ),
        ((replace(GATES[0], version="d" * 64), *GATES[1:]), NOW, "FROZEN_VERSION_MISMATCH"),
        (GATES, T2, "PREREQUISITE_NOT_CURRENT"),
        (GATES[:-1], NOW, "INCOMPLETE_PREREQUISITES"),
        (
            (*GATES, GateEvidence(Gate.R, Finding.PASS, VERSION, "c" * 64, T1, T2, DIGEST)),
            NOW,
            "PREREQUISITE_CONTAINS_R",
        ),
    ],
)
def test_invalid_prerequisites_record_zero_qualified_rejection(
    tmp_path, prerequisites, now, reason
):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews)
    record = authority.admit(
        admission_id="RADM-REJ",
        review_id=review.review_id,
        version=VERSION,
        prerequisites=prerequisites,
        now=now,
    )
    assert record.finding is Finding.FAIL
    assert record.reason_code == reason
    assert record.r_evidence is None
    assert authority.get("RADM-REJ") == record
    assert authority.verify() == 1


@pytest.mark.parametrize(
    ("review_args", "now", "reason"),
    [
        ({"evidence_digest": "f" * 64}, NOW, "REVIEW_DOES_NOT_BIND_PREREQUISITES"),
        (
            {
                "decision": ReviewDecision.REJECT,
                "hard_failures": ("BLIND_SAMPLE_EXPOSED",),
                "reason_code": "BLIND_SAMPLE_EXPOSED",
            },
            NOW,
            "REVIEW_NOT_PASS",
        ),
        (
            {
                "decision": ReviewDecision.INCONCLUSIVE,
                "reason_code": "GATE_EVIDENCE_NOT_PASSING_OR_CURRENT",
            },
            NOW,
            "REVIEW_NOT_PASS",
        ),
        ({"created_at": T0 - timedelta(seconds=1)}, NOW, "REVIEW_PRECEDES_EVIDENCE"),
        ({"created_at": T2}, NOW, "REVIEW_IN_FUTURE"),
    ],
)
def test_review_must_be_passing_independent_and_bound(tmp_path, review_args, now, reason):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews, **review_args)
    record = authority.admit(
        admission_id="RADM-REV",
        review_id=review.review_id,
        version=VERSION,
        prerequisites=GATES,
        now=now,
    )
    assert record.finding is Finding.FAIL
    assert record.reason_code == reason
    assert record.r_evidence is None


def test_missing_review_records_rejection_without_r_evidence(tmp_path):
    _, authority = _authority(tmp_path)
    record = authority.admit(
        admission_id="RADM-MISSING",
        review_id="SYNTH-NO-SUCH-REVIEW",
        version=VERSION,
        prerequisites=GATES,
        now=NOW,
    )
    assert record.finding is Finding.FAIL
    assert record.reason_code == "REVIEW_MISSING"
    assert record.r_evidence is None


def test_duplicate_admission_id_is_idempotent_but_conflicts_are_refused(tmp_path):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews)
    kwargs = {
        "admission_id": "RADM-1",
        "review_id": review.review_id,
        "version": VERSION,
        "prerequisites": GATES,
        "now": NOW,
    }
    first = authority.admit(**kwargs)
    assert authority.admit(**kwargs) == first
    assert authority.verify() == 1
    with pytest.raises(AdmissionRejected, match="different content"):
        authority.admit(**{**kwargs, "now": NOW + timedelta(seconds=1)})


def test_tampered_admission_journal_and_review_chain_are_detected(tmp_path):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews)
    authority.admit(
        admission_id="RADM-1",
        review_id=review.review_id,
        version=VERSION,
        prerequisites=GATES,
        now=NOW,
    )
    with sqlite3.connect(tmp_path / "admissions.db") as conn:
        conn.execute(
            "UPDATE synthetic_r_admissions SET manifest=? WHERE admission_id='RADM-1'",
            (b'{"tampered":true}',),
        )
    with pytest.raises(AdmissionIntegrityError):
        authority.verify()
    with pytest.raises(AdmissionIntegrityError):
        authority.get("RADM-1")

    reviews2, authority2 = _authority(tmp_path / "second")
    conflict = _append_review(reviews2)
    with sqlite3.connect(tmp_path / "second" / "reviews.db") as conn:
        conn.execute(
            "UPDATE synthetic_reviews SET manifest=? WHERE review_id=?",
            (b'{"tampered":true}', conflict.review_id),
        )
    with pytest.raises(AdmissionIntegrityError, match="review chain"):
        authority2.admit(
            admission_id="RADM-2",
            review_id=conflict.review_id,
            version=VERSION,
            prerequisites=GATES,
            now=NOW,
        )
