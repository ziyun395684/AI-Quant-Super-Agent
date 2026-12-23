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


def _panels38():
    from decimal import Decimal

    from poc.data.futures_panel import ContractBar, Delivery, FuturesPanel, TradingDay
    from poc.data.tdx_futures_daily import TdxFuturesBar

    days = tuple(d for i in range(70) if (d := date(2026, 1, 5) + timedelta(days=i)).weekday() < 5)
    a = Delivery(
        ContractSpec("SYN_T2601", 10, 5, 1200, 800, 200, 200, 1), days[0], date(2026, 1, 30)
    )
    b = Delivery(
        ContractSpec("SYN_T2603", 5, 10, 1500, 1100, 100, 100, 1), days[0], date(2026, 3, 31)
    )

    def fixture(days, contracts, rolls):
        bars = []
        for i, day in enumerate(days):
            for delivery in contracts:
                if day > delivery.expiry:
                    continue
                j = i % 7
                close = Decimal((99, 100, 105, 108, 104, 102, 101)[j] + 100 * (delivery == b))
                gap = 1 if j == 0 else -1 if j == 2 else 0
                settle = close + Decimal(1 if j == 1 else -1 if j == 2 else 0)
                daily = TdxFuturesBar(day, close - gap, close + 3, close - 3, close, 10, 13, settle)
                bars.append(ContractBar(delivery.spec.contract, daily, True, True))
        calendar = tuple(TradingDay(d, days[i - 1] if i else None) for i, d in enumerate(days))
        return FuturesPanel("FUTURES", "SYNTHETIC", calendar, contracts, tuple(bars), rolls)

    return fixture(days[:40], (a, b), (days[15],)), fixture(days[40:45], (b,), ())


def _registered38(tmp_path):
    from poc.backtest.futures_experiment import FuturesPlan, evaluate_futures, register_futures

    panel, isolated = _panels38()
    db = tmp_path / "research.db"
    plan = FuturesPlan(5, 5, 5, 2, 0, (10, 500), 4, 10, 100000)
    pid = register_futures(db, "t38-lab", panel, plan)
    report = evaluate_futures(db, pid, panel)
    return db, pid, panel, isolated, report


def _time38():
    from datetime import UTC, datetime

    return datetime(2026, 4, 1, tzinfo=UTC)


def _lab38(value):
    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from poc.research.synthetic_r_admission import SyntheticRAdmissionAuthority

    db, pid, panel, isolated, _ = value
    now = _time38()
    grants = SyntheticRAdmissionAuthority.provision_futures(
        db,
        pid,
        panel,
        isolated,
        now=now,
        expires_at=now + timedelta(hours=2),
        thresholds=(1, 1, 1000),
    )

    def reopen():
        return SyntheticAdmissionPipeline.open_futures(db, pid, panel)

    return grants, reopen


@pytest.fixture
def delivery38(tmp_path):
    return _registered38(tmp_path)


def test_v33_t38_independent_prices_and_recovery(delivery38, monkeypatch):
    from poc.audit.synthetic_review import ReviewDecision
    from poc.backtest import futures_experiment as producer
    from poc.research.trial_ledger import TrialLedger

    db, pid, _, _, report = delivery38
    grants, reopen = _lab38(delivery38)
    now = _time38()
    lab = reopen()

    def forbidden(*args, **kwargs):
        pytest.fail("producer called from independent verification")

    for obj, names in (
        (producer, ("_run", "decide", "evaluate_futures")),
        (producer.accounting, ("run_event_accounting", "run_batch_accounting")),
        (TrialLedger, ("begin", "finish")),
    ):
        for name in names:
            monkeypatch.setattr(obj, name, forbidden)
    review = lab.audit(grants.audit, now=now)
    assert review.decision == ReviewDecision.INCONCLUSIVE
    assert lab.audit(grants.audit, now=now) == review
    partial = lab.replay(grants.replay, lease=0, now=now, limit=2)
    assert not partial.complete and len(partial.events) == 2
    assert partial.events[-1]["settlement"]["position"] == ["SYN_T2601", 1]
    assert partial.events[-1]["session"]["target"] == ["SYN_T2603", 1]
    lab.stop(grants.control, now=now)
    with pytest.raises(ValueError):
        reopen().replay(grants.replay, lease=0, now=now)
    lease = reopen().resume(grants.control, now=now)
    with pytest.raises(ValueError):
        lab.replay(grants.replay, lease=0, now=now)
    result = reopen().replay(grants.replay, lease=lease, now=now)
    assert result.complete and result == reopen().replay(grants.replay, lease=lease, now=now)
    assert result.events[:2] == partial.events and len(result.events) == 10
    assert [ev["settlement"]["equity"] for ev in result.events[:5]] == [
        100000,
        100750,
        103850,
        105550,
        107400,
    ]
    assert result.events[-1]["settlement"]["equity"] == 105400
    assert producer.FuturesTrialLedger(db).export(pid) == report


