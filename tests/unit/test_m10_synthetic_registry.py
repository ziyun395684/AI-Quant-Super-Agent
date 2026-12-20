from datetime import UTC, datetime
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger
from poc.assets.synthetic_registry import (
    AssetConflict, AssetRejected, AssetState, SyntheticAssetRegistry,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)
D1 = sha256(b"candidate").hexdigest()
D2 = sha256(b"code").hexdigest()
D3 = sha256(b"submission").hexdigest()
D4 = sha256(b"evidence").hexdigest()


def setup(tmp_path):
    db = tmp_path / "assets.sqlite"
    reviews = SyntheticReviewLedger(db)
    registry = SyntheticAssetRegistry(db, reviews)
    return registry, reviews


def add_pass(reviews, review_id="SYNTH-REVIEW"):
    reviews.append(ReviewRecord(
        review_id=review_id, candidate_id="SYNTH-CANDIDATE",
        reviewer_id="SYNTH-REVIEWER", submission_digest=D3, evidence_digest=D4,
        decision=ReviewDecision.PASS, hard_failures=(), reason_code="GATES_PASS",
        created_at=NOW,
    ))


def test_register_candidate_and_attach_passing_synthetic_review(tmp_path):
    registry, reviews = setup(tmp_path)
    add_pass(reviews)
    item = registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    assert item.state == AssetState.CANDIDATE
    reviewed = registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW",
                                      event_id="SYNTH-EVENT-2", now=NOW)
    assert reviewed.state == AssetState.REVIEWED
    assert reviewed.review_digest == sha256(reviews.get("SYNTH-REVIEW").manifest()).hexdigest()
    assert len(registry.events("SYNTH-ASSET")) == 2


def test_old_pass_with_later_veto_cannot_promote(tmp_path):
    from dataclasses import replace

    registry, reviews = setup(tmp_path)
    add_pass(reviews)
    reviews.append(replace(reviews.get("SYNTH-REVIEW"), review_id="SYNTH-VETO",
                           decision=ReviewDecision.REJECT, hard_failures=("LOOKAHEAD",)))
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    with pytest.raises(AssetRejected, match="veto"):
        registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW", event_id="SYNTH-EVENT-2", now=NOW)
    assert registry.get("SYNTH-ASSET").state == AssetState.CANDIDATE


def test_rejected_review_cannot_promote_candidate(tmp_path):
    registry, reviews = setup(tmp_path)
    reviews.append(ReviewRecord(
        review_id="SYNTH-REVIEW", candidate_id="SYNTH-CANDIDATE",
        reviewer_id="SYNTH-REVIEWER", submission_digest=D3, evidence_digest=D4,
        decision=ReviewDecision.REJECT, hard_failures=("LOOKAHEAD_BIAS",),
        reason_code="LOOKAHEAD_BIAS", created_at=NOW,
    ))
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    with pytest.raises(AssetRejected, match="passing synthetic review"):
        registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW",
                               event_id="SYNTH-EVENT-2", now=NOW)


def test_invalidated_asset_cannot_be_promoted_or_resurrected(tmp_path):
    registry, reviews = setup(tmp_path)
    add_pass(reviews)
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    invalid = registry.invalidate("SYNTH-ASSET", "SOURCE_INVALIDATED",
                                  event_id="SYNTH-EVENT-2", now=NOW)
    assert invalid.state == AssetState.INVALIDATED
    with pytest.raises(AssetRejected, match="invalidated"):
        registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW",
                               event_id="SYNTH-EVENT-3", now=NOW)
    with pytest.raises(AssetRejected, match="invalidated"):
        registry.archive("SYNTH-ASSET", event_id="SYNTH-EVENT-4", now=NOW)


def test_asset_identity_is_immutable(tmp_path):
    registry, _ = setup(tmp_path)
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    with pytest.raises(AssetConflict):
        registry.register("SYNTH-ASSET", D3, D2, event_id="SYNTH-EVENT-2", now=NOW)


def test_event_identity_conflict_is_rejected(tmp_path):
    registry, _ = setup(tmp_path)
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    with pytest.raises(AssetConflict):
        registry.invalidate("SYNTH-ASSET", "SOURCE_INVALIDATED",
                            event_id="SYNTH-EVENT-1", now=NOW)


def test_archive_is_terminal_for_review_promotion(tmp_path):
    registry, reviews = setup(tmp_path)
    add_pass(reviews)
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    registry.archive("SYNTH-ASSET", event_id="SYNTH-EVENT-2", now=NOW)
    with pytest.raises(AssetRejected, match="archived"):
        registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW",
                               event_id="SYNTH-EVENT-3", now=NOW)


def test_exact_review_attachment_retry_is_idempotent(tmp_path):
    registry, reviews = setup(tmp_path)
    add_pass(reviews)
    registry.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-EVENT-1", now=NOW)
    first = registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW",
                                   event_id="SYNTH-EVENT-2", now=NOW)
    second = registry.attach_review("SYNTH-ASSET", "SYNTH-REVIEW",
                                    event_id="SYNTH-EVENT-2", now=NOW)
    assert first == second
    assert len(registry.events("SYNTH-ASSET")) == 2
