"""Two fixed non-blind windows. Decisions at close, next-close fills, independent accounting."""

import json
from dataclasses import asdict

from poc.backtest import exchange_ledger as ledger
from poc.data.exchange_delivery import PAIR, RESEARCH_DAYS, freeze_rb
from poc.data.exchange_history import Archive
from poc.research import t18_comparison as comparison
from poc.research import t18_protocol as p

CASH = 10_000_000
IDS = ("C01", "C02")
PARTS = {"train": 0, "validation": 7, "test": 14}
SNAPSHOT = "e01e9ac691f64ec322abb13c00da78b7e74174537f331c4c12c1ae6b6227c68b"
T37 = "901654276b2f3aee0f2d602f29e364efecf6828367dc6db1d0c7e52d28c3c7fd"
RECEIPT = "artifacts/v33/T37/exchange-261226-0807/result.json"


def freeze(root, local):
    raw = (root / RECEIPT).read_bytes()
    p.require(p.digest(raw) == T37 and json.loads(raw)["state"] == "PASS", "T37")
    base = root / "artifacts/exchange-history"
    blob = (base / "verified" / (SNAPSHOT + ".json")).read_bytes()
    p.require(p.digest(blob) == SNAPSHOT, "snapshot")
    x, source = freeze_rb(Archive(base), local, research=True)
    p.require(p.digest(json.loads(blob)["source"]) == p.digest(source), "source")
    windows(x)
    return x


def windows(x):
    schedule = [(day, cid) for day in RESEARCH_DAYS[1:] for cid in PAIR]
    p.require(len(schedule) == 76 and [(r.day, r.contract) for r in x] == schedule, "scope")
    dates = [r.day.isoformat() for r in x[::2]]
    return [{part: dates[i + j : i + j + 5] for part, j in PARTS.items()} for i in (0, 19)]


def sample(x, n, part):
    p.require(type(n) is int and n in (1, 2) and part in PARTS, "split")
    windows(x)
    i = ((n - 1) * 19 + PARTS[part]) * 2
    return x[i : i + 10]


def pool(x, n):
    def direction(a, b):
        return "UP" if b > a else "DOWN" if b < a else "FLAT"

    rows = []
    train = sample(x, n, "train")
    for j, code in enumerate(IDS):
        series = train[j::2]
        mean = sum(abs(r.close - r.previous) * 10000 // r.previous for r in series) // len(series)
        rows.append(
            {
                "id": code,
                "trend": direction(series[0].previous, series[-1].close),
                "volume": direction(
                    sum(r.volume for r in series[:2]), sum(r.volume for r in series[-2:])
                ),
                "volatility": "LOW" if mean < 30 else "MID" if mean < 80 else "HIGH",
            }
        )
    return rows


def validate(role, d, rows):
    p.require(role in p.ROLES and type(d) is dict, "decision")
    if role == "A00" or "stop" in d:
        return comparison.validate(role, d, rows)
    if role == "A02":
        p.require(
            set(d) == comparison.PAIR | {"style", "mechanism", "prediction", "falsifier"}
            and d["style"] in ("FADE", "FOLLOW"),
            "hypothesis",
        )
        comparison.profile(rows, d)
        for k in ("comparison", "mechanism", "prediction", "falsifier"):
            comparison._explanation(d[k])
    else:
        p.require(
            set(d) == {"threshold_bps", "rationale"}
            and type(d["threshold_bps"]) is int
            and 0 <= d["threshold_bps"] <= 30,
            "execution",
        )
        comparison._explanation(d["rationale"])
    return d


def compile_rule(decisions, rows):
    p.require(set(decisions) == set(p.ROLES), "decisions")
    for role in p.ROLES:
        d = validate(role, decisions[role], comparison.inputs(role, rows, decisions["A00"]))
        p.require("stop" not in d, "refused")
    return {
        "selected": decisions["A00"]["selected"],
        "style": decisions["A02"]["style"],
        "threshold_bps": decisions["A04"]["threshold_bps"],
    }


def targets(days, rule):
    p.require(
        set(rule) == {"selected", "style", "threshold_bps"}
        and rule["selected"] in IDS
        and rule["style"] in ("FOLLOW", "FADE")
        and type(rule["threshold_bps"]) is int
        and 0 <= rule["threshold_bps"] <= 30
        and len(days) == 10,
        "rule",
    )
    chosen = IDS.index(rule["selected"])
    result = []
    # Fixed calendar rule: if near was selected, transition to far on decision 3.
    # No synthetic continuous-price splice. Each signal uses its own settlement.
    for i in range(3):
        r = days[2 * i + (1 if i == 2 else chosen)]
        move = r.close - r.previous
        sign = (1 if move > 0 else -1) * (1 if rule["style"] == "FOLLOW" else -1)
        result.append(
            (r.contract, sign) if abs(move) * 10000 > rule["threshold_bps"] * r.previous else None
        )
    return (*result, None, None)


def revision(x, old, new):
    train = sample(x, 2, "train")
    before, after = (targets(train, r) for r in (old, new))
    return {
        "window": p.digest(windows(x)[1]["train"]),
        "before": p.digest(before),
        "after": p.digest(after),
        "changed": before != after,
    }


def _study(days, rule, book):
    orders = targets(days, rule)
    events = book(days, orders, CASH)
    p.require(
        len(events) == 5
        and events[-1].position is None
        and all(e.available >= 0 and e.equity == e.available + e.margin for e in events),
        "account",
    )
    costs = sum(e.fees + e.slippage for e in events)
    rolls = sum(len(e.legs) == 2 and e.legs[0].contract != e.legs[1].contract for e in events)
    return {
        "ledger": json.loads(json.dumps([asdict(e) for e in events], default=str)),
        "orders": p.digest(orders),
        "fills": sum(len(e.legs) for e in events),
        "long": sum(bool(e.position and e.position[1] == 1) for e in events),
        "short": sum(bool(e.position and e.position[1] == -1) for e in events),
        "rolls": rolls,
        "roll_scenario": "OBSERVED" if rolls else "NOT_RUN",
        "cost_fen": costs,
        "peak_margin_fen": max(e.margin for e in events),
        "net_fen": events[-1].equity - CASH,
    }


def _report(x, n, rule, book):
    control = {**rule, "style": "FOLLOW", "threshold_bps": 0}
    result = {"round": n, "rule": rule, "source": SNAPSHOT, "window": windows(x)[n - 1]}
    for part in PARTS:
        days = sample(x, n, part)
        a, b = (_study(days, r, book) for r in (rule, control))
        delta = a["net_fen"] - b["net_fen"]
        result[part] = {"candidate": a, "fixed": b, "excess_fen": delta, "cash_fen": 0}
    result["digest"] = p.digest(result)
    return result


def evaluate(x, n, rule):
    return _report(x, n, rule, ledger.compare)


def replay(x, n, rule, result):
    # Recompute every leg from immutable bars using the independent Decimal path.
    checked = _report(x, n, rule, ledger.audit)
    p.require(p.canon(checked) == p.canon(result), "independent replay")
    return {"status": "MATCHED", "digest": checked["digest"], "round": n, "snapshot": SNAPSHOT}


def feedback(result):
    row = result["test"]
    info = row["candidate"]
    if not info["fills"]:
        return "NO_FILL"
    if info["net_fen"] < 0:
        return "LOSS"
    return "LEAD" if row["excess_fen"] > 0 else "LAG" if row["excess_fen"] < 0 else "FLAT"
