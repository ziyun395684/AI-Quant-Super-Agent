"""Offline guardrails of local two-round stock research."""

import json

import pytest

from poc.research import t18_protocol as p

POOL = [
    {"id": "C01", "trend": "UP", "volume": "FLAT", "volatility": "HIGH"},
    {"id": "C02", "trend": "DOWN", "volume": "UP", "volatility": "LOW"},
]
PICK = {
    "selected": "C02",
    "alternative": "C01",
    "question": "能否延续",
    "reason": "量能区分",
    "reject_reason": "波动影响",
    "change": "重新观察",
}
CLOSE = ["field", "close"]
IDEA = {
    "mechanism": "市场摩擦导致交易参与度上升",
    "alternative": "普遍交易活跃",
    "prediction": "扣费净值高于基准",
    "falsifier": "扣费后不超过同期基准时拒绝",
    "negative_control": "将信号向后错开一天",
    "holding": 5,
    "signal": ["gt", CLOSE, ["mean", CLOSE, 4]],
}
RULE = {
    "confirmation": ["gt", ["field", "volume_lots"], ["lag", ["field", "volume_lots"], 1]],
    "exit": ["lt", CLOSE, ["lag", CLOSE, 1]],
    "weight_bps": 2500,
    "rationale": "成交变化与收盘价格交叉核查",
}


COMPARISON = {
    "selected": "C02",
    "comparator": "C01",
    "comparison": "与全池另一候选比较趋势和波动分档",
}
QUIT = {"stop": "NO_OP", "reason": "匿名分档无法区分两种相反解释", **COMPARISON}


def test_v33_t18_only_categorical_and_no_echo():
    two = p.envelope("A00", POOL, "LOSS")
    assert b"C02" in two and b"LOSS" in two
    assert p.validate("A00", PICK, POOL) == PICK
    assert p.validate("A02", IDEA, POOL[1:]) == IDEA
    assert p.validate("A04", RULE, POOL[1:], idea=IDEA) == RULE
    h, s = p.compile_proposal(IDEA, RULE)
    assert s["sizing"]["value"] == 2500 and s["max_holding_sessions"] == h["holding"] == 5
    assert s["entry"][0] == "and" and IDEA["signal"] in s["entry"]
    assert p.envelope("A04", POOL[1:], "LOSS") != p.envelope("A02", POOL[1:], "LOSS")


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "600000"},
        {"symbol": "600000"},
        {"day": "2024-01-01"},
        {"trend": "UP 12.25"},
        {"volume": 23},
        {"close": 1},
        {"volatility": "LOW\n"},
    ],
)
def test_v33_t18_no_unapproved_data(bad):
    with pytest.raises(ValueError):
        p.envelope("A00", [{**POOL[0], **bad}, POOL[1]], "FIRST")


def test_v33_t18_refuse_other_data():
    for args in (
        ("A00", POOL, "price=13"),
        ("A22", POOL, "FIRST"),
        ("A04", POOL, "LOSS"),
        ("A00", POOL + POOL, "FIRST"),
    ):
        with pytest.raises(ValueError):
            p.envelope(*args)
    for patch in ({"selected": "C03"}, {"alternative": "C02"}, {"url": "override"}):
        with pytest.raises(ValueError):
            p.validate("A00", {**PICK, **patch}, POOL)
    for patch in (
        {"holding": True},
        {"signal": ["field", "unknown"]},
        {"signal": ["eval", "forbidden"]},
    ):
        with pytest.raises(ValueError):
            p.validate("A02", {**IDEA, **patch}, POOL[1:])
    for patch in ({"weight_bps": False}, {"weight_bps": 10100}, {"exit": ["int", True]}):
        with pytest.raises(ValueError):
            p.validate("A04", {**RULE, **patch}, POOL[1:], idea=IDEA)


def test_v33_t18_windows_and_feedback():
    from poc.research.t18_mission import feedback, mission, verify_windows

    win = [
        {
            "train_start": "2020-01-01",
            "train_end": "2020-06-05",
            "test_start": "2020-06-06",
            "test_end": "2020-09-20",
        },
        {
            "train_start": "2021-01-01",
            "train_end": "2021-06-05",
            "test_start": "2021-06-06",
            "test_end": "2021-09-20",
        },
    ]
    verify_windows(win)
    with pytest.raises(ValueError):
        verify_windows(win[::-1])
    with pytest.raises(ValueError):
        verify_windows([win[0]] * 2)
    assert mission(37).limits.rounds == 2 and not mission(37).allow_live_orders
    base = {"trades": [1], "return_bps": -12, "benchmark_bps": -50}
    assert feedback(base) == "LOSS" and feedback({**base, "trades": []}) == "NO_FILL"
    assert feedback({**base, "return_bps": 1, "benchmark_bps": 10}) == "LAG"
    assert feedback({**base, "return_bps": 15, "benchmark_bps": 10}) == "LEAD"


