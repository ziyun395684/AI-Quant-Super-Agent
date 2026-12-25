"""T28 host-bound paired research. No model transport, secrets, UI or data discovery.

The host owns the registered identity, permission, dispatch and original receipts.
Its replay=True callback must only read and independently verify those originals.
The only model input here is the current training tuple. D memory stays local.
"""

import json
import re
from pathlib import Path

from poc.backtest.outer_study import _digest, _encode
from poc.research import benchmark_design as design
from poc.research import benchmark_proposals, benchmark_statistics
from poc.research.research_benchmark import (
    Benchmark,
    BenchmarkPlan,
    _path,
    _read,
    _verify,
    _write,
)

_SCOPE = "T28_PAIRED_EXPLORATORY"
_SPACE = (0, 50, 100, 150)
_ACTIVE = ("main", "no_information", "permutation")


def _manifest(plan, identity):
    manifest, series = design._layout(plan, paired=True)
    study = plan.study
    if (
        study.search_bps != _SPACE
        or (
            study.train,
            study.validation,
            study.outer,
            study.holding,
            study.embargo,
            study.cost_bps,
        )
        != (20, 10, 12, 2, 1, 10)
        or len(series["main"]) != 4
        or len(study.calendar) != 201
    ):
        raise ValueError("T28 requires the complete four-block design")
    # No copy of the unexposed raw prices in the investigator-facing plan.
    manifest["input"]["prices_digest"] = _digest(manifest["input"].pop("prices"))
    manifest.update(
        schema="T28.Paired.1",
        identity=identity,
        scope=_SCOPE,
        statistics=benchmark_statistics.paired_policy(),
        active_lanes=list(_ACTIVE),
        total_decisions=24,
        limitations=[
            "SINGLE_STOCK",
            "ONE_UNIT_SIMULATED_NEXT_CLOSE",
            "NO_MARKET_EXECUTABILITY",
            "NOT_G6",
        ],
    )
    # Retain the engine and its accounting conventions. The source is supplied by the host.
    manifest["study"]["regime"] = "T28_HOST_INPUT_SIMULATED_NEXT_CLOSE"
    proposals = manifest["proposals"]
    proposals["version"] = "T28_FULL_RANKING_V1"
    proposals["model"] = {
        "source": "HOST_RECEIPT",
        "identity_digest": _digest(identity),
        "arms": ["C", "D"],
        "role": "A04",
        "calls": 1,
        "rank": "COMPLETE_SPACE_PERMUTATION_THEN_FIRST_TWO",
        "history_to_provider": False,
        "invalid": "STOP_NO_REPLACEMENT",
    }
    constraints = manifest["common_constraints"]
    constraints.update(
        scope="T28_STOCK_FIXED_BUDGET_PER_LANE",
        inference="NO_PROMOTION_SINGLE_SERIES_FOUR_BLOCKS",
        quota="HOST_BOUND_BY_IDENTITY_AND_VERIFIED_PER_RECEIPT",
    )
    constraints["limits_per_arm_per_block"].update(tokens="HOST_LIMIT", cost_minor="HOST_LIMIT")
    return {"id": _digest(manifest), "manifest": manifest}, series


def _metered(result, space):
    if (
        type(result) is not dict
        or set(result) != {"ordered", "tokens", "cost_minor", "event"}
        or type(result["ordered"]) is not list
        or len(result["ordered"]) != len(space)
        or not all(type(x) is int for x in result["ordered"])
        or tuple(sorted(result["ordered"])) != space
        or type(result["event"]) is not str
        or not re.fullmatch("[a-f0-9]{64}", result["event"])
        or not all(type(result[k]) is int and result[k] > 0 for k in ("tokens", "cost_minor"))
    ):
        raise ValueError("invalid ranking or metered receipt")
    return {**result, "ordered": result["ordered"].copy()}


def _failure(exc, result, slot):
    # A fault is not a zero-cost or cash observation. Leave raw responses to the host.
    failure = {"slot": slot, "error": type(exc).__name__, "state": "STOPPED", "retry": False}
    if type(result) is dict:
        for k in ("tokens", "cost_minor"):
            if type(result.get(k)) is int and result[k] >= 0:
                failure[k] = result[k]
        event = result.get("event")
        if type(event) is str and re.fullmatch("[a-f0-9]{64}", event):
            failure["event"] = event
    return failure