@pytest.mark.parametrize("fault", ["signal", "fee", "roll", "fill", "margin"])
def test_v33_t38_reject_common_producer_error(tmp_path, monkeypatch, fault):
    from poc.audit.synthetic_review import ReviewDecision
    from poc.backtest import futures_experiment as producer

    def broken(engine):
        def calculate(*args, **kwargs):
            rows = list(engine(*args, **kwargs))
            if not rows[1].position or rows[1].position[0] == rows[2].position[0]:
                return tuple(rows)
            row = rows[2]
            if fault == "fee":
                legs = (replace(row.legs[0], fee=row.legs[0].fee - 1), row.legs[1])
                rows[2] = replace(row, fees=row.fees - 1, legs=legs)
                for i in range(2, len(rows)):
                    rows[i] = replace(
                        rows[i], equity=rows[i].equity + 1, available=rows[i].available + 1
                    )
            elif fault == "fill":
                rows[2] = replace(
                    row, legs=(replace(row.legs[0], close=row.legs[0].close + 5), row.legs[1])
                )
            elif fault == "margin":
                rows[2] = replace(row, margin=row.margin - 1, available=row.available + 1)
            else:
                rows[2] = replace(row, legs=row.legs[:1])
            return tuple(rows)

        return calculate

    with monkeypatch.context() as patch:
        if fault == "signal":
            patch.setattr(producer, "decide", lambda *args: 0)
        else:
            for name in ("run_event_accounting", "run_batch_accounting"):
                patch.setattr(producer.accounting, name, broken(getattr(producer.accounting, name)))
        value = _registered38(tmp_path)
    outer = value[-1]["attempts"][5]["evidence"]
    assert outer["event_digest"] == outer["batch_digest"]
    grants, reopen = _lab38(value)
    lab = reopen()
    rejected = lab.audit(grants.audit, now=_time38())
    assert rejected.decision == ReviewDecision.REJECT
    with pytest.raises(ValueError):
        reopen().replay(grants.replay, lease=0, now=_time38())
    assert not reopen().status(now=_time38())["complete"]


@pytest.mark.parametrize(
    "bad", ["market", "contract", "multiplier", "continuous", "settlement", "rules", "overlap"]
)
def test_v33_t38_frozen_contract(delivery38, bad):
    db, pid, panel, isolated, report = delivery38
    first, second = panel.deliveries
    if bad == "market":
        panel = replace(panel, market="STOCK")
    elif bad in ("contract", "multiplier", "rules"):
        override = {
            "contract": {"contract": "SYN_T2602"},
            "multiplier": {"multiplier": 11},
            "rules": {"open_fee_cents": 201},
        }[bad]
        panel = replace(
            panel, deliveries=(replace(first, spec=replace(first.spec, **override)), second)
        )
    elif bad == "continuous":
        panel = replace(panel, bars=(replace(panel.bars[0], contract="TL9"), *panel.bars[1:]))
    elif bad == "overlap":
        isolated = panel
    else:
        bar = panel.bars[0]
        panel = replace(
            panel, bars=(replace(bar, daily=replace(bar.daily, settlement=None)), *panel.bars[1:])
        )
    with pytest.raises(ValueError):
        _lab38((db, pid, panel, isolated, report))


