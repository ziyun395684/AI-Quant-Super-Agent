"""A registered, one-shot real stock experiment at the V2 Mission boundary."""

from datetime import UTC, date, datetime
from fractions import Fraction
from itertools import pairwise

from poc.research import autonomous_mission as am
from poc.research import t18_comparison as comparison
from poc.research import t18_history as history
from poc.research import t18_protocol as p
from poc.research.mission_spec import MissionLimits, MissionSpec
from poc.research.opportunity_probe import compare_training
from poc.research.strategy_spec_v2 import compile_strategy_spec
from poc.security.authz import Role

PREVIOUS_ID = "t18-stock-261225-2150"
SECOND_ID = "t18-stock-261225-2222"
ID = "t18-stock-261225-2245"
FIRST_BOUND = 6
SECOND_BOUND = FIRST_BOUND + 9
PREVIOUS_BOUND = SECOND_BOUND + 12  # Nine prior calls at up to 3 fen each.
CAP = 500 - PREVIOUS_BOUND
CALLS = 12
LIFE = 2700


def mission(size):
    return MissionSpec(
        "MissionSpec.v33",
        ID,
        "AUTONOMOUS",
        "STOCK",
        ("1d",),
        "EXTERNAL_AUTHORIZED",
        "LOCAL_HISTORY",
        "t16-local",
        "common-sessions",
        "close-visible",
        "next-close-v2",
        "net-vs-hold",
        "VALIDATED_PLUS_OWN_PREVIOUS",
        MissionLimits(2, size, 1, 20, 6, 6 * (p.INPUT + p.OUTPUT), 1, 1, LIFE, CAP),
        True,
        False,
        False,
    )


def verify_windows(windows):
    p.require(len(windows) == 2, "count")
    dates = [
        date.fromisoformat(w[key])
        for w in windows
        for key in ("train_start", "train_end", "test_start", "test_end")
    ]
    p.require(all(a < b for a, b in pairwise(dates)) and dates[-1] < date(2023, 10, 9), "overlap")


def feedback(result):
    if not result["trades"]:
        return "NO_FILL"
    value = result["return_bps"]
    if value < 0:
        return "LOSS"
    delta = value - result["benchmark_bps"]
    return "LAG" if delta < 0 else "LEAD" if delta > 0 else "FLAT"


def controls(spec, hypothesis, bars):
    """Compare entry/exit with the two old references in both directions, same sizing and holding."""
    result = {}
    for field in ("close", "open"):
        for op, inv in (("gt", "lt"), ("lt", "gt")):
            pair = [["field", "close"], ["lag", ["field", field], 1]]
            old = {**spec, "entry": [op, *pair], "exit": [inv, *pair]}
            evidence = compare_training(spec, old, hypothesis, bars, am.search_scope())
            result[field + "_" + op] = evidence
    return result


class StockExperiment:
    def __init__(self, host):
        from poc.model_gateway.t18_gateway import Gateway

        p.require(type(host) is Gateway, "host")
        self.host = host

    def start(self, spec, principal):
        host = self.host
        plan = host.manifest["history"]
        verify_windows(plan["windows"])
        p.require(
            principal.role == Role.HUMAN_ADMIN
            and principal.subject_id == host.owner
            and type(spec) is MissionSpec
            and spec == mission(plan["pool_size"])
            and spec.to_dict() == host.manifest["spec"],
            "authority",
        )
        host.check()
        host.save("mission", {"manifest": host.approval, "id": spec.mission_id})
        cards = []
        for n in (1, 2):
            row = self._round(n, cards[-1] if cards else None)
            host.save(f"round-{n}", row)
            cards.append(row)
            if row["state"] != "EVALUATED":
                break
        return {
            "cards": cards,
            "complete": len(cards) == 2
            and all(
                r["state"] == "EVALUATED" and r["fills"] > 0 and r["days"] >= 60 for r in cards
            ),
        }

    def _round(self, n, parent):
        host = self.host
        host.check()
        plan = host.manifest["history"]
        bins = history.candidates(host.data_root, plan, n)
        p.require(len(bins) == plan["pool_size"], "coverage")
        category = "FIRST" if n == 1 else parent["feedback"]
        prefix = f"r{n}"
        window = plan["windows"][n - 1]
        context = {
            "schema": "T18.3",
            "mission": ID,
            "round": n,
            "window": window,
            "snapshot": plan["snapshot"],
            "previous": p.digest(parent) if parent else None,
            "received": category,
            "as_of": window["train_end"],
            "pool": p.digest(bins),
            "limit_fen": CAP,
            "authority": host.approval,
        }
        host.save(prefix + "-opportunities", {**context, "candidates": bins})
        decisions = {}
        for role in p.ROLES:
            rows = comparison.inputs(role, bins, decisions.get("A00"))
            decision = host.decide(n, role, rows, category, decisions.get("A02"))
            decisions[role] = decision
            if role == "A02" and "comparator" in decision:
                context["training_comparison"] = comparison.profile(rows, decision)
            if decision.get("stop"):
                return {
                    **context,
                    "state": decision.get("failure", decision["stop"]),
                    "decisions": decisions,
                    "stopped_by": role,
                    "stop_reason": decision.get("reason"),
                    "calls": host.events_for(n),
                }
        selected = decisions["A00"]["selected"]
        p.require(decisions["A02"]["selected"] == selected, "binding")
        h, s = p.compile_proposal(decisions["A02"], decisions["A04"])
        bars = history.training(host.data_root, plan, n, selected)
        p.require(bars[-1]["date"] == window["train_end"], "clock")
        if parent:
            revision = am.revision_probe(
                parent["spec"], parent["hypothesis"], s, h, bars, am.search_scope()
            )
            host.save(prefix + "-revision", revision)
            context["revision"] = p.digest(revision)
            if not revision["changed"]:
                return {**context, "state": "INERT_REVISION", "decisions": decisions}
        checks = controls(s, h, bars)
        host.save(prefix + "-controls", checks)
        frozen = {
            **context,
            "selected": selected,
            "decisions": decisions,
            "hypothesis": h,
            "spec": s,
            "spec_digest": compile_strategy_spec(s).digest,
            "controls": p.digest(checks),
            "parent_spec": parent["spec_digest"] if parent else None,
            "calls": host.events_for(n),
            "frozen_at": datetime.now(UTC).isoformat(),
            "attempt": prefix + "-oos-1",
            "trial_cap": 1,
            "metrics": "net-vs-hold",
            "producer": "A04",
        }
        host.save(prefix + "-frozen", frozen)
        host.check()
        result = history.evaluate(host.data_root, plan, n, selected, s)
        host.save(prefix + "-A05", result)
        host.check()
        p.require(
            result["candidate_id"] == selected
            and result["snapshot"] == plan["snapshot"]
            and result["spec_digest"] == frozen["spec_digest"]
            and result["window"] == window
            and result["digest"]
            == history._digest({k: v for k, v in result.items() if k != "digest"}),
            "experiment",
        )
        fills = len(result["trades"])
        diagnosis = am.round_feedback(
            {"net_return": str(Fraction(result["return_bps"], 10000)), "fills": fills},
            benchmark_ref="same-stock-hold",
        )
        return {
            **frozen,
            "protocol": p.digest(frozen),
            "state": "EVALUATED",
            "result": result["digest"],
            "fills": fills,
            "days": len(result["equity"]),
            "diagnosis": diagnosis,
            "feedback": feedback(result),
            "legacy_probe": {k: v["reason"] for k, v in checks.items()},
            **{
                key: result[key]
                for key in ("return_bps", "benchmark_bps", "drawdown_bps", "cost_fen")
            },
        }
