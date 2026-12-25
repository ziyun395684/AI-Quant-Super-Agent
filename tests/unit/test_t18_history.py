"""T18 synthetic calendar, data isolation, executable A05 and accounting checks."""

import json
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256

import pytest

from poc.data.local_daily_inventory import LocalDailySourceConfig, inventory_local_daily
from poc.research import strategy_runtime as runtime
from poc.research import t18_history as history

START = date(2021, 1, 4)
CASH = 10_000_000


def _date(i):
    return (START + timedelta(days=i)).isoformat()


def _export(root, code, *, offset=0, jumps=None, count=361):
    rows = ["日期,股票代码,开盘,收盘,最高,最低,成交量"]
    for i in range(count):
        price = (jumps or {}).get(i, 1000 + offset)
        p = f"{price // 100}.{price % 100:02}"
        rows.append(f"{_date(i)},{code},{p},{p},{p},{p},10000")
    (root / f"{code}.csv").write_text("\n".join(rows), encoding="utf-8-sig")


def _pin(root, monkeypatch):
    report = inventory_local_daily(LocalDailySourceConfig("HOST_TENCENT_DAILY", root))
    path = root / "inventory.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(history, "_INVENTORY", path)
    monkeypatch.setattr(history, "_INVENTORY_SHA", sha256(path.read_bytes()).hexdigest())


@pytest.fixture
def pool(tmp_path, monkeypatch):
    _export(tmp_path, "600002", offset=1155)
    _export(tmp_path, "000001")
    (tmp_path / "coverage.csv").write_text("not market data", encoding="utf-8")
    _pin(tmp_path, monkeypatch)
    return tmp_path


def _spec():
    return {
        "schema": "StrategySpec.v2",
        "market": "STOCK",
        "period": "1d",
        "entry": ["gt", ["field", "volume_lots"], ["int", 0]],
        "exit": ["ge", ["held_sessions"], ["int", 2]],
        "sizing": {"kind": "target_weight_bps", "value": 5000},
        "execution_ref": "next-close-v2",
        "risk_ref": "host-policy-fixture-v2",
        "max_holding_sessions": 6,
    }


def test_t18_preregistration_and_anonymous_pool(pool):
    plan = json.loads(json.dumps(history.prepare(pool)))
    assert (
        plan["snapshot"]
        == inventory_local_daily(LocalDailySourceConfig(data_root=pool))["snapshot"]["version"]
    )
    assert plan["windows"] == [
        {
            "train_start": _date(i),
            "train_end": _date(i + 119),
            "test_start": _date(i + 120),
            "test_end": _date(i + 179),
        }
        for i in (0, 180)
    ]
    assert plan["qualification"] == "EXPLORATORY" and not plan["strict_pit"]
    assert history.candidates(pool, plan, 1) == [
        {"id": c, "trend": "FLAT", "volatility": "LOW", "volume": "FLAT"} for c in ("C01", "C02")
    ]
    a = history.training(pool, plan, 1, "C02")
    b = history.training(pool, plan, 2, "C01")
    assert len(a) == len(b) == 120
    assert [x["session"] for x in a] == list(range(120))
    assert (a[0]["date"], a[-1]["date"], b[0]["date"]) == (_date(0), _date(119), _date(180))
    assert all(a[0][k] == 2155 for k in ("open", "high", "low", "close"))
    assert b[0]["close"] == 1000 and b[0]["volume_lots"] == 10000


def test_t18_oos_cannot_change_training_or_candidate_selection(pool, monkeypatch):
    one = history.prepare(pool)
    train = history.training(pool, one, 1, "C01")
    choices = history.candidates(pool, one, 1)
    _export(pool, "000001", jumps={120: 1, 179: 100000, 181: 5000})
    with pytest.raises(ValueError):
        history.training(pool, one, 1, "C02")
    _pin(pool, monkeypatch)
    other = history.prepare(pool)
    assert other["snapshot"] != one["snapshot"]
    assert history.training(pool, other, 1, "C01") == train
    assert history.candidates(pool, other, 1) == choices


@pytest.mark.parametrize("fault", ["lost", "short", "tamper", "extra", "pool", "precision"])
def test_t18_no_substitution_or_window_edit(pool, monkeypatch, fault):
    plan = history.prepare(pool)
    if fault == "lost":
        (pool / "600002.csv").unlink()
    elif fault == "short":
        _export(pool, "600002", count=360)
        _pin(pool, monkeypatch)
    elif fault == "tamper":
        plan["windows"][0]["test_end"] = _date(180)
    elif fault == "extra":
        _export(pool, "600003")
    elif fault == "pool":
        (pool / "600002.csv").unlink()
        _pin(pool, monkeypatch)
    else:
        path = pool / "000001.csv"
        path.write_bytes(path.read_bytes().replace(b"10.00,", b"10.001,"))
        _pin(pool, monkeypatch)
        plan = history.prepare(pool)
    with pytest.raises(ValueError):
        history.training(pool, plan, 1, "C01")


@pytest.mark.parametrize(
    "rnd,member", [(0, "C01"), (3, "C01"), (True, "C01"), (1, "C1"), (2, "C03"), (1, "000001")]
)
def test_t18_identity_is_exact(pool, rnd, member):
    with pytest.raises(ValueError):
        history.training(pool, history.prepare(pool), rnd, member)


@pytest.mark.parametrize("field", ["risk_ref", "execution_ref", "market", "period"])
def test_t18_wrong_contract_rejected_before_replay(pool, field, monkeypatch):
    spec = {**_spec(), field: "unapproved"}
    monkeypatch.setattr(runtime, "replay_strategy", lambda *_a, **_kw: pytest.fail("unexpected"))
    with pytest.raises(ValueError):
        history.evaluate(pool, history.prepare(pool), 1, "C01", spec)