def test_v33_t38_worker_and_test_authority(delivery38):
    from poc.research.synthetic_admission import Gate
    from poc.security.blind_execution import BlindExecutionRejected

    grants, reopen = _lab38(delivery38)
    now = _time38()
    isolated = delivery38[3]
    lab = reopen()
    with pytest.raises(ValueError):
        lab.audit(grants.worker, now=now)
    with pytest.raises(ValueError):
        lab.replay(grants.replay, lease=0, now=now)
    lab.audit(grants.audit, now=now)
    with pytest.raises(ValueError):
        lab.replay(grants.audit, lease=0, now=now)
    lab.replay(grants.replay, lease=0, now=now)
    with pytest.raises(ValueError):
        lab.bundle(grants.issuer, now=now)
    artifact = lab.artifact(grants.worker, now=now)
    for grant, submitted, fixture in (
        (grants.replay, artifact, isolated),
        (grants.worker, replace(artifact, market="STOCK"), isolated),
        (grants.worker, replace(artifact, version="0" * 64), isolated),
        (grants.worker, replace(artifact, rules="1" * 64), isolated),
        (grants.worker, artifact, delivery38[2]),
    ):
        with pytest.raises(ValueError):
            lab.worker(grant, submitted, fixture, now=now)
    outcome = lab.worker(grants.worker, artifact, isolated, now=now)
    assert outcome.outcome == "SUPPORTED_ON_FIXTURE" and outcome.status == "COMPLETED"
    assert not hasattr(outcome, "equity") and not hasattr(outcome, "signals")
    with pytest.raises(BlindExecutionRejected):
        reopen().worker(grants.worker, artifact, isolated, now=now)
    bundle = reopen().bundle(grants.issuer, now=now)
    assert {r.gate for r in bundle.receipts} == set(Gate)
    for gate in Gate:
        partial = replace(bundle, receipts=tuple(r for r in bundle.receipts if r.gate != gate))
        with pytest.raises(ValueError):
            lab.publish(partial, now=now)
    with pytest.raises(ValueError):
        lab.publish(replace(bundle, review_id="SYNTH-FORGED"), now=now)
    with pytest.raises(ValueError):
        lab.publish(bundle, now=now, target="FORMAL")
    assert not lab.status(now=now)["complete"]
    result = lab.publish(bundle, now=now)
    assert result == reopen().publish(bundle, now=now) == lab.status(now=now)
    assert result["complete"] and not result["formal_qualification"] and result["active_r"] is None
    reopen().invalidate(grants.control, now=now)
    assert not lab.status(now=now)["complete"]
    with pytest.raises(ValueError):
        lab.publish(bundle, now=now)
    with pytest.raises(ValueError):
        reopen().replay(grants.replay, lease=0, now=now)


def test_v33_t38_expiry_and_backup(delivery38):
    grants, reopen = _lab38(delivery38)
    now = _time38()
    lab = reopen()
    lab.audit(grants.audit, now=now)
    lab.replay(grants.replay, lease=0, now=now, limit=3)
    with pytest.raises(ValueError):
        reopen().replay(grants.replay, lease=0, now=now + timedelta(hours=2))
    with pytest.raises(ValueError):
        reopen().replay(grants.replay, lease=0, now=now)


def _checked38(value):
    grants, reopen = _lab38(value)
    lab = reopen()
    now = _time38()
    review = lab.audit(grants.audit, now=now)
    lab.replay(grants.replay, lease=0, now=now)
    return grants, reopen, review, lab.artifact(grants.worker, now=now)


def test_v33_t38_boundary_independent_veto(delivery38):
    from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger

    grants, reopen, review, artifact = _checked38(delivery38)
    lab = reopen()
    now = _time38()
    lab.worker(grants.worker, artifact, delivery38[3], now=now)
    bundle = lab.bundle(grants.issuer, now=now)
    assert lab.publish(bundle, now=now)["complete"]
    ledger = SyntheticReviewLedger(lab.files[1])
    ledger.append(
        replace(
            review,
            review_id="SYNTH-DELIVERY-CONTRA",
            candidate_id="SYNTH-ALIAS",
            decision=ReviewDecision.REJECT,
            hard_failures=("RULE_WITHDRAWN",),
            reason_code="RULE_WITHDRAWN",
        )
    )
    assert not reopen().status(now=now)["complete"]
    with pytest.raises(ValueError):
        lab.publish(bundle, now=now)
    with pytest.raises(ValueError):
        lab.replay(grants.replay, lease=0, now=now)