def test_v33_t18_lab_never_starts_live_and_no_injected_callback():
    from poc.research.mission_service import MissionService, MissionServiceError
    from poc.research.t18_mission import mission

    with pytest.raises((PermissionError, MissionServiceError)):
        MissionService((), pipeline="AUTONOMOUS_V2").start(mission(37))
    with pytest.raises(MissionServiceError):
        MissionService((), pipeline="AUTONOMOUS_V2", stock_experiment=object())


def test_v33_t18_parse_no_dup_or_tools():
    from poc.model_gateway.t18_gateway import decode, parse_reply

    for raw in ('{"x":0,"x":1}', '{"x":NaN}', "[]"):
        with pytest.raises(ValueError):
            decode(raw)
    for change in ({"model": "unknown"}, {"choices": []}, {"id": None}):
        with pytest.raises(ValueError):
            parse_reply(
                json.dumps({"model": p.MODEL, "id": "test", "choices": [{}], **change}).encode()
            )


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "unknown",
        "inert",
        "no_op",
        "a02_no_op",
        "unexplained",
        "repair",
        "cancel",
        "blocked",
        "malformed",
        "compact",
    ],
)
def test_v33_t18_offline_host(tmp_path, monkeypatch, case):
    """Entirely synthetic account & stock export, no connections or desktop access."""
    import sqlite3
    from contextlib import contextmanager
    from datetime import timedelta
    from types import SimpleNamespace

    from poc.model_gateway import t18_gateway as gateway
    from poc.model_gateway.flash_billing import FlashRates
    from poc.model_gateway.x02_execution_review import ReviewWindow
    from scripts import t18_stock as live
    from unit import test_t18_history as sample

    owner = "a" * 32
    for code in ("000001", "600002"):
        sample._export(tmp_path, code, jumps={i: 1100 if i % 3 == 0 else 1000 for i in range(361)})
    sample._pin(tmp_path, monkeypatch)
    plan = sample.history.prepare(tmp_path)
    rates = FlashRates("lab", 2, 100, 400)
    now = live.now()
    win = ReviewWindow(now, now + timedelta(minutes=5), now + timedelta(hours=1), 500, rates, True)
    base = {
        "history": plan,
        "spec": live.mission(2).to_dict(),
        "host": live.sources(),
        "origin": "bound",
        "peer": "example",
        "start": now.isoformat(),
        "account_version": 1,
        "max_fen": 36,
        "review": "test",
        "prior": "test",
    }
    files = {"plan": json.loads(json.dumps(base))}

    def save(self, name, obj):
        if name in files:
            raise FileExistsError(name)
        files[name] = json.loads(json.dumps(obj, allow_nan=False))

    def read(self, name):
        return files[name]

    @contextmanager
    def reader(path, tables):
        assert path.parent == tmp_path
        db = sqlite3.connect(path)
        try:
            yield db
        finally:
            db.close()

    lib = live.Library(tmp_path / "library.sqlite3")
    with lib.transaction() as db:
        db.execute(
            "INSERT INTO personal_model_access VALUES(?,1,500,'bound','INSTALLED','pin',NULL,0)",
            (owner,),
        )
    target = SimpleNamespace(endpoint="test", model=p.MODEL, verify_config=lambda *_: None)
    monkeypatch.setattr(live, "build_plan", lambda *_: (base, None, target, win, {}))
    monkeypatch.setattr(live, "review", lambda: "test")
    monkeypatch.setattr(live, "prior", lambda: "test")
    monkeypatch.setattr(live, "installed", lambda *_: True)
    monkeypatch.setattr(live.t18_access, "can_inspect", lambda *_: True)
    monkeypatch.setattr(live.access, "_origin", lambda *_: "bound")
    monkeypatch.setattr(live.op, "_memory", lambda: 3000000)
    monkeypatch.setattr(live.op, "tariff", lambda *_: win)
    monkeypatch.setattr(live.op.ws, "_reader", reader)
    monkeypatch.setattr(live, "DATA", tmp_path)
    monkeypatch.setattr(live.Station, "data_root", tmp_path)
    monkeypatch.setattr(live.Station, "save", save)
    monkeypatch.setattr(live.Station, "read", read)
    monkeypatch.setattr(gateway, "open_channel", lambda *_: pytest.fail("offline"))
    attempts = []

    def exchange(self, req, raw):
        attempts.append(req)
        if case == "unknown":
            raise OSError
        self._permission(req, raw)
        pick = PICK if case != "no_op" else {"stop": "NO_OP", "reason": "没有可比较的候选"}
        message_input = json.loads(json.loads(raw)["messages"][1]["content"])
        assert [r["id"] for r in message_input["candidates"]] == {
            "A00": ["C01", "C02"],
            "A02": ["C02", "C01"],
            "A04": ["C02"],
        }[req.role]
        if case == "repair" and len(attempts) == 1:
            pick = {"extra": 1}
        signal = "lt" if req.round_id == "r2" and case != "inert" else "gt"
        decisions = {
            "A00": pick,
            "A02": {**IDEA, **COMPARISON, "signal": [signal, CLOSE, ["mean", CLOSE, 4]]},
            "A04": {**RULE, "confirmation": ["ge", CLOSE, ["field", "open"]]},
        }
        if case in ("a02_no_op", "unexplained"):
            decisions["A02"] = QUIT if case == "a02_no_op" else {"stop": "NO_OP"}
        if case == "compact":
            decisions["A02"]["signal"] = signal + "(close,mean(close,4))"
            decisions["A04"].update(confirmation="ge(close,open)", exit="lt(close,lag(close,1))")
        message = {"role": "assistant", "content": json.dumps(decisions[req.role])}
        if case == "malformed" and req.role == "A02":
            message["content"] = (
                json.dumps(COMPARISON)
                if req.attempt == 1
                else '{"signal":["and",["gt",["close",["mean",["close",5]]]}'
            )

        self.reply = {
            "id": req.intent_key,
            "choices": [{"finish_reason": "stop", "message": message}],
        }
        self.facts = rates.estimate(
            {
                "prompt_cache_hit_tokens": 0,
                "prompt_cache_miss_tokens": 100,
                "prompt_tokens": 100,
                "completion_tokens": 10,
                "total_tokens": 110,
            }
        )
        return gateway.EstimatedReceipt(1, 100, 10, p.digest(self.reply))

    monkeypatch.setattr(gateway.Gateway, "_exchange", exchange)
    if case == "blocked":
        with pytest.raises(ValueError):
            live.Station(tmp_path, owner, tmp_path, "bad")
        return
    host = live.Station(tmp_path, owner, tmp_path, p.digest(base))
    if case == "cancel":
        (tmp_path / "STOP").touch()
    if case in ("unknown", "cancel"):
        with pytest.raises(ValueError):
            host.run()
        assert len(attempts) == int(case == "unknown")
        if attempts:
            assert files["terminal"]["events"][0]["state"] == "UNKNOWN"
    else:
        assert host.run() == (case in ("ok", "repair", "compact"))
        assert (
            len(attempts)
            == {
                "ok": 6,
                "inert": 6,
                "repair": 7,
                "no_op": 1,
                "a02_no_op": 2,
                "unexplained": 2,
                "malformed": 3,
                "compact": 6,
            }[case]
        )
        if case == "malformed":
            assert files["terminal"]["state"] == files["round-1"]["state"] == "INVALID_ROLE_JSON"
            assert files["round-1"]["stopped_by"] == "A02" and "r1-A04" not in files
            assert files["round-1"]["stop_reason"] is None and "r2-opportunities" not in files
        if case == "unexplained":
            assert files["round-1"]["state"] == "INCOMPLETE_NO_OP" and "r1-A04" not in files
        if case == "a02_no_op":
            assert [e.role for e in attempts] == ["A00", "A02"]
            assert files["round-1"]["state"] == "NO_OP"
            assert files["round-1"]["decisions"] == {"A00": PICK, "A02": QUIT}
            assert files["round-1"]["stop_reason"] == QUIT["reason"]
            assert not {
                "r1-frozen",
                "r1-A04",
                "r1-A05",
                "r2-opportunities",
                "round-2",
            }.intersection(files)
            assert all(b["used_cents"] == 2 for b in files["terminal"]["budgets"])
            with pytest.raises(FileExistsError):
                host.run()
        if case == "inert":
            assert "r2-A05" not in files
        if case == "no_op":
            assert "r1-A05" not in files
        if case in ("ok", "repair", "compact"):
            assert files["r2-revision"]["changed"]
            assert files["round-2"]["previous"] == p.digest(files["round-1"])
            assert files["round-2"]["received"] == files["round-1"]["feedback"]
            assert files["r1-A05"]["symbol"] == "600002"
            assert all(b["used_cents"] == len(attempts) for b in files["terminal"]["budgets"])
            with pytest.raises(FileExistsError):
                host.run()
    assert files["terminal"]["control"] == "STOPPED" and files["terminal"]["audit"]


