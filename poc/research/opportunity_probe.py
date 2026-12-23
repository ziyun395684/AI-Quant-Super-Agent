"""Frozen daily training comparisons for the LAB research selector.

Scientific identity is separate from the compiler's versioned artifact digest.
Only validated trees participate, and similarity never acts as an admission gate.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from hashlib import sha256

from poc.research import strategy_runtime as runtime
from poc.research import strategy_spec_v2 as ss
from poc.research.hypothesis_contract import hypothesis_from_raw


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: object) -> str:
    return sha256(_canonical(value).encode()).hexdigest()


def _expression(node: list, *, structure: bool, negate: bool = False) -> list:
    """Normalize comparison direction and associative Boolean operators.

    The restricted interpreter evaluates every operand, including availability.
    Do not fold complements or remove a potentially unavailable operand.
    """
    op, *args = node
    if op == "not":
        return _expression(args[0], structure=structure, negate=not negate)
    if op in ("and", "or"):
        if negate:
            op = "or" if op == "and" else "and"
        terms = {}
        for arg in args:
            child = _expression(arg, structure=structure, negate=negate)
            for term in child[1:] if child[0] == op else [child]:
                terms[_canonical(term)] = term
        if len(terms) == 1:
            return next(iter(terms.values()))
        return [op, *(terms[k] for k in sorted(terms))]
    if negate:
        op = {"gt": "le", "ge": "lt", "lt": "ge", "le": "gt"}[op]
    if op in ("lt", "le"):
        args.reverse()
        op = "gt" if op == "lt" else "ge"
    children = []
    for arg in args:
        if isinstance(arg, list):
            children.append(_expression(arg, structure=structure))
        elif structure and type(arg) is int:
            children.append(None)
        else:
            children.append(arg)
    return [op, *children]


def _identity(spec: dict, *, structure: bool, effective_holding: int | None = None) -> str:
    tree = dict(spec)
    for field in ("entry", "exit"):
        tree[field] = _expression(spec[field], structure=structure)
    if structure:
        tree.pop("max_holding_sessions", None)
        tree["sizing"] = {"kind": spec["sizing"]["kind"]}
    elif effective_holding is not None:
        tree["max_holding_sessions"] = effective_holding
    else:
        tree.setdefault("max_holding_sessions", ss.MAX_HELD_SESSIONS)
    return _digest(tree)


def _validated_training(
    spec: object, hypothesis: dict, scope: runtime.SearchScope
) -> tuple[dict, int]:
    proposal = hypothesis_from_raw(hypothesis, allowed_refs=scope.allowed_features)
    validated = runtime._compile_checked_spec(proposal, scope, spec).spec
    holding = runtime.effective_holding_sessions(validated, training_config(), proposal, scope)
    return validated, holding


def training_holding(spec: object, hypothesis: dict, scope: runtime.SearchScope) -> int:
    """Reconstruct a training receipt's binding limit without running a probe."""
    return _validated_training(spec, hypothesis, scope)[1]


def logic_key(
    spec: object, *, hypothesis: dict | None = None, scope: runtime.SearchScope | None = None
) -> str:
    """Key the executable proposal. Bare specs retain the v1 declared-limit identity."""
    if hypothesis is None and scope is None:
        return _identity(ss.validate_strategy_spec(spec), structure=False)
    if hypothesis is None or scope is None:
        raise ValueError("training identity requires both hypothesis and scope")
    validated, holding = _validated_training(spec, hypothesis, scope)
    return _identity(validated, structure=False, effective_holding=holding)


def structure_key(spec: object) -> str:
    """Comparable topology without tunable window, sizing, or holding constants."""
    return _identity(ss.validate_strategy_spec(spec), structure=True)


def training_config() -> runtime.ReplayConfig:
    return runtime.ReplayConfig(
        initial_cash=10_000_000,
        initial_units=0,
        lot_size=100,
        max_portfolio_units=100_000,
        max_single_units=100_000,
        price_field="close",
    )


def training_trace(rows: tuple[dict, ...], config: runtime.ReplayConfig) -> list[dict]:
    """Project the existing zero-fee Mission probe, preserving its five archived fields."""
    trace = []
    for index, row in enumerate(rows):
        target = row["pending_target_units"]
        if index + 1 < len(rows):
            effective = rows[index + 1]["units"]
        elif target is None:
            effective = row["units"]
        else:
            # A final intent has no known fill. Bound it at the last training
            # mark, never at a price from the following evaluation window.
            effective = runtime.apply_position_limits(
                runtime.PositionLimits(
                    cash=row["cash"],
                    sellable_units=row["units"],
                    price_ticks=row["price"],
                    lot_size=config.lot_size,
                    max_portfolio_units=config.max_portfolio_units,
                    max_single_units=config.max_single_units,
                ),
                current_units=row["units"],
                target_units=target,
                risk_exit=row["pending_control"] == "RISK_EXIT",
                exit_signal=row["pending_control"] == "EXIT_SIGNAL",
            ).bounded_target_units
        trace.append(
            {
                "entry": row["evaluation"]["entry_hit"],
                "exit": row["evaluation"]["exit_hit"],
                "units": row["units"],
                "target": target,
                "effective_target": effective,
            }
        )
    return trace


