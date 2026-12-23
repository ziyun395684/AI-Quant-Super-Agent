import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import (
    ReviewDecision,
    ReviewIntegrityError,
    ReviewRecord,
    ReviewRejected,
    SyntheticReviewLedger,
)

from . import test_r1_lab_mission

lab = test_r1_lab_mission.lab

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


@pytest.fixture
def frozen_stock(tmp_path, request):
    from pathlib import Path

    from poc.data.synthetic_ohlcv import FrozenOHLCVStore
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    from .test_r1_lab_mission import _f1_runner, _f1_setup, _t03_mock

    live = request.getfixturevalue("lab")
    journal = live[0]
    env = _f1_setup(live, tmp_path)
    archived = _f1_runner(live, env, "independent", _t03_mock).run()["archives"][0]
    db = Path(journal.engine.url.database)
    return (
        journal,
        SyntheticExperimentRegister(db),
        LocalStrategyRegistry(db),
        FrozenOHLCVStore(tmp_path / "bars.db"),
        SyntheticReviewLedger(tmp_path / "review.db"),
        archived,
    )


def test_v33_t24_same_version_reconciled_in_separate_store(frozen_stock):
    import json

    from poc.audit.lab_stock_review import review_stock_archive

    _, register, _, store, reviews, archived = frozen_stock
    paths = register._path, store.path
    before = [p.read_bytes() for p in paths]
    now = datetime.now(UTC)
    item = review_stock_archive(*frozen_stock, now=now)
    assert item.decision is ReviewDecision.INCONCLUSIVE
    assert item.submission_digest == archived["digest"]
    report = json.loads(reviews.report(item.review_id))
    assert report["original_engine"] == "MATCH"
    assert report["independent_accounting"] == report["event_comparison"] == "MATCH"
    assert report["g6"] == "NOT_RUN" and not report["promotion_allowed"]
    assert set(report["children"]) == set(report["registered"])
    assert len(report["children"]) == 5
    assert review_stock_archive(*frozen_stock, now=now + timedelta(seconds=1)) == item
    assert before == [p.read_bytes() for p in paths]
    assert reviews.verify() == 1


def test_v33_t24_separate_reviewer_and_storage(frozen_stock):
    from poc.audit.lab_stock_review import review_stock_archive
    from poc.scheduler.agent_roster import AgentId

    journal, register, registry, store, reviews, archived = frozen_stock
    now = datetime.now(UTC)
    for actor in (AgentId.A00, AgentId.A09, "A06", None):
        with pytest.raises(PermissionError):
            review_stock_archive(*frozen_stock, reviewer=actor, now=now)
    shared = SyntheticReviewLedger(register._path)
    with pytest.raises(ValueError, match="separate"):
        review_stock_archive(journal, register, registry, store, shared, archived, now=now)
    assert shared.verify() == reviews.verify() == 0


@pytest.mark.parametrize("missing_parameters", [False, True])
def test_v33_t24_unlisted_failed_child_is_not_invisible(frozen_stock, missing_parameters):
    import json
    from dataclasses import replace

    from poc.audit.lab_stock_review import review_stock_archive
    from poc.research.lab_strategy import encode
    from poc.research.synthetic_experiment_register import AttemptOutcome, OutcomeKind, StopReason

    journal, register, _, store, reviews, archived = frozen_stock
    now = datetime.now(UTC)
    original = review_stock_archive(*frozen_stock, now=now)
    assert original.decision is ReviewDecision.INCONCLUSIVE
    parent = register.protocol(archived["archive"]["protocol_id"])
    payload = encode({"parent": parent.protocol_id, "kind": "DROPPED"})
    child = replace(
        parent, protocol_id="SYNTH-UNLISTED", parameters_ref=sha256(payload).hexdigest()
    )
    with journal.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        register.freeze_ohlcv(
            child, parameters=payload, store=store, connection=conn.connection.driver_connection
        )
    register.start("SYNTH-UNLISTED-RUN", child.protocol_id, started_at=now)
    register.finish(
        "SYNTH-UNLISTED-RUN", AttemptOutcome(now, OutcomeKind.FAILED, StopReason.INVALID_INPUT)
    )
    if missing_parameters:
        with journal.engine.begin() as conn:
            conn.exec_driver_sql(
                "DELETE FROM synthetic_experiment_evidence WHERE digest=?", (child.parameters_ref,)
            )
        assert review_stock_archive(*frozen_stock, now=now).decision is ReviewDecision.REJECT
        assert reviews.has_veto(original)
        return
    decision = review_stock_archive(*frozen_stock, now=now)
    assert decision.decision is ReviewDecision.REJECT
    report = json.loads(reviews.report(decision.review_id))
    assert report["registered"][child.protocol_id][0]["state"] == "FAILED"
    assert reviews.has_veto(original)
    assert review_stock_archive(*frozen_stock, now=now) == decision


