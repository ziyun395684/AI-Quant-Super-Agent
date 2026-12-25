"""Fixed, synthetic T21 benchmark design. No transport, market feed or blind sample."""

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import accumulate, pairwise
from random import Random

from poc.backtest.outer_study import OuterStudy, _digest, _inputs, _plan
from poc.research import benchmark_proposals, benchmark_statistics

ARMS = "ABCD"
LANES = ("main", "identical", "no_information", "permutation")
PRIMARY = "OUTER_NET_MINUS_CASH"
SCOPE = "SYNTHETIC_PIPELINE_ONLY"


@dataclass(frozen=True, slots=True)
class BenchmarkPlan:
    study: OuterStudy
    seed: int
    primary: str = PRIMARY


def synthetic_plan(*, seed=2707):
    """Small development fixture. Three disjoint opportunities, not three independent markets."""
    days = tuple(datetime(2025, 1, 1, 7, tzinfo=UTC) + timedelta(days=i) for i in range(78))
    train = (2000, 2010, 2000, 2010, 2000, 2010)
    valid = (2000, 2008, 2010, 2020, 2050)
    gap = (2000,) * 3
    prices = []
    for outer in (
        (2000, 2008, 2010, 2001, 1970, 1960, 1975),
        (2000, 2007, 2020, 2050, 2080, 2070, 2060),
        (2000, 2025, 2000, 2010, 2030, 2050, 2060),
    ):
        if prices:
            prices.extend(gap)
        prices.extend(train + gap + valid + gap + outer)
    study = OuterStudy(
        "SYNTH-PAIRED",
        "000001",
        days,
        days,
        days,
        tuple(prices),
        (0, 50, 100, 150),
        6,
        5,
        7,
        2,
        1,
        10,
        6,
        15,
    )
    return BenchmarkPlan(study, seed)


def _noise(size, seed):
    # Symmetric independent innovations, no feature-dependent drift.
    rng = Random(f"null:{seed}")
    return tuple(accumulate((rng.choice((-5, 5)) for _ in range(size - 1)), initial=2000))


def _shuffle(values, seed, i):
    increments = [b - a for a, b in pairwise(values)]
    Random(f"permutation:{seed}:{i}").shuffle(increments)
    shuffled = tuple(accumulate(increments, initial=values[0]))
    if min(shuffled) <= 0:
        raise ValueError("invalid synthetic permutation")
    return shuffled


def _shift(study):
    dates = study.visible_at
    delayed = (*dates[:-1], dates[-1] + timedelta(microseconds=1))
    try:
        _plan(replace(study, visible_at=delayed))
    except ValueError:
        return True
    return False


def design(plan):
    return _layout(plan, paired=False)


