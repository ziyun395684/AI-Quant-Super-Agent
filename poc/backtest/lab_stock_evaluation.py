"""Bounded stock LAB diagnostics. No significance or market qualification implied."""

import random
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from math import e, isfinite, sqrt
from pathlib import Path
from statistics import NormalDist, mean, stdev

from poc.research.provisional_evaluation_defaults import (
    StrategyEvaluationThresholds,
    config_digest,
    load_evaluation_config,
)


def freeze_evaluation_policy(path: Path) -> dict:
    config = load_evaluation_config(path)
    limits = config.strategy
    return {
        "version": "LAB_STOCK_EVAL_V1",
        "config_digest": config_digest(config),
        "thresholds": {
            "min_total_return_pct": str(limits.min_total_return_pct),
            "max_drawdown_pct": str(limits.max_drawdown_pct),
            "min_completed_trades": limits.min_completed_trades,
        },
        "forward_folds": 2,
        "training_diagnostics": ["DOUBLE_FEES", "THRESHOLD_PLUS_ONE"],
        "bootstrap": {
            "seed": 7,
            "samples": 99,
            "block_length": 2,
            "method": "CIRCULAR_BLOCK_DESCRIPTIVE",
        },
        "max_strategy_trials": 1,
        "max_training_diagnostics": 2,
        "max_oos_evaluations": 1,
        "rolling_training": {
            "fit_sessions": 4,
            "purge_sessions": 1,
            "validation_sessions": 3,
            "threshold_offsets": [0, 1],
            "max_folds": 6,
            "max_runs": 18,
        },
    }


def dsr_math(
    *,
    sr: float,
    trial_variance: float,
    n_trials: int,
    effective_observations: int,
    skew: float,
    kurtosis: float,
) -> tuple[float, float]:
    """Pure per-period mathematical kernel; callers must first establish sample/family validity.

    It is deliberately not a gate: the one-trial LAB protocol cannot call it.
    Kurtosis is non-excess. Trial Sharpe variance and effective n must be separately justified.
    """
    if (
        type(n_trials) is not int
        or not 2 <= n_trials <= 1_000_000
        or type(effective_observations) is not int
        or effective_observations < 2
        or not all(
            type(v) in (int, float) and isfinite(v) for v in (sr, trial_variance, skew, kurtosis)
        )
        or trial_variance <= 0
        or kurtosis < 1 + skew**2
    ):
        raise ValueError("invalid DSR inputs or insufficient evidence")
    normal = NormalDist()
    gamma = 0.5772156649015329
    hurdle = sqrt(trial_variance) * (
        (1 - gamma) * normal.inv_cdf(1 - 1 / n_trials)
        + gamma * normal.inv_cdf(1 - 1 / (n_trials * e))
    )
    variance = 1 - skew * sr + (kurtosis - 1) * sr**2 / 4
    if variance <= 0 or not isfinite(variance):
        raise ValueError("invalid DSR denominator")
    return hurdle, normal.cdf((sr - hurdle) * sqrt(effective_observations - 1) / sqrt(variance))


def rolling_folds(n: int, policy: dict) -> tuple[tuple[int, int, int], ...]:
    expected = {
        "fit_sessions": 4,
        "purge_sessions": 1,
        "validation_sessions": 3,
        "threshold_offsets": [0, 1],
        "max_folds": 6,
        "max_runs": 18,
    }
    if policy != expected or not 6 <= n <= 24:
        raise ValueError("invalid frozen rolling policy")
    return tuple((start, start + 5, start + 8) for start in range(0, n - 7, 3))


def _returns(window: dict) -> tuple[Fraction, ...]:
    equities = [row["equity"] for row in window["rows"]]
    if any(type(value) is not int or value <= 0 for value in equities):
        raise ValueError("positive integer equity needed for returns")
    return tuple(Fraction(b - a, a) for a, b in pairwise(equities))


