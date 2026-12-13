"""Deterministic OHLC limit-order matching for synthetic historical replay only.

This module has no broker adapter, network route, market-data provider, or live-order path.
It deliberately models all-or-none limit fills and must not be treated as exchange execution.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from hashlib import sha256
import json
import re
from typing import Literal


class MatchingRejected(ValueError):
    """The synthetic replay order or bar violates the matching contract."""


def _decimal(value: Decimal | str | int, field: str) -> Decimal:
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise MatchingRejected(f"{field} must be a finite decimal") from exc
    if not result.is_finite():
        raise MatchingRejected(f"{field} must be a finite decimal")
    return result


def _aware(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise MatchingRejected(f"{field} must be timezone-aware")
    return value


@dataclass(frozen=True, slots=True)
class SyntheticBar:
    instrument: str
    event_time: datetime
    available_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume_lots: int

    def __post_init__(self) -> None:
        if not isinstance(self.instrument, str) or re.fullmatch(r"SYN_[A-Z0-9_]{1,20}", self.instrument) is None:
            raise MatchingRejected("synthetic instrument required")
        _aware(self.event_time, "event_time")
        _aware(self.available_at, "available_at")
        if self.available_at < self.event_time:
            raise MatchingRejected("bar cannot be available before its event time")
        prices = tuple(_decimal(getattr(self, name), name) for name in ("open", "high", "low", "close"))
        if any(price <= 0 for price in prices):
            raise MatchingRejected("OHLC prices must be positive")
        opening, high, low, close = prices
        if low > min(opening, close) or high < max(opening, close) or low > high:
            raise MatchingRejected("inconsistent OHLC range")
        if type(self.volume_lots) is not int or self.volume_lots < 0:
            raise MatchingRejected("volume_lots must be a nonnegative integer")
        for name, value in zip(("open", "high", "low", "close"), prices):
            object.__setattr__(self, name, value)


@dataclass(frozen=True, slots=True)
class SyntheticLimitOrder:
    run_id: str
    ordinal: int
    instrument: str
    side: Literal["BUY", "SELL"]
    quantity_lots: int
    limit_price: Decimal
    submitted_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, str) or re.fullmatch(r"[0-9a-f]{32}", self.run_id) is None:
            raise MatchingRejected("synthetic replay run ID required")
        if not isinstance(self.instrument, str) or re.fullmatch(r"SYN_[A-Z0-9_]{1,20}", self.instrument) is None:
            raise MatchingRejected("synthetic instrument required")
        if self.side not in ("BUY", "SELL"):
            raise MatchingRejected("only BUY and SELL limit orders are supported")
        if type(self.ordinal) is not int or self.ordinal < 1 or type(self.quantity_lots) is not int or self.quantity_lots < 1:
            raise MatchingRejected("positive integer order ordinal and quantity required")
        _aware(self.submitted_at, "submitted_at")
        limit = _decimal(self.limit_price, "limit_price")
        if limit <= 0:
            raise MatchingRejected("limit price must be positive")
        object.__setattr__(self, "limit_price", limit)


@dataclass(frozen=True, slots=True)
class SyntheticFill:
    fill_id: str
    run_id: str
    ordinal: int
    instrument: str
    side: Literal["BUY", "SELL"]
    quantity_lots: int
    fill_price: Decimal
    fee: Decimal
    event_time: datetime
    bar_digest: str


def match_limit_order(
    order: SyntheticLimitOrder,
    bar: SyntheticBar,
    *,
    replay_time: datetime,
    tick_size: Decimal | str,
    fee_rate: Decimal | str = "0",
) -> SyntheticFill | None:
    """Return one deterministic all-or-none fill, or None if the limit is not executable.

    The bar must be available by replay_time and strictly later than order submission.
    This is a conservative fixture matcher: no partial fills, queue priority, or hidden liquidity.
    """
    _aware(replay_time, "replay_time")
    tick = _decimal(tick_size, "tick_size")
    fee_pct = _decimal(fee_rate, "fee_rate")
    if tick <= 0 or fee_pct < 0:
        raise MatchingRejected("tick_size must be positive and fee_rate nonnegative")
    if order.instrument != bar.instrument:
        raise MatchingRejected("order and bar instruments differ")
    if bar.event_time <= order.submitted_at:
        raise MatchingRejected("same-bar or pre-submission matching is forbidden")
    if bar.available_at > replay_time:
        raise MatchingRejected("bar is not yet available at replay time")
    if bar.volume_lots < order.quantity_lots:
        return None

    if order.side == "BUY":
        if bar.low > order.limit_price:
            return None
        raw_price = min(bar.open, order.limit_price)
    else:
        if bar.high < order.limit_price:
            return None
        raw_price = max(bar.open, order.limit_price)

    # Prices must be valid instrument ticks. A gap-open price is already a market price
    # and is rounded down only to avoid granting a better price than the observed bar.
    fill_price = (raw_price / tick).to_integral_value(rounding=ROUND_DOWN) * tick
    if fill_price <= 0:
        raise MatchingRejected("rounded fill price is invalid")
    notional = fill_price * order.quantity_lots
    fee = (notional * fee_pct).quantize(Decimal("0.00000001"))
    bar_record = {
        "instrument": bar.instrument,
        "event_time": bar.event_time.isoformat(),
        "available_at": bar.available_at.isoformat(),
        "open": str(bar.open), "high": str(bar.high), "low": str(bar.low),
        "close": str(bar.close), "volume_lots": bar.volume_lots,
    }
    bar_digest = sha256(json.dumps(bar_record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    identity = [order.run_id, order.ordinal, order.instrument, order.side, order.quantity_lots,
                str(order.limit_price), bar_digest, str(fill_price), str(fee)]
    fill_id = sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return SyntheticFill(
        fill_id, order.run_id, order.ordinal, order.instrument, order.side,
        order.quantity_lots, fill_price, fee, bar.event_time, bar_digest,
    )