def test_v33_t18_stop_does_not_need_budget_or_free_memory(monkeypatch, tmp_path):
    from scripts import t18_stock as live

    folder = tmp_path / live.ID
    folder.mkdir()
    monkeypatch.setattr(live.sys, "argv", ["t18_stock.py", "stop"])
    monkeypatch.setattr(live.op, "_read_home", lambda: tmp_path / "workspace")
    monkeypatch.setattr(live.op.ws, "_root", lambda path: path)
    monkeypatch.setattr(live.op, "_memory", lambda: pytest.fail("low memory"))
    assert live.main() and (folder / "STOP").exists()


def test_v33_t18_full_comparison_and_no_copy():
    from poc.research import t18_comparison as c

    pool = POOL + [{"id": "C03", "trend": "UP", "volume": "DOWN", "volatility": "MID"}]
    ranked = c.inputs("A02", pool, PICK)
    assert ranked == [pool[1], pool[0], pool[2]]
    assert c.inputs("A04", pool, PICK) == [pool[1]]
    for repair in (False, True):
        body = json.loads(c.envelope("A02", ranked, "LOSS", repair))
        assert json.loads(body["messages"][1]["content"]) == {
            "feedback": "LOSS",
            "candidates": ranked,
        }
        assert PICK["reason"] not in str(body) and PICK["question"] not in str(body)
    assert c.validate("A02", {**IDEA, **COMPARISON}, ranked)["selected"] == "C02"
    assert c.validate("A02", QUIT, ranked) == QUIT
    for bad in (POOL[1:], [*pool, pool[0]], [{**pool[0], "date": "2025-01-02"}, pool[1]]):
        with pytest.raises(ValueError):
            c.envelope("A02", bad, "FIRST")
    for extra in (
        {"selected": "C01"},
        {"comparator": "C02"},
        {"comparator": "C77"},
        {"comparison": ""},
    ):
        with pytest.raises(ValueError):
            c.validate("A02", {**IDEA, **COMPARISON, **extra}, ranked)
    for invalid in (
        {"stop": "NO_OP"},
        {**QUIT, "reason": " "},
        {**QUIT, "reason": True},
        {**QUIT, "signal": CLOSE},
        {**QUIT, "comparison": " "},
        {**QUIT, "comparator": "C02"},
    ):
        with pytest.raises(ValueError):
            c.validate("A02", invalid, ranked)


