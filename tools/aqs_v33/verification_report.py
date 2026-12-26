"""Independent scope conclusions. Never project real or formal success from LAB results."""

from tools.aqs_v33.acceptance import file, hash_file, load, receipt, tasks_for
from tools.aqs_v33.verification_replay import require

COLUMNS = ("engineering", "exploration", "increment", "continuity", "qualification")
CHECKS = {"unit", "build", "scan", "openspec", "migration", "rollback"}
# A mechanism is shared only where the roadmap says so. Its own market is still shown.
DEPENDENCIES = {
    "STOCK": {
        "exploration": ("T05", "T16", "T17", "T26", "T12", "T18", "T35"),
        "increment": ("T27", "T28", "T33"),
        "continuity": ("T31", "T32", "T34", "T35"),
        "qualification": ("T29", "T30", "T42"),
    },
    "FUTURES": {
        "exploration": ("T36", "T37", "T38", "T39", "T40", "T12", "T29", "T32"),
        "increment": (),
        "continuity": (),
        "qualification": ("T38", "T40", "T43"),
    },
}


def checks(store, entry):
    path = file(store, "T41/" + entry["run"] + "/checks.json")
    require(hash_file(path) == entry["digest"], "engineering evidence changed")
    data = load(path)
    require(data["schema"] == "AQS.T41.Checks.1" and set(data["checks"]) == CHECKS, "missing stage")
    for check in data["checks"].values():
        require(
            type(check["exit_code"]) is int
            and check["exit_code"] == 0
            and check["command"]
            and check["proof"],
            "failed check",
        )
        for name, expected in check["proof"].items():
            require(hash_file(file(path.parent, name)) == expected, "missing check output")
    tests = data["checks"]["unit"]
    require(
        tests["total"] == tests["measured"] + tests["reused"]
        and tests["measured"] > 0
        and tests["uncovered"] == 0,
        "incomplete suite",
    )
    require(data["source"] == entry["source"], "another source snapshot")
    return {
        name: {k: v for k, v in item.items() if k != "command"}
        for name, item in data["checks"].items()
    }


def observations(store, table, pins, markets):
    needed = set().union(*(tasks_for(m) for m in markets))
    tasks = {}
    for task in sorted(needed):
        row = table[task]
        track, _, state, run = row
        observation = {"track": track, "declared": state, "state": state, "run": run}
        if state != "PASS" and task in pins["receipts"]:
            observation.update(state="RECHECK", gap="REVIEWED_STATUS_CHANGED")
        if state == "PASS":
            try:
                if task == "T41":
                    require(run == pins["engineering"]["run"], "wrong verification run")
                    path = file(store, f"{task}/{run}/result.json")
                    pin = pins["receipts"][task]
                    require(hash_file(path) == pin, "verification receipt changed")
                    result = load(path)
                    require(
                        result["market"] == "ALL"
                        and result["source"] == pins["source"]
                        and result["engineering"] == pins["engineering"]["digest"],
                        "inconsistent verification scope",
                    )
                else:
                    pin = pins["receipts"][task]
                observation.update(receipt(store, task, row, pin))
            except (KeyError, ValueError, OSError, TypeError, AttributeError):
                observation["state"] = "RECHECK"
                observation["gap"] = "RECEIPT_OR_ARTIFACT_INVALID"
        tasks[task] = observation
    return tasks


def columns(market, tasks, proof, engineering, trace):
    """A missing market or host must never be copied into another market's result."""
    required = tasks_for(market)
    invalid = [k for k in required if tasks[k]["state"] == "RECHECK"]
    missing = [k for k in required if tasks[k]["state"] != "PASS"]
    engineering_gaps = [k for k in missing if tasks[k]["track"] == "DEV"]
    if not engineering:
        engineering_gaps.append("ENGINEERING_EVIDENCE")
    if not trace:
        engineering_gaps.append("TRACEABILITY")
    if not proof:
        engineering_gaps.append("OFFLINE_REPLAY")
    result = {
        "engineering": {
            "state": "PARTIAL" if engineering_gaps else "LOCAL_PASS",
            "gaps": engineering_gaps,
            "remote_ci": "NOT_RUN",
            "live_services": "NOT_RUN",
            "historical_ci": "FAILED_UNCONFIRMED_CURRENT",
        }
    }
    for name, ids in DEPENDENCIES[market].items():
        gaps = [k for k in ids if k in missing]
        if not ids:
            gaps.append("NO_MARKET_SPECIFIC_OBSERVATION")
        result[name] = {
            "state": "NOT_VERIFIED" if gaps else "EVIDENCE_PRESENT",
            "required": list(ids),
            "gaps": gaps,
        }

    def observed(task):
        entry = tasks.get(task, {})
        if (
            task in tasks_for(market)
            and entry.get("state") == "PASS"
            and entry.get("track") == "REAL"
        ):
            return entry.get("observed", {})
        return {}

    result["exploration"].update(
        prior_real={
            k: observed(k)["rounds"]
            for k in ("T18", "T35", "T40")
            if observed(k).get("rounds") == 2
        },
        offline="REPLAYED" if proof else "NOT_VERIFIED",
        data_scope="SYNTHETIC",
        real_execution="NOT_RUN",
    )
    result["increment"]["gain"] = observed("T28").get("inference", "UNDETERMINED")
    if market == "FUTURES" and observed("T40"):
        result["exploration"]["prior_nonblind_futures"] = observed("T40")
    wall = observed("T35" if market == "STOCK" else "T40").get("wall_ns")
    result["continuity"].update(
        observation="SHORT_LOCAL" if proof else "NOT_RUN",
        real_duration_seconds=wall / 1_000_000_000 if wall else None,
        virtual_seven_days="HISTORICAL_DEV"
        if market == "STOCK" and "T31" not in missing
        else "NOT_VERIFIED",
    )
    result["qualification"].update(granted_by_verifier=0, formal_window="NOT_RUN")
    gaps = [
        {"market": market, "column": col, "item": item}
        for col in COLUMNS
        for item in result[col]["gaps"]
    ]
    listed = {g["item"] for g in gaps}
    gaps.extend(
        {"market": market, "column": "scope", "item": k} for k in missing if k not in listed
    )
    if trace:
        for key, state in trace["blockers"].items():
            if state != "RESOLVED" and (key != "B12" or market == "FUTURES"):
                gaps.append({"market": market, "column": "blockers", "item": key, "state": state})
    return result, gaps, invalid
