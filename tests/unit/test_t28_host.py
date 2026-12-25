import json
from datetime import UTC, datetime, timedelta

import pytest


@pytest.fixture
def protocol():
    from poc.research import t28_protocol

    return t28_protocol


def bars(n=252):
    from decimal import Decimal
    from types import SimpleNamespace

    current = datetime(2020, 1, 1, 7, tzinfo=UTC)
    return [
        SimpleNamespace(
            event_time=current + timedelta(days=i),
            available_at=current + timedelta(days=i),
            close=Decimal(2000 + i % 13) / 100,
            instrument="300534",
        )
        for i in range(n)
    ]


def test_plan_has_no_pilot_lookahead_or_reuse(protocol):
    source = bars()
    plan, trains = protocol.study(source)
    assert len(plan.study.days) == 201 and plan.study.days[0] == source[51].event_time
    assert len(trains) == 25 and len(set(trains)) == 25
    assert trains[("pilot", 0, "C")] == tuple(2000 + i % 13 for i in range(20))
    assert trains[("main", 0, "D")] == plan.study.prices[:20]
    assert trains[("main", 0, "C")] == trains[("permutation", 0, "C")]
    assert all(len(t) == 20 for t in trains.values())
    for bad in [source[:-1], source[::-1], [*source[:2], source[1], *source[3:]]]:
        with pytest.raises(ValueError):
            protocol.study(bad)
    source[70].available_at += timedelta(days=1)
    with pytest.raises(ValueError):
        protocol.study(source)


def test_anonymous_categories_only(protocol):
    train = tuple(2000 + i * 13 for i in range(20))
    body = json.loads(protocol.envelope(train))
    assert body["model"] == "deepseek-flash" and not body["stream"]
    data = json.loads(body["messages"][1]["content"])
    assert set(data) == {"candidates"} and len(data["candidates"]) == 4
    for row in data["candidates"]:
        assert set(row) == {"id", "frequency", "direction", "dispersion"}
        assert row["id"] in protocol.IDS
        assert set(row.values()) - {row["id"]} <= {"LOW", "MID", "HIGH", "UP", "FLAT", "DOWN"}
    for bad in (train + (1,), train[:-1], ("xx",) * 20, (False,) * 20, (0,) * 20):
        with pytest.raises(ValueError):
            protocol.envelope(bad)


def test_rank_order_and_refusal(protocol):
    assert protocol.ranking({"order": ["C03", "C04", "C02", "C01"]}) == [100, 150, 50, 0]
    for bad in (
        {"order": ["C01"] * 4},
        {"order": ["C01", "C02", "C03", "C05"]},
        {"stop": "NO_OP", "reason": "不适用"},
        {"order": list(protocol.IDS), "other": 1},
        {"order": list(protocol.IDS), "stop": "NO_OP"},
        {"order": [1, 2, 3, 4]},
    ):
        with pytest.raises(ValueError):
            protocol.ranking(bad)


def test_approval_bound_and_slot_identity(protocol):
    from scripts import t28_research as live

    assert live.CALLS == 25 and live.CAP < 500
    _, trains = protocol.study(bars())
    from types import SimpleNamespace

    from poc.model_gateway.t28_gateway import PairedGateway

    gateway = object.__new__(PairedGateway)
    gateway.station = SimpleNamespace(trains=trains)
    gateway.next = 0
    train = trains["pilot", 0, "C"]
    for lane, block, arm, t, h in (
        ("main", 0, "C", train, ()),
        ("pilot", 0, "C", train[::-1], ()),
        ("pilot", 0, "C", train, ("raw",)),
        ("pilot", False, "C", train, ()),
    ):
        with pytest.raises(ValueError):
            gateway.choose(lane, block, arm, t, h, replay=False)


def test_budget_batch_does_not_reset_between_tasks(monkeypatch):
    from contextlib import nullcontext

    from scripts import stock_research_host as host

    assert host.LIMIT == 500
    monkeypatch.setattr(host.op.ws, "_reader", lambda *_: nullcontext("db"))
    monkeypatch.setattr(host.access, "_review_remaining", lambda *args: 24)
    from pathlib import Path

    with pytest.raises(ValueError):
        host.ceiling(Path("."), "owner", object(), 25)
    assert host.ceiling(Path("."), "owner", object(), 24) == 24


