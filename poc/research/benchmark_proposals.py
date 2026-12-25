"""T27 stock proposals and shared ranking. No model transport or outer scoring input."""

import random
import re
from fractions import Fraction
from itertools import pairwise

from poc.backtest.outer_window import BPS

_LIMIT = 2
_HISTORY_FIELDS = {"namespace", "arm", "block", "threshold", "net_return", "source"}


def policy() -> dict:
    """Fresh JSON to include in the preregistration alongside the ordered bps space."""
    return {
        "version": "SYNTHETIC_PROPOSALS_1",
        "grammar": {
            "operator": "positive_close_change_gte_threshold_bps",
            "depth": 1,
            "lag_sessions": 1,
            "long_units": 1,
        },
        "proposal_limit": _LIMIT,
        "charge": "one slot per draw including duplicates and rejects, no replacement attempts",
        "A": "first threshold only",
        "B": "uniform without replacement, Python Random(str(seed)+':'+str(block)).sample",
        "model": {
            "source": "MOCK",
            "arms": ["C", "D"],
            "role": "A04",
            "version": "TRAIN_DISTANCE_1",
            "prompt": "NONE",
            "decoding": "deterministic",
            "calls": 1,
            "tokens": 0,
            "fee": 0,
            "rank": "distance to mean absolute daily training return in bps, then lower bps",
        },
        "memory": {
            "arm": "D",
            "scope": "own completed earlier blocks in chronological order",
            "rank": "latest per threshold, gains first, losses last, zero neutral, then model rank",
        },
        "identical": "first threshold only, no model or memory",
    }


def _digest(value: str) -> bool:
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


def _check_space(arm: str, space: tuple[int, ...], identical: bool) -> None:
    if (
        arm not in ("A", "B", "C", "D")
        or type(identical) is not bool
        or type(space) is not tuple
        or len(space) < _LIMIT + 1
        or any(type(t) is not int or t < 0 for t in space)
        or tuple(sorted(set(space))) != space
    ):
        raise ValueError("invalid benchmark arm, control or threshold space")


def _experience(history: tuple[dict, ...], namespace: str, block: int, space: tuple[int, ...]):
    """The host authenticates the scored evidence. Check scope before using any returns."""
    previous = -1
    seen = set()
    latest = {}
    for row in history:
        if (
            type(row) is not dict
            or row.keys() != _HISTORY_FIELDS
            or row["namespace"] != namespace
            or row["arm"] != "D"
            or type(row["block"]) is not int
            or not previous < row["block"] < block
            or type(row["threshold"]) is not int
            or row["threshold"] not in space
            or not _digest(row["source"])
            or row["source"] in seen
            or type(row["net_return"]) is not str
            or not re.fullmatch(r"-?[0-9]+(?:/[1-9][0-9]*)?", row["net_return"])
        ):
            raise ValueError("invalid or out-of-scope memory")
        previous = row["block"]
        seen.add(row["source"])
        net = Fraction(row["net_return"])
        if str(net) != row["net_return"]:
            raise ValueError("noncanonical memory return")
        latest[row["threshold"]] = (row["source"], net)
    rank = {t: -1 if net > 0 else 1 for t, (_, net) in latest.items() if net}
    adopted = {latest[t][0] for t in rank}
    return rank, adopted


def _classify(draws: list[int], space: tuple[int, ...]) -> tuple[list[dict], list[int]]:
    attempts, accepted = [], []
    for t in draws:
        if t not in space:
            status = "REJECTED"
        elif t in accepted:
            status = "DUPLICATE"
        else:
            status = "ACCEPTED"
            accepted.append(t)
        attempts.append({"threshold": t, "status": status})
    return attempts, accepted


def propose(
    *,
    arm: str,
    namespace: str,
    block: int,
    seed: int,
    space: tuple[int, ...],
    train: tuple[int, ...],
    history: tuple[dict, ...],
    identical: bool = False,
) -> dict:
    _check_space(arm, space, identical)
    if (
        not _digest(namespace)
        or type(block) is not int
        or block < 0
        or type(seed) is not int
        or type(train) is not tuple
        or len(train) < 2
        or any(type(p) is not int or p <= 0 for p in train)
    ):
        raise ValueError("invalid benchmark training input")
    if type(history) is not tuple or (history and (arm != "D" or identical)):
        raise ValueError("memory disabled for this arm or control")
    rank, adopted = _experience(history, namespace, block, space)
    model = not identical and arm in ("C", "D")
    before, after = [], []
    if identical or arm == "A":
        draws = [space[0]]
    elif arm == "B":
        draws = random.Random(f"{seed}:{block}").sample(space, _LIMIT)
    else:
        changes = (Fraction(abs(b - a) * BPS, a) for a, b in pairwise(train))
        target = sum(changes) / (len(train) - 1)
        ordered = sorted(space, key=lambda t: (abs(t - target), t))
        before = ordered[:_LIMIT]
        # Stable sort preserves the exact same cold-start preference as C.
        after = sorted(ordered, key=lambda t: rank.get(t, 0))[:_LIMIT]
        draws = after
    return _pack(space, draws, history, adopted, before, after, model)


