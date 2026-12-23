"""Deterministic next-close accounting for a single LAB instrument, in integer ticks."""

from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from poc.backtest.local_daily_close import close_ticks
from poc.backtest.local_daily_constraints import classify_day, limit_prices
from poc.data.local_daily import SHANGHAI
from poc.replay.simulated_order_journal import SyntheticOrderIntent
from poc.replay.stock_execution import require_intent
from poc.replay.synthetic_matching import SyntheticFill
from poc.research.lab_strategy import encode


@dataclass(frozen=True)
class Rules:
    order_run: str
    symbol: str
    code: str
    feature: str
    initial: int
    fee: int
    surcharge: int
    volume: int


def _denial(intent, flag, volume, minimum, lots, day, price):
    if not volume:
        return "SUSPENDED"
    if volume < minimum:
        return "MIN_VOLUME"
    if intent.side == "BUY" and not flag.buyable or intent.side == "SELL" and not flag.sellable:
        return flag.value
    if intent.side == "SELL" and lots[0]["day"] >= day:
        return "T_PLUS_ONE"
    if (intent.side == "BUY" and price > intent.limit_ticks) or (
        intent.side == "SELL" and price < intent.limit_ticks
    ):
        return "LIMIT_PRICE"
    return None


def project_day(rules, sequence, previous, snapshot, last, decide, *, final):
    """Consume only the current visible observation and the preceding close."""
    bar = snapshot.bar
    now = bar.event_time
    if (
        bar.available_at != now
        or snapshot.ingested_at != now
        or bar.instrument != f"SYN_{rules.symbol}"
        or (previous and not previous.event_time < now)
    ):
        raise ValueError("stock replay observation outside visible session")
    day = now.astimezone(SHANGHAI).date().isoformat()
    price = close_ticks(bar.close)
    flag = classify_day(
        rules.symbol, close_ticks(previous.close) if previous else None, price, bar.volume_lots
    )
    cash = last["row"]["cash"] if last else rules.initial
    lots = last["lots"] if last else []
    units = len(lots)
    order = last["row"]["next_target"] - units if last else 0
    pending = last["pending"] if last else None
    reason = fill = None
    fee = delta = 0
    if bool(pending) != bool(order):
        raise ValueError("missing or spurious stock intent")
    if order:
        intent = SyntheticOrderIntent(**pending)
        require_intent(intent, rules.order_run, sequence - 1, bar.instrument, order)
        reason = _denial(intent, flag, bar.volume_lots, rules.volume, lots, day, price)
        if not reason:
            delta = order
            fee = abs(order) * rules.fee + max(-order, 0) * rules.surcharge
            cash -= delta * price + fee
            if cash < 0:
                raise ValueError("replay cash insufficient")
            fill_id = sha256(encode([pending, snapshot.snapshot_id, price, fee])).hexdigest()
            fill = SyntheticFill(
                fill_id,
                intent.run_id,
                intent.ordinal,
                bar.instrument,
                intent.side,
                abs(delta),
                Decimal(price),
                Decimal(fee),
                now,
                snapshot.snapshot_id,
            )
            lots = (
                [{"day": day, "price": price, "units": 1, "fill_id": fill_id}] if delta > 0 else []
            )
    units = len(lots)
    equity = cash + units * price
    peak = max(equity, last["peak"] if last else rules.initial)
    drawdown = Fraction(peak - equity, peak)
    maximum = max(drawdown, Fraction(last["maximum"]) if last else Fraction())
    target = (
        0
        if previous is None
        else decide(
            rules.code,
            (previous, bar),
            decision_time=now,
            units=units,
            drawdown_pct=-(-100 * drawdown.numerator // drawdown.denominator),
            feature=rules.feature,
        )
    )
    if type(target) is not int or target not in (0, 1):
        raise ValueError("invalid next-close target")
    # Only submit if another session is scheduled. The final target remains in the row.
    pending = None
    if target != units and not final:
        lower, upper = limit_prices(rules.symbol, price)
        pending = asdict(
            SyntheticOrderIntent(
                rules.order_run,
                sequence,
                bar.instrument,
                "BUY" if target else "SELL",
                1,
                upper if target else max(lower, 1),
            )
        )
    row = {
        "time": now.isoformat(),
        "ref": snapshot.snapshot_id,
        "price": price,
        "units": units,
        "fill_units": delta,
        "order_units": order,
        "next_target": target,
        "tradability": flag.value,
        "fee": fee,
        "cash": cash,
        "equity": equity,
    }
    if rules.volume > 1:
        row["volume_lots"] = bar.volume_lots
    event = {
        "sequence": sequence,
        "row": row,
        "peak": peak,
        "maximum": str(maximum),
        "lots": lots,
        "pending": pending,
        "rejection": reason,
        "fill_id": fill.fill_id if fill else None,
    }
    return event, fill


def apply_day(tx, runtime, run_id, account_id, snapshot, last, event, fill):
    if not runtime.advance_stock(
        tx.conn, run_id, event["sequence"], snapshot, account_id=account_id, fill=fill
    ):
        raise ValueError("stock cursor already consumed")
    row = event["row"]
    cash = Decimal(
        tx.conn.execute(
            "SELECT cash FROM synthetic_accounts WHERE account_id=?", (account_id,)
        ).fetchone()[0]
    )
    quantity = tx.conn.execute(
        "SELECT COALESCE(SUM(quantity),0) FROM synthetic_positions WHERE account_id=?",
        (account_id,),
    ).fetchone()[0]
    if (cash, quantity, cash + quantity * row["price"]) != (
        row["cash"],
        row["units"],
        row["equity"],
    ):
        raise ValueError("stock cash, position or equity diverged from projected close")
    if fill:
        entry = tx.conn.execute(
            "SELECT side,quantity,price,fee,cash_delta FROM synthetic_ledger_entries WHERE account_id=? AND fill_id=?",
            (account_id, fill.fill_id),
        ).fetchone()
        if not entry or (entry[0], entry[1], *map(Decimal, entry[2:])) != (
            fill.side,
            fill.quantity_lots,
            row["price"],
            row["fee"],
            row["cash"] - last["row"]["cash"],
        ):
            raise ValueError("stock trade or fee diverged from projected close")
    if last and last["pending"]:
        intent = SyntheticOrderIntent(**last["pending"])
        if not tx.transition(
            intent,
            "MATCHED" if fill else "REJECTED",
            evidence_digest=event["fill_id"],
            reason_code=event["rejection"],
        ):
            raise ValueError("duplicate terminal order")
    if event["pending"] and not tx.record(SyntheticOrderIntent(**event["pending"])).inserted:
        raise ValueError("duplicate stock intent")


def window(events, initial):
    rows = [event["row"] for event in events]
    return {
        "sessions": len(rows),
        "initial_cash": initial,
        "rows": rows,
        "fees": sum(row["fee"] for row in rows),
        "net_return": str(Fraction(rows[-1]["equity"] - initial, initial)),
        "max_drawdown": events[-1]["maximum"],
    }


def compare(actual, expected):
    """Explain the first divergence. Never round a difference away."""
    if encode(actual) == encode(expected):
        return {"status": "EXACT", "tolerance_ticks": 0, "reason": "SAME_NEXT_CLOSE_INTEGER_TICKS"}
    if isinstance(expected, dict) and isinstance(expected.get("rows"), list):
        for i, (reported, computed) in enumerate(
            zip(expected["rows"], actual["rows"], strict=False), 1
        ):
            if not isinstance(reported, dict):
                break
            for field, value in computed.items():
                if field not in reported or encode(reported[field]) != encode(value):
                    raise ValueError(
                        f"stock replay accounting mismatch at {i}: {field}, tolerance=0 (same next close)"
                    )
    raise ValueError("stock replay accounting mismatch: totals or coverage, tolerance=0")
