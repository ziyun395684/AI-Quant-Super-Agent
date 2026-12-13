import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import (
    ReviewDecision, ReviewIntegrityError, ReviewRecord, ReviewRejected, SyntheticReviewLedger,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)
D1 = sha256(b"submission").hexdigest()
D2 = sha256(b"evidence").hexdigest()


def record(review_id="SYNTH-REVIEW-1", decision=ReviewDecision.PASS, failures=()):
    return ReviewRecord(
        review_id=review_id, candidate_id="SYNTH-CANDIDATE-1",
        reviewer_id="SYNTH-REVIEWER-1", submission_digest=D1, evidence_digest=D2,
        decision=decision, hard_failures=failures, reason_code="EVIDENCE_CHECKED",
        created_at=NOW,
    )


def test_append_is_idempotent_and_survives_reopen(tmp_path):
    db = tmp_path / "review.sqlite"
    ledger = SyntheticReviewLedger(db)
    digest = ledger.append(record())
    assert ledger.append(record()) == digest
    reopened = SyntheticReviewLedger(db)
    assert reopened.get("SYNTH-REVIEW-1") == record()
    assert reopened.verify() == 1


def test_same_review_id_cannot_be_rebound(tmp_path):
    ledger = SyntheticReviewLedger(tmp_path / "review.sqlite")
    ledger.append(record())
    changed = ReviewRecord(
        review_id="SYNTH-REVIEW-1", candidate_id="SYNTH-CANDIDATE-1",
        reviewer_id="SYNTH-REVIEWER-1", submission_digest=D1,
        evidence_digest=sha256(b"changed").hexdigest(), decision=ReviewDecision.PASS,
        hard_failures=(), reason_code="EVIDENCE_CHECKED", created_at=NOW,
    )
    with pytest.raises(ReviewRejected, match="different content"):
        ledger.append(changed)


def test_pass_with_hard_failure_is_rejected():
    with pytest.raises(ReviewRejected, match="cannot contain"):
        record(decision=ReviewDecision.PASS, failures=("LOOKAHEAD",))


def test_reject_requires_hard_failure():
    with pytest.raises(ReviewRejected, match="requires at least one"):
        record(decision=ReviewDecision.REJECT)


def test_reject_with_failure_is_persisted(tmp_path):
    ledger = SyntheticReviewLedger(tmp_path / "review.sqlite")
    rejected = record(decision=ReviewDecision.REJECT, failures=("LOOKAHEAD_BIAS",))
    ledger.append(rejected)
    assert ledger.get(rejected.review_id) == rejected


def test_inconclusive_does_not_require_or_allow_hard_failure():
    assert record(decision=ReviewDecision.INCONCLUSIVE).decision is ReviewDecision.INCONCLUSIVE
    with pytest.raises(ReviewRejected):
        record(decision=ReviewDecision.INCONCLUSIVE, failures=("MISSING_EVIDENCE",))


def test_hash_chain_detects_manifest_tampering(tmp_path):
    db = tmp_path / "review.sqlite"
    ledger = SyntheticReviewLedger(db)
    ledger.append(record())
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_reviews SET manifest=? WHERE review_id=?",
            (b'{"tampered":true}', "SYNTH-REVIEW-1"),
        )
    with pytest.raises(ReviewIntegrityError):
        ledger.verify()


def test_hash_chain_detects_deleted_chain_row(tmp_path):
    db = tmp_path / "review.sqlite"
    ledger = SyntheticReviewLedger(db)
    ledger.append(record())
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DELETE FROM synthetic_review_chain")
    with pytest.raises(ReviewIntegrityError):
        ledger.verify()


def test_exact_retry_rejects_corrupted_stored_hash(tmp_path):
    db = tmp_path / "retry.sqlite"
    ledger = SyntheticReviewLedger(db)
    ledger.append(record())
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE synthetic_reviews SET entry_hash=?", ("f" * 64,))
    with pytest.raises(ReviewIntegrityError):
        ledger.append(record())
    with pytest.raises(ReviewIntegrityError):
        ledger.get(record().review_id)
