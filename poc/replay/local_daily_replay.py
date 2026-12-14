"""Replay local daily bars through the synthetic runtime to obtain G7-A evidence.

The fixture stays local-only: bars come from the user's exported CSV, the replay
account and its fills live in the project SQLite file, and nothing is sent anywhere.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import build_close_version, close_ticks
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
) -> str:
    """Tick every selected trading day once and return the completion digest.

    A fill is simulated on any day whose close is at or above ``threshold_ticks``.
    """
    version, schedule = build_close_version(csv_path)
    selected = [
        (key, moment)
        for key, moment in schedule
        if (start is None or moment >= start) and (end is None or moment <= end)
    ]
    if len(selected) < 2:
        raise LocalReplayRejected("at least two trading days are required")
    bars = {bar.available_at: bar for bar in read_daily_csv(csv_path)}
    store = SyntheticSnapshotStore(database)
    snapshots = tuple(store.save(version.freeze((key,), as_of=moment)) for key, moment in selected)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(account_id, initial_cash)
    runtime.clock.freeze(run_id, snapshots)
    order_run = sha256(run_id.encode("ascii")).hexdigest()[:32]
    previous: SyntheticBar | None = None
    for ordinal, (snapshot_id, (_, moment)) in enumerate(zip(snapshots, selected, strict=True), 1):
        fill = None
        bar = bars.get(moment)
        if bar is not None and previous is not None and close_ticks(bar.close) >= threshold_ticks:
            order = SyntheticLimitOrder(
                run_id=order_run,
                ordinal=ordinal,
                instrument=bar.instrument,
                side="BUY",
                quantity_lots=1,
                limit_price=bar.close,
                submitted_at=previous.event_time,
            )
            fill = match_limit_order(
                order, bar, replay_time=bar.event_time, tick_size="0.01", fee_rate="0.001"
            )
        runtime.advance_tick(run_id, ordinal, snapshot_id, account_id=account_id, fill=fill)
        previous = bar
    return runtime.completion_digest(run_id, account_id=account_id)