def _layout(plan, *, paired):
    """Shared T21 time partitions, budgets and controls. Keep the two entry points disjoint."""
    if type(plan) is not BenchmarkPlan or type(plan.study) is not OuterStudy:
        raise ValueError("expected frozen benchmark")
    s = plan.study
    if (
        type(plan.seed) is not int
        or not 0 <= plan.seed < 2**32
        or plan.primary != PRIMARY
        or s.g6
        or s.comparison
        or s.assessment
        or len(s.calendar) > 360
        or len(s.search_bps) < 3
        or len(s.search_bps) > 64
        or type(s.mission) is not str
        or (s.mission != "T28-PAIRED" if paired else not s.mission.startswith("SYNTH-"))
    ):
        raise ValueError("unsupported offline benchmark")
    windows, outer = _plan(s)
    if (
        not outer
        or len(windows) > 12
        or s.trial_limit != 2 * len(windows)
        or s.compute_limit != 5 * len(windows)
        or s.cost_bps <= 0
    ):
        raise ValueError("require 3-12 complete blocks and equal fixed budgets")
    sequences = {}
    for lane in LANES:
        prices = _noise(len(s.prices), plan.seed) if lane == "no_information" else s.prices
        market = dict(zip(s.days, prices, strict=True))
        slices = []
        for i, days in enumerate(windows):
            data = {k: tuple(market[d] for d in part) for k, part in days.items()}
            if lane == "permutation":
                data["outer"] = _shuffle(data["outer"], plan.seed, i)
            slices.append(data)
        sequences[lane] = slices
    manifest = {
        "schema": "PairedResearch.v1",
        "scope": SCOPE,
        "seed": plan.seed,
        "input": json.loads(_inputs(s)),
        "study": outer,
        "primary": plan.primary,
        "proposals": benchmark_proposals.policy(),
        "statistics": benchmark_statistics.policy(),
        "universe": [s.symbol],
        "initial_cash_ticks": 10000,
        "common_constraints": {
            "selection": "VALIDATION_NET_DESC_THRESHOLD_ASC",
            "visibility": "TRAIN_ONLY_THEN_VALIDATION_ONLY_NO_OUTER_BEFORE_FOUR_SEALS",
            "embargo_sessions": s.embargo,
            "purge_sessions": s.holding,
            "limits_per_arm_per_block": {
                "distinct_candidates": 2,
                "compute": 5,
                "repairs": 0,
                "model_calls": 1,
                "tokens": 0,
                "cost_minor": 0,
                "wall_seconds": 60,
            },
            "no_candidate": "FLAT_TRAINING_SAMPLE_OR_EMPTY_UNIVERSE_AFTER_FILTERS",
            "regime": "TRAIN_LAST_GT_FIRST_ELSE_DOWN_OR_FLAT",
            "no_trade": "CASH_ONLY_IF_COMPLETE_NO_ORDER_LEDGER",
            "failures": "PRESERVE_MISSING_NO_RETRY",
            "stop": "EXHAUST_BLOCKS_OR_STOP_ON_INTEGRITY_FAILURE",
            "candidate_cost": "ONE_FIT_ONE_VALIDATION_AT_MOST_ONE_OUTER",
            "minimum_effect_bps": 10,
            "precision_target_bps": 10,
            "inference": "NO_POWER_ESTIMATE_OR_INDEPENDENT_MARKETS_IN_DEV",
            "scope": "SYNTHETIC_STOCK_FIXED_BUDGET_PER_LANE",
        },
        "controls": {
            "identical": "ONE_FIXED_ARTIFACT_IDENTICAL_ALL_ROWS",
            "no_information": "SEEDED_SYMMETRIC_RANDOM_WALK_PLUS_MINUS_5",
            "permutation": "SHUFFLE_OUTER_CLOSE_DIFFERENCES_ONLY_AND_ROTATE_LABELS",
            "alarm": "MISSING_CONTROL_OR_SAME_ARM_NET_POSITIVE_EVERY_NULL_BLOCK_OR_NONZERO_BALANCED_LABEL_EFFECT",
            "time_shift": "LATE_LAST_CLOSE_BY_ONE_MICROSECOND_MUST_FAIL",
            "failure": "FREEZE_CONCLUSION",
        },
        "lanes": {
            lane: [{k: _digest(values) for k, values in w.items()} for w in slices]
            for lane, slices in sequences.items()
        },
        "ordered_arms": list(ARMS),
        "ordered_lanes": list(LANES),
    }
    return manifest, sequences


def negative_checks(plan, lanes):
    """An alert is a conservative investigation trigger, never a significance claim."""
    from fractions import Fraction

    def matched(block):
        rows = list(block["arms"].values())
        return (
            bool(rows[0]["score"]) and len({_digest([r["version"], r["score"]]) for r in rows}) == 1
        )

    def null_ok(blocks):
        if any(r["score"] is None for b in blocks for r in b["arms"].values()):
            return False
        return not any(
            all(Fraction(b["arms"][arm]["score"]["net_return"]) > 0 for b in blocks) for arm in ARMS
        )

    # Rotate each outcome through every label exactly once inside its own block.
    # This is a balance check, not four additional observations.
    rotations = []
    for block in lanes["main"]:
        values = [r["score"] for r in block["arms"].values()]
        if all(values):
            net = [Fraction(v["net_return"]) for v in values]
            rotations.append([[str(x) for x in net[j:] + net[:j]] for j in range(4)])
    balanced = all(
        len({sum(map(Fraction, col)) for col in zip(*block, strict=True)}) == 1
        for block in rotations
    )
    flags = {
        "identical": all(map(matched, lanes["identical"])),
        "permutation": balanced and null_ok(lanes["permutation"]),
        "no_information": null_ok(lanes["no_information"]),
        "time_shift": _shift(plan.study),
    }
    return flags, rotations
