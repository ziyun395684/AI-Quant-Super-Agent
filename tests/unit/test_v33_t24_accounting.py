"""Differential tests on stock fixtures, never market qualification."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from poc.audit.lab_stock_review import review_stock_archive
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.backtest import lab_stock_backtest
from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay import lab_stock_replay
from poc.replay.synthetic_matching import SyntheticBar
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
from poc.scheduler.agent_roster import AgentId

from . import test_r1_lab_mission as stock

lab = stock.lab


@pytest.mark.parametrize("same_bug", [False, True])
def test_v33_t24_both_engines_can_agree_on_the_wrong_signal(lab, tmp_path, monkeypatch, same_bug):
    journal, _, _, _ = lab

    def mock(req, messages):
        if req.role is AgentId.A02:
            return stock.response({"ref": req.refs[0], "method": "MOMENTUM"})
        if req.role is AgentId.A04:
            return stock.response({"operator": "MOMENTUM", "window": 2})
        return stock.picker("000001")(req, messages)

    if same_bug:
        for engine in (lab_stock_backtest, lab_stock_replay):
            monkeypatch.setattr(engine, "target_units", lambda *args, **kwargs: 0)
    runner, _ = stock._research(lab, mock, oos_prices=(10, 10.5, 11))
    for _ in range(5):
        state = runner.tick()
    assert state.status == "BACKTESTED"
    assert runner.tick() == state  # Publish the pending archive.
    db = tmp_path / "tasks.db"
    store = FrozenOHLCVStore(tmp_path / "bars.db")
    register = SyntheticExperimentRegister(db)
    ledger = json.loads(register.evidence(journal.load(state.task_id).result))
    replay = lab_stock_replay.replay_stock_fixture(
        journal, store, tmp_path / "replay.db", state.task_id
    )
    assert ledger["oos"] == replay["replay"]["window"]
    # Day two gains fifty ticks. Fill on day three for 1100 + 7, mark the unit at 1100.
    final = ledger["oos"]["rows"][-1]
    assert (final["fill_units"], final["fee"], final["cash"], final["equity"]) == (
        (0, 0, 10_000, 10_000) if same_bug else (1, 7, 8_893, 9_993)
    )
    reviews = SyntheticReviewLedger(tmp_path / "audit.db")
    review = review_stock_archive(
        journal,
        register,
        LocalStrategyRegistry(db),
        store,
        reviews,
        runner.archive(),
        now=datetime.now(UTC),
    )
    assert review.decision is (ReviewDecision.REJECT if same_bug else ReviewDecision.INCONCLUSIVE)
    report = json.loads(reviews.report(review.review_id))
    assert report["original_engine"] == "MATCH"
    assert report["event_digest"] == replay["digest"]
    assert report["failure"] == ("STOCK_TRAIN_ACCOUNT_MISMATCH" if same_bug else None)


def _golden(root):
    """Hand-account two five-day windows. All amounts are cents."""
    store = FrozenOHLCVStore(root / "input.db")

    def window(start):
        # price, target, intent, fill, held, fee, free cash, marked equity
        points = [
            (1000, 0, 0, 0, 0, 0, 10000, 10000),
            (1050, 1, 0, 0, 0, 0, 10000, 10000),
            (1100, 1, 1, 1, 1, 7, 8893, 9993),
            (1050, 0, 0, 0, 1, 0, 8893, 9943),
            (1060, 0, -1, -1, 0, 12, 9941, 9941),
        ]
        rows = []
        for i, (ticks, target, order, fill, held, fee, cash, equity) in enumerate(points):
            day = start + timedelta(days=i)
            p = Decimal(ticks) / 100
            bar = SyntheticBar("SYN_000001", day, day, p, p, p, p, 100)
            ref = store.save(FrozenOHLCV(1, day, day, bar, Decimal("0.01")))
            rows.append(
                {
                    "time": day.isoformat(),
                    "ref": ref,
                    "price": ticks,
                    "next_target": target,
                    "order_units": order,
                    "fill_units": fill,
                    "units": held,
                    "fee": fee,
                    "cash": cash,
                    "equity": equity,
                    "tradability": "NORMAL",
                }
            )
        return {
            "rows": rows,
            "sessions": 5,
            "initial_cash": 10000,
            "fees": 19,
            "net_return": "-59/10000",
            "max_drawdown": "59/10000",
        }

    first = datetime(2026, 1, 5, 7, tzinfo=UTC)
    training = window(first)
    oos = window(first + timedelta(days=7))
    draft = {
        "symbol": "000001",
        "method": "MOMENTUM",
        "train": [r["ref"] for r in training["rows"]],
        "strategy_config": {"initial_cash": 10000, "threshold_ticks": 50, "max_drawdown_pct": 20},
        "cost": {"fee_ticks_per_unit_change": 7, "sell_surcharge_ticks_per_unit": 5},
    }
    params = {
        "engine": "lab-stock-next-close-v1",
        "draft": draft,
        "oos": [r["ref"] for r in oos["rows"]],
        "train_cutoff": training["rows"][-1]["time"],
        "oos_cutoff": oos["rows"][-1]["time"],
    }
    binding = {
        "protocol_id": "SYNTH-LAB-DEMO",
        "version": 1,
        "code_digest": "b" * 64,
        "parameters_ref": "c" * 64,
        "strategy_id": "SYNTH-SIGNAL",
    }
    return {
        "params": params,
        "store": store,
        "strategy": {**binding, "spec": {"operator": "MOMENTUM", "window": 2}},
        "ledger": {**binding, "engine": params["engine"], "training": training, "oos": oos},
        "event_window": deepcopy(oos),
    }


def test_v33_t24_manual_close_book_and_missing_event(tmp_path):
    from poc.audit.stock_reconciliation import StockMismatch, reconcile_stock_windows

    args = _golden(tmp_path)
    report = reconcile_stock_windows(**args)
    assert report["independent_accounting"] == report["event_comparison"] == "MATCH"
    assert report["windows"]["oos"]["fees"] == 19
    assert (
        report["windows"]["oos"]["digest"]
        == sha256(
            json.dumps(args["event_window"], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )
    args["event_window"] = None
    assert reconcile_stock_windows(**args)["event_comparison"] == "NOT_RUN"
    args["event_window"] = args["ledger"]["oos"]
    with pytest.raises(StockMismatch):
        reconcile_stock_windows(**args)


@pytest.mark.parametrize("corrupt", ["batch", "event", "both"])
@pytest.mark.parametrize(
    "field,wrong",
    [
        ("fill_units", 0),
        ("order_units", 0),
        ("next_target", 0),
        ("fee", 0),
        ("cash", 8900),
        ("units", True),
        ("equity", 10_000),
        ("time", "2026-01-15T07:00:00+00:00"),
    ],
)
def test_v33_t24_independent_each_close(tmp_path, corrupt, field, wrong):
    from poc.audit.stock_reconciliation import StockMismatch, reconcile_stock_windows

    args = _golden(tmp_path)
    for name, window in (("batch", args["ledger"]["oos"]), ("event", args["event_window"])):
        if corrupt in (name, "both"):
            window["rows"][2][field] = wrong
    with pytest.raises(StockMismatch):
        reconcile_stock_windows(**args)


def test_v33_t24_failed_diagnostic_requires_matching_independent_failure(tmp_path):
    from poc.audit.stock_reconciliation import StockMismatch, reconcile_stock_windows

    args = _golden(tmp_path)
    draft = args["params"]["draft"]
    draft["evaluation_policy"] = {"version": "LAB_STOCK_EVAL_V1"}
    draft["cost"]["sell_surcharge_ticks_per_unit"] = 600
    # The base surcharge is legal. Doubling 600 breaches the 1000 tick bound.
    for window in (args["ledger"]["training"], args["ledger"]["oos"], args["event_window"]):
        window["rows"][-1].update(fee=607, cash=9346, equity=9346)
        window.update(fees=614, net_return="-327/5000", max_drawdown="327/5000")
    shifted = deepcopy(args["ledger"]["training"])
    for row in shifted["rows"]:
        row.update(
            units=0, fill_units=0, order_units=0, next_target=0, fee=0, equity=10000, cash=10000
        )
    shifted.update(fees=0, net_return="0", max_drawdown="0")
    doubled = {
        "kind": "DOUBLE_FEES",
        "status": "FAILED",
        "reason": "TRAINING_DIAGNOSTIC_REJECTED",
        "parent_code_digest": "b" * 64,
    }
    higher = {
        "kind": "THRESHOLD_PLUS_ONE",
        "status": "COMPLETED",
        "window": shifted,
        "parent_code_digest": "b" * 64,
        "code_digest": "d" * 64,
    }
    args["ledger"]["diagnostics"] = [doubled, higher]
    assert reconcile_stock_windows(**args)["failed_trials"] == {
        "DOUBLE_FEES": "SELL_SURCHARGE_LIMIT"
    }
    doubled["reason"] = "MISSING"
    with pytest.raises(StockMismatch):
        reconcile_stock_windows(**args)
    doubled["reason"] = "TRAINING_DIAGNOSTIC_REJECTED"
    higher.pop("window")
    higher.update(status="FAILED", reason="TRAINING_DIAGNOSTIC_REJECTED")
    with pytest.raises(StockMismatch):
        reconcile_stock_windows(**args)


def test_v33_t24_legacy_rolling_trials_and_open_delta(tmp_path):
    from poc.audit.stock_reconciliation import StockMismatch, reconcile_stock_windows
    from poc.backtest.lab_stock_evaluation import legacy_evaluation_policy
    from poc.research.lab_strategy import LabStrategyInput, compile_strategy

    store = FrozenOHLCVStore(tmp_path / "history.db")
    days = tuple(datetime(2026, 1, 1, 7, tzinfo=UTC) + timedelta(days=i) for i in range(18))
    refs = []
    for i, day in enumerate(days):
        opening = Decimal("10.20")
        close = Decimal([1000, 1010, 1060, 1040, 990, 1020][i % 6]) / 100
        bar = SyntheticBar(
            "SYN_000001", day, day, opening, max(opening, close), min(opening, close), close, 100
        )
        refs.append(store.save(FrozenOHLCV(1, day, day, bar, Decimal("0.01"))))
    draft = {
        "symbol": "000001",
        "train": refs[:12],
        "method": "REVERSION",
        "lookback": [2, 2],
        "direction": "LONG_OR_FLAT",
        "max_position_units": 1,
        "max_trials": 1,
        "allowed_features": ["OPEN_DELTA"],
        "strategy_config": {"initial_cash": 10000, "threshold_ticks": 5, "max_drawdown_pct": 20},
        "cost": {"fee_ticks_per_unit_change": 7},
        "evaluation_policy": legacy_evaluation_policy(Path("config/evaluation_defaults.json")),
    }
    params = {
        "draft": draft,
        "engine": lab_stock_backtest.ENGINE,
        "oos": refs[12:],
        "train_cutoff": days[11].isoformat(),
        "oos_cutoff": days[-1].isoformat(),
        "max_oos_evaluations": 1,
    }
    source = LabStrategyInput("SYNTH-LAB-ARCHIVED", "a" * 64, "b" * 64, draft)
    spec = {"operator": "REVERSION", "window": 2, "feature": "OPEN_DELTA"}
    strategy = compile_strategy(source, spec)
    payload = {
        "spec": spec,
        "protocol_id": source.protocol_id,
        "parameters_ref": source.parameters_ref,
        "strategy_id": "SYNTH-HISTORY",
        "version": 1,
        "code_digest": strategy.code_digest,
    }
    ledger = json.loads(
        lab_stock_backtest.evaluate_backtest(
            strategy.code,
            params,
            payload,
            store=store,
            train_sessions=days[:12],
            oos_sessions=days[12:],
        )
    )
    args = {"params": params, "strategy": payload, "ledger": ledger, "store": store}
    report = reconcile_stock_windows(**args)
    assert len(report["windows"]) == 10 and not report["failed_trials"]
    assert report["event_comparison"] == "NOT_RUN"
    ledger["rolling_training"][1]["validation"]["window"]["rows"][2]["cash"] += 1
    with pytest.raises(StockMismatch, match="STOCK_TRIAL_ACCOUNT_MISMATCH"):
        reconcile_stock_windows(**args)
