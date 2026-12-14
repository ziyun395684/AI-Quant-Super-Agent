"""Replay local daily bars through the synthetic runtime to obtain G7-A evidence.

The fixture stays local-only: bars come from the user's exported CSV, the replay
account and its fills live in the project SQLite file, and nothing is sent anywhere.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import build_close_version, close_ticks
from poc.backtest.local_daily_constraints import (
    TPlusOneInventory,
    Tradability,
    classify_day,
    trading_date,
)
from poc.data.local_daily import read_daily_csv
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_matching import SyntheticBar, SyntheticLimitOrder, match_limit_order
from poc.replay.synthetic_runtime import SyntheticReplayRuntime


class LocalReplayRejected(ValueError):
    """The local bars cannot produce a complete, evidenced replay run."""


def run_local_replay(
    csv_path: Path,
    *,
    database: Path,
    run_id: str,
    account_id: str,
    initial_cash: str = "1000000",
    threshold_ticks: int = 700,
    start: datetime | None = None,
    end: datetime | None = None,
    enforce_constraints: bool = True,
    max_drawdown_pct: str | Decimal | None = None,
) -> str:
    """Tick every selected trading day once and return the completion digest.

    The fixed-threshold target is long one lot when the close is at or above
    ``threshold_ticks`` and flat below it: buys happen on buyable days and sells on
    sellable days, retrying the target on later days. When ``enforce_constraints``
    is set, suspended (zero volume) and limit-up days do not buy, suspended and
    limit-down days do not sell; lots bought on a day are never sold that day.
    When ``max_drawdown_pct`` is set (a positive fraction, e.g. ``0.05``), the
    strategy pauses placing further orders once equity falls that far below its
    running peak; open positions stay open.
    """
    drawdown_limit: Decimal | None = None
    if max_drawdown_pct is not None:
        try:
            drawdown_limit = Decimal(str(max_drawdown_pct))
        except InvalidOperation as error:
            raise LocalReplayRejected("max_drawdown_pct must be a decimal fraction") from error
        if not drawdown_limit.is_finite() or drawdown_limit <= 0:
            raise LocalReplayRejected("max_drawdown_pct must be positive")
    version, schedule = build_close_version(csv_path)
    selected = [
        (key, moment)
        for key, moment in schedule
        if (start is None or moment >= start) and (end is None or moment <= end)
    ]
    if len(selected) < 2:
        raise LocalReplayRejected("at least two trading days are required")
    parsed = read_daily_csv(csv_path)
    bars = {bar.available_at: bar for bar in parsed}
    tradability: dict[datetime, Tradability] = {}
    previous_close: int | None = None
    for bar in parsed:
        code = bar.instrument.removeprefix("SYN_")
        close = close_ticks(bar.close)
        tradability[bar.available_at] = classify_day(code, previous_close, close, bar.volume_lots)
        previous_close = close
    store = SyntheticSnapshotStore(database)
    snapshots = tuple(store.save(version.freeze((key,), as_of=moment)) for key, moment in selected)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(account_id, initial_cash)
    runtime.clock.freeze(run_id, snapshots)
    order_run = sha256(run_id.encode("ascii")).hexdigest()[:32]
    previous: SyntheticBar | None = None
    inventory = TPlusOneInventory()
    position = 0
    peak_equity = Decimal(initial_cash)
    paused = False
    for ordinal, (snapshot_id, (_, moment)) in enumerate(zip(snapshots, selected, strict=True), 1):
        fill = None
        order_day = None
        bar = bars.get(moment)
        if bar is not None and previous is not None and not paused:
            order_day = trading_date(bar.available_at)
            status = tradability[bar.available_at]
            side: str | None = None
            if close_ticks(bar.close) >= threshold_ticks:
                if position == 0 and (not enforce_constraints or status.buyable):
                    side = "BUY"
            elif (
                position > 0
                and (not enforce_constraints or status.sellable)
                and inventory.sellable(order_day) > 0
            ):
                side = "SELL"
            if side is not None:
                order = SyntheticLimitOrder(
                    run_id=order_run,
                    ordinal=ordinal,
                    instrument=bar.instrument,
                    side=side,
                    quantity_lots=1,
                    limit_price=bar.close,
                    submitted_at=previous.event_time,
                )
                fill = match_limit_order(
                    order, bar, replay_time=bar.event_time, tick_size="0.01", fee_rate="0.001"
                )
        runtime.advance_tick(run_id, ordinal, snapshot_id, account_id=account_id, fill=fill)
        if fill is not None:
            assert order_day is not None
            if fill.side == "BUY":
                inventory.buy(order_day, fill.quantity_lots)
                position += fill.quantity_lots
            else:
                inventory.sell(order_day, fill.quantity_lots)
                position -= fill.quantity_lots
        if drawdown_limit is not None and bar is not None:
            snapshot = runtime.ledger.snapshot(account_id)
            marks = {instrument: bar.close for instrument, lots, _ in snapshot.positions if lots}
            equity = runtime.ledger.value(account_id, marks).equity
            peak_equity = max(peak_equity, equity)
            if (peak_equity - equity) / peak_equity >= drawdown_limit:
                paused = True
        previous = bar
    return runtime.completion_digest(run_id, account_id=account_id)
