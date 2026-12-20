import json
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from poc.backtest.lab_futures_backtest import ContractSpec, Quote
from poc.backtest.lab_futures_evaluation import evaluate_futures_fixture
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister

SPEC = ContractSpec("SYN_A2601", 10, 2, 1000, 800, 3, 4, 1)
DAYS = tuple(date(2026, 1, 5) + timedelta(days=i) for i in range(24))
TRAIN, OOS = DAYS[:13], DAYS[14:]
CONFIG = Path("config/evaluation_defaults.json")


def fixture(*, losing=True):
    prices = [1000 + 20 * i for i in range(14)]
    prices.extend(1500 + ((0, 20, 40, 20)[i % 4] if losing else 20 * i) for i in range(10))
    return tuple(
        Quote(SPEC.contract, d, p, p, 10, True, True) for d, p in zip(DAYS, prices, strict=True)
    )


def run(db, quotes=None, **kwargs):
    options = {
        "calendar": DAYS,
        "train": TRAIN,
        "oos": OOS,
        "initial_cash": 100000,
        "evaluation_config": CONFIG,
    }
    options.update(kwargs)
    return evaluate_futures_fixture(
        db, "SYNTH-FUTURES-TEST", SPEC, fixture() if quotes is None else quotes, **options
    )


@pytest.mark.parametrize("kind", ["clean", "snapshot", "ledger", "extra", "failed", "mismatch"])
def test_futures_replay(tmp_path, kind, monkeypatch):
    import sqlite3
    from datetime import UTC, datetime

    from poc.replay.lab_futures_replay import replay_futures_fixture

    db, replay_db = tmp_path / "research.sqlite", tmp_path / "replay.sqlite"
    report = run(db, initial_cash=1 if kind == "failed" else 100000)
    protocol_id = report["protocol_id"]
    register = SyntheticExperimentRegister(db)
    if kind == "snapshot":
        ref = json.loads(register.evidence(report["attempts"]["OOS"]["evidence_digest"]))[
            "snapshot_ids"
        ][0]
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE synthetic_snapshots SET manifest=? WHERE id=?", (b"{}", ref))
    elif kind == "ledger":
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE synthetic_experiment_evidence SET payload=? WHERE digest=?",
                (b"{}", report["attempts"]["OOS"]["evidence_digest"]),
            )
    elif kind == "extra":
        register.claim_start("SYNTH-EXTRA", protocol_id, started_at=datetime.now(UTC))
    elif kind == "mismatch":
        from poc.backtest.lab_futures_backtest import run_event_accounting

        def wrong(*args, **kwargs):
            rows = run_event_accounting(*args, **kwargs)
            return (*rows[:-1], replace(rows[-1], equity=rows[-1].equity + 1))

        monkeypatch.setattr("poc.replay.lab_futures_replay.run_event_accounting", wrong)
    before = register.attempts(protocol_id)
    if kind == "clean":
        result = replay_futures_fixture(db, replay_db, protocol_id)
        expected = json.loads(register.evidence(report["attempts"]["OOS"]["evidence_digest"]))
        assert result["replay"]["ledger"] == expected["ledger"]
        assert result["replay"]["metrics"] == expected["metrics"]
        assert result["replay"]["g7a"] == "NOT_RUN"
        positions = [r["position"] for r in expected["ledger"]["settlements"] if r["position"]]
        assert {p[1] for p in positions} == {-1, 1}
        assert replay_futures_fixture(db, replay_db, protocol_id) == result
        with sqlite3.connect(replay_db) as conn:
            conn.execute("UPDATE lab_futures_replays SET payload=?", (b"{}",))
        with pytest.raises(ValueError, match="persisted replay evidence mismatch"):
            replay_futures_fixture(db, replay_db, protocol_id)
    else:
        with pytest.raises((ValueError, KeyError)):
            replay_futures_fixture(db, replay_db, protocol_id)
        assert not replay_db.exists()
    assert register.attempts(protocol_id) == before


