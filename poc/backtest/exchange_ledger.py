"""Historical one-lot exchange-cost ledger. No broker add-on or live order path."""

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from itertools import groupby

from poc.backtest.lab_futures_backtest import (
    DeliverySettlement,
    Fill,
    Quote,
    _check_execution,
    _legs,
)
from poc.data.exchange_delivery import PAIR, DeliveryDay


def _books(tape, targets, cash):
    if (
        not tape
        or type(cash) is not int
        or cash <= 0
        or type(targets) is not tuple
        or not targets
        or targets[-1] is not None
    ):
        raise ValueError("finite cash, schedule and no dangling order required")
    books = []
    for day, items in groupby(tape, lambda row: row.day):
        rows = tuple(items)
        if tuple(x.contract for x in rows) != PAIR or day.weekday() >= 5:
            raise ValueError("missing, duplicate or unrecognized delivery")
        if books:
            prev = books[-1][0]
            if (day - prev).days != (3 if prev.weekday() == 4 else 1):
                raise ValueError("out of sequence")
        book = {}
        for x in rows:
            if (
                type(x) is not DeliveryDay
                or any(
                    type(n) is not int or n <= 0
                    for n in (x.volume, x.close, x.settlement, x.previous, x.multiplier, x.tick)
                )
                or type(x.interest) is not int
                or x.interest < 0
            ):
                raise ValueError("empty quote or invalid rule")
            if (
                x.tick != 1
                or x.multiplier != 10
                or not all(
                    type(n) is Decimal and n.is_finite() and 0 < n <= 1
                    for n in (x.intraday, x.margin, x.upper, x.lower, x.fee)
                )
            ):
                raise ValueError("unreviewed contract terms")
            if books and (
                x.previous != books[-1][1][x.contract].settlement
                or x.intraday != books[-1][1][x.contract].margin
            ):
                raise ValueError("previous settlement mismatch")
            # Require one full tick of headroom even on a partial-tick price band.
            lower = (x.previous * (1 - x.lower) / x.tick).to_integral_value(
                rounding=ROUND_CEILING
            ) * x.tick
            upper = (x.previous * (1 + x.upper) // x.tick) * x.tick
            if not lower + x.tick < x.close < upper - x.tick:
                raise ValueError("cannot demonstrate executable price")
            if not x.previous * (1 - x.lower) < x.settlement < x.previous * (1 + x.upper):
                raise ValueError("settlement outside daily limits")
            book[x.contract] = x
        books.append((day, book))
    if len(books) != len(targets) or len(books) < 2:
        raise ValueError("schedule length mismatch")
    for p in targets:
        if p is not None and (
            type(p) is not tuple
            or len(p) != 2
            or p[0] not in PAIR
            or type(p[1]) is not int
            or abs(p[1]) != 1
        ):
            raise ValueError("one registered delivery lot only")
    return books


def _reserve(x, price, rate):
    return int(
        (Decimal(price * 100 * x.multiplier) * rate).to_integral_value(rounding=ROUND_CEILING)
    )


def account(tape, targets, cash):
    books = _books(tape, targets, cash)
    equity = cash
    held = None
    events = []
    for i, (day, book) in enumerate(books):
        target = targets[i - 1] if i else None
        variation = cost = fees = margin = 0
        if held:
            x = book[held[0]]
            variation = (x.settlement - x.previous) * x.multiplier * 100 * held[1]
            if equity + (x.close - x.previous) * x.multiplier * 100 * held[1] < _reserve(
                x, x.close, x.intraday
            ):
                raise ValueError("insufficient marked collateral")
        legs = _legs(held, target)
        quotes = {
            cid: Quote(cid, day, x.close * 100, x.settlement * 100, x.volume, True, True)
            for cid, x in book.items()
        }
        _check_execution(legs, quotes)
        fills = []
        for cid, delta, opening in legs:
            x = book[cid]
            variation += delta * x.multiplier * 100 * (x.settlement - x.close)
            fee = int(
                (x.fee * x.close * x.multiplier * 100).to_integral_value(rounding=ROUND_HALF_UP)
            )
            slip = x.tick * x.multiplier * 100
            cost += slip
            fees += fee
            fills.append(Fill(cid, "OPEN" if opening else "CLOSE", delta, x.close * 100, fee, slip))
        equity += variation - cost - fees
        if target:
            x = book[target[0]]
            margin = _reserve(x, x.settlement, x.margin)
            if equity - (x.settlement - x.close) * 100 * x.multiplier * target[1] < _reserve(
                x, x.close, x.intraday
            ):
                raise ValueError("insufficient execution collateral")
        if equity < margin:
            raise ValueError("insufficient settlement collateral")
        events.append(
            DeliverySettlement(
                day,
                variation,
                fees,
                cost,
                equity,
                margin,
                target,
                margin,
                equity - margin,
                tuple(fills),
            )
        )
        held = target
    return tuple(events)


def audit(tape, targets, cash):
    """Separate, yuan-based mark-to-close then close-to-settlement calculation."""
    books = _books(tape, targets, cash)
    result = []
    rolling = Decimal(cash) / 100
    positions = (None,) + targets[:-1]
    for i, (day, book) in enumerate(books):
        start = positions[i - 1] if i else None
        end = positions[i]
        fees = slip = deposit = 0
        pre = post = Decimal(0)
        fills = []
        if start:
            x = book[start[0]]
            pre = Decimal(x.close - books[i - 1][1][start[0]].settlement) * x.multiplier * start[1]
            if rolling + pre < x.close * x.multiplier * x.intraday:
                raise ValueError("maintenance failed")
        if start != end:
            for pos, direction, action in ((start, -1, "CLOSE"), (end, 1, "OPEN")):
                if pos is None:
                    continue
                x = book[pos[0]]
                if sum(f.contract == pos[0] for f in fills) >= x.volume:
                    raise ValueError("insufficient traded volume")
                charge = int(
                    (Decimal(x.multiplier * x.close) * x.fee).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                    * 100
                )
                impact = x.multiplier * x.tick * 100
                fees += charge
                slip += impact
                fills.append(
                    Fill(pos[0], action, direction * pos[1], x.close * 100, charge, impact)
                )
        rolling += pre - Decimal(fees + slip) / 100
        if end:
            x = book[end[0]]
            if rolling < x.close * x.multiplier * x.intraday:
                raise ValueError("execution margin failed")
            post = Decimal(x.settlement - x.close) * end[1] * x.multiplier
            deposit = int(
                (x.margin * x.multiplier * x.settlement).quantize(
                    Decimal(".01"), rounding=ROUND_CEILING
                )
                * 100
            )
        rolling += post
        balance = int(rolling * 100)
        if balance < deposit:
            raise ValueError("daily margin failed")
        result.append(
            DeliverySettlement(
                day,
                int((pre + post) * 100),
                fees,
                slip,
                balance,
                deposit,
                end,
                deposit,
                balance - deposit,
                tuple(fills),
            )
        )
    return tuple(result)


def compare(tape, targets, cash):
    events = account(tape, targets, cash)
    if events != audit(tape, targets, cash):
        raise ValueError("exchange accounting mismatch")
    return events
