"""T27 descriptive stock controls and T28 paired, small-sample diagnostics."""

from collections import Counter
from fractions import Fraction
from itertools import product
from math import ceil
from statistics import mean

from poc.backtest.stock_metric_dictionary import account_metrics

_ARMS = "ABCD"
_PRIMARY = ("C-B", "D-C")
_SECONDARY = ("D-B", "B-A", "C-A", "D-A")
_CONTROLS = ("identical", "no_information", "permutation", "time_shift")
_STATUSES = ("SCORED", "CASH", "FAILED", "REJECTED", "NO_CANDIDATE")
_PROPOSALS = ("ACCEPTED", "DUPLICATE", "REJECTED")
_USAGE = (
    "model_calls",
    "tokens",
    "cost_minor",
    "cpu_ns",
    "wall_ns",
    "memory_reads",
    "memory_ns",
    "compute_runs",
    "statistical_trials",
    "failures",
    "retries",
)


def policy() -> dict:
    """Return a fresh JSON value to include in the preregistration."""
    return {
        "version": "SYNTHETIC_PAIRED_STOCK_V1",
        "primary": list(_PRIMARY),
        "secondary": list(_SECONDARY),
        "metric": "OUTER_NET_MINUS_CASH",
        "return_unit": "FRACTION_OF_INITIAL_CASH",
        "reference": "BUY_HOLD_NET_RETURN",
        "estimator": "EQUAL_WEIGHT_MEAN_OF_SIGNED_PAIRED_BLOCK_DIFFERENCES",
        "unit": "ONE_DECISION_BLOCK_REGARDLESS_OF_SEED_OR_ATTEMPTS",
        "strata": ["phase", "regime"],
        "coverage": "SCORED_OVER_ALL_BLOCKS",
        "duplicate_rate": "DUPLICATE_DRAWS_WITHIN_BLOCK_OVER_ALL_DRAWS",
        "cross_block_reuse_rate": "ACCEPTED_THRESHOLDS_PREVIOUSLY_ACCEPTED_OVER_ACCEPTED_DRAWS",
        "completion": "SCORED_OR_EXPLICIT_CASH_OVER_ALL_BLOCKS",
        "missing": "KEEP_DENOMINATOR_NO_IMPUTATION_INDETERMINATE",
        "stopping": "FIXED_BLOCK_PLAN_NO_EARLY_SUCCESS_OR_REPLACEMENTS",
        "controls": list(_CONTROLS),
        "control_failure": "FREEZE_CONCLUSIONS",
        "multiplicity": {"method": "HOLM", "family": list(_PRIMARY), "status": "NOT_EVALUATED"},
        "intervals": "NONE_DESCRIPTIVE_ONLY",
        "effect_target": "common_constraints.minimum_effect_bps",
        "precision_target": "common_constraints.precision_target_bps",
        "power": "NOT_EVALUATED",
        "cost_basis": "SEPARATE_RESOURCE_TOTALS_NO_CONVERSION",
    }


def _ratio(numerator: int, denominator: int) -> str | None:
    return str(Fraction(numerator, denominator)) if denominator else None


def _mean(rows: list[dict], key: str) -> str | None:
    values = [Fraction(r[key]) for r in rows if r.get(key) is not None]
    return str(mean(values)) if values else None


def _usage(rows) -> dict:
    total = dict.fromkeys(_USAGE, 0)
    for row in rows:
        for key in _USAGE:
            amount = row["usage"].get(key)
            if type(amount) is not int or amount < 0:
                raise ValueError("missing or invalid benchmark usage")
            total[key] += amount
    return total


def _market(account: dict) -> tuple:
    return account["initial_cash"], tuple(r["price"] for r in account["rows"])


def _benchmarks(arms: dict) -> dict:
    scores = [row["score"] for row in arms.values() if row["score"] is not None]
    if not scores:
        return {}
    bps = scores[0].get("cost_bps")
    if type(bps) is not int or any(s.get("cost_bps") != bps for s in scores):
        raise ValueError("missing or mismatched cost schedules")
    baseline = scores[0]["baselines"]
    for name in ("cash", "buy_hold"):
        if baseline[name]["rule"] != name:
            raise ValueError("unexpected reference account")
        account_metrics({**baseline[name], "cost_bps": bps})
    if baseline["cash"]["orders"] or _market(baseline["buy_hold"]) != _market(baseline["cash"]):
        raise ValueError("cash must stay flat on the same market as buy-and-hold")
    return baseline


