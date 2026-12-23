import json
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


def test_v33_t30_one_review_cannot_publish_two_conflicting_passes(tmp_path):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews)
    request = {
        "review_id": review.review_id,
        "version": VERSION,
        "prerequisites": GATES,
        "now": NOW,
    }
    first = authority.admit(admission_id="RADM-ONE", **request)
    with pytest.raises(AdmissionRejected):
        authority.admit(admission_id="RADM-TWO", **request)
    assert authority.verify() == 1
    assert authority.pass_for_review(review.review_id) == first


def test_v33_t30_historical_pass_is_not_current_at_expiry(tmp_path):
    reviews, authority = _authority(tmp_path)
    review = _append_review(reviews)
    saved = authority.admit(
        admission_id="RADM-EXPIRY",
        review_id=review.review_id,
        version=VERSION,
        prerequisites=GATES,
        now=NOW,
    )
    assert authority.pass_for_review(review.review_id, now=NOW) == saved
    assert authority.pass_for_review(review.review_id, now=T2) is None
    assert authority.get(saved.admission_id) == saved


@pytest.fixture
def stock(tmp_path):
    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from scripts.stock_admission_fixture import bundle

    path = tmp_path / "authority.db"
    package = bundle()
    SyntheticRAdmissionAuthority.provision_stock(path, package)
    return path, package, SyntheticAdmissionPipeline.open_stock(path)


@pytest.mark.parametrize("missing", list(Gate))
def test_v33_t30_each_receipt_is_required_before_any_promotion(stock, missing):
    from poc.assets.synthetic_registry import AssetState

    _, package, pipeline = stock
    partial = replace(package, receipts=tuple(r for r in package.receipts if r.gate != missing))
    record = pipeline.publish_stock(partial, admission_id="RADM-PARTIAL", now=NOW)
    assert record.finding is Finding.FAIL and record.r_evidence is None
    dossier = json.loads(pipeline.stock_dossier(now=NOW).payload)
    assert dossier["asset"]["state"] == AssetState.CANDIDATE
    assert dossier["status"] == "CANDIDATE"
    assert dossier["formal_qualification"] is False and dossier["active_r"] is None
    assert dossier["attempts"][0]["admission_id"] == record.admission_id
    assert len(pipeline._assets.events(package.manifest.asset_id)) == 1


@pytest.mark.parametrize(
    "field",
    [
        "asset_id",
        "protocol",
        "code",
        "parameters",
        "rules",
        "fees",
        "engine",
        "policy",
        "audit_version",
        "snapshots",
        "thresholds",
        "duplicate",
        "issuer",
        "scope",
        "partition",
        "expired",
        "future",
        "revoke_id",
        "risk",
        "cross",
        "veto",
        "exposure",
    ],
)
def test_v33_t30_bad_claim_cannot_override_issued_evidence(stock, field):
    from scripts.stock_admission_fixture import bundle

    _, package, pipeline = stock
    manifest = package.manifest
    receipts = list(package.receipts)
    wrong = "0" * 64
    if field == "asset_id":
        manifest = replace(manifest, asset_id="SYNTH-OTHER")
    elif field == "snapshots":
        manifest = replace(manifest, snapshots=(wrong, *manifest.snapshots[1:]))
    elif field == "thresholds":
        manifest = replace(manifest, thresholds=None)
    elif field == "duplicate":
        receipts.append(receipts[0])
    elif field == "cross":
        receipts[0] = bundle("SYNTH-OTHER").receipts[0]
    elif field in ("issuer", "scope", "partition", "revoke_id"):
        receipts[5] = replace(receipts[5], **{field: wrong})
    elif field == "expired":
        receipts[5] = replace(receipts[5], expires_at=NOW)
    elif field == "future":
        receipts[-1] = replace(receipts[-1], issued_at=T2)
    elif field == "risk":
        receipts[4] = replace(receipts[4], facts=())
    elif field == "exposure":
        receipts[5] = replace(receipts[5], facts=(("exposures", 2),))
    elif field == "veto":
        receipts[4] = replace(receipts[4], finding=Finding.VETO)
    else:
        manifest = replace(manifest, **{field: wrong})
    changed = replace(package, manifest=manifest, receipts=tuple(receipts))
    record = pipeline.publish_stock(changed, admission_id="RADM-WRONG", now=NOW)
    assert record.finding is Finding.FAIL and record.r_evidence is None
    document = json.loads(pipeline.stock_dossier(now=NOW).payload)
    assert document["status"] == "FAILED" and document["active_r"] is None
    assert document["asset"]["state"] == "CANDIDATE"
    assert document["attempts"][0]["reason"] == record.reason_code


