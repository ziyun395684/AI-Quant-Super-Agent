"""Independent batch arithmetic for the fixed synthetic close fixture."""
from itertools import accumulate
from fractions import Fraction
from dataclasses import fields

from poc.backtest.synthetic_close_accounting import (
    CloseStep, FixedThreshold, EquityPoint, FixtureResult, accounts_at_next_close,
)
from poc.data.synthetic_pit import NotAvailable
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore


def batch_accounting(store: SyntheticSnapshotStore, steps: tuple[CloseStep, ...],
                     config: FixedThreshold) -> FixtureResult:
    if type(steps) is not tuple or not 1 <= len(steps) <= 256:
        raise ValueError("bounded nonempty fixture schedule required")
    if type(config) is not FixedThreshold:
        raise ValueError("fixed fixture configuration required")
    rows = []
    version = None
    for step in steps:
        snapshot = store.get(step.snapshot_id)
        if snapshot.as_of != step.decision_time:
            raise NotAvailable("fixture requires an exact decision-time snapshot")
        points = snapshot.read(decision_time=step.decision_time)
        if len(points) != 1:
            raise ValueError("each fixture step requires exactly one close")
        point = points[0]
        if rows and (snapshot.dataset_version != version or point.row.key.symbol != rows[0].row.key.symbol):
            raise ValueError("one fixture symbol and dataset version required")
        if rows and point.row.key.event_time <= steps[len(rows)-1].decision_time:
            raise NotAvailable("prior signal must strictly precede the next close event")
        version = snapshot.dataset_version
        rows.append(point)
    prices = tuple(row.close_ticks for row in rows)
    positions = (0,) + tuple(int(price >= config.threshold_ticks) for price in prices[:-1])
    trades = tuple(b-a for a,b in zip((0,)+positions[:-1], positions))
    fees = tuple(abs(q)*config.fee_per_change for q in trades)
    cash = tuple(accumulate((-q*price-fee for q,price,fee in zip(trades,prices,fees)), initial=config.initial_cash))[1:]
    if min(cash) < 0:
        raise ValueError("fixture cannot borrow cash")
    equity = tuple(c+q*price for c,q,price in zip(cash,positions,prices))
    peaks = tuple(accumulate((config.initial_cash,)+equity, max))[1:]
    marks = tuple(EquityPoint(row.row.key, step, price, q, trade, fee, c, e)
                  for row,step,price,q,trade,fee,c,e in zip(rows,steps,prices,positions,trades,fees,cash,equity))
    return FixtureResult(config, version, marks, sum(fees),
                         Fraction(equity[-1]-config.initial_cash,config.initial_cash),
                         max(Fraction(peak-e,peak) for peak,e in zip(peaks,equity)))


class ReconciliationMismatch(ValueError):
    """Independent accounting paths disagree."""

    def __init__(self, differences: tuple[str, ...]) -> None:
        self.differences = differences
        super().__init__("synthetic engine mismatch: " + ",".join(differences))


def reconcile(store, steps, config) -> FixtureResult:
    """Reject any difference in the complete result, not just headline metrics."""
    batch = batch_accounting(store, steps, config)
    event = accounts_at_next_close(store, steps, config)
    differences = [field.name for field in fields(FixtureResult)
                   if getattr(batch, field.name) != getattr(event, field.name)]
    if differences:
        raise ReconciliationMismatch(tuple(differences))
    return event