def _observation(row: dict, identity: dict, baseline: dict) -> dict:
    status, score = row["status"], row["score"]
    result = {**identity, "status": status, "reason": row["reason"], "excess": None}
    if status not in _STATUSES or (status != "SCORED" and not row["reason"]):
        raise ValueError("unexpected outcome or missing reason")
    if status not in ("SCORED", "CASH"):
        if score is not None:
            raise ValueError("cannot assign a return to a missing outcome")
        return result
    if not score or score["baselines"] != baseline:
        raise ValueError("missing score or inconsistent paired benchmarks")
    if _market(score) != _market(baseline["cash"]):
        raise ValueError("mismatched market or initial capital")
    metrics = account_metrics(score)
    if status == "CASH" and score["orders"]:
        raise ValueError("explicit cash cannot replace a strategy with orders")
    net = Fraction(score["net_return"])
    train = row["train_return"]
    return {
        **result,
        "net_return": str(net),
        "cash_return": baseline["cash"]["net_return"],
        "buy_hold_return": baseline["buy_hold"]["net_return"],
        "excess": str(net - Fraction(baseline["cash"]["net_return"])),
        "decay": None if train is None else str(Fraction(train) - net),
        "fees_ticks": score["fees"],
        "max_drawdown": score["max_drawdown"],
        "turnover": metrics["turnover"]["value"],
        "cvar_95": metrics["cvar_95"]["value"],
        "tail_reason": metrics["cvar_95"]["reason"],
    }


def _panel(blocks: list[dict]) -> dict:
    panel = {arm: [] for arm in _ARMS}
    for index, block in enumerate(blocks):
        arms = block["arms"]
        if (
            type(block["block"]) is not int
            or block["block"] != index
            or block["phase"] != ("LATER" if index else "COLD")
            or not block["regime"]
            or set(arms) != set(_ARMS)
        ):
            raise ValueError("expected one ordered, complete four-arm block per decision")
        identity = {k: block[k] for k in ("block", "phase", "regime")}
        baseline = _benchmarks(arms)
        for arm in _ARMS:
            panel[arm].append(_observation(arms[arm], identity, baseline))
    return panel


def _arm(blocks: list[dict], arm: str, rows: list[dict]) -> dict:
    attempts = [b["arms"][arm] for b in blocks]
    statuses = Counter(r["status"] for r in rows)
    proposals = Counter(p["status"] for a in attempts for p in a["proposals"])
    if proposals.keys() - set(_PROPOSALS):
        raise ValueError("unexpected proposal outcome")
    seen = set()
    reused = 0
    for attempt in attempts:
        accepted = {p["threshold"] for p in attempt["proposals"] if p["status"] == "ACCEPTED"}
        reused += len(accepted & seen)
        seen.update(accepted)
    observed = [r for r in rows if r["excess"] is not None]
    worst = max((r["max_drawdown"] for r in observed), key=Fraction, default=None)
    return {
        "total": len(rows),
        "n": len(observed),
        "statuses": {s: statuses[s] for s in _STATUSES},
        "completion_rate": _ratio(len(observed), len(rows)),
        "coverage": _ratio(statuses["SCORED"], len(rows)),
        "usage": _usage(attempts),
        "fees_ticks": sum(r["fees_ticks"] for r in observed),
        "proposals": {s: proposals[s] for s in _PROPOSALS},
        "duplicate_rate": _ratio(proposals["DUPLICATE"], proposals.total()),
        "reused_across_blocks": reused,
        "cross_block_reuse_rate": _ratio(reused, proposals["ACCEPTED"]),
        "invalid_rate": _ratio(proposals["REJECTED"], proposals.total()),
        "mean_excess": _mean(rows, "excess"),
        "mean_decay": _mean(rows, "decay"),
        "decay_n": sum(r.get("decay") is not None for r in rows),
        "max_drawdown": worst,
        "blocks": rows,
    }


def _distribution(rows: list[dict]) -> dict:
    return {
        "total": len(rows),
        "n": sum(r["delta"] is not None for r in rows),
        "mean": _mean(rows, "delta"),
    }


def _pair(panel: dict, name: str) -> dict:
    left, right = name.split("-")
    rows = []
    for a, b in zip(panel[left], panel[right], strict=True):
        missing = {arm: r["reason"] for arm, r in ((left, a), (right, b)) if r["excess"] is None}
        rows.append(
            {
                "block": a["block"],
                "phase": a["phase"],
                "regime": a["regime"],
                "delta": None if missing else str(Fraction(a["excess"]) - Fraction(b["excess"])),
                "missing": missing,
            }
        )
    return {
        **_distribution(rows),
        "blocks": rows,
        "by_phase": {
            phase: _distribution([r for r in rows if r["phase"] == phase])
            for phase in ("COLD", "LATER")
        },
        "by_regime": {
            regime: _distribution([r for r in rows if r["regime"] == regime])
            for regime in sorted({r["regime"] for r in rows})
        },
    }