def test_v33_t18_cumulative_budget():
    from poc.research import t18_mission as m
    from scripts import t18_stock as launcher

    assert (
        500 - m.FIRST_BOUND == 494
        and 500 - m.SECOND_BOUND == 485
        and m.CAP == 473
        and m.mission(32).limits.cost_minor + m.PREVIOUS_BOUND == 500
    )
    assert launcher.ID != "t18-stock-261225-2150"
    previous = {
        "approval": "proof",
        "control": "STOPPED",
        "state": "NO_OP",
        "complete": False,
        "audit": True,
        "events": [
            {
                "round": 1,
                "role": role,
                "attempt": 1,
                "state": "SETTLED",
                "bound_fen": 3,
                "budget_minor": 1,
                "estimated_micro_fen": cost,
                "diagnostic": "RECORDED",
            }
            for role, cost in zip(("A00", "A02"), (140800, 44500), strict=True)
        ],
    }
    assert launcher.check_previous(previous, "proof") == 185300
    for wrong in (
        {"complete": True},
        {"control": "RUNNING"},
        {"approval": "wrong"},
        {"state": "FAILED"},
        {"events": [{**previous["events"][0], "state": "UNKNOWN"}, previous["events"][1]]},
        {"events": [*previous["events"], previous["events"][1]]},
    ):
        with pytest.raises(ValueError):
            launcher.check_previous({**previous, **wrong}, "proof")