def test_registered_futures_evaluation_and_actual_settlement(tmp_path):
    db = tmp_path / "futures.sqlite"
    report = run(db)
    register = SyntheticExperimentRegister(db)
    records = register.attempts(report["protocol_id"])
    protocol = register.protocol(report["protocol_id"])
    assert len(records) == len(report["policy"]["plan"]) == 11
    assert len({r.attempt_id for r in records}) == 11
    assert protocol.parameters_ref == report["parameters_ref"]
    manifest = json.loads(register.evidence(protocol.parameters_ref))
    assert manifest["spec"]["multiplier"] == 10
    assert manifest["policy"]["max_runs"] == 11
    assert all(r.outcome.kind is OutcomeKind.COMPLETED for r in records)
    attempts = report["attempts"]
    for label, entry in attempts.items():
        evidence = json.loads(register.evidence(entry["evidence_digest"]))
        assert evidence["label"] == label
        ledger = evidence["ledger"]
        assert ledger["format"] == "LAB_FUTURES_ACCOUNTING_V1"
        assert ledger["settlements"][-1]["position"] is None
        assert ledger["settlements"][-1]["equity"] == 100000 + sum(
            r["variation"] - r["fees"] - r["slippage"] for r in ledger["settlements"]
        )
        assert set(evidence["snapshot_ids"]) <= set(protocol.snapshot_ids)
    first_fold = attempts["WF-0-1"]["metrics"]
    assert first_fold["net_return"] == "153/100000"
    assert (
        first_fold["variation_cents"],
        first_fold["fees_cents"],
        first_fold["slippage_cents"],
    ) == (200, 7, 40)
    train = attempts[f"TRAIN-{report['selected_threshold']}"]["metrics"]
    stress = attempts["COST-STRESS"]["metrics"]
    assert Fraction(train["net_return"]) > 0
    assert stress["fees_cents"] == 2 * train["fees_cents"]
    assert stress["slippage_cents"] == 2 * train["slippage_cents"]
    assert Fraction(stress["net_return"]) < Fraction(train["net_return"])
    assert (
        attempts["MARGIN-STRESS"]["metrics"]["max_margin_cents"] == 10 * train["max_margin_cents"]
    )
    assert Fraction(attempts["OOS"]["metrics"]["net_return"]) < 0
    assert report["status"] == "FAIL" and "RETURN_HARD_LINE" in report["failure_codes"]
    assert report["admission"] == "INELIGIBLE"
    stats = report["dimensions"]["statistical_credibility"]
    assert stats["dsr"] is stats["pbo"] is stats["n_effective"] is None
    assert stats["actual_attempts"] == 11 and stats["oos_trials"] == 1
    assert report["dimensions"]["robustness"]["bootstrap"]["status"] == "DESCRIPTIVE_ONLY"
    with pytest.raises(ValueError, match="no OOS rerun"):
        run(db)
    assert register.attempts(report["protocol_id"]) == records


@pytest.mark.parametrize(
    "kind",
    [
        "clean",
        "failed_margin",
        "omit",
        "margin",
        "fee",
        "extra",
        "missing",
        "config",
        "unavailable",
        "ledger_bytes",
        "snapshot_bytes",
    ],
)
def test_futures_audit_recomputes_and_denies(tmp_path, kind):
    from datetime import UTC, datetime

    from poc.audit.lab_futures_review import review_futures_fixture
    from poc.audit.synthetic_review import ReviewDecision, ReviewRejected, SyntheticReviewLedger

    db = tmp_path / "research.sqlite"
    report = run(db, initial_cash=10000 if kind == "failed_margin" else 100000)
    register = SyntheticExperimentRegister(db)
    reviews = SyntheticReviewLedger(tmp_path / "audit.sqlite")
    now = datetime.now(UTC)
    config = CONFIG
    if kind == "omit":
        del report["attempts"]["TRAIN-2"]
    elif kind == "margin":
        report["attempts"]["OOS"]["metrics"]["max_margin_cents"] += 1
    elif kind == "fee":
        report["attempts"]["COST-STRESS"]["metrics"]["fees_cents"] -= 1
    elif kind == "extra":
        register.claim_start("SYNTH-EXTRA", report["protocol_id"], started_at=now)
    elif kind == "missing":
        import sqlite3

        with sqlite3.connect(db) as conn:
            conn.execute(
                "DELETE FROM synthetic_attempt_outcomes WHERE attempt_id=?",
                (report["attempts"]["TRAIN-2"]["attempt_id"],),
            )
    elif kind == "config":
        config = tmp_path / "changed.json"
        data = json.loads(CONFIG.read_bytes())
        data["strategy"]["min_completed_trades"] = 99
        config.write_text(json.dumps(data), encoding="utf-8")
    elif kind == "unavailable":
        config = tmp_path / "missing.json"
    elif kind in ("ledger_bytes", "snapshot_bytes"):
        import sqlite3

        with sqlite3.connect(db) as conn:
            if kind == "ledger_bytes":
                conn.execute(
                    "UPDATE synthetic_experiment_evidence SET payload=? WHERE digest=?",
                    (b"{}", report["attempts"]["OOS"]["evidence_digest"]),
                )
            else:
                ref = register.protocol(report["protocol_id"]).snapshot_ids[0]
                conn.execute("UPDATE synthetic_snapshots SET manifest=? WHERE id=?", (b"{}", ref))
    before = register.attempts(report["protocol_id"])
    record = review_futures_fixture(
        db, report["protocol_id"], report, reviews, evaluation_config=config, now=now
    )
    assert record.decision is (
        ReviewDecision.INCONCLUSIVE if kind in ("clean", "failed_margin") else ReviewDecision.REJECT
    )
    assert (
        review_futures_fixture(
            db,
            report["protocol_id"],
            report,
            reviews,
            evaluation_config=config,
            now=now + timedelta(seconds=1),
        )
        == record
    )
    with pytest.raises(ReviewRejected, match="cannot pass"):
        reviews.append(
            replace(
                record, review_id="SYNTH-FAKE-PASS", decision=ReviewDecision.PASS, hard_failures=()
            )
        )
    assert reviews.verify() == 1
    assert register.attempts(report["protocol_id"]) == before


