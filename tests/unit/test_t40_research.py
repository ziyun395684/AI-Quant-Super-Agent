"""No external transport or real history in this suite."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from poc.data.exchange_delivery import PAIR, RESEARCH_DAYS, DeliveryDay
from poc.research import t18_protocol as p
from poc.research import t40_history as h
from poc.research import t40_mission as m


def tape():
    return tuple(
        DeliveryDay(
            day,
            cid,
            3000 + (1 if j else -1) * (21 if i % 2 else -12),
            3000,
            3000,
            1000 + i,
            1700,
            10,
            1,
            *map(Decimal, [".1", ".1", ".0001", ".06", ".06"]),
        )
        for i, day in enumerate(RESEARCH_DAYS[1:])
        for j, cid in enumerate(PAIR)
    )


def rule(pick="C01", style="FOLLOW", threshold=0):
    return {"selected": pick, "style": style, "threshold_bps": threshold}


def answers(pick="C01", style="FOLLOW"):
    alt = "C02" if pick == "C01" else "C01"
    return {
        "A00": {
            "selected": pick,
            "alternative": alt,
            **dict.fromkeys(p.TEXT["A00"].split(), "候选趋势不同"),
        },
        "A02": {
            "selected": pick,
            "comparator": alt,
            "comparison": "二者趋势不同",
            "style": style,
            "mechanism": "价格延续假设",
            "prediction": "优于固定规则",
            "falsifier": "净值低于基准",
        },
        "A04": {"threshold_bps": 0, "rationale": "保留所有非零变化"},
    }


def test_v33_t40_training_is_local_and_distinct():
    x = tape()
    assert h.windows(x)[0]["test"][-1] < h.windows(x)[1]["train"][0]
    other = x[:10] + tuple(replace(row, close=3022) for row in x[10:])
    assert h.pool(x, 1) == h.pool(other, 1)
    assert h.pool(x, 2) != h.pool(other, 2)
    assert h.pool(x, 1)[0]["trend"] != h.pool(x, 1)[1]["trend"]
    for bad in (x[:38] + x[:38], x[2:], x[::-1], x[:1] + x[:1] + x[2:]):
        with pytest.raises(ValueError):
            h.windows(bad)


def test_v33_t40_fill_timing_roll_and_independent_replay():
    x = tape()
    result = h.evaluate(x, 1, rule())
    info = result["test"]["candidate"]
    ledger = info["ledger"]
    assert not ledger[0]["position"] and not ledger[-1]["position"]
    assert ledger[1]["position"] == [PAIR[0], 1] and ledger[1]["margin"] > 0
    assert info["rolls"] == 1 and info["long"] and info["short"]
    assert sum(r["fees"] + r["slippage"] for r in ledger) == info["cost_fen"] > 0
    assert info["net_fen"] == ledger[-1]["equity"] - h.CASH
    assert h.replay(x, 1, rule(), result)["status"] == "MATCHED"
    ledger[2]["fees"] += 1
    with pytest.raises(ValueError):
        h.replay(x, 1, rule(), result)


def test_v33_t40_nonfirst_and_revision_change_real_behavior():
    x = tape()
    r = rule("C02")
    assert h.revision(x, rule(), r)["changed"]
    assert not h.revision(x, r, rule("C02", threshold=1))["changed"]
    info = h.evaluate(x, 2, r)["test"]["candidate"]
    assert info["rolls"] == 0 and info["roll_scenario"] == "NOT_RUN"
    assert {leg["contract"] for day in info["ledger"] for leg in day["legs"]} == {PAIR[1]}
    assert h.compile_rule(answers("C02"), h.pool(x, 2)) == r
    with pytest.raises(ValueError):
        h.evaluate(x, 1, rule("C03"))


def test_v33_t40_outbound_categories_and_stop():
    pool = h.pool(tape(), 1)
    msg = json.loads(m.envelope("A02", pool[::-1], "LOSS", False))
    assert json.loads(msg["messages"][1]["content"]) == {
        "feedback": "LOSS",
        "candidates": pool[::-1],
    }
    assert "股票" not in str(msg) and "RB27" not in str(msg)
    for extra in ({"price": 1}, {"id": "RB2701"}, {"trend": "UP\nreal"}, {"volatility": "RAW"}):
        with pytest.raises(ValueError):
            m.envelope("A00", [{**pool[0], **extra}, pool[1]], "FIRST", False)
    with pytest.raises(ValueError):
        m.envelope("A00", pool, "actual feedback", False)
    refusal = {"stop": "NO_OP", "reason": "比较结果无法解释"}
    assert m.validate("A00", refusal, pool) == refusal
    with pytest.raises(ValueError):
        m.validate("A00", {"stop": "NO_OP"}, pool)
    for bad in (True, -1, 31, 1.5, "10"):
        with pytest.raises(ValueError):
            m.validate("A04", {**answers()["A04"], "threshold_bps": bad}, pool[:1])
    with pytest.raises(ValueError):
        m.validate("A02", answers("C02")["A02"], pool)


class Offline:
    def __init__(self, folder):
        from datetime import UTC, datetime, timedelta
        from types import SimpleNamespace

        self.folder = folder
        self.tape = tape()
        self.window = SimpleNamespace(deadline=datetime.now(UTC) + timedelta(minutes=5))
        self.manifest = {"history": self.history(self.tape)}
        self.approval = p.digest(self.manifest)
        self.data = {}
        self.events = []
        self.station = self
        self.stop = None
        self.same = False

    def history(self, x):
        return {
            "windows": h.windows(x),
            "mission": m.mission().to_dict(),
            "snapshot": "fixture",
            "execution": {"initial_units": 0},
        }

    def save(self, k, v):
        assert k not in self.data
        self.data[k] = p.canon(v)

    def read(self, k):
        return json.loads(self.data[k])

    def decide(self, n, role, rows, feedback, idea):
        m.verify_input(self, n, role, rows, feedback)
        self.events.append((n, role))
        if self.stop == (n, role):
            return {"stop": "NO_OP", "reason": "缺乏足够的差异"}
        result = answers("C01" if n == 1 or self.same else "C02")[role]
        self.save(f"r{n}-{role}", result)
        return result

    def events_for(self, n):
        return [role for i, role in self.events if i == n]

    def check(self):
        pass


def test_v33_t40_graph_durable_resume_and_controlled_replay(tmp_path):
    g = Offline(tmp_path)
    first = m.run_round(g, 1, None)
    assert first["state"] == "EVALUATED" and first["replay"] == "MATCHED"
    assert g.read("paused")["status"] == "PAUSED" and g.read("resumed")["requests"] == 2
    assert first["review_scope"] == "FAILURE_ONLY"
    g.save("round-1", first)
    for bad, feedback in (
        (h.pool(g.tape, 2)[::-1], first["feedback"]),
        (h.pool(g.tape, 2), "FIRST"),
    ):
        with pytest.raises(ValueError):
            m.verify_input(g, 2, "A00", bad, feedback)
    second = m.run_round(g, 2, first)
    assert second["state"] == "EVALUATED" and second["previous"] == p.digest(first)
    assert len(g.events) == 6 and second["revision"]["changed"]
    assert m.audit(g, 2, second)["status"] == "MATCHED"
    assert len(g.events) == 6
    g.data["r2-A05"] = g.data["r1-A05"]
    with pytest.raises(ValueError):
        m.audit(g, 2, second)


def test_v33_t40_inert_and_refusal_archive_without_trial(tmp_path):
    g = Offline(tmp_path)
    first = m.run_round(g, 1, None)
    g.save("round-1", first)
    g.same = True
    row = m.run_round(g, 2, first)
    assert row["state"] == "INERT_REVISION" and "r2-start" not in g.data
    other = tmp_path / "refusal"
    other.mkdir()
    g = Offline(other)
    g.stop = (1, "A02")
    row = m.run_round(g, 1, None)
    assert row["state"] == "NO_OP" and row["stopped_by"] == "A02" and len(g.events) == 2
    assert g.read("r1-archive")["reason"] == row["reason"] and "r1-frozen" not in g.data


def test_v33_t40_gateway_unknown_no_retry_and_exact_scope(tmp_path):
    from types import SimpleNamespace

    from scripts import t40_futures as host

    station = Offline(tmp_path)
    station.verify_input = lambda *args: m.verify_input(station, *args)
    station.scopes = (
        ("global_daily", "day"),
        ("global_monthly", "month"),
        ("project", m.ID),
        ("task", "T40"),
    )
    g = m.FuturesGateway.__new__(m.FuturesGateway)
    g.station = station
    g.graph = SimpleNamespace(require_dispatch=lambda *args, **kwargs: None)
    g.manifest = station.manifest
    g.approval = station.approval
    g.owner = "synthetic-owner"
    g.target = SimpleNamespace(endpoint="flash")
    g.fence = 1
    g.rates = SimpleNamespace(version="v1")
    g.next = 0
    pool = h.pool(station.tape, 1)
    g.slot = 1, "A00", 1, pool, "FIRST"
    req, raw = g._expected()
    assert req.stage == "futures" and req.purpose == "anonymous-futures-study"
    assert req.message_digest == p.digest(raw) and req.mission == m.ID
    assert host.FuturesHost.gateway_type is m.FuturesGateway
    visits = []

    def fail():
        visits.append(g.slot)
        raise ValueError("unsettled")

    g._one = fail
    with pytest.raises(ValueError, match="unsettled"):
        g.decide(1, "A00", pool, "FIRST", None)
    assert len(visits) == 1 and g.next == 0
    with pytest.raises(ValueError):
        host.isolation(tmp_path, "../unrelated")


@pytest.mark.parametrize(
    "case", ["normal", "no_op", "inert", "stop_replay", "stop_round", "stop_result", "unknown"]
)
def test_v33_t40_measured_graph_offline(case, tmp_path, monkeypatch):
    import json
    import sqlite3
    from contextlib import contextmanager
    from datetime import timedelta
    from types import SimpleNamespace

    import pytest

    from poc.model_gateway import t18_gateway as base
    from poc.model_gateway.flash_billing import FlashRates
    from poc.model_gateway.x02_execution_review import ReviewWindow
    from scripts import t18_stock as host
    from scripts import t40_futures as live

    meta = Offline(tmp_path).history(tape())
    owner = "d" * 32
    now = host.now()
    rates = FlashRates("test", 2, 100, 400)
    window = ReviewWindow(
        now, now + timedelta(minutes=5), now + timedelta(hours=1), 500, rates, True
    )
    manifest = {
        "owner": base.p.digest(owner),
        "history": meta,
        "host": "test",
        "origin": "bound",
        "prior": "test",
        "account_version": 1,
        "review": "test",
        "max_fen": 25,
        "peer": "example",
        "start": now.isoformat(),
    }
    files = {"plan": manifest}

    def save(self, name, obj):
        if name in files:
            raise FileExistsError
        files[name] = json.loads(json.dumps(obj, allow_nan=False))

    @contextmanager
    def reader(path, tables):
        db = sqlite3.connect(path)
        try:
            yield db
        finally:
            db.close()

    lib = host.Library(tmp_path / "library.sqlite3")
    with lib.transaction() as db:
        db.execute(
            "INSERT INTO personal_model_access VALUES(?,1,500,'bound','INSTALLED','pin',NULL,0)",
            (owner,),
        )
    cls = live.FuturesHost

    def local(self):
        self.tape = tape()
        return self.history(self.tape)

    monkeypatch.setattr(cls, "_history", local)
    monkeypatch.setattr(cls, "history", Offline.history)
    target = SimpleNamespace(endpoint="test", model=base.p.MODEL, verify_config=lambda *_: None)
    monkeypatch.setattr(cls, "_prepare", lambda *_: (manifest, None, target, window, {}))
    monkeypatch.setattr(cls, "_review", lambda *_: "test")
    monkeypatch.setattr(cls, "_sources", lambda *_: "test")
    monkeypatch.setattr(cls, "data_root", tmp_path)
    monkeypatch.setattr(cls, "save", save)
    monkeypatch.setattr(cls, "read", lambda _, k: files[k])
    monkeypatch.setattr(host, "prior", lambda: "test")
    monkeypatch.setattr(host, "installed", lambda *_: True)
    monkeypatch.setattr(host.t18_access, "can_inspect", lambda *_: True)
    monkeypatch.setattr(host.access, "_origin", lambda *_: "bound")
    monkeypatch.setattr(host.op, "_memory", lambda: 3000000)
    monkeypatch.setattr(host.op, "tariff", lambda *_: window)
    monkeypatch.setattr(host.op.ws, "_reader", reader)
    monkeypatch.setattr(base, "open_channel", lambda *_: pytest.fail("offline"))
    calls = []

    def exchange(self, req, raw):
        self._permission(req, raw)
        calls.append(req.intent_key)
        assert req.stage == "futures"
        if case == "unknown":
            raise TimeoutError
        decisions = answers("C02" if req.round_id == "r2" and case != "inert" else "C01", "FADE")
        if case == "no_op":
            decisions["A00"] = {"stop": "NO_OP", "reason": "没有可比较的候选"}
        msg = {"role": "assistant", "content": json.dumps(decisions[req.role])}
        usage = {
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 300,
            "prompt_tokens": 300,
            "completion_tokens": 20,
            "total_tokens": 320,
        }
        self.reply = {
            "id": req.intent_key,
            "object": "chat.completion",
            "model": base.p.MODEL,
            "choices": [{"finish_reason": "stop", "message": msg}],
            "usage": usage,
        }
        self.facts = rates.estimate(usage)
        data = base.p.canon(self.reply)
        self.save(req.intent_key + "-reply", {"raw": data.hex()})
        return base.EstimatedReceipt(1, 300, 20, base.p.digest(data))

    monkeypatch.setattr(cls.gateway_type, "_exchange", exchange)
    op = cls(tmp_path, owner, tmp_path, base.p.digest(manifest))

    if case.startswith("stop_"):

        def stop(self, name, obj):
            save(self, name, obj)
            if (name, case) in {("round-2", "stop_round"), ("result", "stop_result")}:
                (tmp_path / "STOP").touch()

        orig = m.audit

        def trip(g, n, context):
            checked = orig(g, n, context)
            if case == "stop_replay" and n == 2:
                (tmp_path / "STOP").touch()
            return checked

        monkeypatch.setattr(cls, "save", stop)
        monkeypatch.setattr(m, "audit", trip)
        with pytest.raises(ValueError):
            op.run()
        assert (tmp_path / "STOP").exists() and len(calls) == 6
        assert "timing" not in files and not files["terminal"]["complete"]
        if case == "stop_replay":
            assert "r2-failure-check" not in files and "r2-audit" not in files
    elif case == "unknown":
        with pytest.raises(ValueError):
            op.run()
        assert len(calls) == 1 and not files["terminal"]["complete"]
        assert files["terminal"]["events"][0]["state"] == "UNKNOWN"
        with sqlite3.connect(tmp_path / "authority.sqlite3") as db:
            holds = db.execute("SELECT reserved_cents FROM aqs_budget_accounts").fetchall()
        assert len(holds) == 4 and all(row[0] > 0 for row in holds)
    else:
        assert op.run() == (case == "normal")
        assert len(calls) == (1 if case == "no_op" else 6)
        assert (
            files["terminal"]["state"]
            == {"normal": "EVALUATED", "no_op": "NO_OP", "inert": "INERT_REVISION"}[case]
        )
    assert files["terminal"]["control"] == "STOPPED" and files["terminal"]["audit"]
