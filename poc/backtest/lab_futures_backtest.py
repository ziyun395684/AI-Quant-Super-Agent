"""Synthetic contract accounting only; explicit next-session targets, no live execution.

Prices and money are integer cents; multiplier is currency exposure per price unit.
Settlement is distinct from the execution close. No contract metadata is inferred.
"""

import json
import re
from dataclasses import asdict, dataclass
from datetime import date
from itertools import accumulate, pairwise


@dataclass(frozen=True, slots=True)
class ContractSpec:
    contract: str
    multiplier: int
    tick_cents: int
    initial_margin_bps: int
    maintenance_margin_bps: int
    open_fee_cents: int
    close_fee_cents: int
    slippage_ticks: int

    def __post_init__(self) -> None:
        if not isinstance(self.contract, str) or not re.fullmatch(
            r"SYN_[A-Z]+[0-9]{4}", self.contract
        ):
            raise ValueError("explicit synthetic delivery contract required; no continuous series")
        values = (
            self.multiplier,
            self.tick_cents,
            self.initial_margin_bps,
            self.maintenance_margin_bps,
            self.open_fee_cents,
            self.close_fee_cents,
            self.slippage_ticks,
        )
        if (
            any(type(v) is not int or not 0 <= v <= 1_000_000 for v in values)
            or not self.multiplier
            or not self.tick_cents
            or not 0 < self.maintenance_margin_bps <= self.initial_margin_bps <= 10_000
        ):
            raise ValueError("invalid explicit contract specification")


@dataclass(frozen=True, slots=True)
class Quote:
    contract: str
    day: date
    close: int
    settlement: int
    volume: int
    can_buy: bool
    can_sell: bool


@dataclass(frozen=True, slots=True)
class Session:
    day: date
    quotes: tuple[Quote, ...]
    # Decision after this session's settlement, executed on the next declared session.
    target: tuple[str, int] | None


@dataclass(frozen=True, slots=True)
class Settlement:
    day: date
    variation: int
    fees: int
    slippage: int
    equity: int
    margin: int
    position: tuple[str, int] | None


@dataclass(frozen=True, slots=True)
class Fill:
    contract: str
    action: str
    delta: int
    close: int
    fee: int
    slippage: int


@dataclass(frozen=True, slots=True)
class DeliverySettlement(Settlement):
    maintenance: int
    available: int
    legs: tuple[Fill, ...]


def _margin(spec: ContractSpec, price: int, units: int, bps: int) -> int:
    return (price * spec.multiplier * abs(units) * bps + 9999) // 10_000


def _inputs(
    specs: tuple[ContractSpec, ...],
    sessions: tuple[Session, ...],
    calendar: tuple[date, ...],
    cash: int,
):
    if type(cash) is not int or cash <= 0 or not specs or len(sessions) < 2:
        raise ValueError("positive cash, specs and two sessions required")
    if any(type(s) is not ContractSpec for s in specs):
        raise ValueError("explicit contract specifications required")
    if any(type(s) is not Session or type(s.quotes) is not tuple for s in sessions):
        raise ValueError("typed sessions required")
    by_id = {s.contract: s for s in specs}
    if (
        len(by_id) != len(specs)
        or tuple(s.day for s in sessions) != calendar
        or any(type(day) is not date for day in calendar)
        or any(a >= b for a, b in pairwise(calendar))
    ):
        raise ValueError("duplicate contract or invalid session calendar")
    books = []
    for session in sessions:
        book = {}
        for q in session.quotes:
            if type(q) is not Quote or not isinstance(q.contract, str):
                raise ValueError("typed quote required")
            spec = by_id.get(q.contract)
            if (
                spec is None
                or q.contract in book
                or q.day != session.day
                or any(
                    type(v) is not int or v <= 0 or v % spec.tick_cents
                    for v in (q.close, q.settlement)
                )
                or type(q.volume) is not int
                or q.volume < 0
                or type(q.can_buy) is not bool
                or type(q.can_sell) is not bool
            ):
                raise ValueError("invalid, missing or cross-session quote")
            book[q.contract] = q
        if session.target is not None:
            if type(session.target) is not tuple or len(session.target) != 2:
                raise ValueError("typed target required")
            contract, units = session.target
            if (
                not isinstance(contract, str)
                or contract not in book
                or type(units) is not int
                or not 0 < abs(units) <= 100
            ):
                raise ValueError("unknown contract or invalid target")
        books.append(book)
    return by_id, books


