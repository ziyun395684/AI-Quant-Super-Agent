"""A fixed, single-instrument accounting fixture, not a market execution engine."""

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction

from poc.data.synthetic_pit import NotAvailable, PointKey
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore


@dataclass(frozen=True, slots=True)
class CloseStep:
    decision_time: datetime
    snapshot_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.decision_time, datetime) or self.decision_time.utcoffset() is None:
            raise ValueError("timezone-aware fixture decision required")
        object.__setattr__(self, "decision_time", self.decision_time.astimezone(UTC))


@dataclass(frozen=True, slots=True)
class FixedThreshold:
    initial_cash: int
    threshold_ticks: int
    fee_per_change: int

    def __post_init__(self) -> None:
        if any(
            type(x) is not int
            for x in (self.initial_cash, self.threshold_ticks, self.fee_per_change)
        ):
            raise ValueError("integer synthetic units required")
        if self.initial_cash <= 0 or self.threshold_ticks <= 0 or self.fee_per_change < 0:
            raise ValueError("invalid fixture cash, threshold or fee")


@dataclass(frozen=True, slots=True)
class EquityPoint:
    key: PointKey
    step: CloseStep
    close_ticks: int
    units: int
    trade_units: int
    fee: int
    cash: int
    equity: int


@dataclass(frozen=True, slots=True)
class FixtureResult:
    config: FixedThreshold
    dataset_version: int
    points: tuple[EquityPoint, ...]
    total_fees: int
    total_return: Fraction
    max_drawdown: Fraction


@dataclass(frozen=True, slots=True)
class CloseObservation:
    key: PointKey
    step: CloseStep
    dataset_version: int
    close_ticks: int


def accounts_at_next_close(
    store: SyntheticSnapshotStore,
    steps: Iterable[CloseStep],
    config: FixedThreshold,
    *,
    eligibility: Sequence[tuple[bool, bool]] | None = None,
) -> FixtureResult:
    """Trade at the next fixture close, with no implicit terminal liquidation.

    ``eligibility`` optionally gives per-step (buyable, sellable) flags; a blocked
    trade is skipped and the pending target is tried again on a later step.
    """
    schedule = tuple(steps)
    if eligibility is not None and len(eligibility) != len(schedule):
        raise ValueError("eligibility must align with the fixture schedule")
    return account_close_observations(
        _snapshot_closes(store, schedule), config, eligibility=eligibility
    )


def _snapshot_closes(
    store: SyntheticSnapshotStore, schedule: tuple[CloseStep, ...]
) -> Iterator[CloseObservation]:
    for step in schedule:
        snapshot = store.get(step.snapshot_id)
        if snapshot.as_of != step.decision_time:
            raise NotAvailable("fixture requires an exact decision-time snapshot")
        rows = snapshot.read(decision_time=step.decision_time)
        if len(rows) != 1:
            raise ValueError("each fixture step requires exactly one close")
        point = rows[0]
        yield CloseObservation(point.row.key, step, snapshot.dataset_version, point.close_ticks)


def validate_sell_surcharge(value: int) -> None:
    if type(value) is not int or not 0 <= value <= 1_000:
        raise ValueError("fixture sell surcharge must be 0–1,000 ticks per unit")


def account_close_observations(
    observations: Iterable[CloseObservation],
    config: FixedThreshold,
    *,
    eligibility: Sequence[tuple[bool, bool]] | None = None,
    decide: Callable[[EquityPoint, Fraction], int] | None = None,
    sell_surcharge: int = 0,
) -> FixtureResult:
    """Apply a signal only at the following close; default to the historical fixture rule."""
    validate_sell_surcharge(sell_surcharge)
    schedule = tuple(observations)
    if eligibility is not None and len(eligibility) != len(schedule):
        raise ValueError("eligibility must align with the fixture schedule")
    inventory = None
    if eligibility is not None:
        from poc.backtest.local_daily_constraints import TPlusOneInventory
        from poc.data.local_daily import SHANGHAI

        inventory = TPlusOneInventory()
    points: list[EquityPoint] = []
    version: int | None = None
    prior_decision: datetime | None = None
    symbol: str | None = None
    cash = peak = config.initial_cash
    units = pending_target = total_fees = 0
    drawdown = Fraction(0)

    for index, observation in enumerate(schedule):
        key, step, price = observation.key, observation.step, observation.close_ticks
        if version is not None and (observation.dataset_version != version or key.symbol != symbol):
            raise ValueError("one fixture symbol and dataset version required")
        if prior_decision is not None and key.event_time <= prior_decision:
            raise NotAvailable("prior signal must strictly precede the next close event")
        version, symbol = observation.dataset_version, key.symbol

        traded = pending_target - units
        day = step.decision_time.astimezone(SHANGHAI).date() if inventory is not None else None
        if eligibility is not None:
            can_buy, can_sell = eligibility[index]
            if (traded > 0 and not can_buy) or (traded < 0 and not can_sell):
                traded = 0
            if traded < 0 and inventory is not None:
                # A-share T+1: lots bought today cannot be sold today.
                sellable = inventory.sellable(day)
                traded = -min(-traded, sellable)
        fee = config.fee_per_change * abs(traded) + sell_surcharge * max(-traded, 0)
        cash -= traded * price + fee
        if cash < 0:
            raise ValueError("fixture cannot borrow cash")
        if inventory is not None:
            if traded > 0:
                inventory.buy(day, traded)
            elif traded < 0:
                inventory.sell(day, -traded)
        units += traded
        equity = cash + units * price
        point = EquityPoint(key, step, price, units, traded, fee, cash, equity)
        points.append(point)
        peak = max(peak, equity)
        current_drawdown = Fraction(peak - equity, peak)
        drawdown = max(drawdown, current_drawdown)
        total_fees += fee

        pending_target = (
            int(price >= config.threshold_ticks)
            if decide is None
            else decide(point, current_drawdown)
        )
        if type(pending_target) is not int or pending_target not in (0, 1):
            raise ValueError("close strategy must target zero or one unit")
        prior_decision = step.decision_time

    if version is None:
        raise ValueError("empty fixture schedule")
    return FixtureResult(
        config,
        version,
        tuple(points),
        total_fees,
        Fraction(points[-1].equity - config.initial_cash, config.initial_cash),
        drawdown,
    )
