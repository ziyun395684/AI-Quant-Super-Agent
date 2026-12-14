"""Cross-module synthetic loop: M05 snapshots → M09 replay → M08 audit → M10/M15 delivery.

This is wiring evidence for the local synthetic loop. It grants no research
qualification, uses no real market data and exercises no live order path.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest

from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.assets.synthetic_dossier import SyntheticDossierExporter
from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.assets.synthetic_research_delivery import SyntheticResearchDelivery
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.audit.synthetic_review_service import (
    AuditCoordinationRejected,
    SyntheticAuditCoordinator,
)
from poc.data.synthetic_pit import (
    CloseRevision,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.memory.synthetic_store import SyntheticMemoryStore
from poc.replay.synthetic_matching import (
    SyntheticBar,
    SyntheticLimitOrder,
    match_limit_order,
)
from poc.replay.synthetic_runtime import SyntheticReplayRuntime
from poc.research.synthetic_admission import Finding, Gate, GateEvidence
from poc.research.synthetic_invalidation_bridge import SyntheticInvalidationBridge
from poc.security.synthetic_audit_submission import (
    SubmissionArtifacts,
    SyntheticAuditSubmissions,
)
from poc.security.synthetic_blind_exposure import SyntheticBlindExposure

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
NOW = BASE + timedelta(hours=2)
ACCOUNT = "SYNTH-LOOP-ACCOUNT"
RUN = "SYNTH-LOOP-RUN"
ORDER_RUN = "0123456789abcdef0123456789abcdef"
VERSION = sha256(b"loop-version").hexdigest()
ARTIFACTS = SubmissionArtifacts(b"code", b"{}", b"[]", b"protocol")


def _snapshots(database):
    rows = tuple(
        CloseRevision(
            PointKey("SYNTH-A", BASE + timedelta(minutes=index)),
            BASE + timedelta(minutes=index + 1),
            BASE + timedelta(minutes=index + 1),
            100 + index,
        )
        for index in (0, 1, 2)
    )
    dataset = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(rows),))
    store = SyntheticSnapshotStore(database)
    return tuple(store.save(dataset.freeze((row.key,), as_of=row.available_at)) for row in rows)


def _fill():
    order = SyntheticLimitOrder(
        run_id=ORDER_RUN,
        ordinal=1,
        instrument="SYN_A",
        side="BUY",
        quantity_lots=2,
        limit_price=Decimal(10),
        submitted_at=BASE,
    )
    bar = SyntheticBar(
        instrument="SYN_A",
        event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1),
        open=Decimal(10),
        high=Decimal(11),
        low=Decimal(9),
        close=Decimal(10),
        volume_lots=10,
    )
    fill = match_limit_order(
        order,
        bar,
        replay_time=BASE + timedelta(minutes=1),
        tick_size="0.01",
        fee_rate="0.001",
    )
    assert fill is not None
    return fill


def _replay(database, *, complete=True):
    ids = _snapshots(database)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT, fill=_fill())
    if complete:
        assert runtime.advance_tick(RUN, 2, ids[1], account_id=ACCOUNT)
        assert runtime.advance_tick(RUN, 3, ids[2], account_id=ACCOUNT)
    return runtime


def _evidence(digest):
    return tuple(
        GateEvidence(
            gate=gate,
            finding=Finding.PASS,
            version=VERSION,
            artifact=(digest if gate is Gate.G7_A else sha256(gate.value.encode()).hexdigest()),
            observed_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(days=5),
        )
        for gate in (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G5, Gate.G6, Gate.G7_A)
    )


def _pipeline(database, runtime):
    submissions = SyntheticAuditSubmissions(database)
    submissions.freeze("SYNTH-SUBMISSION", "SYNTH-CANDIDATE", ARTIFACTS)
    exposures = SyntheticBlindExposure(database)
    reviews = SyntheticReviewLedger(database)
    coordinator = SyntheticAuditCoordinator(
        database,
        submissions,
        exposures,
        reviews,
        runtime=runtime,
        replay_account=ACCOUNT,
    )
    assets = SyntheticAssetRegistry(database, reviews)
    assets.register(
        "SYNTH-ASSET",
        sha256(b"candidate").hexdigest(),
        sha256(b"code").hexdigest(),
        event_id="SYNTH-REG",
        now=NOW,
    )
    admission = SyntheticAdmissionPipeline(coordinator, assets)
    delivery = SyntheticResearchDelivery(
        admission,
        SyntheticDossierExporter(assets, reviews),
        SyntheticInvalidationBridge(database, assets, SyntheticMemoryStore(database)),
    )
    return delivery, assets, exposures


def _review_args(digest, **overrides):
    args = {
        "review_id": "SYNTH-LOOP-REVIEW",
        "candidate_id": "SYNTH-CANDIDATE",
        "reviewer_id": "SYNTH-LOOP-AUDITOR",
        "submission_id": "SYNTH-SUBMISSION",
        "artifacts": ARTIFACTS,
        "evidence": _evidence(digest),
        "replay_run_id": RUN,
        "lineage_id": "SYNTH-LOOP-LINEAGE",
        "blind_windows": (),
    }
    args.update(overrides)
    return args


def test_completed_replay_drives_audit_pass_and_dossier_export(tmp_path):
    database = tmp_path / "loop.sqlite"
    runtime = _replay(database)
    digest = runtime.completion_digest(RUN, account_id=ACCOUNT)
    delivery, assets, _ = _pipeline(database, runtime)

    result = delivery.deliver(
        asset_id="SYNTH-ASSET",
        event_id="SYNTH-LOOP-EVENT",
        now=NOW,
        **_review_args(digest),
    )

    assert result.review.decision is ReviewDecision.PASS
    assert result.asset.state == AssetState.REVIEWED
    assert result.dossier is not None
    assert result.dossier.digest == sha256(result.dossier.payload).hexdigest()
    assert assets.get("SYNTH-ASSET").review_digest == result.asset.review_digest


def test_incomplete_replay_cannot_promote_a_candidate(tmp_path):
    database = tmp_path / "loop.sqlite"
    runtime = _replay(database, complete=False)
    delivery, assets, _ = _pipeline(database, runtime)

    with pytest.raises(AuditCoordinationRejected, match="cannot supply G7-A"):
        delivery.deliver(
            asset_id="SYNTH-ASSET",
            event_id="SYNTH-LOOP-EVENT",
            now=NOW,
            **_review_args("0" * 64),
        )
    assert assets.get("SYNTH-ASSET").state == AssetState.CANDIDATE


def test_caller_supplied_replay_digest_cannot_bypass_the_runtime(tmp_path):
    database = tmp_path / "loop.sqlite"
    runtime = _replay(database)
    delivery, _, _ = _pipeline(database, runtime)

    with pytest.raises(AuditCoordinationRejected, match="differs from the replay runtime"):
        delivery.deliver(
            asset_id="SYNTH-ASSET",
            event_id="SYNTH-LOOP-EVENT",
            now=NOW,
            **_review_args("0" * 64, replay_digest="1" * 64),
        )