def test_v33_t38_boundary_corrupt_prefix(delivery38):
    import sqlite3
    from contextlib import closing

    grants, reopen = _lab38(delivery38)
    lab = reopen()
    now = _time38()
    lab.audit(grants.audit, now=now)
    lab.replay(grants.replay, lease=0, now=now, limit=2)
    with closing(sqlite3.connect(lab.files[2])) as conn, conn:
        conn.execute("UPDATE delivery_ticks SET body=? WHERE seq=1", (b"{}",))
    with pytest.raises(ValueError):
        reopen().replay(grants.replay, lease=0, now=now)
    with closing(sqlite3.connect(lab.files[2])) as conn:
        assert conn.execute("SELECT count(*) FROM delivery_ticks").fetchone() == (2,)


def test_v33_t38_boundary_failure_consumed(delivery38, monkeypatch):
    import sqlite3
    from contextlib import closing

    from poc.security import futures_worker
    from poc.security.blind_execution import BlindExecutionRejected

    grants, reopen, _, artifact = _checked38(delivery38)
    now = _time38()

    def fail(*args):
        raise ValueError("no execution")

    with monkeypatch.context() as patch:
        patch.setattr(futures_worker, "_execute_fixture", fail)
        with pytest.raises(ValueError):
            reopen().worker(grants.worker, artifact, delivery38[3], now=now)
    with pytest.raises(BlindExecutionRejected):
        reopen().worker(grants.worker, artifact, delivery38[3], now=now)
    with closing(sqlite3.connect(reopen().files[3])) as conn:
        assert conn.execute("SELECT status,failure_category FROM blind_attempt").fetchall() == [
            ("FAILED", "EVAL_REJECTED")
        ]
    with pytest.raises(ValueError):
        reopen().bundle(grants.issuer, now=now)


def test_v33_t38_boundary_other_mission(delivery38):
    from poc.backtest.futures_experiment import FuturesPlan, evaluate_futures, register_futures
    from poc.security.blind_execution import BlindExecutionRejected

    db, _, panel, fixture, _ = delivery38
    now = _time38()
    grants, reopen, _, artifact = _checked38(delivery38)
    reopen().worker(grants.worker, artifact, fixture, now=now)
    other = db.with_name("alternative.db")
    pid = register_futures(
        other, "t38-alt", panel, FuturesPlan(5, 5, 5, 2, 0, (10, 700), 4, 10, 100000)
    )
    report = evaluate_futures(other, pid, panel)
    other_grants, again, _, other_artifact = _checked38((other, pid, panel, fixture, report))
    with pytest.raises(ValueError):
        again().worker(grants.worker, artifact, fixture, now=now)
    with pytest.raises(BlindExecutionRejected):
        again().worker(other_grants.worker, other_artifact, fixture, now=now)
    with pytest.raises(ValueError):
        again().publish(reopen().bundle(grants.issuer, now=now), now=now)


def test_v33_t38_boundary_gate_provenance(delivery38):
    import sqlite3
    from contextlib import closing

    grants, reopen, _, artifact = _checked38(delivery38)
    now = _time38()
    lab = reopen()
    lab.worker(grants.worker, artifact, delivery38[3], now=now)
    bundle = lab.bundle(grants.issuer, now=now)
    first, *rest = bundle.receipts
    for change in (
        {"issuer": "SYNTH-STOCK"},
        {"scope": "STOCK"},
        {"expires_at": now},
        {"candidate": "0" * 64},
        {"partition": "0" * 64},
        {"revoke_id": "0" * 64},
    ):
        with pytest.raises(ValueError):
            lab.publish(replace(bundle, receipts=(replace(first, **change), *rest)), now=now)
    assert lab.publish(bundle, now=now)["complete"]
    with closing(sqlite3.connect(lab.files[3])) as conn, conn:
        conn.execute("DELETE FROM synthetic_blind_exposure")
    assert not reopen().status(now=now)["complete"]
    with pytest.raises(ValueError):
        reopen().publish(bundle, now=now)


