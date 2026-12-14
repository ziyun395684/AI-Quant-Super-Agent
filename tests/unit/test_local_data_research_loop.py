"""Local daily bars end to end: M05 PIT → M06 register → M07 fixture → M09 replay → M10/M15.

Everything runs on the user's exported CSV in a throwaway SQLite file. It grants no
research qualification, uses no live order path and sends nothing off the machine.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.assets.synthetic_dossier import SyntheticDossierExporter
from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.assets.synthetic_research_delivery import SyntheticResearchDelivery
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.audit.synthetic_review_service import SyntheticAuditCoordinator
from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.local_daily_walk_forward import run_walk_forward, walk_forward_digest
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.local_daily import freeze_local_daily
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.memory.synthetic_store import SyntheticMemoryStore
from poc.replay.local_daily_replay import LocalReplayRejected, run_local_replay
from poc.replay.synthetic_runtime import SyntheticReplayRuntime
from poc.research.local_daily_experiment import (
    LocalExperimentRejected,
    result_evidence,
    run_registered_local_experiment,
)
from poc.research.synthetic_admission import Finding, Gate, GateEvidence
from poc.research.synthetic_invalidation_bridge import SyntheticInvalidationBridge
from poc.security.synthetic_audit_submission import SubmissionArtifacts, SyntheticAuditSubmissions
from poc.security.synthetic_blind_exposure import SyntheticBlindExposure

NOW = datetime(2026, 2, 2, 9, 30, tzinfo=UTC)
ACCOUNT = "SYNTH-LOCAL-ACCOUNT"
RUN = "SYNTH-LOCAL-RUN"
VERSION = sha256(b"local-version").hexdigest()
ARTIFACTS = SubmissionArtifacts(b"code", b"{}", b"[]", b"protocol")
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=700, fee_per_change=100)
DAY = timedelta(days=1)
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
CLOSES = ("6.60", "6.80", "7.00", "7.20", "7.10", "6.90")


def _csv(tmp_path):
    rows = [
        f"2026-01-{day:02d},600000,{close},{close},{close},{close},1000\n"
        for day, close in enumerate(CLOSES, start=5)
    ]
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + "".join(rows), encoding="utf-8")
    return path


def _evidence(g7a, experiment, backtest):
    return tuple(
        GateEvidence(
            gate=gate,
            finding=Finding.PASS,
            version=VERSION,
            artifact=(
                experiment
                if gate is Gate.G3
                else backtest
                if gate is Gate.G4
                else g7a
                if gate is Gate.G7_A
                else sha256(gate.value.encode()).hexdigest()
            ),
            observed_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(days=5),
        )
        for gate in (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G5, Gate.G6, Gate.G7_A)
    )


def _delivery(database):
    submissions = SyntheticAuditSubmissions(database)
    submissions.freeze("SYNTH-SUBMISSION", "SYNTH-CANDIDATE", ARTIFACTS)
    reviews = SyntheticReviewLedger(database)
    coordinator = SyntheticAuditCoordinator(
        database,
        submissions,
        SyntheticBlindExposure(database),
        reviews,
        runtime=SyntheticReplayRuntime(database),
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
    return (
        SyntheticResearchDelivery(
            SyntheticAdmissionPipeline(coordinator, assets),
            SyntheticDossierExporter(assets, reviews),
            SyntheticInvalidationBridge(database, assets, SyntheticMemoryStore(database)),
        ),
        assets,
    )


def test_local_daily_bars_reach_the_delivered_dossier(tmp_path):
    path = _csv(tmp_path)
    database = tmp_path / "loop.sqlite"

    frozen = freeze_local_daily(path, as_of=NOW)
    store = FrozenOHLCVStore(database)
    for snapshot in frozen:
        store.get(store.save(snapshot), decision_time=NOW)

    outcome, digest = run_registered_local_experiment(
        path,
        register_path=database,
        protocol_id="SYNTH-LOCAL-PROTOCOL",
        attempt_id="SYNTH-LOCAL-ATTEMPT",
        config=CONFIG,
    )
    assert digest is not None
    measured = run_local_close_backtest(path, store_path=database, config=CONFIG)
    assert len(measured.points) == len(CLOSES)
    walk_forward = run_walk_forward(
        path,
        store_path=database,
        config=CONFIG,
        train_days=2,
        test_days=2,
        thresholds=(650, 700, 750),
    )
    assert len(walk_forward.folds) == 2

    replay = run_local_replay(
        path, database=database, run_id=RUN, account_id=ACCOUNT, threshold_ticks=700
    )

    delivery, assets = _delivery(database)
    result = delivery.deliver(
        asset_id="SYNTH-ASSET",
        event_id="SYNTH-LOCAL-EVENT",
        now=NOW,
        review_id="SYNTH-LOCAL-REVIEW",
        candidate_id="SYNTH-CANDIDATE",
        reviewer_id="SYNTH-LOCAL-AUDITOR",
        submission_id="SYNTH-SUBMISSION",
        artifacts=ARTIFACTS,
        evidence=_evidence(replay, digest, walk_forward_digest(walk_forward)),
        replay_run_id=RUN,
        lineage_id="SYNTH-LOCAL-LINEAGE",
        blind_windows=(),
    )

    assert outcome.kind.value == "COMPLETED"
    assert result.review.decision is ReviewDecision.PASS
    assert assets.get("SYNTH-ASSET").state == AssetState.REVIEWED
    assert result.dossier.digest == sha256(result.dossier.payload).hexdigest()


def test_recorded_experiment_evidence_reproduces_the_local_fixture(tmp_path):
    path = _csv(tmp_path)
    database = tmp_path / "loop.sqlite"

    _, digest = run_registered_local_experiment(
        path,
        register_path=database,
        protocol_id="SYNTH-LOCAL-PROTOCOL",
        attempt_id="SYNTH-LOCAL-ATTEMPT",
        config=CONFIG,
    )
    assert digest is not None
    replay = run_local_close_backtest(path, store_path=database, config=CONFIG)
    assert sha256(result_evidence(replay)).hexdigest() == digest


def test_single_day_windows_are_rejected_before_any_evidence(tmp_path):
    path = _csv(tmp_path)
    late = datetime(2026, 1, 10, 15, 0, tzinfo=datetime.now().astimezone().tzinfo)

    with pytest.raises(LocalExperimentRejected, match="at least two trading days"):
        run_registered_local_experiment(
            path,
            register_path=tmp_path / "register.sqlite",
            protocol_id="SYNTH-LOCAL-PROTOCOL",
            attempt_id="SYNTH-LOCAL-ATTEMPT",
            config=CONFIG,
            start=late,
        )
    with pytest.raises(LocalReplayRejected, match="at least two trading days"):
        run_local_replay(
            path,
            database=tmp_path / "replay.sqlite",
            run_id=RUN,
            account_id=ACCOUNT,
            start=late,
        )