def _pack(space, draws, history, adopted, before, after, model):
    sources = [row["source"] for row in history]
    attempts, thresholds = _classify(draws, space)
    return {
        "thresholds": thresholds,
        "proposals": attempts,
        "model_calls": int(model),
        "tokens": 0,
        "memory": {
            "retrieved": sources,
            "adopted": [s for s in sources if s in adopted],
            "rejected": [s for s in sources if s not in adopted],
            "before": before,
            "after": after,
            "changed": before != after,
        },
    }


def ranked(ctx: dict, decision: dict) -> dict:
    """Apply the same stable D-only rule to a complete, metered host ranking."""
    arm, space, history = ctx["arm"], ctx["space"], ctx["history"]
    _check_space(arm, space, ctx["identical"])
    if arm not in ("C", "D") or ctx["identical"] or (arm == "C" and history):
        raise ValueError("unexpected ranking or memory")
    ordered = decision["ordered"]
    if (
        type(ordered) is not list
        or any(type(t) is not int for t in ordered)
        or tuple(sorted(ordered)) != space
    ):
        raise ValueError("expected a permutation of all frozen thresholds")
    rank, adopted = _experience(history, ctx["namespace"], ctx["block"], space)
    after = sorted(ordered, key=lambda t: rank.get(t, 0))[:_LIMIT]
    result = _pack(space, after, history, adopted, ordered[:_LIMIT], after, True)
    result.update(tokens=decision["tokens"], cost_minor=decision["cost_minor"], decision=decision)
    _validate_draws(result, arm, space, False)
    return result


def validate_proposals(result: dict, *, arm: str, space: tuple[int, ...], identical: bool) -> None:
    """Check all charged attempts before fitting. The host also replays frozen inputs."""
    _check_space(arm, space, identical)
    model = not identical and arm in ("C", "D")
    if (
        type(result) is not dict
        or result.keys() != {"thresholds", "proposals", "model_calls", "tokens", "memory"}
        or type(result["model_calls"]) is not int
        or result["model_calls"] != int(model)
        or type(result["tokens"]) is not int
        or result["tokens"] != 0
    ):
        raise ValueError("invalid mock model budget or proposal fields")
    _validate_draws(result, arm, space, identical)


def _validate_draws(result, arm, space, identical):
    model = not identical and arm in ("C", "D")
    attempts = result["proposals"]
    fixed = identical or arm == "A"
    if type(attempts) is not list or len(attempts) != (1 if fixed else _LIMIT):
        raise ValueError("proposal limit or attempt count mismatch")
    if any(type(item) is not dict or type(item.get("threshold")) is not int for item in attempts):
        raise ValueError("malformed threshold attempt")
    draws = [item["threshold"] for item in attempts]
    classified, accepted = _classify(draws, space)
    if (
        attempts != classified
        or (fixed and draws != [space[0]])
        or type(result["thresholds"]) is not list
        or any(type(t) is not int for t in result["thresholds"])
        or result["thresholds"] != accepted
    ):
        raise ValueError("proposal classification or executable thresholds mismatch")

    memory = result["memory"]
    keys = {"retrieved", "adopted", "rejected", "before", "after", "changed"}
    if type(memory) is not dict or memory.keys() != keys:
        raise ValueError("malformed proposal memory")
    if any(type(memory[key]) is not list for key in keys - {"changed"}):
        raise ValueError("invalid memory lists")
    sources = memory["retrieved"]
    used = memory["adopted"] + memory["rejected"]
    before, after = memory["before"], memory["after"]
    if (
        (sources and (arm != "D" or identical))
        or not all(_digest(s) for s in sources + used)
        or len(set(sources)) != len(sources)
        or sorted(sources) != sorted(used)
        or any(type(t) is not int or t not in space for t in before + after)
        or len(before) != len(after)
        or len(set(before)) != len(before)
        or after != (draws if model else [])
        or memory["changed"] is not (before != after)
        or (before != after and not memory["adopted"])
    ):
        raise ValueError("proposal memory scope, sources or impact mismatch")