def test_v33_t30_isolated_atomic_publish_idempotence_and_fresh_replay(stock, tmp_path):
    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from poc.assets.synthetic_registry import AssetRejected, AssetState

    db, package, pipeline = stock
    asset_id = package.manifest.asset_id
    request = {"admission_id": "RADM-ONE", "now": NOW}
    with pytest.raises(AssetRejected):
        pipeline._assets.attach_review(asset_id, package.review_id, event_id="SYNTH-FAKE", now=NOW)
    with pytest.raises(AdmissionRejected):
        pipeline.publish_stock(package, **request, target="FORMAL")
    with pytest.raises(AdmissionRejected):
        pipeline._reviews.admit(
            review_id=package.review_id,
            version=package.manifest.digest,
            prerequisites=package.prerequisites,
            **request,
        )
    other, _ = _authority(tmp_path / "ordinary")
    with pytest.raises(AdmissionRejected):
        SyntheticAdmissionPipeline.open_stock(tmp_path / "ordinary" / "reviews.db")
    assert other.verify() == 0
    first = pipeline.publish_stock(package, **request)
    assert first.finding is Finding.PASS
    assert (
        check_research_evidence(
            package.manifest.digest, (*package.prerequisites, first.r_evidence), now=NOW
        )
        == first.prerequisite_digest
    )
    reopened = SyntheticAdmissionPipeline.open_stock(db)
    assert reopened.publish_stock(package, **request) == first
    assert reopened._reviews.verify() == 1
    assert len(reopened._assets.verify_events(asset_id)) == 2
    doc = reopened.stock_dossier(now=NOW)
    reopened.verify_stock(doc, now=NOW)
    data = json.loads(doc.payload)
    assert data["asset"]["state"] == AssetState.REVIEWED
    assert data["status"] == "SYNTHETIC_COMPLETE" and data["formal_qualification"] is False
    assert data["active_r"]["admission_id"] == first.admission_id
    assert set(data["gates"]) == set(Gate)
    with pytest.raises(AdmissionRejected):
        reopened.publish_stock(replace(package, receipts=()), **request)
    assert reopened.stock_dossier(now=NOW) == doc


@pytest.mark.parametrize("trigger", ["veto", "expired", "withdraw", *Gate])
def test_v33_t30_invalidation_survives_reopen_and_blocks_replay(stock, trigger):
    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from poc.assets.synthetic_dossier import DossierRejected

    db, package, pipeline = stock
    asset_id = package.manifest.asset_id
    record = pipeline.publish_stock(package, admission_id="RADM-PASS", now=NOW)
    doc = pipeline.stock_dossier(now=NOW)
    at = NOW + timedelta(minutes=2)
    if trigger == "veto":
        reviews = SyntheticReviewLedger(db)
        reviews.append(
            replace(
                reviews.get(package.review_id),
                review_id="SYNTH-VETO",
                decision=ReviewDecision.REJECT,
                hard_failures=("LOOKAHEAD",),
                created_at=at,
            )
        )
    elif trigger == "withdraw":
        pipeline._assets.invalidate(asset_id, "SOURCE_WITHDRAWN", event_id="SYNTH-REVOKE", now=at)
    elif trigger == "expired":
        at = T2
    else:
        key = next(r.revoke_id for r in package.receipts if r.gate == trigger)
        pipeline.revoke_stock(key, now=at)
    with pytest.raises(DossierRejected):
        pipeline.verify_stock(doc, now=at)
    reopened = SyntheticAdmissionPipeline.open_stock(db)
    data = json.loads(reopened.stock_dossier(now=at).payload)
    assert data["status"] == "INVALIDATED" and data["active_r"] is None
    assert data["attempts"][0]["finding"] == "PASS"
    assert reopened._reviews.get(record.admission_id) == record
    assert reopened._reviews.pass_for_review(package.review_id, now=NOW) is None
    assert len(reopened._assets.verify_events(asset_id)) == 3
    with pytest.raises(AdmissionRejected):
        reopened.publish_stock(package, admission_id="RADM-PASS", now=NOW)


