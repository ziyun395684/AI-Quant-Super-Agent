"""Cross-version vetoes follow recorded bindings, never merely shared code."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

import pytest

from poc.assets.synthetic_registry import (
    AssetConflict,
    AssetRejected,
    AssetState,
    SyntheticAssetRegistry,
)
from poc.audit.synthetic_review import (
    ReviewDecision,
    ReviewIntegrityError,
    ReviewRejected,
    SyntheticReviewLedger,
)
from poc.research.synthetic_invalidation_bridge import PropagationRejected
from poc.research.synthetic_r_admission import SyntheticRAdmissionAuthority

from . import test_m10_independent_r_admission as admissions
from .test_m08_synthetic_review_ledger import record
from .test_v33_t20_invalidation import LATER, NOW, setup_queue
from .test_v33_t24_veto import veto


def register(assets, name, digest, code, review=None):
    key = "SYNTH-" + name
    assets.register(key, digest * 64, code * 64, event_id=key + "-REG", now=NOW)
    if review:
        assets.attach_review(key, review.review_id, event_id=key + "-REVIEW", now=NOW)
    return key


def assert_queue(queue):
    for index in ("1", "3"):
        assert queue.state("task-" + index) == "BLOCKED"
        assert queue.candidate_state("candidate-" + index) == "BLOCKED"
        with pytest.raises(PropagationRejected):
            queue.execute("task-" + index, now=LATER, action=lambda: pytest.fail("revoked work"))
    queue.claim("task-2", now=LATER)
    assert queue.execute("task-2", now=LATER, action=lambda: "unrelated") == "unrelated"


@pytest.mark.parametrize("split", [False, True])
def test_v33_t24_bound_source_reaches_old_r_and_claimed_queue(tmp_path, split):
    queue, _, _ = setup_queue(tmp_path)
    queue.claim("task-3", now=NOW)
    audit_path = tmp_path / "audit.db" if split else queue.database
    reviews = SyntheticReviewLedger(audit_path)
    assets = SyntheticAssetRegistry(queue.database, reviews)
    old = admissions._append_review(reviews)
    authority_path = tmp_path / "r.db"
    authority = SyntheticRAdmissionAuthority(authority_path, reviews)
    args = {
        "review_id": old.review_id,
        "version": admissions.VERSION,
        "prerequisites": admissions.GATES,
        "now": admissions.NOW,
    }
    original = authority.admit(admission_id="RADM-ORIGINAL", **args)
    assert original.r_evidence is not None
    # The rejected archive reaches the first alias. The second alias has a
    # different submission and shares a prior candidate with the R receipt.
    later = replace(old, review_id="SYNTH-LATER", submission_digest="c" * 64)
    reviews.append(later)
    register(assets, "ARCHIVE", "d", "1")
    register(assets, "ALIAS", "d", "2", later)
    register(assets, "ORIGINAL", "e", "3", old)
    independent = replace(
        old, review_id="SYNTH-SAFE", candidate_id="SYNTH-OTHER", submission_digest="a" * 64
    )
    reviews.append(independent)
    register(assets, "SAFE", "f", "1", independent)
    rejected = veto(replace(record(), submission_digest="d" * 64))
    digest = reviews.append(rejected)
    # A read-only consumer reopening just the audit database must not revive R.
    reopened = SyntheticReviewLedger(audit_path)
    authority = SyntheticRAdmissionAuthority(authority_path, reopened)
    assert reopened.get(old.review_id) == old
    assert reopened.veto(old) == reopened.veto(later) == rejected
    assert not reopened.has_veto(independent)
    assert authority.get(original.admission_id) == original
    assert authority.pass_for_review(old.review_id) is None
    assert authority.admit(admission_id="RADM-RETRY", **args).reason_code == "REVIEW_VETO"
    assets = SyntheticAssetRegistry(queue.database, reopened)
    assert reopened.append(rejected) == digest
    for name in ("SYNTH-ARCHIVE", "SYNTH-ALIAS", "SYNTH-ORIGINAL"):
        assert assets.get(name).state == AssetState.INVALIDATED
        assert [e[1] for e in assets.verify_events(name)].count("INVALIDATED") == 1
    assert assets.get("SYNTH-SAFE").state == AssetState.REVIEWED
    assert_queue(queue)


@pytest.mark.parametrize("binding", ["none", "before", "after"])
def test_v33_t24_relabel_cannot_escape_transitive_submission_veto(tmp_path, binding):
    path = tmp_path / "audit.db"
    db = tmp_path / "research.db" if binding != "none" else None
    reviews = SyntheticReviewLedger(path, research_database=db if binding == "before" else None)
    first = replace(record(), submission_digest="a" * 64)
    renamed = replace(first, review_id="SYNTH-TWO", candidate_id="SYNTH-COPY")
    third = replace(renamed, review_id="SYNTH-THREE", submission_digest="b" * 64)
    rejected = veto(replace(first, submission_digest="c" * 64))
    for entry in (third, renamed, first, rejected):
        reviews.append(entry)
    reviews = SyntheticReviewLedger(path, research_database=db)
    assert reviews.veto(third) == rejected
    for item in (first, renamed, third):
        with pytest.raises(ReviewRejected, match="veto"):
            reviews.append(
                replace(item, review_id="SYNTH-HUMAN", candidate_id="SYNTH-NEW", created_at=LATER)
            )
    assert reviews.verify() == 4


def test_v33_t24_late_inconclusive_evidence_connects_an_existing_source(tmp_path):
    queue, _, _ = setup_queue(tmp_path)
    queue.claim("task-3", now=NOW)
    reviews = SyntheticReviewLedger(tmp_path / "audit.db", research_database=queue.database)
    old = replace(record(), submission_digest="b" * 64)
    reviews.append(old)
    rejection = veto(replace(old, candidate_id="SYNTH-ARCHIVE", submission_digest="d" * 64))
    reviews.append(rejection)
    assert queue.state("task-3") == "CLAIMED" and not reviews.has_veto(old)
    new = replace(
        old,
        review_id="SYNTH-LATER",
        candidate_id=rejection.candidate_id,
        decision=ReviewDecision.INCONCLUSIVE,
        created_at=LATER,
    )
    reviews.append(new)
    assert reviews.get(new.review_id) == new
    assert reviews.veto(old) == rejection
    assert_queue(queue)


def test_v33_t24_rebind_repairs_legacy_partial_asset_withdrawal(tmp_path):
    path, db = tmp_path / "audit.db", tmp_path / "assets.db"
    reviews = SyntheticReviewLedger(path)
    assets = SyntheticAssetRegistry(db, reviews)
    old = record()
    reviews.append(old)
    register(assets, "ONE", "e", "1")
    register(assets, "TWO", "e", "2", old)
    # Reproduce a pre-upgrade store: one withdrawal event, its two local
    # subjects and no corresponding decision in the separate audit journal.
    with closing(sqlite3.connect(db)) as conn, conn:
        assets._append_event(
            conn, "SYNTH-REV", "SYNTH-ONE", "INVALIDATED", {"reason": "RETRACTED"}, LATER
        )
        conn.execute(
            "UPDATE synthetic_assets SET state='INVALIDATED',invalidation_reason='RETRACTED',"
            "updated_at=? WHERE asset_id='SYNTH-ONE'",
            (LATER.isoformat(timespec="microseconds"),),
        )
        conn.executemany(
            "INSERT INTO synthetic_veto_subjects VALUES(?,'SYNTH-REV')",
            [("SYNTH-ONE",), ("e" * 64,)],
        )
    before = assets.verify_events("SYNTH-ONE")
    for _ in range(2):
        assets = SyntheticAssetRegistry(db, SyntheticReviewLedger(path))
        assert assets.verify_events("SYNTH-ONE") == before
        assert assets.get("SYNTH-TWO").state == AssetState.INVALIDATED
        assert len(assets.verify_events("SYNTH-TWO")) == 3
    detached = SyntheticReviewLedger(path)
    assert detached.get(old.review_id) == old and detached.verify() == 1
    assert detached.has_veto(old) and detached.veto(old) is None


@pytest.mark.parametrize("split", [True, False])
def test_v33_t24_first_open_of_pre_projection_store_keeps_r_closed(tmp_path, split):
    path = tmp_path / "reviews.db"
    db = tmp_path / "assets.db" if split else path
    reviews, authority = admissions._authority(tmp_path)
    old = admissions._append_review(reviews)
    original = authority.admit(
        admission_id="RADM-LEGACY",
        review_id=old.review_id,
        version=admissions.VERSION,
        prerequisites=admissions.GATES,
        now=admissions.NOW,
    )
    assets = SyntheticAssetRegistry(db, reviews)
    register(assets, "ARCHIVE", "d", "1", old)
    report = b"unlisted child"
    rejection = veto(
        replace(record(), submission_digest="d" * 64, evidence_digest=sha256(report).hexdigest())
    )
    reviews.append(rejection, report=report)
    # Expose the pre-upgrade schema in this disposable fixture, keeping all
    # historical events, reports, binding identity and R records unchanged.
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE synthetic_review_revocations RENAME TO unused_new_projection")
    detached = SyntheticReviewLedger(path)
    authority = SyntheticRAdmissionAuthority(tmp_path / "admissions.db", detached)
    assert authority.get(original.admission_id) == original and original.r_evidence is not None
    assert detached.get(old.review_id) == old and detached.report(rejection.review_id) == report
    if split:
        with pytest.raises(ReviewIntegrityError, match="rebind"):
            authority.pass_for_review(old.review_id)
        with pytest.raises(ReviewRejected):
            detached.bind_research(tmp_path / "wrong.db")
        with pytest.raises(ReviewIntegrityError, match="rebind"):
            SyntheticReviewLedger(path).has_veto(old)
        detached.bind_research(db)
    assert detached.veto(old) == rejection
    assert authority.pass_for_review(old.review_id) is None
    assert SyntheticReviewLedger(path).veto(old) == rejection


def test_v33_t24_audit_event_cannot_be_relabelled_as_manual(tmp_path):
    db = tmp_path / "registry.db"
    reviews = SyntheticReviewLedger(db)
    assets = SyntheticAssetRegistry(db, reviews)
    key = register(assets, "ONE", "e", "1")
    reviews.append(veto(replace(record(), submission_digest="e" * 64)))
    event = assets.verify_events(key)[-1][0]
    forged = json.dumps({"reason": "RETRACTED", "event_id": event}).encode()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_asset_events SET payload=?,event_digest=? WHERE event_id=?",
            (forged, sha256(forged).hexdigest(), event),
        )
        conn.execute("UPDATE synthetic_assets SET invalidation_reason='RETRACTED'")
    with pytest.raises(AssetConflict):
        assets.verify_events(key)


@pytest.mark.parametrize("audit_veto", [False, True])
def test_v33_t24_existing_aliases_rollback_then_revoke_together(tmp_path, audit_veto):
    queue, _, _ = setup_queue(tmp_path)
    queue.claim("task-3", now=NOW)
    path = tmp_path / "audit.db"
    reviews = SyntheticReviewLedger(path)
    assets = SyntheticAssetRegistry(queue.database, reviews)
    first = record()
    other = replace(
        first, candidate_id="SYNTH-OTHER", review_id="SYNTH-OLD", submission_digest="b" * 64
    )
    for item in (first, other):
        reviews.append(item)
    register(assets, "ONE", "e", "1", first)
    register(assets, "TWO", "e", "2", other)
    register(assets, "PENDING", "e", "3")
    register(assets, "SAFE", "f", "1")

    def revoke():
        if audit_veto:
            return reviews.append(veto(first))
        return assets.invalidate("SYNTH-ONE", "SOURCE_RETRACTED", event_id="SYNTH-REV", now=LATER)

    with closing(sqlite3.connect(queue.database)) as conn, conn:
        conn.execute("""
            CREATE TRIGGER reject_block BEFORE UPDATE ON research_queue
            WHEN new.task_id='task-3' AND new.status='BLOCKED'
            BEGIN SELECT RAISE(ABORT, 'rollback at alias source'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="rollback at alias source"):
        revoke()
    assert reviews.verify() == 2 and not reviews.has_veto(other)
    assert assets.get("SYNTH-ONE").state == assets.get("SYNTH-TWO").state == AssetState.REVIEWED
    assert assets.get("SYNTH-PENDING").state == AssetState.CANDIDATE
    assert queue.state("task-1") == "PENDING" and queue.state("task-3") == "CLAIMED"
    with closing(sqlite3.connect(queue.database)) as conn, conn:
        conn.execute("DROP TRIGGER reject_block")
    receipt = revoke()
    reviews = SyntheticReviewLedger(path)
    assets = SyntheticAssetRegistry(queue.database, reviews)
    assert revoke() == receipt
    for name in ("SYNTH-ONE", "SYNTH-TWO", "SYNTH-PENDING"):
        assert assets.get(name).state == AssetState.INVALIDATED
        assert [e[1] for e in assets.verify_events(name)].count("INVALIDATED") == 1
    with pytest.raises(AssetRejected):
        register(assets, "LATE", "e", "4")
    with pytest.raises(AssetRejected):
        assets.attach_review("SYNTH-PENDING", other.review_id, event_id="SYNTH-TRY", now=LATER)
    with pytest.raises(ReviewRejected, match="veto"):
        reviews.append(replace(other, review_id="SYNTH-RETRY", candidate_id="SYNTH-RENAME"))
    assert assets.get("SYNTH-SAFE").state == AssetState.CANDIDATE
    assert_queue(queue)
