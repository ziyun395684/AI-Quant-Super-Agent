"""Independent, nonblind tick accounting for sealed stock walk-forward attempts."""

import json
import sqlite3
from contextlib import closing
from fractions import Fraction
from math import ceil

from poc.backtest.lab_stock_evaluation import read_stock_assessment, score_window
from poc.backtest.outer_study import _plan, _restore, reconcile_study
from poc.backtest.stock_stress import stock_stress_case
from poc.research.trial_ledger import TrialLedger


def _equal(left, right):
    # bool, integer and float values have different evidence encodings.
    if json.dumps(left, sort_keys=True, allow_nan=False) != json.dumps(
        right, sort_keys=True, allow_nan=False
    ):
        raise ValueError("inconsistent stock audit evidence")


def _account(result, prices, threshold, holding, cost_bps, *, case=None, rule="strategy"):
    """Schedule immutable one-unit lots from the previous signal, never from observed fills."""
    rate = cost_bps * (2 if case == "double_fee" else 1)
    limit = threshold + {"parameter_low": -1, "parameter_high": 1}.get(case, 0)
    if limit < 0 or rate >= 10_000 or (not rate and case == "double_fee"):
        _equal(result["rows"], [])
        _equal(result["status"], "NOT_EVALUATED")
        return
    lag = 2 if case == "delay" else 1
    delay_until = None
    entry_due = 1 if rule == "buy_hold" else None
    cash = 10_000
    cost = units = entries = filled = 0
    prior = None
    _equal(result["initial_cash"], cash)
    for i, (raw, row) in enumerate(zip(prices, result["rows"], strict=True)):
        close = max(1, raw * 4 // 5) if case == "market_shock" and i >= 3 else raw
        order = 1 if i == entry_due else -1 if i == delay_until else 0
        fill = fee = 0
        if order:
            trade = max(1, close + order) if case == "slippage" else close
            charge = ceil(Fraction(trade * rate, 10_000))
            if order > 0:
                entries += 1
                entry_due = None
                if cash >= trade + charge and not (case == "liquidity" and entries % 2):
                    fill = 1
                    delay_until = len(prices) - 1 if rule == "buy_hold" else i + holding
            else:
                fill = -1
                delay_until = None
            if fill:
                fee = charge
                cash -= trade * fill + fee
                units += fill
                cost += fee
                filled += 1
        expected = {
            "index": i,
            "price": close,
            "order_units": order,
            "fill_units": fill,
            "cash": cash,
            "units": units,
            "fee": fee,
            "equity": cash + close * units,
        }
        _equal({key: row[key] for key in expected}, expected)
        if (
            rule == "strategy"
            and not units
            and entry_due is None
            and prior is not None
            and close > prior
            and Fraction(close - prior, prior) >= Fraction(limit, 10_000)
            and i + lag + holding < len(prices)
        ):
            entry_due = i + lag
        if case is None:
            _equal(row["next_target"], int(entry_due == i + 1 or (units and delay_until != i + 1)))
        else:
            _equal([row["entry_due"], row["exit_due"]], [entry_due, delay_until])
        prior = close
    _equal(
        [units, result["fees"], result["fills"], result["net_return"]],
        [0, cost, filled, str(Fraction(cash - 10_000, 10_000))],
    )


def check_study(assessment, ledger_path, execution_path, report):
    paths = {"ledger_path": ledger_path, "execution_path": execution_path}
    pid = assessment["protocol_id"]
    attempts = TrialLedger(ledger_path).export(pid)["attempts"]
    report["attempts"] = [a["attempt_id"] for a in attempts]
    report["incomplete"] = [a["attempt_id"] for a in attempts if a["state"] != "COMPLETED"]
    # Revalidate both stores, selection order and the original family prefix.
    book = reconcile_study(pid, **paths)
    _equal(read_stock_assessment(pid, **paths), assessment)
    with closing(sqlite3.connect(execution_path)) as db:
        (raw,) = db.execute(
            "SELECT inputs FROM outer_inputs WHERE protocol_id=?", (pid,)
        ).fetchone()
    spec = _restore(raw)
    windows, manifest = _plan(spec)
    _equal(book["manifest"], manifest)
    series = dict(zip(spec.days, spec.prices, strict=True))
    count = 0
    diagnostic = iter(manifest["assessment"]["stress_cases"] * len(windows))
    for attempt in attempts:
        stage = attempt["stage"]
        if stage == "SEAL":
            continue
        role = {"VALIDATE": "validation", "OUTER": "outer", "FIT": "train", "DIAGNOSTIC": "train"}[
            stage
        ]
        prices = tuple(series[d] for d in windows[attempt["fold"]][role])
        result = attempt["evidence"]["result"]
        args = {
            "threshold": attempt["evidence"]["threshold"],
            "holding": spec.holding,
            "cost_bps": spec.cost_bps,
        }
        if stage == "DIAGNOSTIC":
            case = next(diagnostic, None)
            _equal(result, stock_stress_case(case, prices, **args))
            _account(result, prices, **args, case=case)
        else:
            _equal(result, score_window(prices, **args))
            for rule in ("buy_hold", "cash"):
                _account(result["baselines"][rule], prices, **args, rule=rule)
            _account(result, prices, **args)
        count += 1
    _equal(count, book["compute_runs"])
    report.update(
        original_engine="MATCH",
        independent_accounting="MATCH",
        verified_runs=count,
        family_statistical_trials=book["family_statistical_trials"],
        family_compute_runs=book["family_compute_runs"],
        historical_status=assessment["status"],
    )
