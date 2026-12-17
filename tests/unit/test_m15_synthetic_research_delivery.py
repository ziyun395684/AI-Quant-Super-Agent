import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.assets.synthetic_dossier import (
    DossierRejected,
    ResearchDossier,
    SyntheticDossierExporter,
)
from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.assets.synthetic_research_delivery import DeliveryRejected, SyntheticResearchDelivery
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.audit.synthetic_review_service import SyntheticAuditCoordinator
from poc.memory.synthetic_store import MemoryType, MemoryVisibility, SyntheticMemoryStore
from poc.research.synthetic_admission import (
    Finding,
    Gate,
    GateEvidence,
    check_research_evidence,
    prerequisite_digest,
)
from poc.research.synthetic_invalidation_bridge import SyntheticInvalidationBridge
from poc.research.synthetic_r_admission import SyntheticRAdmissionAuthority
from poc.security.synthetic_audit_submission import SubmissionArtifacts, SyntheticAuditSubmissions
from poc.security.synthetic_blind_exposure import (
    ExposureKind,
    SyntheticBlindExposure,
    SyntheticBlindWindow,
)

NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
VERSION = sha256(b"version").hexdigest()
REPLAY = sha256(b"replay").hexdigest()
ARTIFACTS = SubmissionArtifacts(b"code", b"{} ", b"[]", b"protocol")
WINDOW = SyntheticBlindWindow("SYNTH-TEST-SERIES", NOW.date(), (NOW + timedelta(days=10)).date())


def setup(tmp_path, *, delivery_has_r=True, exporter_requires_r=True):
    db = tmp_path / "delivery.sqlite"
    submissions = SyntheticAuditSubmissions(db)
    submissions.freeze("SYNTH-SUBMISSION", "SYNTH-CANDIDATE", ARTIFACTS)
    exposures = SyntheticBlindExposure(db)
    reviews = SyntheticReviewLedger(db)
    coordinator = SyntheticAuditCoordinator(db, submissions, exposures, reviews)
    assets = SyntheticAssetRegistry(db, reviews)
    assets.register(
        "SYNTH-ASSET",
        sha256(b"candidate").hexdigest(),
        sha256(b"code").hexdigest(),
        event_id="SYNTH-REG",
        now=NOW,
    )
    admission = SyntheticAdmissionPipeline(coordinator, assets)
    r_admissions = SyntheticRAdmissionAuthority(db, reviews)
    exporter = SyntheticDossierExporter(
        assets, reviews, r_admissions if exporter_requires_r else None
    )
    memories = SyntheticMemoryStore(db)
    invalidations = SyntheticInvalidationBridge(db, assets, memories)
    delivery = SyntheticResearchDelivery(
        admission, exporter, invalidations, r_admissions if delivery_has_r else None
    )
    return delivery, exposures, memories, assets


def evidence(finding=Finding.PASS):
    return tuple(
        GateEvidence(
            gate=gate,
            finding=finding,
            version=VERSION,
            artifact=REPLAY if gate is Gate.G7_A else sha256(gate.value.encode()).hexdigest(),
            observed_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(days=5),
        )
        for gate in (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G5, Gate.G6, Gate.G7_A)
    )


def review_args(finding=Finding.PASS):
    return {
        "review_id": "SYNTH-REVIEW",
        "candidate_id": "SYNTH-CANDIDATE",
        "reviewer_id": "SYNTH-REVIEWER",
        "submission_id": "SYNTH-SUBMISSION",
        "artifacts": ARTIFACTS,
        "evidence": evidence(finding),
        "replay_digest": REPLAY,
        "lineage_id": "SYNTH-LINEAGE",
        "blind_windows": (WINDOW,),
    }


def test_pass_review_promotes_and_exports_verified_dossier(tmp_path):
    delivery, _, _, _ = setup(tmp_path)
    args = review_args()
    result = delivery.deliver(
        asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **args
    )
    assert result.review.decision is ReviewDecision.PASS
    assert result.asset.state == AssetState.REVIEWED
    assert result.dossier is not None
    document = json.loads(result.dossier.payload)
    assert document["asset"]["review"]["review_digest"] == result.asset.review_digest
    assert result.dossier.digest == sha256(result.dossier.payload).hexdigest()
    assert "no_live_trading_permission" in document["limitations"]
    assert result.r_evidence is not None
    assert result.r_evidence.gate is Gate.R
    assert result.r_evidence.prerequisites == prerequisite_digest(args["evidence"])
    assert result.r_evidence.artifact == sha256(result.review.manifest()).hexdigest()
    independent_r = document["independent_r"]
    assert independent_r["finding"] == "PASS"
    assert independent_r["prerequisite_digest"] == result.review.evidence_digest
    assert independent_r["r_evidence"]["artifact"] == result.r_evidence.artifact
    assert (
        check_research_evidence(VERSION, (*args["evidence"], result.r_evidence), now=NOW)
        == result.review.evidence_digest
    )