def test_v33_t38_boundary_threshold_before_exposure(delivery38):
    import sqlite3
    from contextlib import closing

    from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
    from poc.research.synthetic_r_admission import SyntheticRAdmissionAuthority

    db, pid, panel, fixture, _ = delivery38
    now = _time38()
    grants = SyntheticRAdmissionAuthority.provision_futures(
        db,
        pid,
        panel,
        fixture,
        now=now,
        expires_at=now + timedelta(hours=1),
        thresholds=(1, 9000, 1000),
    )
    lab = SyntheticAdmissionPipeline.open_futures(db, pid, panel)
    lab.audit(grants.audit, now=now)
    lab.replay(grants.replay, lease=0, now=now)
    with pytest.raises(ValueError):
        lab.artifact(grants.worker, now=now)
    with closing(sqlite3.connect(lab.files[3])) as conn:
        assert conn.execute("SELECT count(*) FROM blind_attempt").fetchone() == (0,)


def _reservation38(path):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(path)) as conn:
        return (
            conn.execute("SELECT status FROM blind_attempt").fetchall(),
            conn.execute("SELECT kind FROM synthetic_blind_exposure").fetchall(),
        )


@pytest.mark.parametrize(
    "fault",
    ["attempt", "exposure", "both", "redirect", "erase_attempt", "rewrite_kind", "duplicate"],
)
def test_v33_t38_fix1_reserve_before_compute(delivery38, monkeypatch, fault):
    import sqlite3
    from contextlib import closing

    from poc.security import futures_worker
    from poc.security.blind_execution import BlindExecutionRejected

    grants, reopen, _, artifact = _checked38(delivery38)
    worker = reopen().files[3]
    now = _time38()
    seen = []
    execute = futures_worker._execute_fixture

    def observe(*args):
        seen.append(_reservation38(worker))
        return execute(*args)

    monkeypatch.setattr(futures_worker, "_execute_fixture", observe)
    effects = {
        "redirect": "UPDATE blind_attempt SET candidate_id='SYNTH-OTHER'",
        "erase_attempt": "DELETE FROM blind_attempt",
        "rewrite_kind": "UPDATE synthetic_blind_exposure SET kind='feedback_used'",
        "duplicate": """INSERT INTO synthetic_blind_exposure
            SELECT 'SYNTH-OTHER',lineage_id,series_id,starts,stops,kind FROM synthetic_blind_exposure""",
    }
    with closing(sqlite3.connect(worker)) as conn, conn:
        if fault in ("attempt", "both"):
            conn.execute("""CREATE TRIGGER no_attempt BEFORE INSERT ON blind_attempt
                BEGIN SELECT RAISE(IGNORE); END""")
        if fault in ("exposure", "both"):
            conn.execute("""CREATE TRIGGER no_exposure BEFORE INSERT ON synthetic_blind_exposure
                BEGIN SELECT RAISE(IGNORE); END""")
        if fault in effects:
            conn.execute(f"""CREATE TRIGGER changed AFTER INSERT ON synthetic_blind_exposure
                BEGIN {effects[fault]}; END""")

    def run():
        return reopen().worker(grants.worker, artifact, delivery38[3], now=now)

    for _ in range(2):
        with pytest.raises(BlindExecutionRejected):
            run()
        assert seen == [] and _reservation38(worker) == ([], [])
    with closing(sqlite3.connect(worker)) as conn, conn:
        for trigger in ("no_attempt", "no_exposure", "changed"):
            conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
    assert run().status == "COMPLETED"
    with pytest.raises(BlindExecutionRejected):
        run()
    assert seen == [([("RESERVED",)], [("data_seen",)])]
    assert _reservation38(worker) == ([("COMPLETED",)], [("data_seen",)])


def test_v33_t38_fix1_interrupted_worker_consumes_once(delivery38, monkeypatch):
    from poc.security import futures_worker
    from poc.security.blind_execution import BlindExecutionRejected

    grants, reopen, _, artifact = _checked38(delivery38)

    class Interrupted(BaseException):
        pass

    def abort(*args):
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(futures_worker, "_execute_fixture", abort)
        with pytest.raises(Interrupted):
            reopen().worker(grants.worker, artifact, delivery38[3], now=_time38())
    with pytest.raises(BlindExecutionRejected):
        reopen().worker(grants.worker, artifact, delivery38[3], now=_time38())
    assert _reservation38(reopen().files[3]) == ([("RESERVED",)], [("data_seen",)])