def test_t18_next_close_costed_replay_t1_whole_lots_equity(pool, monkeypatch):
    _export(pool, "000001", jumps={122: 1007, 179: 900})
    _pin(pool, monkeypatch)
    plan = history.prepare(pool)
    replay = runtime.replay_strategy
    calls = []

    def track(*args, **kwargs):
        result = replay(*args, **kwargs)
        calls.append(result)
        return result

    monkeypatch.setattr(runtime, "replay_strategy", track)
    spec = _spec()
    frozen = deepcopy(spec)
    result = history.evaluate(pool, plan, 1, "C01", spec)
    assert len(calls) == 1 and frozen == spec
    assert calls[0].ledger_digest == result["ledger_digest"]
    assert result["symbol"] == "000001"
    assert len(result["equity"]) == 60 and result["equity"][0]["equity_fen"] == CASH
    first = result["trades"][0]
    assert first["signal_date"] == _date(120) and first["date"] == _date(121)
    assert first["price_fen"] == 1000 and first["shares"] == 5000
    assert first["side"] == "BUY" and first["cost_fen"] == 5000
    cash, shares, high, dd = CASH, 0, CASH, 0
    trades = {x["date"]: x for x in result["trades"]}
    assert len(trades) == len(result["trades"])
    for day in result["equity"]:
        if day["date"] in trades:
            tx = trades[day["date"]]
            qty = tx["shares"]
            assert qty > 0 and qty % 100 == 0 and tx["signal_date"] < day["date"]
            if tx["side"] == "SELL":
                assert qty <= shares
                qty = -qty
            assert tx["cost_fen"] == abs(qty) * (1 if qty > 0 else 2)
            cash -= qty * tx["price_fen"] + tx["cost_fen"]
            shares += qty
        assert day["equity_fen"] == cash + shares * day["close_fen"]
        high = max(high, day["equity_fen"])
        dd = max(dd, (high - day["equity_fen"]) / high)
    assert result["cost_fen"] == sum(t["cost_fen"] for t in trades.values())
    assert result["return_bps"] == round((day["equity_fen"] - CASH) * 10000 / CASH)
    assert result["benchmark_bps"] == -1000
    assert result["drawdown_bps"] == round(dd * 10000)
    assert len(result["digest"]) == 64 and json.loads(json.dumps(result)) == result


def test_t18_warmup_uses_only_trailing_training_and_no_train_fills(pool):
    spec = _spec()
    spec["entry"] = ["ge", ["field", "close"], ["mean", ["field", "close"], 120]]
    res = history.evaluate(pool, history.prepare(pool), 2, "C02", spec)
    assert len(res["equity"]) == 60 and res["equity"][0]["date"] == _date(300)
    assert res["trades"][0]["signal_date"] == _date(300)
    assert res["trades"][0]["date"] == _date(301)


def test_t18_no_signal_does_not_invent_fills(pool):
    spec = _spec()
    spec["entry"] = ["lt", ["field", "close"], ["int", 0]]
    res = history.evaluate(pool, history.prepare(pool), 1, "C01", spec)
    assert res["trades"] == [] and len(res["equity"]) == 60
    assert res["return_bps"] == res["cost_fen"] == res["drawdown_bps"] == 0


def test_t18_nonflat_training_classifies_without_reordering(pool, monkeypatch):
    _export(pool, "600002", jumps={119: 1200})
    path = pool / "600002.csv"
    rows = path.read_text("utf-8-sig").splitlines()
    for i in range(110, 120):
        rows[i + 1] = rows[i + 1].rsplit(",", 1)[0] + ",20000"
    path.write_text("\n".join(rows), encoding="utf-8-sig")
    _pin(pool, monkeypatch)
    choices = history.candidates(pool, history.prepare(pool), 1)
    assert choices[0]["id"] == "C01"
    assert choices[1] == {"id": "C02", "trend": "UP", "volatility": "HIGH", "volume": "UP"}


def test_t18_partial_reduction_preserves_lots_and_age(pool, monkeypatch):
    _export(pool, "000001", jumps={122: 1200})
    _pin(pool, monkeypatch)
    plan = history.prepare(pool)
    result = history.evaluate(pool, plan, 1, "C01", _spec())
    # 5000 shares plus 4,995,000 fen cash. At 1200 fen, target is 4581 shares.
    sale, exit_trade = result["trades"][1:3]
    assert (sale["date"], sale["side"], sale["shares"]) == (_date(123), "SELL", 400)
    assert (exit_trade["date"], exit_trade["shares"]) == (_date(124), 4600)
    assert result == history.evaluate(pool, plan, 1, "C01", _spec())


@pytest.mark.parametrize("fault", ["time", "fee", "cash", "summary"])
def test_t18_independent_reconciliation_rejects_corrupt_replay(pool, monkeypatch, fault):
    replay = runtime.replay_strategy

    def corrupt(*args, **kwargs):
        result = replay(*args, **kwargs)
        row = next(row for row in result.rows if row["fill"])
        if fault == "time":
            row["order"]["signal_session"] = row["session"]
        elif fault == "fee":
            row["order"]["fees"] += 1
        elif fault == "cash":
            row["cash"] += 1
        else:
            result.summary["fills"] += 1
        return result

    monkeypatch.setattr(runtime, "replay_strategy", corrupt)
    with pytest.raises(ValueError, match="invalid stock fill|mismatch"):
        history.evaluate(pool, history.prepare(pool), 1, "C01", _spec())