def test_paid_rank_replay_never_dispatches(protocol):
    from types import SimpleNamespace

    from poc.model_gateway import t28_gateway as g
    from poc.model_gateway.flash_billing import FlashRates
    from poc.research import t18_protocol as p

    _, trains = protocol.study(bars())
    gate = object.__new__(g.PairedGateway)
    archive = {}
    rate = FlashRates("fixture", 2, 100, 400)
    gate.station = SimpleNamespace(
        trains=trains, read=archive.__getitem__, save=archive.__setitem__
    )
    gate.next = 0
    gate.events = []
    gate.rates = rate
    gate.check = lambda: None
    key = "a" * 64
    train = trains["pilot", 0, "C"]
    msg = {"order": list(protocol.IDS)}
    usage = {
        "prompt_tokens": 200,
        "completion_tokens": 30,
        "total_tokens": 230,
        "prompt_cache_hit_tokens": 0,
        "prompt_cache_miss_tokens": 200,
    }
    data = {
        "model": p.MODEL,
        "object": "chat.completion",
        "id": "paid1",
        "usage": usage,
        "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(msg)}}
        ],
    }

    def dispatch():
        reply = p.canon(data)
        wire = protocol.envelope(train)
        e = {
            "role": "A04",
            "round": 1,
            "attempt": 1,
            "provider_digest": p.digest(data["id"]),
            "sent_digest": p.digest(wire),
            "reply_digest": p.digest(reply),
            "intent": key,
            "state": "SETTLED",
            "diagnostic": "RECORDED",
            **rate.estimate(usage),
        }
        archive[key + "-event"] = e
        archive[key + "-reply"] = {"raw": reply.hex()}
        archive[key + "-request"] = {"wire": wire.decode()}
        gate.events.append(e)
        return data

    gate._one = dispatch
    args = ("pilot", 0, "C", train, ())
    actual = gate.choose(*args, replay=False)
    gate._one = lambda: pytest.fail("unexpected dispatch")
    assert actual == gate.choose(*args, replay=True)
    with pytest.raises(ValueError):
        gate.choose(*args, replay=False)
    archive[key + "-reply"] = {"raw": "00"}
    with pytest.raises(ValueError):
        gate.choose(*args, replay=True)


def test_t28_complete_metered_host_offline(protocol, tmp_path, monkeypatch):
    import sqlite3
    from contextlib import contextmanager
    from types import SimpleNamespace

    from poc.model_gateway import t18_gateway as base
    from poc.model_gateway.flash_billing import FlashRates
    from poc.model_gateway.x02_execution_review import ReviewWindow
    from scripts import t18_stock as host
    from scripts import t28_research as live

    plan, trains = protocol.study(bars())
    meta = {
        "snapshot": "fixture",
        "execution": {"holding": 2},
        "wire": [base.p.digest(protocol.envelope(v)) for v in trains.values()],
    }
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
    cls = live.PairedHost
    target = SimpleNamespace(endpoint="test", model=base.p.MODEL, verify_config=lambda *_: None)
    monkeypatch.setattr(cls, "_prepare", lambda *_: (manifest, None, target, window, {}))
    monkeypatch.setattr(cls, "_review", lambda *_: "test")
    monkeypatch.setattr(cls, "_sources", lambda *_: "test")
    monkeypatch.setattr(cls, "_history", lambda *_: meta)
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
        msg = {"role": "assistant", "content": json.dumps({"order": list(protocol.IDS)})}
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
    op.plan, op.trains = plan, trains
    assert op.run()
    assert len(calls) == len(set(calls)) == 25
    assert files["terminal"]["control"] == "STOPPED" and files["terminal"]["complete"]
    assert all(row["used_cents"] == 25 for row in files["terminal"]["budgets"])
    with lib.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM model_usage WHERE task='T28'").fetchone()[0] == 25
    with pytest.raises(FileExistsError):
        op.run()