@pytest.mark.parametrize("stage", ["issue", "publish", "read"])
def test_v33_t38_fix1_required_g6_at_each_use(delivery38, stage):
    import sqlite3
    from contextlib import closing
    from dataclasses import asdict

    from poc.security.blind_execution import BlindExecutionRejected

    grants, reopen, _, artifact = _checked38(delivery38)
    now = _time38()
    lab = reopen()
    result = lab.worker(grants.worker, artifact, delivery38[3], now=now)
    if stage != "issue":
        bundle = lab.bundle(grants.issuer, now=now)
        if stage == "read":
            assert lab.publish(bundle, now=now)["complete"]
    valid = asdict(result)
    missing = [{k: v for k, v in valid.items() if k != name} for name in valid]

    def raw(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

    invalid = [raw(value) for value in missing] + [
        raw(valid | {"evidence_digest": "0" * 64}),
        raw(valid | {"evidence_digest": 42}),
        raw(valid | {"failure_category": "TIMEOUT"}),
        raw(valid | {"outcome": False}),
        raw(valid | {"attempt_id": "SYNTH-OTHER"}),
        raw(valid | {"candidate_id": artifact.candidate}),
        raw(valid | {"schema": 1}),
        b'{"status":"FAILED",' + raw(valid)[1:],
        b"[]",
        b"bad",
    ]
    with closing(sqlite3.connect(lab.files[1])) as conn:
        for data in invalid:
            with conn:
                conn.execute("UPDATE control SET worker=?", (data,))
            if stage == "issue":
                with pytest.raises(ValueError):
                    reopen().bundle(grants.issuer, now=now)
                assert conn.execute("SELECT issued FROM control").fetchone() == (None,)
            elif stage == "publish":
                with pytest.raises(ValueError):
                    reopen().publish(bundle, now=now)
                assert conn.execute("SELECT published FROM control").fetchone() == (None,)
            else:
                state = reopen().status(now=now)
                assert not state["complete"] and state["active_r"] is None
    with pytest.raises(BlindExecutionRejected):
        reopen().worker(grants.worker, artifact, delivery38[3], now=now)
    assert _reservation38(lab.files[3]) == ([("COMPLETED",)], [("data_seen",)])


def test_v33_t38_fix1_invalid_execution_digest_in_both_stores(delivery38):
    import sqlite3
    from contextlib import closing
    from dataclasses import asdict

    grants, reopen, _, artifact = _checked38(delivery38)
    now = _time38()
    lab = reopen()
    result = lab.worker(grants.worker, artifact, delivery38[3], now=now)
    bad = "z" * 64
    with closing(sqlite3.connect(lab.files[3])) as conn, conn:
        conn.execute("UPDATE blind_attempt SET evidence_digest=?", (bad,))
    with closing(sqlite3.connect(lab.files[1])) as conn, conn:
        conn.execute(
            "UPDATE control SET worker=?",
            (
                json.dumps(
                    asdict(result) | {"evidence_digest": bad}, sort_keys=True, separators=(",", ":")
                ).encode(),
            ),
        )
    with pytest.raises(ValueError):
        lab.bundle(grants.issuer, now=now)


def test_v33_t38_fix1_canonical_instant(delivery38):
    from datetime import timezone

    grants, reopen, _, artifact = _checked38(delivery38)
    now = _time38() + timedelta(microseconds=123)
    lab = reopen()
    lab.worker(grants.worker, artifact, delivery38[3], now=now)
    bundle = lab.bundle(grants.issuer, now=now)
    east = timezone(timedelta(hours=5, minutes=45))
    west = timezone(-timedelta(hours=7))
    equivalent = replace(
        bundle,
        receipts=tuple(
            replace(
                r, issued_at=r.issued_at.astimezone(east), expires_at=r.expires_at.astimezone(west)
            )
            for r in bundle.receipts
        ),
    )
    for field in ("issued_at", "expires_at"):
        first, *others = equivalent.receipts
        change = replace(first, **{field: getattr(first, field) + timedelta(microseconds=1)})
        with pytest.raises(ValueError):
            reopen().publish(replace(equivalent, receipts=(change, *others)), now=now)
        assert not reopen().status(now=now)["complete"]
    verified = lab.publish(equivalent, now=now)
    assert verified["complete"] and not verified["formal_qualification"]
    assert reopen().status(now=now) == verified
    assert reopen().publish(bundle, now=now) == reopen().publish(equivalent, now=now) == verified