@pytest.mark.parametrize(
    "finish,message",
    [
        ("length", {"content": json.dumps(QUIT)}),
        ("content_filter", {"content": "{}"}),
        ("stop", {"content": '{"stop":"NO_OP"'}),
        ("stop", {"content": '{"stop":"NO_OP","reason":"x","reason":"y"}'}),
        ("stop", {"content": "{}", "refusal": "no"}),
        ("stop", {"content": '{"status":"NO_OP"}'}),
    ],
)
def test_v33_t18_no_retry_on_unparseable_or_filtered(monkeypatch, finish, message):
    from types import SimpleNamespace

    from poc.model_gateway.t18_gateway import Gateway

    instance = object.__new__(Gateway)
    instance.manifest = {}
    instance.next = 1
    instance.station = SimpleNamespace(verify_input=lambda *_: None)
    calls = []

    def one():
        calls.append(1)
        return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", **message}}]}

    monkeypatch.setattr(instance, "_one", one)
    monkeypatch.setattr(instance, "save", lambda *_: None)
    out = instance.decide(1, "A02", POOL[::-1], "FIRST", None)
    assert out["stop"] == "INCOMPLETE_NO_OP" and len(calls) == 1


def test_v33_t18_compact_preserves_exact_signal():
    from poc.research import t18_comparison as c

    raw = {
        **IDEA,
        **COMPARISON,
        "signal": "and(gt(close,mean(close,5)), gt(volume_lots,mean(volume_lots,5)))",
    }
    expected = [
        "and",
        ["gt", CLOSE, ["mean", CLOSE, 5]],
        ["gt", ["field", "volume_lots"], ["mean", ["field", "volume_lots"], 5]],
    ]
    assert c.validate("A02", raw, POOL[::-1])["signal"] == expected
    assert isinstance(raw["signal"], str)
    assert (
        "comparator"
        in json.loads(c.envelope("A02", POOL[::-1], "LOSS", True))["messages"][0]["content"]
    )


@pytest.mark.parametrize(
    "bad",
    [
        "gt(close, mean(close, 0))",
        "gt(close,lag(close,-1))",
        "gt(close,mean(close,16))",
        "gt(close,volume_lots)",
        "gt(close,close) trailing",
        "gt(open,close",
        "gt(close,unknown)",
        "ge(low,max(low,5),close)",
        "gt(close, 1)",
        "gt(close,open);print(1)",
        "gt(close,mean(" * 50,
    ],
)
def test_v33_t18_compact_rejects_invalid(bad):
    from poc.research import t18_comparison as c

    with pytest.raises(ValueError):
        c.validate("A02", {**IDEA, **COMPARISON, "signal": bad}, POOL[::-1])


@pytest.mark.parametrize("raw", [r'{"reason":"\ud800"}', r'{"holding":1e9999}'])
def test_v33_t18_unsafe_values_stop_and_archive(monkeypatch, raw):
    from types import SimpleNamespace

    from poc.model_gateway.t18_gateway import Gateway

    instance = object.__new__(Gateway)
    instance.manifest = {}
    instance.next = 1
    instance.station = SimpleNamespace(verify_input=lambda *_: None)
    attempts = []
    saved = []

    def one():
        attempts.append(1)
        return {
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": raw}}]
        }

    monkeypatch.setattr(instance, "_one", one)
    monkeypatch.setattr(instance, "save", lambda *args: saved.append(args))
    outcome = instance.decide(1, "A02", POOL[::-1], "FIRST", None)
    assert outcome["failure"] == "INVALID_REPLY" and len(attempts) == len(saved) == 1
    assert saved[0][1]["failure"] == "INVALID_REPLY"


def test_t18_carry_engineering_failure():
    from scripts import t18_stock as launcher

    second = {
        "control": "STOPPED",
        "complete": False,
        "approval": "second",
        "state": "INCOMPLETE_NO_OP",
        "audit": True,
        "events": [
            {
                "role": role,
                "attempt": attempt,
                "round": 1,
                "state": "SETTLED",
                "bound_fen": 3,
                "diagnostic": "RECORDED",
                "budget_minor": 1,
                "estimated_micro_fen": cost,
            }
            for role, attempt, cost in (("A00", 1, 164200), ("A02", 1, 162200), ("A02", 2, 202212))
        ],
    }
    assert (
        500 - launcher.SECOND_BOUND == 485 and launcher.CAP == 473 and launcher.PREVIOUS_BOUND == 27
    )
    assert launcher.check_previous(second, "second", second=True) == 528612
    for change in (
        {"state": "NO_OP"},
        {"complete": True},
        {"control": "RUNNING"},
        {"events": second["events"][:-1]},
        {"events": [*second["events"][:2], {**second["events"][2], "state": "UNKNOWN"}]},
    ):
        with pytest.raises(ValueError):
            launcher.check_previous({**second, **change}, "second", second=True)