class Paired(Benchmark):
    """One immutable four-block experiment. Register before any callback.

    decide(lane,block,arm,train,(),replay=False) supplies one metered ranking.
    The verifier has the same interface with replay=True and must never dispatch.
    A separate verifier may be supplied to keep write capability out of readback.
    """

    def __init__(self, root: Path, plan: BenchmarkPlan, identity: dict, decide, *, verify=None):
        super().__init__(root, plan)
        if type(identity) is not dict or not identity:
            raise ValueError("frozen host identity required")
        if not callable(decide) or (verify is not None and not callable(verify)):
            raise ValueError("host decision and readback callbacks required")
        self.identity = identity
        self._decide = decide
        self._verify_decision = decide if verify is None else verify
        self._active = None

    def _design(self):
        return _manifest(self.plan, json.loads(_encode(self.identity)))

    def register(self):
        return self.freeze()

    def _confirm(self, record):
        super()._confirm(record)
        if _encode(self.identity) != _encode(record["manifest"]["identity"]):
            raise ValueError("host identity changed")

    def _proposal(self, ctx, lane, location, *, write):
        arm = ctx["arm"]
        if arm in ("A", "B") or lane == "identical":
            return super()._proposal(ctx, lane, location, write=write)
        if lane not in _ACTIVE or arm not in ("C", "D") or (arm == "C" and ctx["history"]):
            raise ValueError("unauthorized model input")
        exp, seen = self._active
        self._confirm(exp)
        train = ctx["train"]
        args = (lane, ctx["block"], arm, train, ())
        slot = {
            "experiment": exp["id"],
            "lane": lane,
            "block": ctx["block"],
            "arm": arm,
            "train_digest": _digest(train),
            "memory_digest": _digest(ctx["history"]),
        }
        intent = _path(location, "attempt.json")
        receipt = _path(location, "decision.json")
        failure = _path(location, "failure.json")
        if failure.exists():
            raise ValueError("failed decision cannot be reused")
        if write:
            _write(intent, slot)
        else:
            _verify(intent, slot)
            stored = _metered(_read(receipt), ctx["space"])
        raw = None
        try:
            # Never pass namespace, experiment, D history, earlier responses or later data.
            raw = (
                self._decide(*args, replay=False)
                if write
                else self._verify_decision(*args, replay=True)
            )
            decision = _metered(raw, ctx["space"])
            if decision["event"] in seen:
                raise ValueError("reused model receipt")
            seen.add(decision["event"])
            self._confirm(exp)
            _verify(intent, slot)
            if write:
                _write(receipt, decision)
            elif stored != decision:
                raise ValueError("host decision differs from recorded proposal")
            _verify(receipt, decision)
            return benchmark_proposals.ranked(ctx, decision)
        except Exception as exc:
            if write:
                _write(failure, _failure(exc, raw, slot))
            raise

    def _drive(self, exp, series, *, write):
        if self._active is not None:
            raise ValueError("paired benchmark already running")
        seen = set()
        self._active = exp, seen
        try:
            report = super()._drive(exp, series, write=write)
        finally:
            self._active = None
        if len(seen) != exp["manifest"]["total_decisions"]:
            raise ValueError("incomplete paired model decisions")
        summaries = [
            report["statistics"],
            report["identical_statistics"],
            *report["control_statistics"].values(),
        ]
        for summary in summaries:
            benchmark_statistics.extend_paired(summary, exp["manifest"])
        usage = {k: sum(s["usage"][k] for s in summaries) for k in summaries[0]["usage"]}
        if usage["model_calls"] != len(seen):
            raise ValueError("missing or unexpected model charges")
        report.update(
            scope=_SCOPE,
            usage=usage,
            identity=exp["manifest"]["identity"],
            conclusion=report["statistics"]["conclusion"],
            promotion_allowed=False,
        )
        return report
