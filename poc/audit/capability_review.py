"""Independent accounting for the two fixed research methods in the T27 fixture."""

from fractions import Fraction

from poc.backtest.outer_study import _digest, _encode
from poc.research.benchmark_design import ARMS, LANES, SCOPE, design, negative_checks
from poc.research.benchmark_reconciliation import reconcile_score
from poc.research.benchmark_statistics import summarize


def _budget(row, lane, arm, limits):
    usage = row["usage"]
    trials = 1 if lane == "identical" or arm == "A" else limits["distinct_candidates"]
    expected = {
        "compute_runs": 2 * trials + 1,
        "statistical_trials": trials,
        "model_calls": int(arm in ("C", "D") and lane != "identical"),
        "tokens": 0,
        "cost_minor": 0,
        "retries": 0,
        "failures": 0,
        "memory_reads": len(row["memory"]["retrieved"]),
    }
    if (
        not all(type(n) is int and n >= 0 for n in usage.values())
        or any(usage[k] != n for k, n in expected.items())
        or not 0 < usage["wall_ns"] <= limits["wall_seconds"] * 10**9
        or usage["memory_ns"] > usage["wall_ns"]
        or usage["compute_runs"] > limits["compute"]
        or usage["model_calls"] > limits["model_calls"]
    ):
        raise ValueError("failed, incomplete or over-budget arm")


def assess(report, plan, current, candidate):
    """Require the complete sealed panel. This decision can only admit an isolated rehearsal."""
    manifest, series = design(plan)
    experiment = _digest(manifest)
    folds = manifest["study"]["folds"]
    rules = manifest["common_constraints"]
    if (
        (current, candidate) not in (("C", "D"), ("D", "C"))
        or report["scope"] != SCOPE
        or report["experiment"] != experiment
        or len(folds) < 3
    ):
        raise ValueError("wrong paired methods or frozen design")
    lanes = {lane: report["blocks" if lane == "main" else lane] for lane in LANES}
    for lane, blocks in lanes.items():
        if len(blocks) != len(folds):
            raise ValueError("missing paired block")
        for i, block in enumerate(blocks):
            if (
                type(block["block"]) is not int
                or block["block"] != i
                or block["window"] != folds[i]
                or set(block["arms"]) != set(ARMS)
            ):
                raise ValueError("unpaired or reordered observations")
            for arm, row in block["arms"].items():
                if (
                    row["arm"] != arm
                    or row["namespace"] != _digest([experiment, lane, arm])
                    or row["barrier"] != block["barrier"]
                    or row["status"] not in ("SCORED", "CASH")
                    or row["threshold"] not in plan.study.search_bps
                ):
                    raise ValueError("missing outcome or foreign method")
                _budget(row, lane, arm, rules["limits_per_arm_per_block"])
                reconcile_score(
                    row["score"], series[lane][i]["outer"], row["threshold"], plan.study
                )
    flags, rotations = negative_checks(plan, lanes)
    stats = summarize(lanes["main"], controls=flags)
    if (
        not all(flags.values())
        or _encode(report["controls"]) != _encode(flags)
        or rotations != report["rotations"]
        or _encode(stats) != _encode(report["statistics"])
        or stats["conclusion"] != "DESCRIPTIVE_ONLY"
    ):
        raise ValueError("negative control or paired summary failed")
    differences = []
    for block in lanes["main"]:
        arms = block["arms"]
        differences.append(
            Fraction(arms[candidate]["score"]["net_return"])
            - Fraction(arms[current]["score"]["net_return"])
        )
    mean = sum(differences) / len(folds)
    paired = Fraction(stats["pairs"]["D-C"]["mean"])
    if mean != (paired if candidate == "D" else -paired):
        raise ValueError("paired difference did not reconcile")
    return {
        "experiment": experiment,
        "panel": _digest(report),
        "current": current,
        "candidate": candidate,
        "n": len(folds),
        "failure_rate": "0",
        "deltas": list(map(str, differences)),
        "mean_bps": str(mean * 10000),
        "minimum_bps": rules["minimum_effect_bps"],
        "eligible": mean * 10000 >= rules["minimum_effect_bps"],
        "promotion": False,
        "scope": SCOPE,
    }
