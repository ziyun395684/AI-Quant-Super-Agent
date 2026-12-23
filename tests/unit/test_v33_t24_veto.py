"""A06 revocation must reach existing M10 and M11 consumers, including claimed work."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256

import pytest

from poc.assets.synthetic_registry import AssetRejected, AssetState, SyntheticAssetRegistry
from poc.audit.synthetic_review import (
    ReviewDecision,
    ReviewIntegrityError,
    ReviewRejected,
    SyntheticReviewLedger,
)
from poc.memory.synthetic_store import MemoryRejected, ReviewedMemory
from poc.research.synthetic_invalidation_bridge import PropagationRejected, ResearchQueue

from .test_m08_synthetic_review_ledger import record
from .test_m11_synthetic_store import HISTORY, publish
from .test_v33_t20_invalidation import LATER, NOW, enqueue, setup_queue


def veto(first):
    return replace(
        first,
        review_id="SYNTH-NEW-VETO",
        decision=ReviewDecision.REJECT,
        hard_failures=("MISSING_TRIAL",),
        reason_code="MISSING_TRIAL",
        created_at=LATER,
    )


@pytest.mark.parametrize("separate", [True, False])
def test_v33_t24_post_review_veto_blocks_descendants_and_old_authority(tmp_path, separate):
    q, parent, untouched = setup_queue(tmp_path)
    db = q.database
    audit = tmp_path / "audit.db" if separate else db
    reviews = SyntheticReviewLedger(audit)
    assets = SyntheticAssetRegistry(db, reviews)
    first = replace(record(), submission_digest="a" * 64)
    reviews.append(first)
    assets.register("SYNTH-X", "d" * 64, "1" * 64, event_id="SYNTH-X-REG", now=NOW)
    assets.attach_review("SYNTH-X", first.review_id, event_id="SYNTH-X-ATTACH", now=NOW)
    day = timedelta(days=1)
    child = parent
    for i, char in enumerate("ef", 1):
        end = HISTORY + 10 * i * day
        child = publish(
            q.memory,
            source=char * 64,
            now=NOW,
            expires_at=NOW + day,
            start=end - day,
            end=end,
            visible_at=end,
            parents=(child,),
        )
        q.memory.approve(child, now=NOW)
    enqueue(q, "derived", child)
    q.claim("task-derived", now=NOW)
    q.claim("task-1", now=NOW)
    rejection = veto(first)
    digest = reviews.append(rejection)
    reopened = SyntheticReviewLedger(audit)
    assets = SyntheticAssetRegistry(db, reopened)
    assert assets.get("SYNTH-X").state == AssetState.INVALIDATED
    assert reopened.append(rejection) == digest
    assert len(assets.verify_events("SYNTH-X")) == 3
    assert reopened.get(first.review_id) == first and reopened.has_veto(first)
    assert reopened.veto(first) == rejection
    q = ResearchQueue(db, ReviewedMemory(db))
    for key in ("1", "2", "derived"):
        assert q.candidate_state("candidate-" + key) == q.state("task-" + key) == "BLOCKED"
        with pytest.raises(PropagationRejected):
            q.execute("task-" + key, now=LATER, action=lambda: pytest.fail("revoked work"))
    with pytest.raises(ValueError):
        enqueue(q, "late", child, now=NOW)
    with pytest.raises(MemoryRejected):
        q.memory.approve(parent, reviewer="A06", now=LATER)
    with pytest.raises(AssetRejected):
        assets.attach_review("SYNTH-X", first.review_id, event_id="SYNTH-X-AGAIN", now=LATER)
    with pytest.raises(AssetRejected):
        assets.register("SYNTH-ALIAS", "d" * 64, "1" * 64, event_id="SYNTH-CLONE", now=LATER)
    q.claim("task-3", now=LATER)
    assert q.execute("task-3", now=LATER, action=lambda: untouched) == untouched


@pytest.mark.parametrize("role", ["SYNTH-A00", "SYNTH-HUMAN", "SYNTH-A06"])
def test_v33_t24_duplicate_pass_and_relabeling_do_not_overwrite_a_veto(tmp_path, role):
    reviews = SyntheticReviewLedger(tmp_path / "audit.db")
    first = record()
    reviews.append(first)
    reviews.append(veto(first))
    for retry in (
        first,
        replace(first, review_id="SYNTH-LATER", reviewer_id=role, submission_digest="a" * 64),
        replace(first, review_id="SYNTH-RENAMED", reviewer_id=role, candidate_id="SYNTH-COPY"),
    ):
        with pytest.raises(ReviewRejected, match="veto"):
            reviews.append(retry)
    assert reviews.verify() == 2


def test_v33_t24_separate_review_binding_prevents_skipping_authority(tmp_path):
    audit, db = tmp_path / "audit.db", tmp_path / "queue.db"
    reviews = SyntheticReviewLedger(audit, research_database=db)
    reviews.bind_research(db)
    with pytest.raises(ReviewRejected):
        SyntheticReviewLedger(audit, research_database=tmp_path / "other.db")
    with pytest.raises(ReviewRejected):
        SyntheticReviewLedger(tmp_path / "new.db", research_database=db)
    reviews.append(veto(replace(record(), submission_digest="a" * 64)))
    memory = ReviewedMemory(db)
    with pytest.raises(MemoryRejected):
        publish(memory, now=NOW, source="a" * 64)


def test_v33_t24_existing_queue_without_asset_registry_obeys_local_review(tmp_path):
    queue, _, _ = setup_queue(tmp_path)
    queue.claim("task-1", now=NOW)
    ledger = SyntheticReviewLedger(queue.database)
    first = replace(record(), submission_digest="a" * 64)
    ledger.append(first)
    ledger.append(veto(first))
    assert ledger.has_veto(first)
    assert queue.state("task-1") == queue.state("task-2") == "BLOCKED"
    with pytest.raises(PropagationRejected):
        queue.claim("task-2", now=LATER)
    with pytest.raises(PropagationRejected):
        queue.execute("task-1", now=LATER, action=lambda: pytest.fail("local veto bypass"))
    assert queue.state("task-3") == "PENDING"


@pytest.mark.parametrize("earlier", [True, False])
def test_v33_t24_first_memory_obeys_local_review_even_without_assets(tmp_path, earlier):
    db = tmp_path / "review_and_queue.db"
    ledger = SyntheticReviewLedger(db)
    rejection = veto(replace(record(), submission_digest="a" * 64))
    if earlier:
        ledger.append(rejection)
    memory = ReviewedMemory(db)
    queue = ResearchQueue(db, memory)
    if not earlier:
        ledger.append(rejection)
    with pytest.raises(MemoryRejected, match="veto"):
        publish(memory, source="a" * 64, now=LATER)
    good = publish(memory, source="b" * 64, now=LATER)
    memory.approve(good, now=LATER)
    enqueue(queue, "safe", good, now=LATER)
    assert queue.state("task-safe") == "PENDING"


def test_v33_t24_report_committed_and_checked_in_review_chain(tmp_path):
    db = tmp_path / "reviews.db"
    reviews = SyntheticReviewLedger(db)
    body = b"independent nonblind evidence"
    first = replace(record(), evidence_digest=sha256(body).hexdigest())
    with pytest.raises(ReviewRejected):
        reviews.append(first, report=body + b"!")
    assert reviews.verify() == 0
    entry = reviews.append(first, report=body)
    reopened = SyntheticReviewLedger(db)
    assert reopened.append(first, report=body) == entry
    assert reopened.report(first.review_id) == body
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DELETE FROM synthetic_review_reports")
    with pytest.raises(ReviewIntegrityError):
        reopened.verify()
    with pytest.raises(ReviewIntegrityError):
        reopened.report(first.review_id)


def test_v33_t24_old_r_admission_no_longer_usable(tmp_path):
    from .test_m10_independent_r_admission import (
        GATES,
        VERSION,
        _append_review,
        _authority,
    )
    from .test_m10_independent_r_admission import NOW as CHECKED

    reviews, authority = _authority(tmp_path)
    passing = _append_review(reviews)
    admission = authority.admit(
        admission_id="RADM-1",
        review_id=passing.review_id,
        version=VERSION,
        prerequisites=GATES,
        now=CHECKED,
    )
    assert authority.pass_for_review(passing.review_id) == admission
    reviews.append(veto(passing))
    assert authority.get(admission.admission_id) == admission
    assert authority.pass_for_review(passing.review_id) is None


def test_v33_t24_prior_asset_memory_link_is_revoked(tmp_path):
    from .test_m10_m11_invalidation_bridge import setup

    assets, memories, bridge = setup(tmp_path)
    first = record()
    reviews = SyntheticReviewLedger(tmp_path / "cross-module.sqlite")
    reviews.append(first)
    assets.attach_review("SYNTH-ASSET", first.review_id, event_id="SYNTH-BIND", now=NOW)
    reviews.append(veto(first))
    with pytest.raises(MemoryRejected):
        memories.get("MEMORY_01", actor="A02", as_of=LATER)
    with pytest.raises(ValueError):
        bridge.link("SYNTH-ASSET", "MEMORY_01", as_of=LATER)


def test_v33_t24_atomic_rollback_at_queue_and_duplicate_recovery(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    q, _, _ = setup_queue(tmp_path)
    db, audit = q.database, tmp_path / "audit.db"
    reviews = SyntheticReviewLedger(audit, research_database=db)
    assets = SyntheticAssetRegistry(db, reviews)
    assets.register("SYNTH-BOUND", "a" * 64, "1" * 64, event_id="SYNTH-E", now=NOW)
    report = b"nonblind refusal"
    rejected = veto(
        replace(record(), submission_digest="a" * 64, evidence_digest=sha256(report).hexdigest())
    )
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""
            CREATE TRIGGER stop_projection BEFORE UPDATE ON research_queue
            WHEN new.status='BLOCKED'
            BEGIN SELECT RAISE(ABORT, 'outbox failed'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="outbox failed"):
        reviews.append(rejected, report=report)
    assert reviews.verify() == 0 and assets.get("SYNTH-BOUND").state == AssetState.CANDIDATE
    with pytest.raises(KeyError):
        reviews.report(rejected.review_id)
    assert q.state("task-1") == "PENDING"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DROP TRIGGER stop_projection")

    def submit():
        return SyntheticReviewLedger(audit, research_database=db).append(rejected, report=report)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(submit)
        b = pool.submit(submit)
        assert a.result(timeout=15) == b.result(timeout=15)
    assert reviews.verify() == 1 and reviews.report(rejected.review_id) == report
    assert q.state("task-1") == "BLOCKED" and len(assets.verify_events("SYNTH-BOUND")) == 2


def test_v33_t24_preexisting_asset_invalidation_blocks_queue(tmp_path):
    q, parent, _ = setup_queue(tmp_path)
    q.claim("task-1", now=NOW)
    reviews = SyntheticReviewLedger(tmp_path / "audit.db")
    assets = SyntheticAssetRegistry(q.database, reviews)
    assets.register("SYNTH-X", "a" * 64, "b" * 64, event_id="SYNTH-REG", now=NOW)
    for _ in range(2):
        assets.invalidate("SYNTH-X", "SOURCE_RETRACTED", event_id="SYNTH-REV", now=LATER)
    assert q.state("task-1") == q.state("task-2") == "BLOCKED"
    with pytest.raises(PropagationRejected):
        enqueue(q, "another", parent, now=NOW)
    with pytest.raises(AssetRejected):
        assets.register("SYNTH-ALIAS", "a" * 64, "d" * 64, event_id="SYNTH-REG2", now=LATER)


def test_v33_t24_binding_rejects_hidden_writes_and_unbound_reopen(tmp_path):
    host = tmp_path / "audit.db"
    research = tmp_path / "reviewed.db"
    other = tmp_path / "other.db"
    SyntheticReviewLedger(host, research_database=research)
    with pytest.raises(ReviewRejected):
        SyntheticReviewLedger(host, research_database=other)
    assert not other.exists()
    with pytest.raises(ReviewRejected):
        SyntheticReviewLedger(host).append(veto(record()))


def test_v33_t24_admission_pipeline_returns_revoked_asset(tmp_path):
    from poc.security.synthetic_blind_exposure import ExposureKind

    from .test_m08_m10_admission_pipeline import NOW as ISSUED
    from .test_m08_m10_admission_pipeline import WINDOW, args, setup

    pipeline, exposure, assets = setup(tmp_path)
    review, asset = pipeline.review_candidate(
        asset_id="SYNTH-ASSET", event_id="SYNTH-BIND", now=ISSUED, **args()
    )
    assert review.decision is ReviewDecision.PASS and asset.state == AssetState.REVIEWED
    exposure.record("SYNTH-EXPOSURE", "SYNTH-LINEAGE", WINDOW, ExposureKind.DATA_SEEN)
    rejection, denied = pipeline.review_candidate(
        asset_id="SYNTH-ASSET",
        event_id="SYNTH-REJECT",
        now=ISSUED + timedelta(hours=1),
        **(args() | {"review_id": "SYNTH-NEW"}),
    )
    assert rejection.decision is ReviewDecision.REJECT
    assert denied == assets.get("SYNTH-ASSET") and denied.state == AssetState.INVALIDATED
    with pytest.raises(ReviewRejected):
        pipeline.review_candidate(
            asset_id="SYNTH-ASSET", event_id="SYNTH-RETURN", now=ISSUED, **args()
        )
