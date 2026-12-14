"""A-share daily trading constraints: price limits, suspension and T+1.

Local synthetic slice toward M07-02. The rules here only classify exported daily
bars; historical exchange-rule changes, ST flags and IPO no-limit windows stay
open until formal authorized data exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from pathlib import Path

from poc.backtest.local_daily_close import close_ticks
from poc.data.local_daily import SHANGHAI, read_daily_csv


class ConstraintRejected(ValueError):
    """An order violates a local A-share trading constraint."""


class Tradability(str, Enum):
    NORMAL = "NORMAL"
    SUSPENDED = "SUSPENDED"
    LIMIT_UP = "LIMIT_UP"
    LIMIT_DOWN = "LIMIT_DOWN"

    @property
    def buyable(self) -> bool:
        return self in (Tradability.NORMAL, Tradability.LIMIT_DOWN)

    @property
    def sellable(self) -> bool:
        return self in (Tradability.NORMAL, Tradability.LIMIT_UP)


def limit_band(code: str, *, is_st: bool = False) -> Decimal:
    """Daily price-limit band by board; unknown codes fall back to the main board."""
    if is_st:
        return Decimal("0.05")
    if code.startswith(("300", "301", "688", "689")):
        return Decimal("0.20")
    if code.startswith(("8", "4", "920")):
        return Decimal("0.30")
    return Decimal("0.10")


def limit_prices(code: str, prev_close_ticks: int, *, is_st: bool = False) -> tuple[int, int]:
    """Return (lower, upper) limit prices in cent ticks, rounded half-up to one cent."""
    if type(prev_close_ticks) is not int or prev_close_ticks <= 0:
        raise ConstraintRejected("previous close must be positive integer ticks")
    prev = Decimal(prev_close_ticks) / 100
    band = limit_band(code, is_st=is_st)
    upper = (prev * (1 + band)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    lower = (prev * (1 - band)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(lower * 100), int(upper * 100)


def classify_day(
    code: str,
    prev_close_ticks: int | None,
    close_ticks: int,
    volume_lots: int,
    *,
    is_st: bool = False,
) -> Tradability:
    """Classify one trading day; the first day without a previous close has no limits."""
    if type(close_ticks) is not int or close_ticks <= 0:
        raise ConstraintRejected("close must be positive integer ticks")
    if type(volume_lots) is not int or volume_lots < 0:
        raise ConstraintRejected("volume must be integer lots")
    if volume_lots == 0:
        return Tradability.SUSPENDED
    if prev_close_ticks is None:
        return Tradability.NORMAL
    lower, upper = limit_prices(code, prev_close_ticks, is_st=is_st)
    if close_ticks >= upper:
        return Tradability.LIMIT_UP
    if close_ticks <= lower:
        return Tradability.LIMIT_DOWN
    return Tradability.NORMAL


@dataclass(frozen=True, slots=True)
class DayStatus:
    trading_day: date
    code: str
    close_ticks: int
    volume_lots: int
    tradability: Tradability
    lower_limit_ticks: int | None
    upper_limit_ticks: int | None


def classify_local_daily(csv_path: Path, *, is_st: bool = False) -> tuple[DayStatus, ...]:
    """Classify every exported daily bar in file order."""
    statuses: list[DayStatus] = []
    previous_close: int | None = None
    for bar in read_daily_csv(csv_path):
        code = bar.instrument.removeprefix("SYN_")
        close = close_ticks(bar.close)
        lots = bar.volume_lots
        tradability = classify_day(code, previous_close, close, lots, is_st=is_st)
        limits = (
            limit_prices(code, previous_close, is_st=is_st) if previous_close is not None else None
        )
        statuses.append(
            DayStatus(
                bar.available_at.astimezone(SHANGHAI).date(),
                code,
                close,
                lots,
                tradability,
                limits[0] if limits else None,
                limits[1] if limits else None,
            )
        )
        previous_close = close
    return tuple(statuses)


def trading_date(moment: datetime) -> date:
    """Calendar date of a timestamp in the A-share timezone."""
    if moment.utcoffset() is None:
        raise ConstraintRejected("timezone-aware trading timestamp required")
    return moment.astimezone(SHANGHAI).date()


@dataclass(slots=True)
class TPlusOneInventory:
    """Lots bought on a day become sellable from the next trading day."""

    _lots_by_day: dict[date, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self._lots_by_day.values())

    def buy(self, day: date, lots: int) -> None:
        if type(lots) is not int or lots <= 0:
            raise ConstraintRejected("buy lots must be a positive integer")
        self._lots_by_day[day] = self._lots_by_day.get(day, 0) + lots

    def sellable(self, day: date) -> int:
        return sum(lots for bought, lots in self._lots_by_day.items() if bought < day)

    def sell(self, day: date, lots: int) -> None:
        if type(lots) is not int or lots <= 0:
            raise ConstraintRejected("sell lots must be a positive integer")
        if lots > self.sellable(day):
            raise ConstraintRejected("T+1: lots bought today are not sellable today")
        remaining = lots
        for bought in sorted(self._lots_by_day):
            if bought >= day:
                break
            take = min(remaining, self._lots_by_day[bought])
            self._lots_by_day[bought] -= take
            remaining -= take
            if self._lots_by_day[bought] == 0:
                del self._lots_by_day[bought]
            if remaining == 0:
                break