def test_t18_grounded_count_never_becomes_a_wire_field():
    from poc.research import t18_comparison as c

    rows = [POOL[1], POOL[0], {**POOL[0], "id": "C03"}]
    assert c.profile(rows, COMPARISON) == {
        "selected_group": 1,
        "comparator_group": 2,
        "pool_size": 3,
    }
    for role in ("A00", "A02"):
        body = json.loads(c.envelope(role, rows, "LOSS"))
        assert json.loads(body["messages"][1]["content"]) == {
            "candidates": rows,
            "feedback": "LOSS",
        }
    with pytest.raises(ValueError):
        c.profile(rows, {**COMPARISON, "comparator": "C09"})


def test_t18_a04_owned_id_is_verified_not_ignored():
    from poc.research import t18_comparison as c

    base = c.validate("A04", RULE, POOL[1:], idea=IDEA)
    tagged = c.validate("A04", {**RULE, "id": "C02"}, POOL[1:], idea=IDEA)
    assert tagged["id"] == "C02" and p.compile_proposal(IDEA, tagged) == p.compile_proposal(
        IDEA, base
    )
    for bad in (
        {"id": "C01"},
        {"id": None},
        {"id": "C02", "unknown": 0},
        {"id": "C02", "weight_bps": 6000},
    ):
        with pytest.raises(ValueError):
            c.validate("A04", {**RULE, **bad}, POOL[1:], idea=IDEA)


def test_t18_resume_exact_cost_and_order():
    from scripts.t18_restore import validate_calls

    events = [
        {
            "round": 1,
            "role": r,
            "attempt": n,
            "intent": str(k) * 64,
            "state": "SETTLED",
            "bound_fen": 3,
            "budget_minor": 1,
            "diagnostic": "RECORDED",
            "estimated_micro_fen": fee,
        }
        for k, (r, n, fee) in enumerate(
            (("A00", 1, 76936), ("A02", 1, 215100), ("A04", 1, 85600), ("A04", 2, 80256))
        )
    ]
    assert validate_calls(events) == 457892
    for invalid in (events[:-1], events[::-1], events + events[-1:]):
        with pytest.raises(ValueError):
            validate_calls(invalid)
    for bad in (
        {"role": "A02"},
        {"attempt": 1},
        {"round": 2},
        {"intent": "0" * 64},
        {"state": "UNKNOWN"},
        {"estimated_micro_fen": 9000000},
    ):
        with pytest.raises(ValueError):
            validate_calls([*events[:-1], {**events[-1], **bad}])


def test_t18_sealed_first_round_cannot_dispatch():
    from types import SimpleNamespace

    from poc.model_gateway.t18_gateway import Gateway
    from poc.research import t18_comparison as c

    g = object.__new__(Gateway)
    items = {"A00": PICK, "A02": {**IDEA, **COMPARISON}, "A04": {**RULE, "id": "C02"}}
    saved = {}
    g.next = 0
    g.station = SimpleNamespace(verify_input=lambda *_: None, save=saved.__setitem__)
    g.check = lambda: None
    g.manifest = {
        "restored": items,
        "reuse": {"decision_digest": p.digest(items), "events": [1, 2, 3, 4]},
    }
    g.slot = 1, "A00", 1, POOL, "FIRST"
    with pytest.raises(ValueError):
        g._expected()
    for role in p.ROLES:
        assert (
            g.decide(1, role, c.inputs(role, POOL, PICK), "FIRST", saved.get("r1-A02"))
            == items[role]
        )
    assert len(saved) == 3 and g.next == 3 and g.events_for(1) == [1, 2, 3, 4]
    g.next = 0
    items["A04"] = {"stop": "NO_OP", "reason": "主动停止"}
    with pytest.raises(ValueError):
        g.decide(1, "A00", POOL, "FIRST", None)
    g.manifest["reuse"]["decision_digest"] = p.digest(items)
    with pytest.raises(ValueError):
        g.decide(1, "A00", POOL, "FIRST", None)