def test_v33_t30_two_publishers_cannot_leave_two_active_decisions(stock):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline

    db, package, pipeline = stock
    ready = Barrier(2)

    def publish(name):
        worker = SyntheticAdmissionPipeline.open_stock(db)
        ready.wait(timeout=15)
        try:
            return worker.publish_stock(package, admission_id=name, now=NOW)
        except AdmissionRejected:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(publish, ("RADM-A", "RADM-B")))
    assert sum(r is not None and r.finding is Finding.PASS for r in results) == 1
    assert pipeline._reviews.verify() == 1
    assert len(pipeline._assets.verify_events(package.manifest.asset_id)) == 2


def test_v33_t30_fault_between_record_and_asset_rolls_back(stock):
    db, package, pipeline = stock
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TRIGGER fail BEFORE UPDATE ON synthetic_assets
                       BEGIN SELECT RAISE(ABORT, 'stop publish'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="stop publish"):
        pipeline.publish_stock(package, admission_id="RADM-FAIL", now=NOW)
    assert pipeline._reviews.verify() == 0
    assert pipeline._assets.get(package.manifest.asset_id).state == "CANDIDATE"
    assert len(pipeline._assets.events(package.manifest.asset_id)) == 1


def test_v33_t30_real_stock_closure_without_g6_stays_candidate(tmp_path):
    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from scripts.stock_admission_fixture import bundle

    from .test_v33_stock_e2e import example, snapshot

    with example(tmp_path / "mission", "candidate") as (service, spec, _scope):
        report = service.run_stock(spec)
        before = snapshot(tmp_path / "mission")
        path = tmp_path / "candidate.db"
        pipeline = SyntheticAdmissionPipeline.capture_stock(path, service, spec.mission_id, now=NOW)
        data = json.loads(pipeline.stock_dossier(now=NOW).payload)
        assert data["status"] == "CANDIDATE" and data["active_r"] is None
        assert data["source"]["g6"] == "NOT_RUN"
        assert data["source"]["archive"] == report["rounds"][-1]["archive_digest"]
        with pytest.raises(AdmissionRejected):
            pipeline.publish_stock(bundle(), admission_id="RADM-OTHER", now=NOW)
        assert snapshot(tmp_path / "mission") == before


def test_v33_t30_current_r_read_commits_expiry_before_backdated_reuse(stock):
    db, package, pipeline = stock
    pipeline.publish_stock(package, admission_id="RADM-ONE", now=NOW)
    assert pipeline._reviews.pass_for_review(package.review_id, now=NOW)
    assert pipeline._reviews.pass_for_review(package.review_id, now=T2) is None
    reopened = SyntheticRAdmissionAuthority(db, SyntheticReviewLedger(db))
    assert reopened.pass_for_review(package.review_id, now=NOW) is None
    assert pipeline._assets.get(package.manifest.asset_id).state == "INVALIDATED"


def test_v33_t30_dossier_time_and_missing_gate_history_are_bound(stock):
    from poc.assets.synthetic_dossier import DossierRejected

    _, package, pipeline = stock
    incomplete = replace(package, receipts=tuple(r for r in package.receipts if r.gate != Gate.G6))
    pipeline.publish_stock(incomplete, admission_id="RADM-SKIP", now=NOW)
    doc = pipeline.stock_dossier(now=NOW)
    with pytest.raises(DossierRejected):
        pipeline.verify_stock(replace(doc, created_at=T0), now=NOW)
    complete = pipeline.publish_stock(package, admission_id="RADM-FULL", now=NOW)
    assert complete.finding == Finding.PASS
    data = json.loads(pipeline.stock_dossier(now=NOW).payload)
    assert data["attempts"][0]["missing"] == ["G6"]
    assert data["attempts"][1]["missing"] == []


def test_v33_t30_original_test_review_is_not_portable_to_ordinary_authority(stock, tmp_path):
    _, package, pipeline = stock
    ordinary, receiver = _authority(tmp_path / "ordinary")
    ordinary.append(pipeline._reviews._reviews.get(package.review_id))
    record = receiver.admit(
        admission_id="RADM-MOVED",
        review_id=package.review_id,
        version=package.manifest.digest,
        prerequisites=package.prerequisites,
        now=NOW,
    )
    assert record.finding is Finding.FAIL and not record.r_evidence


def test_v33_t30_independent_reviewer_cannot_be_the_candidate(tmp_path):
    from scripts.stock_admission_fixture import bundle

    path = tmp_path / "same.db"
    with pytest.raises(ValueError):
        SyntheticRAdmissionAuthority.provision_stock(path, bundle("SYNTH-INDEPENDENT-R"))
    assert not path.exists()


