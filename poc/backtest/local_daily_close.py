"""Run the fixed close-only accounting fixture over the local A-share daily export.

This is the same M07 fixture engine as `accounts_at_next_close`; the adapter only
turns exported daily bars into exact-key PIT snapshots, one decision point each day.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from poc.backtest.synthetic_close_accounting import (
    CloseStep,
    FixedThreshold,
    FixtureResult,
    accounts_at_next_close,
)
from poc.data.local_daily import SHANGHAI, read_daily_csv
from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore


class LocalBacktestRejected(ValueError):
    """The exported bars cannot drive the fixed fixture without inventing data."""


def close_ticks(price: Decimal) -> int:
    """Prices are yuan; the fixture counts integer cents, so off-tick prices fail closed."""
    scaled = price * 100
    if scaled != scaled.to_integral_value():
        raise LocalBacktestRejected("daily close is not on a one-cent tick")
    return int(scaled)


def build_close_version(
    csv_path: Path, *, dataset_version: int = 1
) -> tuple[SyntheticCloseVersion, tuple[tuple[PointKey, datetime], ...]]:
    """One revision per trading day; a bar is published at its own close."""
    rows: list[CloseRevision] = []
    schedule: list[tuple[PointKey, datetime]] = []
    for bar in read_daily_csv(csv_path):
        code = bar.instrument.removeprefix("SYN_")
        key = PointKey(f"SYNTH-{code}", bar.available_at)
        rows.append(
            CloseRevision(
                key,
                bar.available_at,
                bar.available_at + timedelta(seconds=1),
                close_ticks(bar.close),
            )
        )
        schedule.append((key, bar.available_at))
    return SyntheticCloseVersion(
        dataset_version=dataset_version, batches=(SyntheticBatch(rows),)
    ), tuple(schedule)


def run_local_close_backtest(
    csv_path: Path,
    *,
    store_path: Path,
    config: FixedThreshold,
    start: datetime | None = None,
    end: datetime | None = None,
) -> FixtureResult:
    """Freeze each selected day and let the M07 fixture trade the next close.

    Trades follow A-share daily constraints: no buys on limit-up or suspended days
    and no sells on limit-down or suspended days.
    """
    from poc.backtest.local_daily_constraints import classify_local_daily

    version, schedule = build_close_version(csv_path)
    selected = [
        (key, moment)
        for key, moment in schedule
        if (start is None or moment >= start) and (end is None or moment <= end)
    ]
    if len(selected) < 2:
        raise LocalBacktestRejected("at least two trading days are required")
    store = SyntheticSnapshotStore(store_path)
    steps = [
        CloseStep(moment, store.save(version.freeze((key,), as_of=moment)))
        for key, moment in selected
    ]
    statuses = {status.trading_day: status.tradability for status in classify_local_daily(csv_path)}
    eligibility = [
        (
            statuses[moment.astimezone(SHANGHAI).date()].buyable,
            statuses[moment.astimezone(SHANGHAI).date()].sellable,
        )
        for _, moment in selected
    ]
    return accounts_at_next_close(store, steps, config, eligibility=eligibility)
