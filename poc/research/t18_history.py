"""T18 offline history for the caller's preregistered, single-use A05 evaluation.

The mission owns sealing, attempt consumption and access to the local-only result.
This module neither dispatches a model nor chooses an instrument or a strategy.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import re
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.data.local_daily import parse_daily_csv
from poc.data.local_daily_inventory import INVENTORY_FORMAT, LOT_SIZE
from poc.research import strategy_runtime as runtime
from poc.research import strategy_spec_v2 as ss

_INVENTORY = Path(__file__).resolve().parents[2] / "artifacts/v33/T16/T16-20261222/inventory.json"
_INVENTORY_SHA = "dbe097c4b1a5f21751979b1def713d993a72bb5e6acd3d048cfcd2835617f679"
_SPLIT = "2023-10-09"  # T16 first validation date, fixed before inspecting any T18 results
_TRAIN, _TEST = 120, 60
_CONFIG = runtime.ReplayConfig(initial_cash=10_000_000, lot_size=LOT_SIZE)
_COSTS = runtime.CostModel(buy_fee_ticks_per_unit=1, sell_fee_ticks_per_unit=2)
_PRICES = ("open", "high", "low", "close")


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(value):
    return sha256(_canonical(value)).hexdigest()


def _calendar(data):
    # Date metadata alone defines the split. Never rank or drop a member using OOS values.
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    days = [row["日期"].strip() for row in reader]
    _require(days and days == sorted(set(days)), "invalid daily calendar")
    return {day for day in days if day < _SPLIT}


def _freeze(data_root):
    raw = _INVENTORY.read_bytes()
    _require(sha256(raw).hexdigest() == _INVENTORY_SHA, "unverified T16 inventory")
    report = json.loads(raw)
    source = report["source"]
    _require(
        report["format"] == INVENTORY_FORMAT
        and report["task_id"] == "T16"
        and source["source_id"] == "HOST_TENCENT_DAILY"
        and source["provider"] == "TENCENT",
        "wrong history source",
    )
    root = Path(data_root)
    _require(root.is_absolute() and root == Path(source["data_root"]), "wrong history root")
    _require(root.is_dir() and root.resolve() == root, "unavailable history root")
    codes = report["valid_symbols"]
    _require(
        len(codes) >= 2
        and codes == sorted(set(codes))
        and all(re.fullmatch("[0-9]{6}", code) for code in codes),
        "insufficient or invalid T16 pool",
    )
    files = {i["name"]: i["sha256"] for i in report["files"] if i["status"] == "ACCEPTED"}
    _require(
        set(files)
        == {f"{code}.csv" for code in codes}
        == {p.name for p in root.iterdir() if re.fullmatch(r"[0-9]{6}\.csv", p.name)},
        "T16 pool changed",
    )
    snapshot = (
        "sha256:"
        + sha256("\n".join(f"{name}:{files[name]}" for name in sorted(files)).encode()).hexdigest()
    )
    _require(snapshot == report["snapshot"]["version"], "inconsistent T16 snapshot")
    members = {}
    common = None
    for i, code in enumerate(codes, 1):
        path = root / f"{code}.csv"
        _require(path.is_file() and path.resolve() == path, "invalid pool member")
        data = path.read_bytes()
        _require(sha256(data).hexdigest() == files[path.name], "T16 source changed")
        members[f"C{i:02d}"] = (code, data)
        days = _calendar(data)
        common = days if common is None else common & days

    size = _TRAIN + _TEST
    dates = sorted(common)[-2 * size - 1 : -1]  # leave T16's terminal training close untouched
    _require(len(dates) == 2 * size, "insufficient common history before T16 validation")
    windows = [
        {
            "train_start": dates[i],
            "train_end": dates[i + _TRAIN - 1],
            "test_start": dates[i + _TRAIN],
            "test_end": dates[i + size - 1],
        }
        for i in (0, size)
    ]
    plan = {
        "format": "T18.History.1",
        "source_id": source["source_id"],
        "snapshot": snapshot,
        "inventory_sha256": _INVENTORY_SHA,
        "pool_size": len(codes),
        "pool_order": "T16 accepted codes ascending, C01 onwards",
        "windows": windows,
        "split": "last 360 common days before the last common pre-2023-10-09 day; 120+60 twice",
        "qualification": "EXPLORATORY",
        "strict_pit": False,
        "limitations": [
            "T16 baseline training previously touched this history. Not a blind evaluation.",
            "Fixed export universe, survivorship bias, no historical membership or revision times.",
            "Assume 15:00 Shanghai availability. Unknown adjustments, dividends and missing sessions.",
            "Use native sessions in each interval. No interpolation or price-limit reconstruction.",
            "Synthetic costs only. No order book, separate tax, minimum commission or slippage model.",
            "B05 open. No formal qualification or external data permission.",
        ],
        "features": {
            "trend": "20-session close return beyond +/-3%",
            "volatility": "20 daily simple returns, population standard deviation below 1.5% or at least 3%",
            "volume": "last 10 vs previous 10 sessions total lots beyond +/-20%",
        },
        "execution": {
            "engine": runtime.ENGINE_REF,
            "config": _CONFIG.document,
            "price_unit": "fen per share",
            "volume_unit": "lots",
            "buy_fen_per_share": _COSTS.buy_fee_ticks_per_unit,
            "sell_fen_per_share": _COSTS.sell_fee_ticks_per_unit,
            "rule": "next observed close, T+1, whole lots, unfilled final orders expire, final holdings marked",
            "warmup": "trailing training bars for indicators only, start flat at first test close",
            "benchmark": "same symbol gross close return from first to last test close",
            "rounding": "basis points rounded to nearest integer, ties to even",
        },
    }
    return plan, members


def prepare(data_root: Path) -> dict:
    """Read T16 frozen file hashes and date metadata. No strategy or return is evaluated."""
    return _freeze(data_root)[0]


def _window(data_root, plan, round_no):
    _require(type(round_no) is int and round_no in (1, 2), "invalid round")
    frozen, members = _freeze(data_root)
    _require(_canonical(plan) == _canonical(frozen), "unregistered history plan")
    return frozen["windows"][round_no - 1], members


def _bars(member, start, end, minimum):
    code, data = member
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")))
    header = next(rows)
    idx = header.index("日期")
    selected = io.StringIO()
    writer = csv.writer(selected)
    writer.writerow(header)
    writer.writerows(row for row in rows if row and start <= row[idx].strip() <= end)
    selected.seek(0)
    bars = []
    for i, row in enumerate(parse_daily_csv(selected)):
        _require(
            row.instrument == f"SYN_{code}" and row.volume_lots > 0, "invalid or halted session"
        )
        prices = {}
        for key in _PRICES:
            value = getattr(row, key) * 100
            _require(value == int(value) > 0, "non-fen stock price")
            prices[key] = int(value)
        bars.append(
            {
                "session": i,
                "market": "STOCK",
                "date": row.available_at.date().isoformat(),
                **prices,
                "volume_lots": row.volume_lots,
            }
        )
    _require(
        len(bars) >= minimum and bars[0]["date"] == start and bars[-1]["date"] == end,
        "incomplete history window",
    )
    return bars


def _train(member, window):
    return _bars(member, window["train_start"], window["train_end"], _TRAIN)


def _direction(new, old, percent):
    if new * 100 > old * (100 + percent):
        return "UP"
    return "DOWN" if new * 100 < old * (100 - percent) else "FLAT"


def _summary(key, bars):
    closes = [bar["close"] for bar in bars[-21:]]
    volumes = [bar["volume_lots"] for bar in bars[-20:]]
    returns = [Fraction(b - a, a) for a, b in itertools.pairwise(closes)]
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / len(returns)
    return {
        "id": key,
        "trend": _direction(closes[-1], closes[0], 3),
        "volatility": "LOW"
        if variance < Fraction(15, 1000) ** 2
        else "HIGH"
        if variance >= Fraction(3, 100) ** 2
        else "MID",
        "volume": _direction(sum(volumes[10:]), sum(volumes[:10]), 20),
    }


def candidates(data_root: Path, plan: dict, round_no: int) -> list[dict]:
    window, members = _window(data_root, plan, round_no)
    return [_summary(key, _train(member, window)) for key, member in members.items()]


def training(data_root: Path, plan: dict, round_no: int, candidate_id: str) -> list[dict]:
    window, members = _window(data_root, plan, round_no)
    _require(type(candidate_id) is str and candidate_id in members, "unknown candidate")
    return _train(members[candidate_id], window)


def _whole_lot_limits(strategy, bars, warmup):
    """Derive T15 sellable overrides causally, without evaluating alternative strategies.

    T15 floors buys to lots but permits partial odd-lot reductions. For each next
    close, expose at most the whole lots requested by the previous close. The
    public T15 position controller advances holdings for the next limit. Only
    replay_strategy creates the strategy ledger.
    """
    limits = []
    cash, units, held = _CONFIG.initial_cash, 0, 0
    holding = runtime.effective_holding_sessions(strategy.spec, _CONFIG, None, None)
    for i in range(warmup, len(bars) - 1):
        signal = ss.evaluate_strategy(strategy, bars[: i + 1], held_sessions=held)
        exit_now = signal.available and signal.exit_hit
        risk = units > 0 and held >= holding
        target = units
        if risk or exit_now:
            target = 0
        elif signal.available and signal.entry_hit:
            price = bars[i]["close"]
            target = (cash + units * price) * signal.target_weight_bps // (10_000 * price)
        sale = max(0, units - target)
        sellable = units
        if sale % LOT_SIZE:
            sellable = sale // LOT_SIZE * LOT_SIZE
            limits.append((bars[i + 1]["session"], sellable))
        step = runtime.apply_position_limits(
            runtime.PositionLimits(
                cash=cash,
                sellable_units=sellable,
                lot_size=LOT_SIZE,
                max_portfolio_units=_CONFIG.max_portfolio_units,
                max_single_units=_CONFIG.max_single_units,
                price_ticks=bars[i + 1]["close"],
                buy_fee_ticks_per_unit=_COSTS.buy_fee_ticks_per_unit,
                sell_fee_ticks_per_unit=_COSTS.sell_fee_ticks_per_unit,
            ),
            target_units=target,
            current_units=units,
            risk_exit=risk,
            exit_signal=exit_now,
        )
        held = held + 1 if units and step.units_after else 0
        cash, units = step.cash_after, step.units_after
    return tuple(limits)


def _account(result, bars, warmup):
    cash = peak = _CONFIG.initial_cash
    units = costs = 0
    trades, equity = [], []
    drawdown = Fraction(0)
    _require(len(result.rows) == len(bars), "incomplete replay")
    for i, (bar, row) in enumerate(zip(bars, result.rows, strict=True)):
        price, day = bar["close"], bar["date"]
        _require(
            row["session"] == bar["session"] and row["price"] == price, "replay clock mismatch"
        )
        if row["fill"] is not None:
            fill = row["fill"]["fill_units"]
            order = row["order"]
            _require(
                i > warmup
                and order["signal_session"] == bars[i - 1]["session"]
                and fill == order["fill_units"]
                and fill != 0
                and fill % LOT_SIZE == 0
                and -units <= fill
                and abs(fill) <= bar["volume_lots"] * LOT_SIZE,
                "invalid stock fill",
            )
            fee = abs(fill) * (
                _COSTS.buy_fee_ticks_per_unit if fill > 0 else _COSTS.sell_fee_ticks_per_unit
            )
            _require(fee == order["fees"], "fee mismatch")
            costs += fee
            cash -= fill * price + fee
            units += fill
            trades.append(
                {
                    "date": day,
                    "signal_date": bars[i - 1]["date"],
                    "side": "BUY" if fill > 0 else "SELL",
                    "shares": abs(fill),
                    "price_fen": price,
                    "cost_fen": fee,
                    "control": order["control"],
                    "cash_fen": cash,
                    "position": units,
                }
            )
        value = cash + units * price
        _require(
            cash >= 0 and (cash, units, value) == (row["cash"], row["units"], row["equity"]),
            "stock ledger mismatch",
        )
        if i >= warmup:
            peak = max(peak, value)
            drawdown = max(drawdown, Fraction(peak - value, peak))
            equity.append(
                {
                    "date": day,
                    "close_fen": price,
                    "cash_fen": cash,
                    "shares": units,
                    "equity_fen": value,
                }
            )
    summary = result.summary
    _require(
        (summary["fees"], summary["fills"], summary["final_equity"])
        == (costs, len(trades), equity[-1]["equity_fen"]),
        "replay summary mismatch",
    )
    first = equity[0]["close_fen"]
    return {
        "trades": trades,
        "equity": equity,
        "return_bps": round(
            Fraction(equity[-1]["equity_fen"] - _CONFIG.initial_cash, _CONFIG.initial_cash) * 10000
        ),
        "benchmark_bps": round(Fraction(equity[-1]["close_fen"] - first, first) * 10000),
        "drawdown_bps": round(drawdown * 10000),
        "cost_fen": costs,
        "ledger_digest": result.ledger_digest,
    }


def evaluate(data_root: Path, plan: dict, round_no: int, candidate_id: str, spec: dict) -> dict:
    """Run the caller's sealed specification once. Never search, retry, or substitute."""
    window, members = _window(data_root, plan, round_no)
    return _evaluate(plan, round_no, candidate_id, spec, window, members, _TRAIN)