def test_v33_t30_replay_checks_failed_requests_in_the_r_chain(stock):
    from poc.research.stock_evidence import digest

    _, package, pipeline = stock
    wrong = replace(package, receipts=())
    result = pipeline.publish_stock(wrong, admission_id="RADM-MISSING", now=NOW)
    bound = json.loads(pipeline._reviews.get(result.admission_id).manifest())
    assert bound["stock_request"] == digest(wrong.document())


@pytest.mark.parametrize(
    "corruption", ["policy", "ledger", "risk", "duplicate_partition", "exposure", "issuer"]
)
def test_v33_t30_issuer_checks_underlying_facts_even_with_matching_coverage(tmp_path, corruption):
    from scripts.stock_admission_fixture import bundle

    package = bundle()
    items = list(package.receipts)
    if corruption == "policy":
        package = replace(package, manifest=replace(package.manifest, thresholds=None))
    elif corruption == "duplicate_partition":
        original = package.manifest.snapshots
        package = replace(
            package, manifest=replace(package.manifest, snapshots=(*original[:3], original[2]))
        )
    elif corruption == "issuer":
        items[-1] = replace(items[-1], issuer=items[0].issuer)
    else:
        index, key, value = {
            "ledger": (6, "ledger", "0" * 64),
            "risk": (4, "open_risks", 1),
            "exposure": (5, "exposures", 2),
        }[corruption]
        items[index] = replace(
            items[index], facts=tuple(sorted({**dict(items[index].facts), key: value}.items()))
        )
    coverage = prerequisite_digest(tuple(r.evidence() for r in items[:-1]))
    items[-1] = replace(
        items[-1], facts=tuple(sorted({**dict(items[-1].facts), "coverage": coverage}.items()))
    )
    path = tmp_path / "invalid.db"
    with pytest.raises(ValueError):
        SyntheticRAdmissionAuthority.provision_stock(path, replace(package, receipts=tuple(items)))
    assert not path.exists()


@pytest.mark.parametrize("mode", ["revocation", "expiry"])
def test_v33_t30_linked_memory_loses_authority_on_stock_invalidation(stock, mode):
    from poc.memory.synthetic_store import (
        MemoryRejected,
        MemoryType,
        MemoryVisibility,
        SyntheticMemoryStore,
    )
    from poc.research.synthetic_invalidation_bridge import SyntheticInvalidationBridge

    db, package, pipeline = stock
    pipeline.publish_stock(package, admission_id="RADM-PASS", now=NOW)
    memories = SyntheticMemoryStore(db)
    bridge = SyntheticInvalidationBridge(db, pipeline._assets, memories)
    memories.add(
        "MEMORY_01",
        MemoryType.STRATEGY,
        "A02",
        MemoryVisibility.SHARED,
        "candidate research knowledge",
        "c" * 64,
        experiment_digest=package.manifest.digest,
        created_at=NOW,
        confidence=0.8,
        event_id="EVENT_CREATE",
    )
    memories.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="EVENT_VERIFY"
    )
    bridge.link(package.manifest.asset_id, "MEMORY_01", as_of=NOW)
    assert memories.get("MEMORY_01", actor="A02", as_of=NOW)
    if mode == "revocation":
        pipeline.revoke_stock(package.receipts[0].revoke_id, now=NOW)
    else:
        assert pipeline._reviews.pass_for_review(package.review_id, now=T2) is None
    with pytest.raises(MemoryRejected, match="verified valid"):
        SyntheticMemoryStore(db).get("MEMORY_01", actor="A02", as_of=T2)
    assert bridge.pending() == 0


def test_v33_t30_parallel_veto_never_leaves_live_qualification(stock):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline

    db, package, pipeline = stock
    reviews = SyntheticReviewLedger(db)
    veto = replace(
        reviews.get(package.review_id),
        review_id="SYNTH-VETO",
        decision=ReviewDecision.REJECT,
        hard_failures=("LOOKAHEAD",),
        created_at=NOW,
    )
    ready = Barrier(2)

    def dispatch(action):
        ready.wait(timeout=15)
        if action == "veto":
            reviews.append(veto)
            return
        try:
            return pipeline.publish_stock(package, admission_id="RADM-RACE", now=NOW)
        except AdmissionRejected:
            return None

    with ThreadPoolExecutor(2) as pool:
        _, result = list(pool.map(dispatch, ("veto", "publish")))
    reopened = SyntheticAdmissionPipeline.open_stock(db)
    data = json.loads(reopened.stock_dossier(now=NOW).payload)
    assert data["status"] == "INVALIDATED" and data["active_r"] is None
    assert reopened._reviews.pass_for_review(package.review_id, now=NOW) is None
    assert reopened._reviews.verify() == int(result is not None)
    assert len(data["events"]) == 2 + int(result is not None)


