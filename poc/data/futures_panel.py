"""Typed synthetic deliveries. A night belongs to its explicitly declared trading day."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from poc.data.local_daily import SHANGHAI
from poc.data.tdx_futures_daily import TdxFuturesBar

if TYPE_CHECKING:
    from poc.backtest.lab_futures_backtest import ContractSpec


@dataclass(frozen=True, slots=True)
class TradingDay:
    day: date
    night: date | None


@dataclass(frozen=True, slots=True)
class Delivery:
    spec: "ContractSpec"
    listed: date
    expiry: date


@dataclass(frozen=True, slots=True)
class ContractBar:
    contract: str
    daily: TdxFuturesBar
    can_buy: bool
    can_sell: bool
    night_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class FuturesPanel:
    market: str
    source: str
    calendar: tuple[TradingDay, ...]
    deliveries: tuple[Delivery, ...]
    bars: tuple[ContractBar, ...]
    rolls: tuple[date, ...]  # decisions in delivery order


def session_dates(calendar: tuple[TradingDay, ...]) -> tuple[date, ...]:
    if type(calendar) is not tuple or not calendar:
        raise ValueError("frozen calendar required")
    previous = None
    for session in calendar:
        if type(session) is not TradingDay or type(session.day) is not date:
            raise ValueError("typed trading day required")
        if previous and session.day <= previous:
            raise ValueError("unordered calendar")
        night = session.night
        if night is not None and (
            type(night) is not date or night >= session.day or (previous and night != previous)
        ):
            raise ValueError("ambiguous night session")
        previous = session.day
    return tuple(s.day for s in calendar)


def trading_day(calendar: tuple[TradingDay, ...], stamp: datetime) -> date:
    """DEV schedule, UTC+08. Friday night and its tail can belong to Monday."""
    if type(stamp) is not datetime or stamp.utcoffset() is None:
        raise ValueError("aware timestamp required")
    session_dates(calendar)
    local = stamp.astimezone(SHANGHAI)
    day, clock = local.date(), local.time()
    for session in calendar:
        if day == session.day and time(9) <= clock <= time(15):
            return session.day
        if session.night and (
            (day == session.night and clock >= time(21))
            or (day == session.night + timedelta(days=1) and clock <= time(2, 30))
        ):
            return session.day
    raise ValueError("outside declared sessions")


def _cents(price: Decimal, tick: int) -> int:
    if type(price) is not Decimal or not price.is_finite() or not 0 < price <= 10**12:
        raise ValueError("explicit finite positive price and settlement required")
    numerator, denominator = price.as_integer_ratio()
    cents, remainder = divmod(numerator * 100, denominator)
    if remainder or cents % tick:
        raise ValueError("price off tick")
    return cents


def daily_features(bar: TdxFuturesBar, tick: int) -> dict[str, int]:
    """Consume only in-memory synthetic bars, without opening an importer path."""
    if (
        type(bar) is not TdxFuturesBar
        or type(bar.trading_day) is not date
        or any(type(n) is not int or n < 0 for n in (bar.volume, bar.open_interest))
    ):
        raise ValueError("invalid daily bar")
    opening, high, low, close, settle = (
        _cents(value, tick) for value in (bar.open, bar.high, bar.low, bar.close, bar.settlement)
    )
    if not low <= min(opening, close, settle) <= max(opening, close, settle) <= high:
        raise ValueError("inconsistent synthetic daily range")
    return {
        "open": opening,
        "high": high,
        "low": low,
        "close": close,
        "settle": settle,
        "volume_lots": bar.volume,
    }