def _evaluate(plan, round_no, candidate_id, spec, window, members, minimum):
    _require(type(spec) is dict, "expected a frozen strategy object")
    strategy = ss.compile_strategy_spec(spec)
    _require(
        strategy.spec["market"] == "STOCK"
        and strategy.spec["period"] == "1d"
        and strategy.spec["execution_ref"] in runtime.APPROVED_EXECUTION_REFS
        and strategy.spec["risk_ref"] in runtime.APPROVED_RISK_REFS,
        "wrong strategy contract",
    )
    _require(type(candidate_id) is str and candidate_id in members, "unknown candidate")
    member = members[candidate_id]
    warmup = strategy.requires_bars - 1
    earlier = _bars(member, window["train_start"], window["train_end"], minimum)
    _require(warmup <= len(earlier), "inadequate training history")
    test = _bars(member, window["test_start"], window["test_end"], _TEST)
    # Exactly N-1 training bars make the first available signal the first test close.
    bars = [{**bar, "session": i} for i, bar in enumerate(earlier[len(earlier) - warmup :] + test)]
    config = replace(_CONFIG, sellable_overrides=_whole_lot_limits(strategy, bars, warmup))
    result = runtime.replay_strategy(strategy, bars, config, costs=_COSTS)
    outcome = {
        "round_no": round_no,
        "candidate_id": candidate_id,
        "symbol": member[0],
        "window": window,
        "snapshot": plan["snapshot"],
        "plan_digest": _digest(plan),
        "spec_digest": strategy.digest,
        "bars_digest": _digest(bars),
        "config_digest": config.digest,
        "warmup": warmup,
        **_account(result, bars, warmup),
    }
    return {**outcome, "digest": _digest(outcome)}