def descriptive_block_bootstrap(returns: tuple[Fraction, ...], policy: dict) -> dict:
    if len(returns) < 8 or len(set(returns)) < 2:
        return {"status": "NOT_EVALUATED", "reason": "INSUFFICIENT_OR_DEGENERATE_RETURNS"}
    rng = random.Random(policy["seed"])
    outcomes = []
    for _ in range(policy["samples"]):
        selected = []
        while len(selected) < len(returns):
            start = rng.randrange(len(returns))
            selected.extend(
                returns[(start + i) % len(returns)] for i in range(policy["block_length"])
            )
        growth = Fraction(1)
        for value in selected[: len(returns)]:
            growth *= 1 + value
        outcomes.append(growth - 1)
    outcomes.sort()
    return {
        "status": "DESCRIPTIVE_ONLY",
        "policy": policy,
        "p05": str(outcomes[(len(outcomes) - 1) // 20]),
        "median": str(outcomes[len(outcomes) // 2]),
        "p95": str(outcomes[(len(outcomes) - 1) * 19 // 20]),
    }


def summarize_stock_evaluation(
    training: dict,
    oos: dict,
    diagnostics: list[dict],
    policy: dict,
    *,
    rolling: list[dict] | None = None,
) -> dict:
    """Calculate from actual ledger rows; fixed-version chronological folds, no refitting."""
    if (
        policy["version"] != "LAB_STOCK_EVAL_V1"
        or policy["forward_folds"] != 2
        or policy["max_strategy_trials"] != 1
        or policy["max_oos_evaluations"] != 1
        or policy["max_training_diagnostics"] != 2
        or policy["training_diagnostics"] != ["DOUBLE_FEES", "THRESHOLD_PLUS_ONE"]
        or policy["bootstrap"]
        != {"seed": 7, "samples": 99, "block_length": 2, "method": "CIRCULAR_BLOCK_DESCRIPTIVE"}
        or [item["kind"] for item in diagnostics] != policy["training_diagnostics"]
    ):
        raise ValueError("stock evaluation policy mismatch")
    limits = StrategyEvaluationThresholds(
        Decimal(policy["thresholds"]["min_total_return_pct"]),
        Decimal(policy["thresholds"]["max_drawdown_pct"]),
        policy["thresholds"]["min_completed_trades"],
    )
    returns = _returns(oos)
    if len(returns) < 5:
        raise ValueError("two fixed forward folds require at least six OOS sessions")
    net, dd = Fraction(oos["net_return"]), Fraction(oos["max_drawdown"])
    completed = sum(row["fill_units"] < 0 for row in oos["rows"])
    failures = []
    if net <= 0 or net * 100 < limits.min_total_return_pct:
        failures.append("RETURN_HARD_LINE")
    if dd * 100 > limits.max_drawdown_pct:
        failures.append("DRAWDOWN_HARD_LINE")
    if completed < limits.min_completed_trades:
        failures.append("TRADE_COUNT_HARD_LINE")
    if any(item["status"] != "COMPLETED" for item in diagnostics):
        failures.append("TRAINING_DIAGNOSTIC_FAILED")
    if rolling is not None and (
        not rolling
        or any(
            fold["validation"] is None or fold["validation"]["status"] != "COMPLETED"
            for fold in rolling
        )
    ):
        failures.append("ROLLING_VALIDATION_FAILED")
    folds = []
    midpoint = len(returns) // 2
    for start, end in ((0, midpoint), (midpoint, len(returns))):
        rows = oos["rows"][start : end + 1]
        peak, drawdown = rows[0]["equity"], Fraction(0)
        for row in rows[1:]:
            peak = max(peak, row["equity"])
            drawdown = max(drawdown, Fraction(peak - row["equity"], peak))
        folds.append(
            {
                "start": rows[0]["time"],
                "end": rows[-1]["time"],
                "return_periods": end - start,
                "net_return": str(Fraction(rows[-1]["equity"], rows[0]["equity"]) - 1),
                "max_drawdown": str(drawdown),
                "fills": sum(row["fill_units"] != 0 for row in rows[1:]),
                "fees": sum(row["fee"] for row in rows[1:]),
            }
        )
    volatility = stdev(returns) if len(returns) > 1 else 0
    # No annualization without known market frequency, zero risk-free baseline for descriptive SR.
    sr = float(mean(returns)) / volatility if volatility and len(returns) >= 8 else None
    downside = sqrt(sum(float(min(r, 0)) ** 2 for r in returns) / len(returns))
    return {
        "status": "FAIL" if failures else "NOT_EVALUATED",
        "admission": "INELIGIBLE",
        "threshold_status": "PROVISIONAL",
        "failure_codes": failures,
        "training_return": training["net_return"],
        "folds": folds,
        "fold_method": "FIXED_VERSION_FORWARD_SEGMENTS_NO_REFIT",
        "dimensions": {
            "return": {"net_return": str(net)},
            "risk_adjusted_return": {
                "sharpe_per_period_zero_rf": sr,
                "sortino_per_period_zero_rf": float(mean(returns)) / downside
                if downside and len(returns) >= 8
                else None,
                "calmar": None,
                "reason": "NO_ANNUALIZATION_OR_INSUFFICIENT_VARIANCE",
            },
            "risk_control": {"max_drawdown": str(dd)},
            "trade_quality": {
                "completed_trades": completed,
                "fees_cents": oos["fees"],
                "fills": sum(row["fill_units"] != 0 for row in oos["rows"]),
            },
            "robustness": {
                "training_diagnostics": [
                    {k: v for k, v in item.items() if k != "window"}
                    | ({"net_return": item["window"]["net_return"]} if "window" in item else {})
                    for item in diagnostics
                ],
                "bootstrap": descriptive_block_bootstrap(returns, policy["bootstrap"]),
            },
            "oos": {"net_return": str(net), "periods": len(returns), "folds": len(folds)},
            "market_feasibility": {"status": "NOT_EVALUATED", "reason": "FIXTURE_EXECUTION_ONLY"},
            "statistical_credibility": {
                "status": "NOT_EVALUATED",
                "dsr": None,
                "pbo": None,
                "reason": "SINGLE_PREREGISTERED_STRATEGY_TRIAL_AND_UNKNOWN_EFFECTIVE_SAMPLE_SIZE",
                "n_trials_total": 1,
                "eligible_trials": 1,
                "n_effective": None,
                "period": "DECLARED_SESSION",
                "sr_per_period": sr,
                "methodology_version": "LAB_CONSERVATIVE_SINGLE_TRIAL_V1",
            },
        },
    }
