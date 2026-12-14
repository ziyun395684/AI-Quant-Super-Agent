"""M09 replay blocks a tick whose frozen snapshot lacks the filled instrument."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.data.synthetic_pit import (
    CloseRevision,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_matching import (
    SyntheticBar,
    SyntheticLimitOrder,
    match_limit_order,
)
from poc.replay.synthetic_runtime import ReplayRuntimeConflict, SyntheticReplayRuntime

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
ACCOUNT = "SYNTH-MISSING"
RUN = "SYNTH-MISSING-RUN"
ORDER_RUN = "fedcba9876543210fedcba9876543210"


def _snapshots(database, symbol):
    rows = tuple(
        CloseRevision(
            PointKey(symbol, BASE + timedelta(minutes=index)),
            BASE + timedelta(minutes=index + 1),
            BASE + timedelta(minutes=index + 1),
            100 + index,
        )
        for index in (0, 1)
    )
    dataset = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(rows),))
    store = SyntheticSnapshotStore(database)
    return tuple(store.save(dataset.freeze((row.key,), as_of=row.available_at)) for row in rows)


def _fill():
    order = SyntheticLimitOrder(
        run_id=ORDER_RUN,
        ordinal=1,
        instrument="SYN_A",
        side="BUY",
        quantity_lots=1,
        limit_price=Decimal(10),
        submitted_at=BASE,
    )
    bar = SyntheticBar(
        instrument="SYN_A",
        event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1),
        open=Decimal(10),
        high=Decimal(11),
        low=Decimal(9),
        close=Decimal(10),
        volume_lots=10,
    )
    fill = match_limit_order(
        order,
        bar,
        replay_time=BASE + timedelta(minutes=1),
        tick_size="0.01",
        fee_rate="0.001",
    )
    assert fill is not None
    return fill


def test_fill_without_frozen_market_data_blocks_and_rolls_back(tmp_path):
    database = tmp_path / "missing.sqlite"
    ids = _snapshots(database, "SYNTH-B")  # snapshot holds another instrument
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    with pytest.raises(ReplayRuntimeConflict, match="market data"):
        runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT, fill=_fill())
    assert runtime.clock.cursor(RUN).sequence == 0
    assert runtime.ledger.snapshot(ACCOUNT).ledger_entries == 0
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT)


def test_fill_with_frozen_market_data_is_applied(tmp_path):
    database = tmp_path / "present.sqlite"
    ids = _snapshots(database, "SYNTH-A")
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT, fill=_fill())
    assert runtime.ledger.snapshot(ACCOUNT).ledger_entries == 1