def test_dossier_requires_passing_r_admission_even_after_promotion(tmp_path):
    delivery, _, _, _ = setup(tmp_path, delivery_has_r=False, exporter_requires_r=True)
    with pytest.raises(DeliveryRejected, match="dossier failed integrity"):
        delivery.deliver(
            asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **review_args()
        )


def test_dossier_verify_rejects_r_evidence_bound_to_another_bundle(tmp_path):
    delivery, _, _, _ = setup(tmp_path)
    result = delivery.deliver(
        asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **review_args()
    )
    assert result.dossier is not None
    document = json.loads(result.dossier.payload)
    document["independent_r"]["r_evidence"]["prerequisites"] = "0" * 64
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )
    forged = ResearchDossier(
        result.dossier.asset_id, payload, sha256(payload).hexdigest(), result.dossier.created_at
    )
    with pytest.raises(DossierRejected, match="independent R"):
        delivery._exporter.verify(forged, expected_asset_id="SYNTH-ASSET")


def test_inconclusive_review_never_exports_or_promotes(tmp_path):
    delivery, _, _, _ = setup(tmp_path)
    result = delivery.deliver(
        asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **review_args(Finding.FAIL)
    )
    assert result.review.decision is ReviewDecision.INCONCLUSIVE
    assert result.asset.state == AssetState.CANDIDATE
    assert result.dossier is None


def test_blind_overlap_rejection_never_exports_dossier(tmp_path):
    delivery, exposures, _, _ = setup(tmp_path)
    exposures.record("SYNTH-EXPOSURE", "SYNTH-LINEAGE", WINDOW, ExposureKind.DATA_SEEN)
    result = delivery.deliver(
        asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **review_args()
    )
    assert result.review.decision is ReviewDecision.REJECT
    assert result.asset.state == AssetState.CANDIDATE
    assert result.dossier is None


def test_invalidation_after_delivery_updates_asset_and_linked_memory(tmp_path):
    delivery, _, memories, assets = setup(tmp_path)
    result = delivery.deliver(
        asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **review_args()
    )
    assert result.dossier is not None
    memories.add(
        "MEMORY_01",
        MemoryType.STRATEGY,
        "A02",
        MemoryVisibility.SHARED,
        "candidate knowledge",
        sha256(b"source").hexdigest(),
        experiment_digest=sha256(b"candidate").hexdigest(),
        created_at=NOW,
        confidence=0.9,
        event_id="MEMORY-CREATED",
    )
    memories.verify(
        "MEMORY_01",
        reviewer_agent="A06",
        verified_at=NOW,
        accepted=True,
        event_id="MEMORY-VERIFIED",
    )
    delivery.link_memory("SYNTH-ASSET", "MEMORY_01", as_of=NOW)
    assert (
        delivery.invalidate_asset(
            "SYNTH-ASSET",
            "SOURCE_INVALIDATED",
            event_id="SYNTH-INVALIDATION",
            at=NOW + timedelta(days=1),
        )
        == 1
    )
    assert assets.get("SYNTH-ASSET").state == AssetState.INVALIDATED


def test_delivery_verifies_exported_dossier_before_return(tmp_path, monkeypatch):
    from dataclasses import replace

    from poc.assets.synthetic_research_delivery import DeliveryRejected

    delivery, _, _, _ = setup(tmp_path)
    exporter = delivery._exporter
    original = exporter.export

    def forged(*args, **kwargs):
        result = original(*args, **kwargs)
        return replace(result, payload=result.payload + b" ")

    monkeypatch.setattr(exporter, "export", forged)
    import pytest

    with pytest.raises(DeliveryRejected, match="dossier"):
        delivery.deliver(
            asset_id="SYNTH-ASSET", event_id="SYNTH-REVIEW-EVENT", now=NOW, **review_args()
        )
