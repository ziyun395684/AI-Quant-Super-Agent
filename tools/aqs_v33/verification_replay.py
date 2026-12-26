"""Exercise both native Mission routes without an external runner or existing store."""

import os
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def offline():
    require(
        os.environ.get("LAB_OFFLINE") == "1"
        and os.environ.get("AQS_PROFILE") == "LAB_OFFLINE"
        and not os.getenv("AQS_V33_LAB_HOST"),
        "LAB_OFFLINE required",
    )


def _round(entry, stock):
    from poc.scheduler.mission_graph import mission_graph

    roles = {}
    for node in mission_graph("CANDIDATE"):
        state = entry["nodes"][node.name]
        require(state["owner"] == node.owner.value and state["attempt"] in (0, 1), "role binding")
        roles[node.name] = {k: state[k] for k in ("task_id", "owner", "attempt", "state")}
    require(roles["archive"]["state"] == "succeeded", "no archive")
    if stock:
        ev = entry["candidate"]
        require(
            entry["g6"] == "NOT_RUN" and entry["admission"] == "INELIGIBLE", "unexpected admission"
        )
        attempts = [a["id"] for a in ev["attempts"]]
        calls = [{k: c[k] for k in ("call_id", "role", "task", "status")} for c in entry["calls"]]
        strategy = ev["code_digest"]
        risk = ev["risk"]
        previous = entry["previous_archive_digest"]
        ledger = ev["backtest_digest"]
    else:
        ev = entry["evaluation"]
        require(
            ev["market"] == "FUTURES" and not entry["entry"]["archive"]["promotion_allowed"],
            "wrong futures scope",
        )
        attempts = [a[0] for a in ev["attempts"]]
        calls = []
        strategy = ev["version"]
        risk = entry["risk"]
        previous = entry["previous_archive"]
        ledger = ev["ledger"]
    require(
        attempts and len(attempts) == len(set(attempts)) and ev["attempt_id"] in attempts,
        "attempt mismatch",
    )
    return {
        "round": entry["round_no"],
        "state": entry["status"],
        "reason": entry["reason"],
        "decision": entry["decision"],
        "roles": roles,
        "calls": calls,
        "window": entry["window"],
        "protocol": ev["protocol_id"],
        "strategy": strategy,
        "attempts": attempts,
        "selected": ev["attempt_id"],
        "ledger": ledger,
        "risk": risk["status"],
        "risk_detail": risk,
        "audit": entry["audit"],
        "replay": entry["replay"],
        "archive": entry["archive_digest"],
        "previous": previous,
        "memory": entry.get("memory") if not stock else entry["decision"],
        "hypothesis": entry.get("hypothesis") if not stock else entry["method"],
    }


def _proof(market, spec, result, raw):
    stock = market == "STOCK"
    require(
        result["mission_id"] == spec.mission_id == raw["mission_id"]
        and spec.market == market
        and spec.model_source == "MOCK"
        and spec.data_kind == "SYNTHETIC"
        and not any((spec.allow_live_orders, spec.allow_real_transport, spec.allow_blind)),
        "invalid Mission",
    )
    usage = result["usage"]
    require(
        not result["assets_admitted" if stock else "admitted_count"] and usage["cost_minor"] == 0,
        "cost or admission",
    )
    first, second = (_round(row, stock) for row in result["rounds"])
    require(
        [a["digest"] for a in raw["archives"]] == [first["archive"], second["archive"]],
        "archive index",
    )
    require(
        first["round"] == 1
        and second["round"] == 2
        and not first["previous"]
        and first["archive"] == second["previous"]
        and first["strategy"] != second["strategy"]
        and first["protocol"] != second["protocol"]
        and not set(first["attempts"]).intersection(second["attempts"]),
        "round lineage",
    )
    require(
        first["state"] == "FAILED"
        and first["risk"] == "REJECT"
        and first["audit"] is first["replay"] is None,
        "failed route",
    )
    require(
        second["state"] == "COMPLETED"
        and second["risk"] == "PASS"
        and second["audit"]["decision"] == "INCONCLUSIVE"
        and second["replay"]["status"] == "RECONCILED",
        "unconfirmed independent replay",
    )
    require(len(first["calls"]) + len(second["calls"]) == usage["model_calls"], "missing call")
    if stock:
        require(
            first["decision"]["action"] == "CHANGE_METHOD"
            and first["decision"]["reason"] == "FEE_EROSION"
            and first["hypothesis"] != second["hypothesis"]
            and second["audit"]["event_digest"] == second["replay"]["digest"],
            "stock decision",
        )
    else:
        require(
            first["decision"] == "CHANGE_HYPOTHESIS"
            and first["reason"] == "ROLL_COST_EROSION"
            and first["memory"]["archive"] == first["archive"]
            and first["memory"]["ref"] == second["hypothesis"]["memory_ref"]
            and second["audit"]["candidate"] == second["replay"]["candidate"] == second["ledger"],
            "delivery decision",
        )
    return {
        "market": market,
        "mission": spec.mission_id,
        "configuration": spec.digest,
        "rounds": [first, second],
        "reopened": True,
        "admitted": 0,
        "usage": usage,
        "cost_minor": usage["cost_minor"],
        "source": "MOCK",
        "billing": {
            "requests": usage["model_calls"],
            "reserved_units": usage.get("reserved_units", 0),
            "metered_tokens": usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
            "external_requests": 0,
            "reserved_minor": 0,
            "actual_minor": 0,
            "unknown_minor": 0,
            "settlement": "NO_CHARGE",
        },
    }


@contextmanager
def _temporary_run(parent):
    work = TemporaryDirectory(dir=parent)
    try:
        yield work.name
    finally:
        # After engine.dispose(), a Windows sharing violation can persist briefly.
        # Retry only cleanup on this same private directory, never the experiment.
        for attempt in range(4):
            try:
                work.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 3:
                    raise
                time.sleep(0.05 * (2**attempt))


def replay(market: str, parent: Path, *, mission=None):
    offline()
    require(market in {"STOCK", "FUTURES"}, "invalid market")
    from poc.research.mission_service import MissionService
    from scripts.futures_e2e_fixture import prepare_futures_case
    from scripts.stock_e2e_fixture import prepare_stock_case

    stock = market == "STOCK"
    setup = prepare_stock_case if stock else prepare_futures_case
    with _temporary_run(parent) as directory:
        service, spec, scope = setup(Path(directory), "fees" if stock else "roll")
        try:
            if mission is not None:
                spec = replace(spec, mission_id=mission)
            result = service.run_stock(spec) if stock else service.run(spec)
            scope.journal.engine.dispose()
            reader = MissionService((scope,), service._authorizer, service._credential)
            read = reader.stock_report if stock else reader.futures_report
            require(read(spec.mission_id) == result, "different after reopen")
            return _proof(market, spec, result, reader.archive(spec.mission_id))
        finally:
            scope.journal.engine.dispose()