@pytest.mark.parametrize("consumer", ["r", "dossier"])
def test_v33_t30_partial_restore_without_stock_scope_cannot_downgrade_to_legacy(stock, consumer):
    from contextlib import closing

    from poc.assets.synthetic_dossier import DossierRejected, SyntheticDossierExporter

    db, package, pipeline = stock
    pipeline.publish_stock(package, admission_id="RADM-PASS", now=NOW)
    # Simulate restoring the review, asset and R journal without either scope marker.
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA application_id=0")
        conn.execute("ALTER TABLE stock_test_scope RENAME TO missing_scope")
    if consumer == "r":
        with pytest.raises(AdmissionIntegrityError):
            pipeline._reviews.pass_for_review(package.review_id, now=NOW)
    else:
        legacy = SyntheticDossierExporter(pipeline._assets, SyntheticReviewLedger(db))
        with pytest.raises(DossierRejected):
            legacy.export(package.manifest.asset_id, created_at=NOW)


def test_v33_t30_dossier_cannot_predate_its_own_rejected_request(stock):
    from poc.assets.synthetic_dossier import DossierRejected

    _, package, pipeline = stock
    pipeline.publish_stock(replace(package, receipts=()), admission_id="RADM-EMPTY", now=NOW)
    doc = pipeline.stock_dossier(now=NOW)
    data = json.loads(doc.payload)
    data["exported_at"] = T1.isoformat(timespec="microseconds")
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
    reconstructed = replace(doc, created_at=T1, payload=payload, digest=sha256(payload).hexdigest())
    with pytest.raises(DossierRejected):
        pipeline.verify_stock(reconstructed, now=NOW)


@pytest.mark.parametrize("asset_id", ["SYNTH-LAB-NONBLIND", "SYNTH-ARCHIVE-IMPORTED"])
def test_v33_t30_provision_rejects_reserved_candidates_before_creation(tmp_path, asset_id):
    from scripts.stock_admission_fixture import bundle

    db = tmp_path / "reserved.db"
    with pytest.raises(ValueError):
        SyntheticRAdmissionAuthority.provision_stock(db, bundle(asset_id))
    assert not db.exists()


@pytest.mark.parametrize(
    "action",
    [
        "INSERT ON synthetic_r_admissions",
        "INSERT ON synthetic_r_admission_chain",
        "INSERT ON synthetic_asset_events",
        "UPDATE ON synthetic_assets",
    ],
)
def test_v33_t30_silent_loss_cannot_leave_a_partial_publication(stock, action):
    from contextlib import closing

    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from poc.assets.synthetic_registry import AssetConflict

    db, package, pipeline = stock
    before = pipeline.stock_dossier(now=NOW)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(f"CREATE TRIGGER omit BEFORE {action} BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises((AdmissionIntegrityError, AssetConflict)):
        pipeline.publish_stock(package, admission_id="RADM-IGNORE", now=NOW)
    reopened = SyntheticAdmissionPipeline.open_stock(db)
    assert reopened.stock_dossier(now=NOW) == before
    assert reopened._reviews.verify() == 0
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM synthetic_r_admission_chain").fetchone() == (0,)


@pytest.mark.parametrize(
    "action", ["INSERT ON synthetic_asset_events", "UPDATE ON synthetic_assets"]
)
def test_v33_t30_silent_loss_in_revocation_rolls_back_and_can_retry(stock, action):
    from contextlib import closing

    from poc.assets.synthetic_registry import AssetConflict

    db, package, pipeline = stock
    pipeline.publish_stock(package, admission_id="RADM-PASS", now=NOW)
    key = package.receipts[0].revoke_id
    before = pipeline.stock_dossier(now=NOW)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(f"CREATE TRIGGER omit BEFORE {action} BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(AssetConflict):
        pipeline.revoke_stock(key, now=NOW)
    assert pipeline.stock_dossier(now=NOW) == before
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TRIGGER omit")
    pipeline.revoke_stock(key, now=NOW)
    assert json.loads(pipeline.stock_dossier(now=NOW).payload)["status"] == "INVALIDATED"
