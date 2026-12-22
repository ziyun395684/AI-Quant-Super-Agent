"""Bounded stock LAB diagnostics. No significance or market qualification implied."""

import hashlib
import json
import random
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from math import e, isfinite, sqrt
from pathlib import Path
from statistics import NormalDist, mean, stdev

from poc.backtest.outer_window import score_paired_accounts
from poc.backtest.stock_assessment import read_stock_assessment as _read_stock_assessment
from poc.backtest.stock_assessment import run_assessment
from poc.research.provisional_evaluation_defaults import (
    StrategyEvaluationThresholds,
    config_digest,
    load_evaluation_config,
)

LEGACY_EVALUATION_VERSION = "LAB_STOCK_EVAL_V1"
EVALUATION_VERSION = "LAB_STOCK_EVAL_V2"
# V3.3 T03: V2 derives the validation window from strategy dependencies instead of a 3-day constant.
# The historical V1 layout (4 fit + 1 purge + 3 validation, step 3, 2 offsets) stays reproducible
# as an accounting sample only. V2 layout: 6 fit + 1 purge + 5 independent score days, step 5; a
# 2-day signal with next-close execution (lag 1) and at most 2 holding intervals gives
# 2 + 1 + 2 = 5 observable bars, so every fold can show a complete buy/sell round trip. A
# later fold may start before the previous score window ends (step 5 < 6+1+5), so a new fold is
# independent at its own boundary (purge separates fit from score) while never grading a shared
# session twice. The 1-day purge is only valid for a 1-day label span; longer dependencies need
# a longer purge and are rejected (see FoldPlan).
ROLLING_V2 = {
    "schema": "ROLLING_SPLIT_V2",
    "fit_sessions": 6,
    "purge_sessions": 1,
    "warmup_sessions": 0,
    "score_sessions": 5,
    "step_sessions": 5,
    "signal_days": 2,
    "signal_lag": 1,
    "max_holding_sessions": 2,
    "threshold_offsets": [0, 1],
    "max_folds": 6,
    "max_runs": 18,
}
ROLLING_V1 = {
    "fit_sessions": 4,
    "purge_sessions": 1,
    "validation_sessions": 3,
    "threshold_offsets": [0, 1],
    "max_folds": 6,
    "max_runs": 18,
}
EXECUTION_MODEL = {
    "fill": "NEXT_CLOSE",
    "signal_lag": 1,
    "T_plus_1": True,
    "cooldown": 0,
    "terminal_policy": "MARK_TO_MARKET_LAST_CLOSE",
}


def score_window(prices: tuple[int, ...], *, threshold: int, holding: int, cost_bps: int) -> dict:
    """One sealed block with paired controls. Holding spans do not prove independence."""
    result = score_paired_accounts(prices, threshold=threshold, holding=holding, cost_bps=cost_bps)
    result["sample"] = {
        "daily_intervals": len(prices) - 1,
        "nonoverlapping_holding_intervals": (len(prices) - 3) // holding,
        "window_count": 1,
        "independent_observations": None,
        "dependence": "NOT_EVALUATED",
    }
    return result


def freeze_evaluation_policy(path: Path) -> dict:
    """Freeze the V2 policy. The V1 dict (``legacy_evaluation_policy``) is accounting-only."""
    config = load_evaluation_config(path)
    limits = config.strategy
    return {
        "version": EVALUATION_VERSION,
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
        "rolling_training": dict(ROLLING_V2),
        "execution": dict(EXECUTION_MODEL),
        "validation_mode": "V2_DEPENDENCY_DERIVED",
    }