def summarize(blocks: list[dict], *, controls: dict) -> dict:
    """Keep incomplete pairs visible without treating failures as cash or wins."""
    panel = _panel(blocks)
    arms = {arm: _arm(blocks, arm, rows) for arm, rows in panel.items()}
    pairs = {name: _pair(panel, name) for name in _PRIMARY + _SECONDARY}
    failures = [name for name in _CONTROLS if controls.get(name) is not True]
    if set(controls) - set(_CONTROLS):
        failures.append("UNREGISTERED_CONTROL")
    if failures:
        conclusion = "FROZEN"
    elif not blocks or any(a["n"] != len(blocks) for a in arms.values()):
        conclusion = "INDETERMINATE"
    else:
        conclusion = "DESCRIPTIVE_ONLY"
    return {
        "scope": "SYNTHETIC_PIPELINE_ONLY",
        "policy": policy(),
        "control_failures": failures,
        "conclusion": conclusion,
        "significance": None,
        "independent_observations": None,
        "inference_reasons": [
            "SYNTHETIC_MARKET_AND_MOCK_MODELS",
            "UNKNOWN_BLOCK_DEPENDENCE",
            "NO_CALIBRATED_NULL_OR_INTERVAL",
            "NO_VALIDATED_POWER_OR_PRECISION",
        ],
        "confirmed_or_refuted_hypothesis_rate": None,
        "cost_per_reproducible_finding": None,
        "findings_reason": "NO_INDEPENDENT_HYPOTHESIS_ADJUDICATION",
        "arms": arms,
        "usage": _usage(arms.values()),
        "pairs": pairs,
    }


def paired_policy():
    frozen = policy()
    frozen.update(
        version="T28_PAIRED_STOCK_V1",
        intervals={
            "method": "EXACT_CIRCULAR_MOVING_BLOCK_PERCENTILE",
            "block_length": 2,
            "samples": "ALL_ORDERED_PAIRS_OF_ADJACENT_TWO_BLOCK_RUNS_WITH_REPLACEMENT",
            "percentile": "NEAREST_RANK",
            "primary_family": "BONFERRONI_TWO_DESCRIPTIVE_97.5_PERCENT",
            "secondary": "DESCRIPTIVE_95_PERCENT",
            "missing": "NO_INTERVAL",
            "sensitivity": ["DELETE_EACH_BLOCK", "EXCLUDE_COLD_START", "BY_TRAIN_REGIME"],
            "interpretation": "UNCALIBRATED_SINGLE_SERIES_NO_CLAIM_OF_COVERAGE",
        },
        power="NOT_ESTABLISHED_FOUR_TIME_BLOCKS",
    )
    return frozen


def _paired_interval(pair, *, primary, precision_bps):
    """Resample whole signed differences, never each arm separately."""
    observations = pair["blocks"]
    if pair["total"] != 4 or pair["n"] != 4:
        return {"interval": None, "sensitivity": None, "reason": "INCOMPLETE_PAIRS"}
    values = [Fraction(row["delta"]) for row in observations]
    adjacent = [values[i] + values[(i + 1) % 4] for i in range(4)]
    draws = sorted((a + b) / 4 for a, b in product(adjacent, repeat=2))
    tail = Fraction(1, 80 if primary else 40)
    low = draws[ceil(tail * len(draws)) - 1]
    high = draws[ceil((1 - tail) * len(draws)) - 1]
    reduced = [mean(values[:i] + values[i + 1 :]) for i in range(4)]
    return {
        "interval": {
            "lower": str(low),
            "upper": str(high),
            "nominal_level": str(1 - 2 * tail),
            "resamples": len(draws),
            "unit": "FRACTION_OF_INITIAL_CASH",
            "half_width_bps": str((high - low) * 5000),
            "within_numeric_target": (high - low) * 5000 <= precision_bps,
            "calibrated": False,
        },
        "sensitivity": {
            "leave_one_out": [str(x) for x in reduced],
            "without_cold": str(reduced[0]),
            "direction_stable": all(v > 0 for v in reduced) or all(v < 0 for v in reduced),
        },
        "reason": "FOUR_BLOCKS_UNCALIBRATED",
    }


def extend_paired(summary, manifest):
    """Keep T27 missingness, secondary metrics, and conservative control alarms."""
    method = manifest["statistics"]
    limits = manifest["common_constraints"]
    reasons = [
        "UNKNOWN_BLOCK_DEPENDENCE",
        "UNCALIBRATED_SMALL_SAMPLE",
        "NO_VALIDATED_POWER_OR_PRECISION",
    ]
    if summary["control_failures"]:
        reasons.append("CONTROL_FAILURE")
    if any(row["n"] != row["total"] for row in summary["arms"].values()):
        reasons.append("MISSING_ARMS")
    conclusion = "FROZEN" if summary["control_failures"] else "INCONCLUSIVE"
    for name, pair in summary["pairs"].items():
        pair.update(
            _paired_interval(
                pair,
                primary=name in method["primary"],
                precision_bps=limits["precision_target_bps"],
            )
        )
        pair["conclusion"] = conclusion
        pair["mean_bps"] = None if pair["mean"] is None else str(Fraction(pair["mean"]) * 10000)
    summary.update(
        scope=manifest["scope"],
        policy=method,
        conclusion=conclusion,
        inference_reasons=reasons,
        promotion_allowed=False,
        effect_target_bps=limits["minimum_effect_bps"],
        precision_target_bps=limits["precision_target_bps"],
    )