def _signals(row: dict) -> tuple[bool, bool]:
    return row["entry"], row["exit"]


def _position(row: dict) -> tuple[int, int]:
    return row["units"], row["effective_target"]


def compare_training(
    spec: object,
    control: object,
    hypothesis: dict,
    bars: list[dict],
    scope: runtime.SearchScope,
    *,
    legacy: bool = False,
    guard=None,
) -> dict:
    """Replay frozen training arms, retaining v1 declared-limit keys for old archives."""
    proposal = hypothesis_from_raw(hypothesis, allowed_refs=scope.allowed_features)
    # Compile both before either run incurs a computation.
    proposed = runtime._compile_checked_spec(proposal, scope, spec)
    reference = runtime._compile_checked_spec(proposal, scope, control)
    costs = runtime.CostModel(0, 0)
    config = training_config()

    def run(arm: ss.CompiledStrategy) -> tuple[list[dict], dict]:
        if guard is not None:
            guard()
        result = runtime.replay_strategy(
            arm, bars, config, costs=costs, hypothesis=proposal, scope=scope
        )
        if guard is not None:
            guard()
        trace = training_trace(result.rows, config)
        for point, row in zip(trace, result.rows, strict=True):
            point.update(
                session=row["session"],
                available=row["evaluation"]["available"],
                reason_codes=row["evaluation"]["reason_codes"],
            )
        return trace, result.summary

    candidate, candidate_summary = run(proposed)
    baseline, baseline_summary = run(reference)
    pairs = list(zip(candidate, baseline, strict=True))
    changed = any(_position(a) != _position(b) for a, b in pairs)
    valid = [(a, b) for a, b in pairs if a["available"] and b["available"]]
    size = len(valid)
    signal = sum(_signals(a) == _signals(b) for a, b in valid) / size if size else None
    behavior = sum(_position(a) == _position(b) for a, b in valid) / size if size else None
    holding = runtime.effective_holding_sessions(proposed.spec, config, proposal, scope)
    control_holding = runtime.effective_holding_sessions(reference.spec, config, proposal, scope)
    key = _identity(proposed.spec, structure=False, effective_holding=None if legacy else holding)
    prior_key = _identity(
        reference.spec, structure=False, effective_holding=None if legacy else control_holding
    )
    shape = _identity(proposed.spec, structure=True)
    prior_shape = _identity(reference.spec, structure=True)

    if key == prior_key:
        reason = "EXACT_DUPLICATE"
    elif len(bars) < max(proposed.requires_bars, reference.requires_bars):
        reason = "INSUFFICIENT_HISTORY"
    elif not size:
        # The runtime only retains warm-up and safe-division failures.
        reason = "FACTOR_FAILED"
    elif shape == prior_shape:
        reason = "PARAMETER_ONLY"
    elif signal == 1 or behavior == 1:
        reason = "BEHAVIOR_SIMILAR"
    else:
        reason = "NEW_LOGIC"

    # Ranking only. Even identical behavior for a different tree retains half
    # its original weight. Unavailable sessions cannot inflate agreement.
    priority = 1 / (1 + max(signal, behavior)) if size else None
    result = {
        "schema": "TrainingComparison.v1" if legacy else "TrainingComparison.v2",
        "spec": proposed.spec,
        "control": reference.spec,
        "spec_digest": proposed.digest,
        "control_digest": reference.digest,
        "logic_key": key,
        "control_logic_key": prior_key,
        "structure_key": shape,
        "control_structure_key": prior_shape,
        "train_bars_digest": _digest(bars),
        "scope_digest": scope.digest,
        "holding": proposal.holding,
        "engine_ref": runtime.ENGINE_REF,
        "costs": asdict(costs),
        "execution": config.document,
        "compute_runs": 2,
        "candidate": candidate,
        "baseline": baseline,
        "candidate_summary": candidate_summary,
        "baseline_summary": baseline_summary,
        "comparable_sessions": size,
        "signal_similarity": signal,
        "behavior_similarity": behavior,
        "priority_before": 1,
        "priority_after": priority,
        "changed": changed,
        "novel_logic": reason == "NEW_LOGIC",
        "reason": reason,
    }
    if not legacy:
        result.update(effective_holding=holding, control_effective_holding=control_holding)
    return result
