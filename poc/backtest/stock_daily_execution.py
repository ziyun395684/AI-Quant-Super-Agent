"""Restricted, versioned daily stock execution with explicit market rules.

The legacy synthetic close fixture in ``synthetic_close_accounting`` stays intact.
This module is the T11 execution boundary: strategies only receive a
point-in-time feature view, fills use raw prices and the versioned NEXT_CLOSE
policy, and every rule/cost input must be explicit. Missing institutional or
adjustment basis is reported as EXPLORATORY rather than silently treated as zero.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise

from poc.backtest.local_daily_constraints import classify_day

ENGINE = "stock-daily-execution-v1"


class ExecutionRejected(ValueError):
    """A signal, order, rule or accounting input violates the execution contract."""


class FillPolicy(str, Enum):
    NEXT_CLOSE = "NEXT_CLOSE_V1"
    NEXT_OPEN_V1 = "NEXT_OPEN_V1"


def _require_int(value: object, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ExecutionRejected(f"{name} must be an integer >= {minimum}")
    return value


def _require_fraction(value: object, name: str) -> Fraction:
    if value is None:
        raise ExecutionRejected(f"missing institutional cost basis: {name}")
    if type(value) is not Fraction:
        raise ExecutionRejected(f"{name} must be an explicit Fraction")
    if value < 0:
        raise ExecutionRejected(f"{name} must be nonnegative")
    return value


def _round_half_up(value: Fraction) -> int:
    if value < 0:
        raise ExecutionRejected("fee value must be nonnegative")
    return int((value + Fraction(1, 2)) // 1)


@dataclass(frozen=True, slots=True)
class MarketRules:
    version: str
    lot_size: int
    commission_rate: Fraction
    commission_min_ticks: int
    stamp_duty_rate: Fraction
    transfer_fee_rate: Fraction
    slippage_ticks: int
    max_volume_participation: Fraction
    t_plus_one: bool
    partial_fills: bool
    basis_ref: str | None = None
    adjustment_basis_ref: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ExecutionRejected("market rules version is required")
        _require_int(self.lot_size, "lot size", minimum=1)
        _require_fraction(self.commission_rate, "commission_rate")
        _require_int(self.commission_min_ticks, "commission_min_ticks")
        _require_fraction(self.stamp_duty_rate, "stamp_duty_rate")
        _require_fraction(self.transfer_fee_rate, "transfer_fee_rate")
        _require_int(self.slippage_ticks, "slippage_ticks")
        _require_fraction(self.max_volume_participation, "max_volume_participation")
        if not 0 < self.max_volume_participation <= 1:
            raise ExecutionRejected("max_volume_participation must be in (0, 1]")
        if type(self.t_plus_one) is not bool or type(self.partial_fills) is not bool:
            raise ExecutionRejected("t_plus_one and partial_fills must be boolean")
        for name in ("basis_ref", "adjustment_basis_ref"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ExecutionRejected(f"{name} must be a nonempty string when supplied")

    @property
    def evidence_class(self) -> str:
        if self.basis_ref is not None and self.adjustment_basis_ref is not None:
            return "REFERENCED"
        return "EXPLORATORY"

    @property
    def limitations(self) -> tuple[str, ...]:
        items = [
            "SYNTHETIC_DAILY_BAR_ASSUMPTIONS",
            "HISTORICAL_RULES_AND_LOT_SIZES_NOT_VERIFIED",
        ]
        if self.basis_ref is None:
            items.append("INSTITUTIONAL_COST_BASIS_MISSING")
        if self.adjustment_basis_ref is None:
            items.append("ADJUSTMENT_BASIS_MISSING")
        return tuple(items)

    def as_dict(self) -> dict:
        return {
            "version": self.version,
            "lot_size": self.lot_size,
            "commission_rate": str(self.commission_rate),
            "commission_min_ticks": self.commission_min_ticks,
            "stamp_duty_rate": str(self.stamp_duty_rate),
            "transfer_fee_rate": str(self.transfer_fee_rate),
            "slippage_ticks": self.slippage_ticks,
            "max_volume_participation": str(self.max_volume_participation),
            "t_plus_one": self.t_plus_one,
            "partial_fills": self.partial_fills,
            "basis_ref": self.basis_ref,
            "adjustment_basis_ref": self.adjustment_basis_ref,
        }


@dataclass(frozen=True, slots=True)
class DailyBar:
    day: date
    symbol: str
    open_at: datetime
    close_at: datetime
    open_ticks: int
    close_ticks: int
    feature_close_ticks: int
    volume_lots: int
    is_st: bool = False

    def __post_init__(self) -> None:
        if type(self.day) is not date:
            raise ExecutionRejected("daily bar day must be a date")
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ExecutionRejected("daily bar symbol is required")
        if (
            not isinstance(self.open_at, datetime)
            or not isinstance(self.close_at, datetime)
            or self.open_at.utcoffset() is None
            or self.close_at.utcoffset() is None
        ):
            raise ExecutionRejected("daily bar timestamps must be timezone-aware")
        if self.open_at >= self.close_at:
            raise ExecutionRejected("daily bar open must precede close")
        for name in ("open_ticks", "close_ticks", "feature_close_ticks"):
            _require_int(getattr(self, name), name, minimum=1)
        _require_int(self.volume_lots, "volume_lots")
        if type(self.is_st) is not bool:
            raise ExecutionRejected("is_st must be boolean")


@dataclass(frozen=True, slots=True)
class FeatureView:
    symbol: str
    day: date
    visible_at: datetime
    feature_price_ticks: int


@dataclass(frozen=True, slots=True)
class CorporateAction:
    cash_dividend_ticks_per_share: int = 0
    split_ratio: Fraction = Fraction(1, 1)

    def __post_init__(self) -> None:
        _require_int(self.cash_dividend_ticks_per_share, "cash dividend", minimum=0)
        if type(self.split_ratio) is not Fraction or self.split_ratio <= 0:
            raise ExecutionRejected("split ratio must be a positive Fraction")


@dataclass(frozen=True, slots=True)
class Fill:
    order_id: str
    side: str
    lots: int
    shares: int
    price_ticks: int
    fee_ticks: int


@dataclass(frozen=True, slots=True)
class OrderLedgerEvent:
    order_id: str
    symbol: str
    submitted_day: date
    signal_visible_at: datetime
    earliest_fill_day: date | None
    earliest_fill_at: datetime | None
    attempt_day: date
    side: str
    target_lots: int
    requested_lots: int
    filled_lots: int
    price_ticks: int | None
    fee_ticks: int
    status: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class PendingOrder:
    order_id: str
    symbol: str
    submitted_day: date
    signal_visible_at: datetime
    earliest_fill_day: date | None
    earliest_fill_at: datetime | None
    side: str
    target_lots: int
    remaining_lots: int
    last_reason: str | None


@dataclass(frozen=True, slots=True)
class CorporateActionLedger:
    day: date
    symbol: str
    cash_dividend_ticks_per_share: int
    dividend_ticks: int
    units_before: int
    split_ratio: Fraction
    units_after: int


@dataclass(frozen=True, slots=True)
class DayLedger:
    day: date
    close_ticks: int
    cash_ticks: int
    units: int
    fees_ticks: int
    fills: tuple[Fill, ...]
    equity_ticks: int
    pending_lots: int
    desired_target_lots: int
    dividend_ticks: int
    split_units: int


class PositionLots:
    """Share inventory with acquisition-day T+1 sellability."""

    def __init__(self) -> None:
        self._lots: dict[date, int] = {}

    @property
    def total(self) -> int:
        return sum(self._lots.values())

    def buy(self, day: date, shares: int) -> None:
        if type(day) is not date:
            raise ExecutionRejected("purchase day must be a date")
        _require_int(shares, "shares", minimum=1)
        self._lots[day] = self._lots.get(day, 0) + shares

    def sellable(self, day: date, *, t_plus_one: bool = True) -> int:
        if type(day) is not date:
            raise ExecutionRejected("sell day must be a date")
        if t_plus_one:
            return sum(shares for bought, shares in self._lots.items() if bought < day)
        return sum(shares for bought, shares in self._lots.items() if bought <= day)

    def sell(self, day: date, shares: int, *, t_plus_one: bool = True) -> None:
        if type(day) is not date:
            raise ExecutionRejected("sell day must be a date")
        _require_int(shares, "shares", minimum=1)
        available = self.sellable(day, t_plus_one=t_plus_one)
        if shares > available:
            if t_plus_one:
                raise ExecutionRejected("T+1: lots bought today are not sellable today")
            raise ExecutionRejected("cannot sell shares not acquired by the sell day")
        remaining = shares
        for bought in sorted(self._lots):
            if t_plus_one and bought >= day:
                break
            if not t_plus_one and bought > day:
                break
            take = min(remaining, self._lots[bought])
            self._lots[bought] -= take
            remaining -= take
            if self._lots[bought] == 0:
                del self._lots[bought]
            if remaining == 0:
                break

    def split(self, ratio: Fraction) -> None:
        if type(ratio) is not Fraction or ratio <= 0:
            raise ExecutionRejected("split ratio must be a positive Fraction")
        updated: dict[date, int] = {}
        for bought, shares in self._lots.items():
            scaled = Fraction(shares) * ratio
            if scaled.denominator != 1:
                raise ExecutionRejected("fractional share split requires an explicit basis")
            updated[bought] = scaled.numerator
        self._lots = updated


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    engine: str
    baseline: str
    rules: MarketRules
    policy: FillPolicy
    days: tuple[DayLedger, ...]
    orders: tuple[OrderLedgerEvent, ...]
    corporate_actions: tuple[CorporateActionLedger, ...]
    pending_orders: tuple[PendingOrder, ...]
    evidence_class: str
    limitations: tuple[str, ...]

    @property
    def total_fees_ticks(self) -> int:
        return sum(day.fees_ticks for day in self.days)

    @property
    def final_equity_ticks(self) -> int:
        return self.days[-1].equity_ticks if self.days else 0

    @property
    def fills(self) -> tuple[Fill, ...]:
        return tuple(fill for day in self.days for fill in day.fills)

    @property
    def completed_trades(self) -> int:
        return sum(1 for fill in self.fills if fill.side == "SELL")

    @property
    def no_fill(self) -> bool:
        return len(self.fills) == 0

    @property
    def baseline_outcome(self) -> str:
        if self.no_fill:
            return "NO_FILL"
        if self.days and self.days[-1].units == 0:
            return "FLAT"
        return "OPEN_POSITION"


def _plain_code(symbol: str) -> str:
    plain = symbol.removeprefix("SYN_")
    if len(plain) >= 6 and plain[-6:].isdigit():
        return plain[-6:]
    return plain


def _validate_policy(fill_policy: FillPolicy | str) -> FillPolicy:
    try:
        policy = FillPolicy(fill_policy)
    except ValueError as error:
        raise ExecutionRejected(
            f"fill policy {fill_policy!r} is closed until separately tested"
        ) from error
    if policy is not FillPolicy.NEXT_CLOSE:
        raise ExecutionRejected(f"fill policy {policy.value} is closed until separately tested")
    return policy


def _validate_bars(bars: Sequence[DailyBar], rules: MarketRules) -> tuple[DailyBar, ...]:
    if not isinstance(rules, MarketRules):
        raise ExecutionRejected("explicit MarketRules are required")
    sequential = tuple(bars)
    if not sequential:
        raise ExecutionRejected("at least one daily bar is required")
    if any(not isinstance(bar, DailyBar) for bar in sequential):
        raise ExecutionRejected("all bars must be DailyBar values")
    if len({bar.symbol for bar in sequential}) != 1:
        raise ExecutionRejected("one symbol per execution run is required")
    for previous, current in pairwise(sequential):
        if current.close_at <= previous.close_at or current.day <= previous.day:
            raise ExecutionRejected("daily bars must be strictly ordered in time")
    return sequential


def _validate_actions(
    corporate_actions: Mapping[date, CorporateAction] | None,
) -> dict[date, CorporateAction]:
    if corporate_actions is None:
        return {}
    if not isinstance(corporate_actions, Mapping):
        raise ExecutionRejected("corporate actions must be a mapping by trading day")
    actions: dict[date, CorporateAction] = {}
    for day, action in corporate_actions.items():
        if type(day) is not date or not isinstance(action, CorporateAction):
            raise ExecutionRejected("corporate action entries must be date -> CorporateAction")
        actions[day] = action
    return actions


def _units_lots(inventory: PositionLots, rules: MarketRules) -> int:
    if inventory.total % rules.lot_size:
        raise ExecutionRejected("position is not a whole number of lots")
    return inventory.total // rules.lot_size


def _validate_target(target: object) -> int:
    if type(target) is not int or target < 0 or target > 10_000_000:
        raise ExecutionRejected("strategy target lots must be a nonnegative integer")
    return target


def _order_id(
    symbol: str,
    submitted_day: date,
    signal_visible_at: datetime,
    target_lots: int,
    side: str,
    rules_version: str,
) -> str:
    raw = (
        f"{rules_version}|{symbol}|{submitted_day.isoformat()}|"
        f"{signal_visible_at.isoformat()}|{target_lots}|{side}"
    )
    return sha256(raw.encode("utf-8")).hexdigest()[:16]


def _fee_ticks(value_ticks: int, side: str, rules: MarketRules) -> int:
    commission = max(
        rules.commission_min_ticks,
        _round_half_up(Fraction(value_ticks) * rules.commission_rate),
    )
    stamp = _round_half_up(Fraction(value_ticks) * rules.stamp_duty_rate) if side == "SELL" else 0
    transfer = _round_half_up(Fraction(value_ticks) * rules.transfer_fee_rate)
    return commission + stamp + transfer


def _max_affordable_lots(
    cash_ticks: int, price_ticks: int, rules: MarketRules, requested_lots: int
) -> int:
    low, high = 0, requested_lots
    while low < high:
        middle = (low + high + 1) // 2
        value = middle * rules.lot_size * price_ticks
        cost = value + _fee_ticks(value, "BUY", rules)
        if cost <= cash_ticks:
            low = middle
        else:
            high = middle - 1
    return low


def _apply_action(
    bar: DailyBar,
    action: CorporateAction,
    inventory: PositionLots,
    cash_ticks: int,
    pending_target_lots: int,
) -> tuple[int, int, int, int, CorporateActionLedger]:
    units_before = inventory.total
    dividend = units_before * action.cash_dividend_ticks_per_share
    cash_ticks += dividend
    if action.split_ratio != 1:
        inventory.split(action.split_ratio)
        adjusted = Fraction(pending_target_lots) * action.split_ratio
        if adjusted.denominator != 1:
            raise ExecutionRejected(
                "fractional pending target after split requires an explicit basis"
            )
        pending_target_lots = adjusted.numerator
    ledger = CorporateActionLedger(
        day=bar.day,
        symbol=bar.symbol,
        cash_dividend_ticks_per_share=action.cash_dividend_ticks_per_share,
        dividend_ticks=dividend,
        units_before=units_before,
        split_ratio=action.split_ratio,
        units_after=inventory.total,
    )
    return (
        cash_ticks,
        pending_target_lots,
        dividend,
        inventory.total - units_before,
        ledger,
    )


def _reject_event(
    *,
    order_id: str,
    bar: DailyBar,
    submitted_day: date,
    signal_visible_at: datetime,
    earliest_fill_day: date | None,
    earliest_fill_at: datetime | None,
    side: str,
    target_lots: int,
    requested_lots: int,
    reason: str,
) -> OrderLedgerEvent:
    return OrderLedgerEvent(
        order_id=order_id,
        symbol=bar.symbol,
        submitted_day=submitted_day,
        signal_visible_at=signal_visible_at,
        earliest_fill_day=earliest_fill_day,
        earliest_fill_at=earliest_fill_at,
        attempt_day=bar.day,
        side=side,
        target_lots=target_lots,
        requested_lots=requested_lots,
        filled_lots=0,
        price_ticks=None,
        fee_ticks=0,
        status="REJECTED",
        reason=reason,
    )


def _try_fill(
    *,
    rules: MarketRules,
    bar: DailyBar,
    prev_close_ticks: int | None,
    side: str,
    target_lots: int,
    requested_lots: int,
    inventory: PositionLots,
    cash_ticks: int,
    order_id: str,
    submitted_day: date,
    signal_visible_at: datetime,
    earliest_fill_day: date | None,
    earliest_fill_at: datetime | None,
) -> tuple[int, OrderLedgerEvent, Fill | None]:
    status = classify_day(
        _plain_code(bar.symbol),
        prev_close_ticks,
        bar.close_ticks,
        bar.volume_lots,
        is_st=bar.is_st,
    )
    common = {
        "order_id": order_id,
        "bar": bar,
        "submitted_day": submitted_day,
        "signal_visible_at": signal_visible_at,
        "earliest_fill_day": earliest_fill_day,
        "earliest_fill_at": earliest_fill_at,
        "side": side,
        "target_lots": target_lots,
        "requested_lots": requested_lots,
    }
    if side == "BUY" and not status.buyable:
        return (
            cash_ticks,
            _reject_event(**common, reason=status.value),
            None,
        )
    if side == "SELL" and not status.sellable:
        return (
            cash_ticks,
            _reject_event(**common, reason=status.value),
            None,
        )
    price_ticks = bar.close_ticks + (
        rules.slippage_ticks if side == "BUY" else -rules.slippage_ticks
    )
    if price_ticks <= 0:
        return (
            cash_ticks,
            _reject_event(**common, reason="INVALID_SLIPPAGE_PRICE"),
            None,
        )
    capacity_lots = (
        bar.volume_lots * rules.max_volume_participation.numerator
    ) // rules.max_volume_participation.denominator
    limiting: list[str] = []
    if capacity_lots < requested_lots:
        limiting.append("VOLUME_LIMIT")
    if side == "BUY":
        affordable = _max_affordable_lots(cash_ticks, price_ticks, rules, requested_lots)
        fill_lots = min(requested_lots, capacity_lots, affordable)
        if affordable < requested_lots:
            limiting.append("INSUFFICIENT_CASH")
    else:
        sellable_lots = inventory.sellable(bar.day, t_plus_one=rules.t_plus_one) // rules.lot_size
        fill_lots = min(requested_lots, capacity_lots, sellable_lots)
        if sellable_lots < requested_lots:
            limiting.append("T_PLUS_ONE")
    if fill_lots <= 0 or (fill_lots < requested_lots and not rules.partial_fills):
        reason = limiting[0] if limiting else "PARTIAL_FILL_DISABLED"
        return (
            cash_ticks,
            _reject_event(**common, reason=reason),
            None,
        )
    shares = fill_lots * rules.lot_size
    value = shares * price_ticks
    fee = _fee_ticks(value, side, rules)
    if side == "BUY":
        new_cash = cash_ticks - value - fee
        if new_cash < 0:
            return (
                cash_ticks,
                _reject_event(**common, reason="INSUFFICIENT_CASH"),
                None,
            )
        inventory.buy(bar.day, shares)
    else:
        new_cash = cash_ticks + value - fee
        if new_cash < 0:
            return (
                cash_ticks,
                _reject_event(**common, reason="INSUFFICIENT_CASH"),
                None,
            )
        inventory.sell(bar.day, shares, t_plus_one=rules.t_plus_one)
    fill = Fill(
        order_id=order_id,
        side=side,
        lots=fill_lots,
        shares=shares,
        price_ticks=price_ticks,
        fee_ticks=fee,
    )
    event = OrderLedgerEvent(
        order_id=order_id,
        symbol=bar.symbol,
        submitted_day=submitted_day,
        signal_visible_at=signal_visible_at,
        earliest_fill_day=earliest_fill_day,
        earliest_fill_at=earliest_fill_at,
        attempt_day=bar.day,
        side=side,
        target_lots=target_lots,
        requested_lots=requested_lots,
        filled_lots=fill_lots,
        price_ticks=price_ticks,
        fee_ticks=fee,
        status="FILLED" if fill_lots == requested_lots else "PARTIAL",
        reason=None if fill_lots == requested_lots else (limiting[0] if limiting else None),
    )
    return new_cash, event, fill


def _cancel_event(
    *,
    order_id: str,
    bar: DailyBar,
    submitted_day: date,
    signal_visible_at: datetime,
    earliest_fill_day: date | None,
    earliest_fill_at: datetime | None,
    side: str,
    target_lots: int,
    units_lots: int,
) -> OrderLedgerEvent:
    return OrderLedgerEvent(
        order_id=order_id,
        symbol=bar.symbol,
        submitted_day=submitted_day,
        signal_visible_at=signal_visible_at,
        earliest_fill_day=earliest_fill_day,
        earliest_fill_at=earliest_fill_at,
        attempt_day=bar.day,
        side=side,
        target_lots=target_lots,
        requested_lots=abs(target_lots - units_lots),
        filled_lots=0,
        price_ticks=None,
        fee_ticks=0,
        status="CANCELLED",
        reason="TARGET_CHANGED",
    )


def _terminal_pending(
    *,
    rules: MarketRules,
    bar: DailyBar,
    inventory: PositionLots,
    pending_target_lots: int,
    pending_submitted_day: date | None,
    pending_signal_visible_at: datetime | None,
    pending_earliest_fill_day: date | None,
    pending_earliest_fill_at: datetime | None,
    pending_last_reason: str | None,
) -> tuple[PendingOrder, ...]:
    if pending_signal_visible_at is None or pending_submitted_day is None:
        return ()
    units_lots = _units_lots(inventory, rules)
    if pending_target_lots == units_lots:
        return ()
    delta = pending_target_lots - units_lots
    side = "BUY" if delta > 0 else "SELL"
    return (
        PendingOrder(
            order_id=_order_id(
                bar.symbol,
                pending_submitted_day,
                pending_signal_visible_at,
                pending_target_lots,
                side,
                rules.version,
            ),
            symbol=bar.symbol,
            submitted_day=pending_submitted_day,
            signal_visible_at=pending_signal_visible_at,
            earliest_fill_day=pending_earliest_fill_day,
            earliest_fill_at=pending_earliest_fill_at,
            side=side,
            target_lots=pending_target_lots,
            remaining_lots=abs(delta),
            last_reason=pending_last_reason,
        ),
    )


def _validate_run_inputs(
    bars: Sequence[DailyBar],
    rules: MarketRules,
    strategy: Callable[[FeatureView], int],
    initial_cash_ticks: int,
    fill_policy: FillPolicy | str,
    corporate_actions: Mapping[date, CorporateAction] | None,
) -> tuple[
    tuple[DailyBar, ...],
    FillPolicy,
    dict[date, CorporateAction],
]:
    sequential = _validate_bars(bars, rules)
    policy = _validate_policy(fill_policy)
    if not callable(strategy):
        raise ExecutionRejected("strategy must be callable")
    _require_int(initial_cash_ticks, "initial cash", minimum=1)
    actions = _validate_actions(corporate_actions)
    bar_days = {bar.day for bar in sequential}
    if any(day not in bar_days for day in actions):
        raise ExecutionRejected("corporate action day is not present in the bars")
    return sequential, policy, actions


def run_event_engine(
    bars: Sequence[DailyBar],
    rules: MarketRules,
    strategy: Callable[[FeatureView], int],
    *,
    initial_cash_ticks: int,
    baseline: str = "CUSTOM",
    fill_policy: FillPolicy | str = FillPolicy.NEXT_CLOSE,
    corporate_actions: Mapping[date, CorporateAction] | None = None,
) -> ExecutionResult:
    """Run the event-driven engine; signals are visible only at bar close."""
    sequential, policy, actions = _validate_run_inputs(
        bars, rules, strategy, initial_cash_ticks, fill_policy, corporate_actions
    )
    inventory = PositionLots()
    cash = initial_cash_ticks
    pending_target = 0
    pending_submitted_day: date | None = None
    pending_signal_visible_at: datetime | None = None
    pending_earliest_fill_day: date | None = None
    pending_earliest_fill_at: datetime | None = None
    pending_last_reason: str | None = None
    prev_close: int | None = None
    days: list[DayLedger] = []
    orders: list[OrderLedgerEvent] = []
    action_ledgers: list[CorporateActionLedger] = []

    for index, bar in enumerate(sequential):
        day_fills: list[Fill] = []
        dividend_ticks = 0
        split_units = 0
        action = actions.get(bar.day)
        if action is not None:
            cash, pending_target, dividend_ticks, split_units, ledger = _apply_action(
                bar, action, inventory, cash, pending_target
            )
            action_ledgers.append(ledger)
        units_before_signal = _units_lots(inventory, rules)
        if pending_signal_visible_at is not None and pending_target != units_before_signal:
            if bar.close_at <= pending_signal_visible_at:
                raise ExecutionRejected(
                    "NEXT_CLOSE cannot fill at or before the signal visible time"
                )
            if pending_earliest_fill_at is not None and bar.close_at < pending_earliest_fill_at:
                raise ExecutionRejected("earliest fill time has not been reached")
            delta = pending_target - units_before_signal
            side = "BUY" if delta > 0 else "SELL"
            order_id = _order_id(
                bar.symbol,
                pending_submitted_day,
                pending_signal_visible_at,
                pending_target,
                side,
                rules.version,
            )
            cash, event, fill = _try_fill(
                rules=rules,
                bar=bar,
                prev_close_ticks=prev_close,
                side=side,
                target_lots=pending_target,
                requested_lots=abs(delta),
                inventory=inventory,
                cash_ticks=cash,
                order_id=order_id,
                submitted_day=pending_submitted_day,
                signal_visible_at=pending_signal_visible_at,
                earliest_fill_day=pending_earliest_fill_day,
                earliest_fill_at=pending_earliest_fill_at,
            )
            orders.append(event)
            if fill is not None:
                day_fills.append(fill)
            pending_last_reason = None if event.status == "FILLED" else event.reason

        view = FeatureView(
            symbol=bar.symbol,
            day=bar.day,
            visible_at=bar.close_at,
            feature_price_ticks=bar.feature_close_ticks,
        )
        new_target = _validate_target(strategy(view))
        units_after = _units_lots(inventory, rules)
        if new_target != pending_target:
            if pending_signal_visible_at is not None and pending_target != units_after:
                old_delta = pending_target - units_after
                old_side = "BUY" if old_delta > 0 else "SELL"
                orders.append(
                    _cancel_event(
                        order_id=_order_id(
                            bar.symbol,
                            pending_submitted_day,
                            pending_signal_visible_at,
                            pending_target,
                            old_side,
                            rules.version,
                        ),
                        bar=bar,
                        submitted_day=pending_submitted_day,
                        signal_visible_at=pending_signal_visible_at,
                        earliest_fill_day=pending_earliest_fill_day,
                        earliest_fill_at=pending_earliest_fill_at,
                        side=old_side,
                        target_lots=pending_target,
                        units_lots=units_after,
                    )
                )
            pending_target = new_target
            pending_submitted_day = bar.day
            pending_signal_visible_at = bar.close_at
            next_bar = sequential[index + 1] if index + 1 < len(sequential) else None
            pending_earliest_fill_day = next_bar.day if next_bar else None
            pending_earliest_fill_at = next_bar.close_at if next_bar else None
            pending_last_reason = None
        days.append(
            DayLedger(
                day=bar.day,
                close_ticks=bar.close_ticks,
                cash_ticks=cash,
                units=inventory.total,
                fees_ticks=sum(fill.fee_ticks for fill in day_fills),
                fills=tuple(day_fills),
                equity_ticks=cash + inventory.total * bar.close_ticks,
                pending_lots=abs(new_target - units_after),
                desired_target_lots=new_target,
                dividend_ticks=dividend_ticks,
                split_units=split_units,
            )
        )
        prev_close = bar.close_ticks

    pending_orders = _terminal_pending(
        rules=rules,
        bar=sequential[-1],
        inventory=inventory,
        pending_target_lots=pending_target,
        pending_submitted_day=pending_submitted_day,
        pending_signal_visible_at=pending_signal_visible_at,
        pending_earliest_fill_day=pending_earliest_fill_day,
        pending_earliest_fill_at=pending_earliest_fill_at,
        pending_last_reason=pending_last_reason,
    )
    return ExecutionResult(
        engine=ENGINE,
        baseline=baseline,
        rules=rules,
        policy=policy,
        days=tuple(days),
        orders=tuple(orders),
        corporate_actions=tuple(action_ledgers),
        pending_orders=pending_orders,
        evidence_class=rules.evidence_class,
        limitations=rules.limitations,
    )


def run_batch_engine(
    bars: Sequence[DailyBar],
    rules: MarketRules,
    strategy: Callable[[FeatureView], int],
    *,
    initial_cash_ticks: int,
    baseline: str = "CUSTOM",
    fill_policy: FillPolicy | str = FillPolicy.NEXT_CLOSE,
    corporate_actions: Mapping[date, CorporateAction] | None = None,
) -> ExecutionResult:
    """Independent batch path: precompute all feature signals, then simulate."""
    sequential, policy, actions = _validate_run_inputs(
        bars, rules, strategy, initial_cash_ticks, fill_policy, corporate_actions
    )
    targets = tuple(
        _validate_target(
            strategy(
                FeatureView(
                    symbol=bar.symbol,
                    day=bar.day,
                    visible_at=bar.close_at,
                    feature_price_ticks=bar.feature_close_ticks,
                )
            )
        )
        for bar in sequential
    )
    inventory = PositionLots()
    cash = initial_cash_ticks
    pending_target = 0
    pending_submitted_day: date | None = None
    pending_signal_visible_at: datetime | None = None
    pending_earliest_fill_day: date | None = None
    pending_earliest_fill_at: datetime | None = None
    pending_last_reason: str | None = None
    prev_close: int | None = None
    days: list[DayLedger] = []
    orders: list[OrderLedgerEvent] = []
    action_ledgers: list[CorporateActionLedger] = []

    for index, bar in enumerate(sequential):
        day_fills: list[Fill] = []
        dividend_ticks = 0
        split_units = 0
        action = actions.get(bar.day)
        if action is not None:
            cash, pending_target, dividend_ticks, split_units, ledger = _apply_action(
                bar, action, inventory, cash, pending_target
            )
            action_ledgers.append(ledger)
        units_before_signal = _units_lots(inventory, rules)
        if pending_signal_visible_at is not None and pending_target != units_before_signal:
            if bar.close_at <= pending_signal_visible_at:
                raise ExecutionRejected(
                    "NEXT_CLOSE cannot fill at or before the signal visible time"
                )
            if pending_earliest_fill_at is not None and bar.close_at < pending_earliest_fill_at:
                raise ExecutionRejected("earliest fill time has not been reached")
            delta = pending_target - units_before_signal
            side = "BUY" if delta > 0 else "SELL"
            order_id = _order_id(
                bar.symbol,
                pending_submitted_day,
                pending_signal_visible_at,
                pending_target,
                side,
                rules.version,
            )
            cash, event, fill = _try_fill(
                rules=rules,
                bar=bar,
                prev_close_ticks=prev_close,
                side=side,
                target_lots=pending_target,
                requested_lots=abs(delta),
                inventory=inventory,
                cash_ticks=cash,
                order_id=order_id,
                submitted_day=pending_submitted_day,
                signal_visible_at=pending_signal_visible_at,
                earliest_fill_day=pending_earliest_fill_day,
                earliest_fill_at=pending_earliest_fill_at,
            )
            orders.append(event)
            if fill is not None:
                day_fills.append(fill)
            pending_last_reason = None if event.status == "FILLED" else event.reason
        new_target = targets[index]
        units_after = _units_lots(inventory, rules)
        if new_target != pending_target:
            if pending_signal_visible_at is not None and pending_target != units_after:
                old_delta = pending_target - units_after
                old_side = "BUY" if old_delta > 0 else "SELL"
                orders.append(
                    _cancel_event(
                        order_id=_order_id(
                            bar.symbol,
                            pending_submitted_day,
                            pending_signal_visible_at,
                            pending_target,
                            old_side,
                            rules.version,
                        ),
                        bar=bar,
                        submitted_day=pending_submitted_day,
                        signal_visible_at=pending_signal_visible_at,
                        earliest_fill_day=pending_earliest_fill_day,
                        earliest_fill_at=pending_earliest_fill_at,
                        side=old_side,
                        target_lots=pending_target,
                        units_lots=units_after,
                    )
                )
            pending_target = new_target
            pending_submitted_day = bar.day
            pending_signal_visible_at = bar.close_at
            next_bar = sequential[index + 1] if index + 1 < len(sequential) else None
            pending_earliest_fill_day = next_bar.day if next_bar else None
            pending_earliest_fill_at = next_bar.close_at if next_bar else None
            pending_last_reason = None
        days.append(
            DayLedger(
                day=bar.day,
                close_ticks=bar.close_ticks,
                cash_ticks=cash,
                units=inventory.total,
                fees_ticks=sum(fill.fee_ticks for fill in day_fills),
                fills=tuple(day_fills),
                equity_ticks=cash + inventory.total * bar.close_ticks,
                pending_lots=abs(new_target - units_after),
                desired_target_lots=new_target,
                dividend_ticks=dividend_ticks,
                split_units=split_units,
            )
        )
        prev_close = bar.close_ticks

    pending_orders = _terminal_pending(
        rules=rules,
        bar=sequential[-1],
        inventory=inventory,
        pending_target_lots=pending_target,
        pending_submitted_day=pending_submitted_day,
        pending_signal_visible_at=pending_signal_visible_at,
        pending_earliest_fill_day=pending_earliest_fill_day,
        pending_earliest_fill_at=pending_earliest_fill_at,
        pending_last_reason=pending_last_reason,
    )
    return ExecutionResult(
        engine=ENGINE,
        baseline=baseline,
        rules=rules,
        policy=policy,
        days=tuple(days),
        orders=tuple(orders),
        corporate_actions=tuple(action_ledgers),
        pending_orders=pending_orders,
        evidence_class=rules.evidence_class,
        limitations=rules.limitations,
    )


class EngineDivergence(ValueError):
    """Batch and event engines disagree on a daily ledger field."""

    def __init__(self, day: date, field: str, batch_value: object, event_value: object) -> None:
        self.day = day
        self.field = field
        self.batch_value = batch_value
        self.event_value = event_value
        super().__init__(
            f"engine divergence at {day.isoformat()} field {field}: "
            f"batch={batch_value!r} event={event_value!r}"
        )


def compare_engine_results(batch: ExecutionResult, event: ExecutionResult) -> None:
    if len(batch.days) != len(event.days):
        day = (batch.days or event.days or ())[-1].day if (batch.days or event.days) else None
        raise EngineDivergence(day, "days", len(batch.days), len(event.days))
    for batch_day, event_day in zip(batch.days, event.days):
        for field in (
            "day",
            "close_ticks",
            "cash_ticks",
            "units",
            "fees_ticks",
            "fills",
            "equity_ticks",
            "pending_lots",
            "desired_target_lots",
            "dividend_ticks",
            "split_units",
        ):
            if getattr(batch_day, field) != getattr(event_day, field):
                raise EngineDivergence(
                    batch_day.day,
                    field,
                    getattr(batch_day, field),
                    getattr(event_day, field),
                )
    last_day = batch.days[-1].day if batch.days else None
    for field in ("orders", "corporate_actions", "pending_orders"):
        if getattr(batch, field) != getattr(event, field):
            raise EngineDivergence(last_day, field, getattr(batch, field), getattr(event, field))


def reconcile_engines(
    bars: Sequence[DailyBar],
    rules: MarketRules,
    strategy: Callable[[FeatureView], int],
    *,
    initial_cash_ticks: int,
    baseline: str = "CUSTOM",
    fill_policy: FillPolicy | str = FillPolicy.NEXT_CLOSE,
    corporate_actions: Mapping[date, CorporateAction] | None = None,
) -> ExecutionResult:
    """Reject the first differing day/field and return the event result."""
    event = run_event_engine(
        bars,
        rules,
        strategy,
        initial_cash_ticks=initial_cash_ticks,
        baseline=baseline,
        fill_policy=fill_policy,
        corporate_actions=corporate_actions,
    )
    batch = run_batch_engine(
        bars,
        rules,
        strategy,
        initial_cash_ticks=initial_cash_ticks,
        baseline=baseline,
        fill_policy=fill_policy,
        corporate_actions=corporate_actions,
    )
    compare_engine_results(batch, event)
    return event


def cash_strategy(view: FeatureView) -> int:
    return 0


def pre_fixed_holding_strategy(hold_lots: int) -> Callable[[FeatureView], int]:
    _require_int(hold_lots, "hold_lots")
    return lambda view: hold_lots


def simple_rule_strategy(threshold_ticks: int) -> Callable[[FeatureView], int]:
    _require_int(threshold_ticks, "threshold_ticks")
    return lambda view: 1 if view.feature_price_ticks >= threshold_ticks else 0


def run_baselines(
    bars: Sequence[DailyBar],
    rules: MarketRules,
    *,
    initial_cash_ticks: int,
    hold_lots: int = 1,
    threshold_ticks: int = 1000,
    fill_policy: FillPolicy | str = FillPolicy.NEXT_CLOSE,
    corporate_actions: Mapping[date, CorporateAction] | None = None,
) -> dict[str, ExecutionResult]:
    strategies: dict[str, Callable[[FeatureView], int]] = {
        "CASH": cash_strategy,
        "PRE_FIXED_HOLDING": pre_fixed_holding_strategy(hold_lots),
        "SIMPLE_RULE": simple_rule_strategy(threshold_ticks),
    }
    return {
        name: run_event_engine(
            bars,
            rules,
            strategy,
            initial_cash_ticks=initial_cash_ticks,
            baseline=name,
            fill_policy=fill_policy,
            corporate_actions=corporate_actions,
        )
        for name, strategy in strategies.items()
    }


def baseline_summary(result: ExecutionResult) -> dict:
    return {
        "baseline": result.baseline,
        "final_equity_ticks": result.final_equity_ticks,
        "total_fees_ticks": result.total_fees_ticks,
        "fills": len(result.fills),
        "completed_trades": result.completed_trades,
        "terminal_units": result.days[-1].units if result.days else 0,
        "pending_orders": len(result.pending_orders),
        "outcome": result.baseline_outcome,
    }


def execution_summary(
    bars: Sequence[DailyBar],
    rules: MarketRules,
    *,
    initial_cash_ticks: int,
    hold_lots: int = 1,
    threshold_ticks: int = 1000,
) -> dict:
    """Freeze engine/rules/costs/baseline summaries with a stable digest."""
    results = run_baselines(
        bars,
        rules,
        initial_cash_ticks=initial_cash_ticks,
        hold_lots=hold_lots,
        threshold_ticks=threshold_ticks,
    )
    baselines = {name: baseline_summary(result) for name, result in results.items()}
    costs = {
        "commission_rate": str(rules.commission_rate),
        "commission_min_ticks": rules.commission_min_ticks,
        "stamp_duty_rate": str(rules.stamp_duty_rate),
        "transfer_fee_rate": str(rules.transfer_fee_rate),
        "slippage_ticks": rules.slippage_ticks,
    }
    payload = {
        "engine": ENGINE,
        "policy": FillPolicy.NEXT_CLOSE.value,
        "rules": rules.as_dict(),
        "costs": costs,
        "initial_cash_ticks": initial_cash_ticks,
        "hold_lots": hold_lots,
        "threshold_ticks": threshold_ticks,
        "baselines": baselines,
        "evidence_class": rules.evidence_class,
        "limitations": list(rules.limitations),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return {**payload, "digest": "sha256:" + sha256(encoded).hexdigest()}
