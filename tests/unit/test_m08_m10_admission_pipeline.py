from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.audit.synthetic_review_service import SyntheticAuditCoordinator
from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.security.synthetic_audit_submission import SubmissionArtifacts, SyntheticAuditSubmissions
from poc.security.synthetic_blind_exposure import SyntheticBlindExposure, SyntheticBlindWindow
from poc.research.synthetic_admission import Gate, GateEvidence, Finding

NOW=datetime(2026,12,13,12,tzinfo=UTC)
VERSION=sha256(b"version").hexdigest()
REPLAY=sha256(b"replay").hexdigest()
ART=SubmissionArtifacts(b"code",b"{} ",b"[]",b"protocol")
WINDOW=SyntheticBlindWindow("SYNTH-TEST-SERIES",NOW.date(),(NOW+timedelta(days=10)).date())


def setup(tmp_path):
    db=tmp_path/"pipeline.sqlite"
    submissions=SyntheticAuditSubmissions(db)
    submissions.freeze("SYNTH-SUBMISSION","SYNTH-CANDIDATE",ART)
    exposure=SyntheticBlindExposure(db)
    reviews=SyntheticReviewLedger(db)
    coordinator=SyntheticAuditCoordinator(db,submissions,exposure,reviews)
    assets=SyntheticAssetRegistry(db,reviews)
    assets.register("SYNTH-ASSET",sha256(b"candidate").hexdigest(),sha256(b"code").hexdigest(),event_id="SYNTH-REG",now=NOW)
    return SyntheticAdmissionPipeline(coordinator,assets),exposure,assets


def evidence(finding=Finding.PASS):
    return tuple(GateEvidence(gate=gate,finding=finding,version=VERSION,
        artifact=REPLAY if gate is Gate.G7_A else sha256(gate.value.encode()).hexdigest(),
        observed_at=NOW-timedelta(minutes=1),expires_at=NOW+timedelta(days=5))
        for gate in (Gate.G1,Gate.G2,Gate.G3,Gate.G4,Gate.G5,Gate.G6,Gate.G7_A))


def args(finding=Finding.PASS):
    return dict(review_id="SYNTH-REVIEW",candidate_id="SYNTH-CANDIDATE",
        reviewer_id="SYNTH-REVIEWER",submission_id="SYNTH-SUBMISSION",
        artifacts=ART,evidence=evidence(finding),replay_digest=REPLAY,
        lineage_id="SYNTH-LINEAGE",blind_windows=(WINDOW,))


def test_passing_review_promotes_and_binds_exact_digest(tmp_path):
    pipeline,_,assets=setup(tmp_path)
    review,asset=pipeline.review_candidate(asset_id="SYNTH-ASSET",event_id="SYNTH-REVIEW-EVENT",now=NOW,**args())
    assert review.decision is ReviewDecision.PASS
    assert asset.state == AssetState.REVIEWED
    assert asset.review_digest == sha256(review.manifest()).hexdigest()


def test_inconclusive_review_never_promotes_asset(tmp_path):
    pipeline,_,assets=setup(tmp_path)
    review,asset=pipeline.review_candidate(asset_id="SYNTH-ASSET",event_id="SYNTH-REVIEW-EVENT",now=NOW,**args(Finding.FAIL))
    assert review.decision is ReviewDecision.INCONCLUSIVE
    assert asset.state == AssetState.CANDIDATE
    assert asset.review_digest is None


def test_blind_overlap_rejects_and_never_promotes(tmp_path):
    pipeline,exposure,assets=setup(tmp_path)
    exposure.record("SYNTH-EXPOSURE","SYNTH-LINEAGE",WINDOW,__import__("poc.security.synthetic_blind_exposure",fromlist=["ExposureKind"]).ExposureKind.DATA_SEEN)
    review,asset=pipeline.review_candidate(asset_id="SYNTH-ASSET",event_id="SYNTH-REVIEW-EVENT",now=NOW,**args())
    assert review.decision is ReviewDecision.REJECT
    assert asset.state == AssetState.CANDIDATE
    assert asset.review_digest is None


def test_submission_code_mismatch_prevents_review_and_promotion(tmp_path):
    from poc.assets.synthetic_admission_pipeline import AdmissionPipelineRejected
    pipeline, _, assets = setup(tmp_path)
    assets.register("SYNTH-OTHER", sha256(b"other").hexdigest(), sha256(b"other-code").hexdigest(),
                    event_id="SYNTH-OTHER-REG", now=NOW)
    with pytest.raises(AdmissionPipelineRejected, match="code"):
        pipeline.review_candidate(asset_id="SYNTH-OTHER", event_id="SYNTH-OTHER-REVIEW",
                                  now=NOW, **args())
    assert assets.get("SYNTH-OTHER").state == AssetState.CANDIDATE