def legacy_evaluation_policy(path: Path) -> dict:
    """V1 exactly as frozen before V3.3. Kept only to reproduce old accounting samples."""
    config = load_evaluation_config(path)
    limits = config.strategy
    return {
        "version": LEGACY_EVALUATION_VERSION,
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
        "rolling_training": dict(ROLLING_V1),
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


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def build_fold_plan(
    *,
    n_train: int,
    policy: dict,
    label_span: int = 1,
    max_holding: int | None = None,
) -> dict:
    """Derive the immutable fold plan from a frozen policy and the real dependency spans.

    Left-closed, right-open trading-day indices. Rules (see V3.3 §5.2):
    - with L history bars, E execution lag and H holding intervals the first observable hold
      needs at least L + E + H bars; the score window is sized from that, not a constant 3;
    - a label never crosses the end of fit or the end of score; longer label spans must be
      matched by a longer purge, otherwise the plan is rejected rather than silently re-cut.
    """
    rolling = policy.get("rolling_training")
    execution = policy.get("execution")
    if not isinstance(rolling, dict) or not isinstance(execution, dict):
        raise TypeError("frozen rolling policy missing")
    if (
        type(n_train) is not int
        or type(label_span) is not int
        or type(execution.get("signal_lag")) is not int
    ):
        raise TypeError("invalid fold dependency input")
    if (
        n_train < 0
        or label_span < 1
        or not 1 <= execution["signal_lag"] <= 2
        or execution.get("fill") != "NEXT_CLOSE"
    ):
        raise ValueError("invalid fold dependency input")
    fit = rolling.get("fit_sessions")
    purge = rolling.get("purge_sessions")
    warmup = rolling.get("warmup_sessions", 0)
    score = rolling.get("score_sessions")
    step = rolling.get("step_sessions")
    max_folds = rolling.get("max_folds")
    if any(type(v) is not int or v < 0 for v in (fit, purge, warmup, score, step, max_folds)):
        raise ValueError("invalid fold plan sizes")
    if fit < 2 or purge < 0 or score < 1 or max_folds < 1 or label_span > purge:
        raise ValueError("invalid fold plan sizes")
    if step < score:
        raise ValueError("fold step cannot overlap score spans")
    signal_days = rolling.get("signal_days", 2)
    lag = execution["signal_lag"]
    holding = rolling.get("max_holding_sessions") if max_holding is None else max_holding
    structural = (signal_days, lag, holding)
    if any(type(v) is not int or v < 1 for v in structural):
        raise ValueError("invalid fold plan sizes")
    # Warm-up bars are only consumed by the strategy before the first fit bar; normally 0. A
    # non-zero warm-up reduces the usable fit window but never makes it negative.
    if warmup >= fit:
        raise ValueError("warmup exceeds fit window")
    # L includes both the history and decision bars. E is the next-close lag;
    # H counts intervals from an entry fill to an exit fill, not held rows.
    structural_min = signal_days + lag + holding
    if score < structural_min:
        raise ValueError("score window cannot observe a complete hold: L+E+H exceeds score")
    # Step >= score above; every later fold is checked against its own boundary: same-schema folds
    # share the frozen policy, so a fold with a too-long dependency chain (L+E+H > score, or
    # label_span > purge) is rejected when the plan is built or verified, never silently re-cut.
    stride = step
    folds = []
    start = 0
    while True:
        fit_end = start + fit
        purge_end = fit_end + purge
        score_end = purge_end + score
        if score_end > n_train or len(folds) >= max_folds:
            break
        folds.append(
            {
                "index": len(folds),
                "train_span": [start, score_end],
                "fit_span": [start, fit_end],
                "purge_span": [fit_end, purge_end],
                "warmup_span": [start, start + warmup],
                "score_span": [purge_end, score_end],
                "embargo_span": [score_end, score_end],
                "oos_span": None,
            }
        )
        start += stride
    body = {
        "schema": "FOLD_PLAN_V2",
        "policy_version": policy.get("version"),
        "n_train": n_train,
        "clock": "SESSION_INDEX",
        "left_closed_right_open": True,
        "fit_sessions": fit,
        "purge_sessions": purge,
        "score_sessions": score,
        "max_folds": max_folds,
        "signal": {"lookback_days": signal_days, "signal_lag": lag, "signal_span": [0, 1]},
        "max_holding": holding,
        "effective_holding_span": structural_min,
        "terminal_policy": execution.get("terminal_policy", "MARK_TO_MARKET_LAST_CLOSE"),
        "structural_hold_min_bars": structural_min,
        "folds": folds,
        "fold_count": len(folds),
        "fold_state": "HAS_FOLDS" if folds else "NO_FOLDS",
        "reason": None if folds else "INSUFFICIENT_TRAINING_SESSIONS",
        "label_span": label_span,
        "step_sessions": step,
        "warmup_span_len": warmup,
    }
    body["plan_digest"] = hashlib.sha256(_encode(body)).hexdigest()
    return body


def verify_fold_plan(plan: dict) -> dict:
    """Re-derive the plan from its own inputs and check the frozen digest."""
    if not isinstance(plan, dict) or plan.get("schema") != "FOLD_PLAN_V2":
        raise ValueError("fold plan missing")
    body = {k: v for k, v in plan.items() if k != "plan_digest"}
    digest = hashlib.sha256(_encode(body)).hexdigest()
    if digest != plan.get("plan_digest"):
        raise ValueError("fold plan digest mismatch")
    n_train = plan["n_train"]
    fit = plan["fit_sessions"]
    purge = plan["purge_sessions"]
    score = plan["score_sessions"]
    for fold in plan["folds"]:
        fit_lo, fit_hi = fold["fit_span"]
        pu_lo, pu_hi = fold["purge_span"]
        sc_lo, sc_hi = fold["score_span"]
        if not (
            0 <= fit_lo < fit_hi <= pu_lo <= pu_hi <= sc_lo < sc_hi <= n_train
            and fit_hi - fit_lo == fit
            and pu_lo == fit_hi
            and pu_hi - pu_lo == purge
            and sc_lo == pu_hi
            and sc_hi - sc_lo == score
        ):
            raise ValueError("fold plan span order invalid")
    if len(plan["folds"]) > plan["max_folds"]:
        raise ValueError("fold plan fold count invalid")
    # The score window must be able to show a complete hold (L+E+H), and the folds must be the
    # exact stride sequence of the frozen layout (no skipped or re-ordered windows).
    structural = plan.get("structural_hold_min_bars")
    dependencies = (
        plan["signal"]["lookback_days"],
        plan["signal"]["signal_lag"],
        plan["max_holding"],
    )
    if (
        any(type(value) is not int or value < 1 for value in dependencies)
        or type(structural) is not int
        or structural != sum(dependencies)
        or plan.get("effective_holding_span") != structural
        or score < structural
        or not 1 <= plan["label_span"] <= purge
    ):
        raise ValueError("score window cannot observe a complete hold: L+E+H exceeds score")
    step = plan.get("step_sessions")
    if type(step) is not int or step < score:
        raise ValueError("fold plan step overlaps score spans")
    warm = plan.get("warmup_span_len", 0)
    for expected_index, fold in enumerate(plan["folds"]):
        if fold.get("index") != expected_index or fold["fit_span"][0] != expected_index * step:
            raise ValueError("fold plan origin does not follow the declared step")
        if fold.get("train_span") != [fold["fit_span"][0], fold["score_span"][1]]:
            raise ValueError("fold plan train span invalid")
        if fold.get("warmup_span") != [fold["fit_span"][0], fold["fit_span"][0] + warm]:
            raise ValueError("fold plan warmup span invalid")
        if fold.get("embargo_span") != [fold["score_span"][1], fold["score_span"][1]]:
            raise ValueError("fold plan embargo span invalid")
    expected_count = 0
    while expected_count < plan["max_folds"]:
        origin = expected_count * step
        if origin + fit + purge + score > n_train:
            break
        expected_count += 1
    if len(plan["folds"]) != expected_count or plan.get("fold_count") != expected_count:
        raise ValueError("fold plan fold count invalid")
    return plan


def validate_bars_for_plan(plan: dict, n_train: int) -> None:
    """A plan may only be applied to the exact training length it was derived from."""
    if not isinstance(plan, dict) or plan.get("schema") != "FOLD_PLAN_V2":
        raise ValueError("fold plan missing")
    if plan.get("n_train") != n_train:
        raise ValueError("fold plan version or training length mismatch")
    verify_fold_plan(plan)


def rolling_folds(n: int, policy: dict) -> tuple[tuple[int, int, int], ...]:
    """Legacy V1 folds (4 fit + 1 purge + 3 validation, step 3). Accounting sample only.

    V2 callers must use :func:`build_fold_plan` so fit, purge, warm-up, score and execution
    boundaries all come from one frozen plan.
    """
    expected = dict(ROLLING_V1)
    if policy != expected or not 6 <= n <= 24:
        raise ValueError("invalid frozen rolling policy")
    return tuple((start, start + 5, start + 8) for start in range(0, n - 7, 3))


def fold_windows(plan: dict) -> list[dict]:
    """Readable per-fold windows from a frozen plan (no hidden constants)."""
    verify_fold_plan(plan)
    return [
        {
            "index": fold["index"],
            "fit": fold["fit_span"],
            "purge": fold["purge_span"],
            "score": fold["score_span"],
        }
        for fold in plan["folds"]
    ]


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


def effective_holding_days(window: dict, plan: dict | None = None) -> int:
    """Longest elapsed holding intervals, including observed intervals of open positions."""
    longest = current = 0
    # A position held after a close spans the interval to the next close, if observed.
    for row in window.get("rows", ())[:-1]:
        if row.get("units", 0) > 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def hypothesis_outcome(window: dict, evaluation: dict | None = None) -> str:
    """A ledger without an independently sufficient, completed sample is not a hypothesis test."""
    rows = window["rows"]
    if (
        not rows
        or not any(row["fill_units"] < 0 for row in rows)
        or rows[-1].get("units", 0) != 0
        or (
            evaluation is not None
            and (
                evaluation.get("sample_sufficiency", {}).get("status", "SUFFICIENT") != "SUFFICIENT"
                or any(
                    code in evaluation["failure_codes"]
                    for code in ("TRAINING_DIAGNOSTIC_FAILED", "ROLLING_VALIDATION_FAILED")
                )
            )
        )
    ):
        return "NOT_EVALUATED"
    return "SUPPORTED_ON_FIXTURE" if Fraction(window["net_return"]) > 0 else "FALSIFIED_ON_FIXTURE"


def _independent_windows(training: dict, oos: dict) -> bool:
    try:
        rows = training["rows"] + oos["rows"]
        times = [datetime.fromisoformat(row["time"]) for row in rows]
        refs = [row["ref"] for row in rows]
        return (
            bool(training["rows"])
            and all(time.utcoffset() is not None for time in times)
            and all(a < b for a, b in pairwise(times))
            and len(set(refs)) == len(refs)
            and all(isinstance(ref, str) and ref for ref in refs)
        )
    except (KeyError, TypeError, ValueError):
        return False


def _fold_scores(plan: dict, rolling: list[dict], training: dict) -> list[dict]:
    """Per-fold observable record: score bounds, effective hold, fills, incomplete, state."""
    out = []
    folds = plan.get("folds") or []
    for index, fold in enumerate(folds):
        obs = rolling[index] if index < len(rolling) else None
        fit_status = [item.get("status") for item in (obs or {}).get("fit", [])]
        validation = (obs or {}).get("validation")
        valid = validation is not None and validation.get("status") == "COMPLETED"
        window = validation.get("window") if valid else None
        rows = window.get("rows", []) if window else []
        fills = sum(row["fill_units"] != 0 for row in rows)
        closed = sum(1 for row in rows if row["fill_units"] < 0)
        open_at_end = bool(rows and rows[-1]["units"] > 0)
        incomplete = 1 if open_at_end else 0
        selected = (obs or {}).get("selected_offset")
        score_lo, score_hi = fold["score_span"]
        expected_rows = training["rows"][score_lo:score_hi]
        score_matches = len(rows) == score_hi - score_lo == len(expected_rows) and all(
            (row.get("ref"), row["time"]) == (expected.get("ref"), expected["time"])
            for row, expected in zip(rows, expected_rows, strict=True)
        )
        if obs is None:
            state, reason, observable = "NO_FOLDS", "MISSING_FOLD_RECORD", False
        elif (
            fit_status != ["COMPLETED", "COMPLETED"]
            or type(selected) is not int
            or selected not in (0, 1)
        ):
            state, reason, observable = "INVALID_FIT_SELECTION", "FIT_SELECTION_INVALID", False
        elif not valid:
            state, reason, observable = "NO_SCORE", "NO_VALIDATION", False
        elif not score_matches:
            state, reason, observable = "NO_SCORE", "SCORE_WINDOW_MISMATCH", False
        else:
            state = "COMPLETED" if fills > 0 else "NO_FILL"
            reason, observable = None, True
        out.append(
            {
                "index": fold["index"],
                "fit_span": fold["fit_span"],
                "purge_span": fold["purge_span"],
                "score_span": fold["score_span"],
                "effective_holding": effective_holding_days(window) if window else 0,
                "fills": fills,
                "completed": closed,
                "incomplete": incomplete,
                "score_observable": observable,
                "state": state,
                "reason": reason,
                **({"validation_return": window["net_return"]} if window is not None else {}),
            }
        )
    if not out:
        out.append(
            {
                "index": None,
                "fit_span": None,
                "purge_span": None,
                "score_span": None,
                "effective_holding": 0,
                "fills": 0,
                "completed": 0,
                "incomplete": 0,
                "score_observable": False,
                "state": "NO_FOLDS",
                "reason": plan.get("reason") or "INSUFFICIENT_TRAINING_SESSIONS",
            }
        )
    return out


def _legacy_summary(
    training: dict, oos: dict, diagnostics: list[dict], policy: dict, *, rolling: list[dict] | None
) -> dict:
    """The V1 evaluation shape bit-for-bit (accounting sample only)."""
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


def _v2_policy_ok(policy: dict, diagnostics: list[dict]) -> None:
    if (
        not isinstance(policy, dict)
        or policy.get("version") != EVALUATION_VERSION
        or policy.get("validation_mode") != "V2_DEPENDENCY_DERIVED"
        or policy.get("forward_folds") != 2
        or policy.get("max_strategy_trials") != 1
        or policy.get("max_oos_evaluations") != 1
        or policy.get("max_training_diagnostics") != 2
        or policy.get("training_diagnostics") != ["DOUBLE_FEES", "THRESHOLD_PLUS_ONE"]
        or policy.get("bootstrap")
        != {"seed": 7, "samples": 99, "block_length": 2, "method": "CIRCULAR_BLOCK_DESCRIPTIVE"}
        or policy.get("rolling_training") != dict(ROLLING_V2)
        or policy.get("execution") != dict(EXECUTION_MODEL)
        or [item.get("kind") for item in diagnostics] != policy["training_diagnostics"]
    ):
        raise ValueError("stock evaluation policy mismatch")


def summarize_stock_evaluation(
    training: dict,
    oos: dict,
    diagnostics: list[dict],
    policy: dict,
    *,
    rolling: list[dict] | None = None,
    fold_plan: dict | None = None,
) -> dict:
    """Evaluate from actual ledger rows.

    V1 (``LAB_STOCK_EVAL_V1``) reproduces the original accounting-only output unchanged.
    V2 (``LAB_STOCK_EVAL_V2``) grades the rolling validation along the frozen FoldPlan and
    reports run status, sample sufficiency and admission separately; it never treats a
    ``COMPLETED`` run or a positive return as a sufficient or admitted result.
    """
    if isinstance(policy, dict) and policy.get("version") == EVALUATION_VERSION:
        return _summarize_v2(
            training, oos, diagnostics, policy, rolling=rolling, fold_plan=fold_plan
        )
    return _legacy_summary(training, oos, diagnostics, policy, rolling=rolling)


def _summarize_v2(
    training: dict,
    oos: dict,
    diagnostics: list[dict],
    policy: dict,
    *,
    rolling: list[dict] | None,
    fold_plan: dict | None,
) -> dict:
    _v2_policy_ok(policy, diagnostics)
    limits = StrategyEvaluationThresholds(
        Decimal(policy["thresholds"]["min_total_return_pct"]),
        Decimal(policy["thresholds"]["max_drawdown_pct"]),
        policy["thresholds"]["min_completed_trades"],
    )
    returns = _returns(oos)
    if len(returns) < 5:
        raise ValueError("two fixed forward folds require at least six OOS sessions")
    if fold_plan is None:
        # A standalone ledger evaluation without an explicit plan is graded on the plan
        # derivable from the declared policy alone; the frozen result (and its digest) is
        # still compared byte-for-byte by the archive and audit paths.
        fold_plan = build_fold_plan(n_train=len(training["rows"]), policy=policy, label_span=1)
    if not isinstance(fold_plan, dict):
        raise TypeError("fold plan missing")
    verify_fold_plan(fold_plan)
    expected_plan = build_fold_plan(
        n_train=len(training["rows"]), policy=policy, label_span=fold_plan["label_span"]
    )
    if fold_plan != expected_plan:
        raise ValueError("fold plan does not match frozen policy or training length")
    net, dd = Fraction(oos["net_return"]), Fraction(oos["max_drawdown"])
    completed = sum(row["fill_units"] < 0 for row in oos["rows"])
    failures: list[str] = []
    sample_reasons: list[str] = []
    denials: list[str] = []

    # A hard line is judged on the declared thresholds only (net return, drawdown, completed
    # trades, diagnostics). Sample facts never add a failure code: zero round trips is an
    # INSUFFICIENT_SAMPLE denial, never a claim that the rule was falsified.
    if net <= 0 or net * 100 < limits.min_total_return_pct:
        failures.append("RETURN_HARD_LINE")
    if dd * 100 > limits.max_drawdown_pct:
        failures.append("DRAWDOWN_HARD_LINE")
    if completed < limits.min_completed_trades:
        failures.append("TRADE_COUNT_HARD_LINE")
    if any(item["status"] != "COMPLETED" for item in diagnostics):
        failures.append("TRAINING_DIAGNOSTIC_FAILED")

    if fold_plan["fold_count"] == 0:
        sample_reasons.append("NO_FOLDS")
    rolling_list = rolling or []
    if len(rolling_list) > fold_plan["fold_count"]:
        raise ValueError("rolling fold count exceeds fold plan")
    scores = _fold_scores(fold_plan, rolling_list, training)
    any_invalid = any(
        fold["state"] not in ("COMPLETED", "NO_FILL") or not fold["score_observable"]
        for fold in scores
    )
    # An empty plan (zero folds) or a fold that cannot be graded is a rolling validation
    # failure: it never becomes a valid-return pass and never becomes a sample-statistics
    # claim about the rule.
    if fold_plan["fold_count"] == 0 or any_invalid:
        failures.append("ROLLING_VALIDATION_FAILED")
    effective_hold = max((fold["effective_holding"] for fold in scores), default=0)
    oos_hold = effective_holding_days(oos)
    oos_incomplete = bool(oos["rows"][-1].get("units", 0))
    max_hold = fold_plan["max_holding"]
    valid_sample_folds = sum(
        fold["score_observable"]
        and fold["completed"] >= max(1, limits.min_completed_trades)
        and not fold["incomplete"]
        and 0 < fold["effective_holding"] <= max_hold
        for fold in scores
    )
    if fold_plan["fold_count"] and not valid_sample_folds:
        sample_reasons.append("NO_COMPLETE_ROLLING_SAMPLE")
    if completed == 0:
        sample_reasons.append("ZERO_COMPLETED_TRADES")
    elif completed < limits.min_completed_trades:
        sample_reasons.append("INSUFFICIENT_COMPLETED_TRADES")
    if oos_incomplete:
        sample_reasons.append("INCOMPLETE_OOS_POSITION")
    if oos_hold > max_hold or effective_hold > max_hold:
        sample_reasons.append("HOLDING_SPAN_EXCEEDED")
    if completed and not oos_hold:
        sample_reasons.append("ZERO_EFFECTIVE_HOLDING")
    # Training score and OOS are separate evidence; neither counts trades for the other.
    if not _independent_windows(training, oos):
        sample_reasons.append("OOS_NOT_INDEPENDENT")
    if any_invalid:
        denials.append("ROLLING_VALIDATION_INVALID")
    if sample_reasons:
        denials.append("INSUFFICIENT_SAMPLE")
    if failures:
        denials.append("HARD_LINE_FAILED")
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
    sr = float(mean(returns)) / volatility if volatility and len(returns) >= 8 else None
    downside = sqrt(sum(float(min(r, 0)) ** 2 for r in returns) / len(returns))
    run_ok = (
        not any_invalid
        and fold_plan["fold_count"] > 0
        and "TRAINING_DIAGNOSTIC_FAILED" not in failures
    )
    sample_sufficient = not sample_reasons and run_ok
    status = "FAIL" if sample_sufficient and failures else "NOT_EVALUATED"
    if not run_ok and not sample_reasons:
        sample_reasons.append("NO_EVALUABLE_SCORE_WINDOW")
    admitted = run_ok and sample_sufficient and not failures
    if not admitted:
        if sample_reasons and "INSUFFICIENT_SAMPLE" not in denials:
            denials.append("INSUFFICIENT_SAMPLE")
        if not denials:
            denials.append("HARD_LINE_FAILED")
    return {
        "status": status,
        "admission": "INELIGIBLE",
        "threshold_status": "PROVISIONAL",
        "failure_codes": failures,
        "run_status": "COMPLETED" if run_ok else "INVALID_OR_EMPTY",
        "sample_sufficiency": {
            "status": "SUFFICIENT" if sample_sufficient else "INSUFFICIENT",
            "reasons": sample_reasons,
            "valid_rolling_folds": valid_sample_folds,
            "oos_completed_trades": completed,
        },
        "admission_decision": {
            "status": "ADMITTED" if admitted else "DENIED",
            "reasons": [] if admitted else denials,
        },
        "training_return": training["net_return"],
        "folds": folds,
        "fold_method": "FROZEN_FOLD_PLAN_V2_NO_REFIT",
        "fold_plan": {
            "plan_digest": fold_plan["plan_digest"],
            "label_span": fold_plan["label_span"],
            "purge_sessions": fold_plan["purge_sessions"],
            "step_sessions": fold_plan["step_sessions"],
            "signal_lag": fold_plan["signal"]["signal_lag"],
            "max_holding": fold_plan["max_holding"],
            "structural_hold_min_bars": fold_plan["structural_hold_min_bars"],
            "fold_count": fold_plan["fold_count"],
        },
        "rolling_folds": scores,
        "effective_holding": {
            "max_holding": fold_plan["max_holding"],
            "observed": effective_hold,
            "oos_observed": oos_hold,
        },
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


def run_stock_assessment(study, *, ledger_path: Path, execution_path: Path, guard=None) -> dict:
    """Freeze the daily stock policy before training, then evaluate the reconciled book."""
    return run_assessment(
        study,
        ledger_path=ledger_path,
        execution_path=execution_path,
        score=score_window,
        guard=guard,
    )


def read_stock_assessment(protocol_id: str, *, ledger_path: Path, execution_path: Path) -> dict:
    """Recheck the frozen study without consuming another scoring attempt."""
    return _read_stock_assessment(
        protocol_id, ledger_path=ledger_path, execution_path=execution_path
    )