def _quote(book: dict[str, Quote], contract: str) -> Quote:
    if contract not in book:
        raise ValueError("required contract quote missing on declared session")
    return book[contract]


def _legs(old: tuple[str, int] | None, new: tuple[str, int] | None):
    if old == new:
        return ()
    # Explicit close/open, including both legs of a reversal or roll.
    if old and new and old[0] == new[0] and old[1] * new[1] > 0:
        change = new[1] - old[1]
        return ((old[0], change, abs(new[1]) > abs(old[1])),)
    return tuple(
        leg
        for leg in (
            (old[0], -old[1], False) if old else None,
            (new[0], new[1], True) if new else None,
        )
        if leg is not None
    )


def _check_execution(legs, book):
    volumes = {}
    for contract, delta, _ in legs:
        q = _quote(book, contract)
        volumes[contract] = volumes.get(contract, 0) + abs(delta)
        if volumes[contract] > q.volume or not (q.can_buy if delta > 0 else q.can_sell):
            raise ValueError("insufficient liquidity or blocked execution side")


def run_event_accounting(
    specs: tuple[ContractSpec, ...],
    sessions: tuple[Session, ...],
    *,
    calendar: tuple[date, ...],
    initial_cash: int,
    detailed: bool = False,
) -> tuple[Settlement, ...]:
    by_id, books = _inputs(specs, sessions, calendar, initial_cash)
    equity = initial_cash
    held = None
    rows = [
        DeliverySettlement(calendar[0], 0, 0, 0, equity, 0, None, 0, equity, ())
        if detailed
        else Settlement(calendar[0], 0, 0, 0, equity, 0, None)
    ]
    for i in range(1, len(sessions)):
        book, prior = books[i], books[i - 1]
        target = sessions[i - 1].target
        variation = fees = slippage = 0
        if held:
            cid, units = held
            spec, q = by_id[cid], _quote(book, cid)
            previous = _quote(prior, cid)
            # Check maintenance at execution close before any new order.
            marked = equity + units * spec.multiplier * (q.close - previous.settlement)
            if marked < _margin(spec, q.close, units, spec.maintenance_margin_bps):
                raise ValueError(
                    "maintenance margin insufficient; stop without assumed liquidation"
                )
            variation = units * spec.multiplier * (q.settlement - previous.settlement)
        legs = _legs(held, target)
        _check_execution(legs, book)
        fills = []
        for cid, delta, opening in legs:
            spec, q = by_id[cid], book[cid]
            variation += delta * spec.multiplier * (q.settlement - q.close)
            fee = abs(delta) * (spec.open_fee_cents if opening else spec.close_fee_cents)
            cost = abs(delta) * spec.multiplier * spec.tick_cents * spec.slippage_ticks
            fees += fee
            slippage += cost
            fills.append(Fill(cid, "OPEN" if opening else "CLOSE", delta, q.close, fee, cost))
        equity += variation - fees - slippage
        margin = maintenance = 0
        if target:
            cid, units = target
            spec, q = by_id[cid], _quote(book, cid)
            margin = _margin(spec, q.settlement, units, spec.initial_margin_bps)
            maintenance = _margin(spec, q.settlement, units, spec.maintenance_margin_bps)
            # Also require funding at fill, not just after favorable settlement.
            at_close = equity - units * spec.multiplier * (q.settlement - q.close)
            if at_close < _margin(spec, q.close, units, spec.initial_margin_bps):
                raise ValueError("initial margin insufficient at execution")
        if equity < margin:
            raise ValueError("insufficient settlement margin or equity")
        held = target
        values = calendar[i], variation, fees, slippage, equity, margin, held
        rows.append(
            DeliverySettlement(*values, maintenance, equity - margin, tuple(fills))
            if detailed
            else Settlement(*values)
        )
    return tuple(rows)


def _batch_fills(old, new, book, specs):
    """Count contracts carried through the close on each side of the inventory."""
    fills = []
    for cid in dict.fromkeys(pos[0] for pos in (old, new) if pos):
        before = old[1] if old and old[0] == cid else 0
        after = new[1] if new and new[0] == cid else 0
        carried = min(abs(before), abs(after)) if before * after > 0 else 0
        closed, opened = abs(before) - carried, abs(after) - carried
        quote, spec = _quote(book, cid), specs[cid]
        if closed + opened > quote.volume or (
            (after > before and not quote.can_buy) or (after < before and not quote.can_sell)
        ):
            raise ValueError("insufficient liquidity or blocked execution side")
        cost = spec.tick_cents * spec.slippage_ticks * spec.multiplier
        if closed:
            fills.append(
                Fill(
                    cid,
                    "CLOSE",
                    closed if before < 0 else -closed,
                    quote.close,
                    closed * spec.close_fee_cents,
                    closed * cost,
                )
            )
        if opened:
            fills.append(
                Fill(
                    cid,
                    "OPEN",
                    opened if after > 0 else -opened,
                    quote.close,
                    opened * spec.open_fee_cents,
                    opened * cost,
                )
            )
    return tuple(fills)


