"""Independent one-lot delivery oracle for the offline intraday research family.

Only typed daily observations and the frozen liquidation horizon enter the
calculation. No producer targets, replay fills or backtest functions are inputs.
"""

import json
from fractions import Fraction
from hashlib import sha256
from math import ceil

from poc.data.futures_panel import FuturesPanel, session_dates, trading_day


def encode(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str
    ).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def same(left, right):
    if encode(left) != encode(right):
        raise ValueError("frozen futures evidence mismatch")


def _cents(value, tick):
    if value is None or not value.is_finite():
        raise ValueError("missing price")
    exact = Fraction(value) * 100
    if exact <= 0 or exact % tick:
        raise ValueError("invalid futures price")
    return int(exact)


class DeliveryTape:
    def __init__(self, panel: FuturesPanel):
        if (
            type(panel) is not FuturesPanel
            or panel.market != "FUTURES"
            or panel.source != "SYNTHETIC"
        ):
            raise ValueError("only synthetic futures deliveries")
        self.days = session_dates(panel.calendar)
        self.chain = tuple(d.spec.contract for d in panel.deliveries)
        self.specs = {d.spec.contract: d.spec for d in panel.deliveries}
        self.rolls = panel.rolls
        self.book = {day: {} for day in self.days}
        for item in panel.bars:
            cid, bar = item.contract, item.daily
            day = bar.trading_day
            if cid not in self.specs or day not in self.book or cid in self.book[day]:
                raise ValueError("unbound or duplicate daily bar")
            delivery = panel.deliveries[self.chain.index(cid)]
            if (
                not delivery.listed <= day <= delivery.expiry
                or cid[-4:] != delivery.expiry.strftime("%y%m")
                or (item.night_at is not None and trading_day(panel.calendar, item.night_at) != day)
            ):
                raise ValueError("delivery outside session or lifetime")
            tick = delivery.spec.tick_cents
            self.book[day][cid] = {
                "contract": cid,
                "day": day.isoformat(),
                "open": _cents(bar.open, tick),
                "close": _cents(bar.close, tick),
                "settlement": _cents(bar.settlement, tick),
                "volume": bar.volume,
                "can_buy": item.can_buy,
                "can_sell": item.can_sell,
            }

    def inputs(self, days):
        return [
            [{k: v for k, v in q.items() if k != "open"} for q in self.book[d].values()]
            for d in days
        ]

    def contracts(self, day):
        index = sum(d < day for d in self.rolls)
        return self.chain[index], self.chain[index + 1] if day in self.rolls else None


def _side(bar, threshold, holding, current, age):
    distance = (bar["close"] - bar["open"]) * 10000
    boundary = threshold * bar["open"]
    proposed = int(distance > boundary) - int(distance < -boundary)
    if not current or proposed == -current:
        return proposed
    return 0 if age >= holding else current


def _margin(spec, price, *, maintenance=False):
    rate = spec.maintenance_margin_bps if maintenance else spec.initial_margin_bps
    return ceil(Fraction(spec.multiplier * price * rate, 10000))


def _mark(tape, day, previous, position, cash, fee_factor):
    book = tape.book[day]
    old = previous["position"] if previous else None
    pnl = margin = maintenance = 0
    legs = []

    def fill(contract, action, delta):
        q, spec = book[contract], tape.specs[contract]
        volume = 1 + sum(leg["contract"] == contract for leg in legs)
        if q["volume"] < volume or not q["can_buy" if delta > 0 else "can_sell"]:
            raise ValueError("blocked synthetic fill")
        fee = spec.open_fee_cents if action == "OPEN" else spec.close_fee_cents
        legs.append(
            {
                "contract": contract,
                "action": action,
                "delta": delta,
                "close": q["close"],
                "fee": fee * fee_factor,
                "slippage": spec.tick_cents * spec.multiplier * spec.slippage_ticks,
            }
        )

    if old:
        cid, units = old
        spec = tape.specs[cid]
        price = book[cid]["close"]
        prior_day = tape.days[tape.days.index(day) - 1]
        pnl = units * spec.multiplier * (price - tape.book[prior_day][cid]["settlement"])
        if cash + pnl < _margin(spec, price, maintenance=True):
            raise ValueError("maintenance shortfall")
        if old != position:
            fill(cid, "CLOSE", -units)
    if position and old != position:
        fill(position[0], "OPEN", position[1])
    fees = sum(leg["fee"] for leg in legs)
    slip = sum(leg["slippage"] for leg in legs)
    if position:
        cid, units = position
        spec, q = tape.specs[cid], book[cid]
        if cash + pnl - fees - slip < _margin(spec, q["close"]):
            raise ValueError("unfunded opening")
        pnl += units * spec.multiplier * (q["settlement"] - q["close"])
        margin = _margin(spec, q["settlement"])
        maintenance = _margin(spec, q["settlement"], maintenance=True)
    equity = cash + pnl - fees - slip
    if equity <= 0 or equity < margin:
        raise ValueError("unfunded settlement")
    return {
        "day": day.isoformat(),
        "position": position,
        "variation": pnl,
        "fees": fees,
        "slippage": slip,
        "equity": equity,
        "margin": margin,
        "maintenance": maintenance,
        "available": equity - margin,
        "legs": legs,
    }


def events(tape, days, threshold, holding, cash, *, decision=None, fee_factor=1):
    """Mark yesterday's instruction before observing the next direction."""
    previous = pending = None
    age = 0
    for i, day in enumerate(days):
        current = pending[1] if pending else 0
        row = _mark(tape, day, previous, pending, cash, fee_factor)
        cid, roll = tape.contracts(day)
        if i == len(days) - 1:
            roll = None
        if current and pending[0] != cid:
            raise ValueError("unrolled delivery")
        bar = tape.book[day][cid]
        if i >= len(days) - 2:
            next_side = 0
            label = "FLATTEN" if current else "END"
        else:
            next_side = (
                _side(bar, threshold, holding, current, age)
                if decision is None
                else decision(i, bar, current, age)
            )
            label = (
                "HOLD" if current == next_side else {-1: "SHORT", 1: "LONG", 0: "EXIT"}[next_side]
            )
        pending = [roll or cid, next_side] if next_side else None
        signal = {
            "day": day.isoformat(),
            "contract": cid,
            "roll_to": roll,
            "held": age,
            "signal": label,
            "target_lots": next_side,
        }
        session = {"day": day.isoformat(), "quotes": tape.inputs((day,))[0], "target": pending}
        yield {"signal": signal, "session": session, "settlement": row}
        age = (age + 1 if current == next_side else 1) if next_side else 0
        cash, previous = row["equity"], row


def metrics(rows):
    equity = [r["equity"] for r in rows]
    peak = equity[0]
    drawdown = Fraction(0)
    for value in equity:
        peak = max(value, peak)
        drawdown = max(drawdown, Fraction(peak - value, peak))
    return {
        "net_return": str(Fraction(equity[-1] - equity[0], equity[0])),
        "max_drawdown": str(drawdown),
        "completed_trades": sum(leg["action"] == "CLOSE" for r in rows for leg in r["legs"]),
        "fees_cents": sum(r["fees"] for r in rows),
        "slippage_cents": sum(r["slippage"] for r in rows),
        "variation_cents": sum(r["variation"] for r in rows),
        "max_margin_cents": max(r["margin"] for r in rows),
        "max_margin_utilization": str(max(Fraction(r["margin"], r["equity"]) for r in rows)),
    }