def test_future_change_cannot_change_training_and_bootstrap_reproducible(tmp_path):
    a = run(tmp_path / "a.sqlite", fixture(losing=False))
    b = run(tmp_path / "b.sqlite", fixture(losing=True))
    c = run(tmp_path / "c.sqlite", fixture(losing=True))
    assert a["selected_threshold"] == b["selected_threshold"]
    for label in a["attempts"]:
        if label != "OOS":
            assert a["attempts"][label]["metrics"] == b["attempts"][label]["metrics"]
    assert a["status"] == "NOT_EVALUATED" and a["admission"] == "INELIGIBLE"
    assert b["dimensions"]["robustness"]["bootstrap"] == c["dimensions"]["robustness"]["bootstrap"]
    assert b["attempts"] == c["attempts"]


def test_margin_stress_failure_is_registered_and_never_promoted(tmp_path):
    db = tmp_path / "stress.sqlite"
    report = run(db, fixture(losing=False), initial_cash=10000)
    failure = report["attempts"]["MARGIN-STRESS"]
    assert failure["status"] == "FAILED" and "margin" in failure["reason"]
    assert "metrics" not in failure
    records = SyntheticExperimentRegister(db).attempts(report["protocol_id"])
    assert (
        next(r for r in records if r.attempt_id == failure["attempt_id"]).outcome.kind
        is OutcomeKind.FAILED
    )
    assert report["status"] == "FAIL" and report["admission"] == "INELIGIBLE"


@pytest.mark.parametrize("kind", ["overlap", "gap", "wrong_day", "foreign_contract"])
def test_bad_inputs_rejected_before_attempt(tmp_path, kind):
    db = tmp_path / "bad.sqlite"
    quotes = list(fixture())
    kwargs = {}
    if kind == "overlap":
        kwargs["oos"] = DAYS[12:]
    elif kind == "gap":
        kwargs["train"] = TRAIN[:5] + TRAIN[6:]
    elif kind == "wrong_day":
        quotes[2] = replace(quotes[2], day=DAYS[1])
    else:
        quotes[2] = replace(quotes[2], contract="OTHER")
    with pytest.raises(ValueError):
        run(db, tuple(quotes), **kwargs)
    assert not db.exists()


def test_rolling_selection_executes_nondefault_candidate(tmp_path):
    quotes = list(fixture())
    for i, price in enumerate((1000, 1002, 1004, 1002)):
        quotes[i] = replace(quotes[i], close=price, settlement=price)
    report = run(tmp_path / "selection.sqlite", tuple(quotes))
    attempts = report["attempts"]
    assert Fraction(attempts["WF-0-1"]["metrics"]["net_return"]) < 0
    assert attempts["WF-0-2"]["metrics"]["net_return"] == "0"
    assert attempts["WF-0-VALID"]["threshold_ticks"] == 2
    assert attempts["WF-0-VALID"]["metrics"]["completed_trades"] == 1


def test_all_training_failures_block_holdout(tmp_path):
    report = run(tmp_path / "unfunded.sqlite", initial_cash=1)
    assert report["selected_threshold"] is None
    assert report["attempts"]["TRAIN-1"]["status"] == "FAILED"
    assert report["attempts"]["TRAIN-2"]["status"] == "FAILED"
    assert report["attempts"]["OOS"]["status"] == "NOT_RUN"
    assert report["dimensions"]["statistical_credibility"]["oos_trials"] == 0
    assert report["admission"] == "INELIGIBLE"


def test_frozen_drawdown_and_trade_hard_lines(tmp_path):
    config = json.loads(CONFIG.read_bytes())
    config["strategy"].update(max_drawdown_pct="0", min_completed_trades=100)
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    report = run(tmp_path / "hard.sqlite", evaluation_config=path)
    assert {"DRAWDOWN_HARD_LINE", "TRADE_COUNT_HARD_LINE"} <= set(report["failure_codes"])
    assert report["admission"] == "INELIGIBLE"


def test_interruption_preserves_claim_and_blocks_reexecution(tmp_path, monkeypatch):
    db = tmp_path / "interrupt.sqlite"

    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("poc.backtest.lab_futures_evaluation.compare_accounting", stop)
    with pytest.raises(KeyboardInterrupt):
        run(db)
    records = SyntheticExperimentRegister(db).attempts("SYNTH-FUTURES-TEST")
    assert len(records) == 1 and records[0].outcome is None
    with pytest.raises(ValueError, match="no OOS rerun"):
        run(db)
    assert SyntheticExperimentRegister(db).attempts("SYNTH-FUTURES-TEST") == records