def _reserve(notional, rate):
    return -(-(abs(notional) * rate) // 10_000)


def run_batch_accounting(
    specs: tuple[ContractSpec, ...],
    sessions: tuple[Session, ...],
    *,
    calendar: tuple[date, ...],
    initial_cash: int,
    detailed: bool = False,
) -> tuple[Settlement, ...]:
    """Independent close-to-close decomposition; same target tape and cost rules."""
    by_id, books = _inputs(specs, sessions, calendar, initial_cash)
    positions = (None, *(s.target for s in sessions[:-1]))
    variations, fees, costs, margins, close_margins, to_close, after_close = (
        [0],
        [0],
        [0],
        [0],
        [0],
        [0],
        [0],
    )
    executions = [()]
    reserves = [0]
    for i, (old, new) in enumerate(pairwise(positions), 1):
        book, previous = books[i], books[i - 1]
        # Independent split: yesterday's holdings until today's close, new holdings thereafter.
        pre = post = required = maintenance = required_close = 0
        if old:
            cid, units = old
            spec, q = by_id[cid], _quote(book, cid)
            pre = units * spec.multiplier * (q.close - _quote(previous, cid).settlement)
            maintenance = _reserve(units * spec.multiplier * q.close, spec.maintenance_margin_bps)
        reserve = 0
        if new:
            cid, units = new
            spec, q = by_id[cid], _quote(book, cid)
            exposure = units * spec.multiplier
            post = exposure * (q.settlement - q.close)
            required = _reserve(exposure * q.settlement, spec.initial_margin_bps)
            required_close = _reserve(exposure * q.close, spec.initial_margin_bps)
            reserve = _reserve(exposure * q.settlement, spec.maintenance_margin_bps)
        fills = _batch_fills(old, new, book, by_id)
        executions.append(fills)
        reserves.append(reserve)
        fees.append(sum(f.fee for f in fills))
        costs.append(sum(f.slippage for f in fills))
        variations.append(pre + post)
        margins.append(required)
        close_margins.append(required_close)
        to_close.append((pre, maintenance))
        after_close.append(post)
    equities = tuple(
        accumulate(
            (v - f - s for v, f, s in zip(variations, fees, costs, strict=True)),
            initial=initial_cash,
        )
    )[1:]
    for i in range(1, len(equities)):
        pre, maintenance = to_close[i]
        if positions[i - 1] and equities[i - 1] + pre < maintenance:
            raise ValueError("maintenance margin insufficient; stop without assumed liquidation")
        if positions[i] and equities[i] - after_close[i] < close_margins[i]:
            raise ValueError("initial margin insufficient at execution")
        if equities[i] < margins[i]:
            raise ValueError("insufficient settlement margin or equity")
    return tuple(
        DeliverySettlement(*row, reserves[i], equities[i] - margins[i], executions[i])
        if detailed
        else Settlement(*row)
        for i, row in enumerate(
            zip(calendar, variations, fees, costs, equities, margins, positions, strict=True)
        )
    )


def compare_accounting(
    specs: tuple[ContractSpec, ...],
    sessions: tuple[Session, ...],
    *,
    calendar: tuple[date, ...],
    initial_cash: int,
) -> bytes:
    """Return deterministic fixture evidence only if both accounting paths agree."""
    event = run_event_accounting(specs, sessions, calendar=calendar, initial_cash=initial_cash)
    batch = run_batch_accounting(specs, sessions, calendar=calendar, initial_cash=initial_cash)
    if event != batch:
        raise ValueError("futures accounting engines disagree")
    return json.dumps(
        {
            "format": "LAB_FUTURES_ACCOUNTING_V1",
            "scope": "LAB_OFFLINE",
            "source": "SYNTHETIC",
            "market_executability": "NOT_EVALUATED",
            "initial_cash": initial_cash,
            "calendar": calendar,
            "specs": [asdict(s) for s in specs],
            "sessions": [asdict(s) for s in sessions],
            "settlements": [asdict(r) for r in event],
        },
        default=date.isoformat,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