def test_v33_t24_failure_ledger_separate_from_historical_assessment(tmp_path):
    import json

    from poc.audit.synthetic_review_service import StockReviewService
    from poc.backtest.lab_stock_evaluation import run_stock_assessment
    from poc.research.trial_ledger import TrialLedger
    from poc.scheduler.agent_roster import AgentId

    from .test_r2_stock_evaluation import assessment_stores, evaluation_fixture

    paths = assessment_stores(tmp_path)
    result = run_stock_assessment(evaluation_fixture(), **paths)
    before = TrialLedger(paths["ledger_path"]).export(result["protocol_id"])
    reviews = SyntheticReviewLedger(tmp_path / "review.db")
    service = StockReviewService(reviews, reviewer=AgentId.A06)
    now = datetime.now(UTC)
    original = service.review_study(result, now=now, **paths)
    assert original.decision is ReviewDecision.INCONCLUSIVE
    later = run_stock_assessment(evaluation_fixture(shift=100), **paths)
    assert later["family_statistical_trials"] == 18
    snap = [p.read_bytes() for p in paths.values()]
    assert service.review_study(result, now=now, **paths) == original
    report = json.loads(reviews.report(original.review_id))
    assert report["family_statistical_trials"] == 9 and report["family_compute_runs"] == 39
    assert report["attempts"] == [a["attempt_id"] for a in before["attempts"]]
    assert report["independent_accounting"] == "MATCH"
    assert report["verified_runs"] == 39
    bad = dict(result, compute_runs=38)
    assert service.review_study(bad, now=now, **paths).decision is ReviewDecision.REJECT
    assert snap == [p.read_bytes() for p in paths.values()]
    with pytest.raises(PermissionError):
        StockReviewService(reviews, reviewer=AgentId.A04)


@pytest.mark.parametrize("fault", ["missing", "risk", "copy"])
def test_v33_t24_unavailable_or_vetoed_study_is_not_cleared(tmp_path, fault):
    from poc.audit.synthetic_review_service import StockReviewService
    from poc.backtest.lab_stock_evaluation import run_stock_assessment
    from poc.scheduler.agent_roster import AgentId

    from .test_r2_stock_evaluation import assessment_stores, evaluation_fixture

    paths = assessment_stores(tmp_path)
    spec = evaluation_fixture(
        **({"outcome": (100, 110, 5000, 2500, 140, 139, 120)} if fault == "risk" else {})
    )
    report = run_stock_assessment(spec, **paths)
    service = StockReviewService(
        SyntheticReviewLedger(tmp_path / "review.db"), reviewer=AgentId.A06
    )
    if fault == "missing":
        paths["execution_path"] = tmp_path / "never-created.db"
    elif fault == "copy":
        with closing(sqlite3.connect(paths["execution_path"])) as db, db:
            db.execute("DELETE FROM outer_execution WHERE rowid=1")
    else:
        assert report["stop_reason"] == "A07_VETO"
    decision = service.review_study(report, now=NOW, **paths)
    assert decision.decision is ReviewDecision.REJECT
    if fault == "missing":
        assert not paths["execution_path"].exists()
    elif fault == "risk":
        assert decision.reason_code == "A07_VETO"


def test_v33_t24_frozen_input_cannot_receive_veto(frozen_stock, tmp_path):
    from poc.audit.lab_stock_review import review_stock_archive

    journal, register, registry, store, _, archived = frozen_stock
    bound = SyntheticReviewLedger(tmp_path / "other.db", research_database=register._path)
    before = register._path.read_bytes()
    with pytest.raises(ValueError, match="separate"):
        review_stock_archive(journal, register, registry, store, bound, archived, now=NOW)
    assert register._path.read_bytes() == before and bound.verify() == 0
