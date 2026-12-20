from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from poc.backtest.synthetic_close_accounting import (
    CloseObservation,
    CloseStep,
    FixedThreshold,
    account_close_observations,
    accounts_at_next_close,
)
from poc.data.synthetic_pit import (
    CloseRevision,
    NotAvailable,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore

BASE = datetime(2024, 1, 2, 7, tzinfo=UTC)
DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
CONFIG = FixedThreshold(initial_cash=1000, threshold_ticks=100, fee_per_change=2)


@pytest.fixture
def store(tmp_path):
    return SyntheticSnapshotStore(tmp_path / "backtest.sqlite")


def schedule(store, prices, *, first_lag=MINUTE, version=1, symbol="SYNTH-GOLD"):
    rows = []
    for idx, price in enumerate(prices):
        key = PointKey(symbol, BASE + idx * DAY)
        available = key.event_time + (first_lag if idx == 0 else MINUTE)
        rows.append(CloseRevision(key, available, available, price))
    source = SyntheticCloseVersion(dataset_version=version, batches=[SyntheticBatch(tuple(rows))])
    return tuple(
        CloseStep(row.available_at, store.save(source.freeze((row.key,), as_of=row.available_at)))
        for row in rows
    )


def test_golden_exact_cash_inventory_equity_and_fees(store):
    steps = schedule(store, [110, 115, 96, 90, 120])
    result = accounts_at_next_close(store, steps, CONFIG)
    # At 110, queue a buy (no trade); buy at 115; hold at 96 while queuing exit;
    # sell at 90, and don't buy using the final close's own threshold signal.
    assert [mark.trade_units for mark in result.points] == [0, 1, 0, -1, 0]
    assert [mark.units for mark in result.points] == [0, 1, 1, 0, 0]
    assert [mark.fee for mark in result.points] == [0, 2, 0, 2, 0]
    assert [mark.cash for mark in result.points] == [1000, 883, 883, 971, 971]
    assert [mark.equity for mark in result.points] == [1000, 998, 979, 971, 971]
    assert result.total_fees == 4
    assert result.total_return == -Fraction(29, 1000)
    assert result.max_drawdown == Fraction(29, 1000)
    assert tuple(mark.step for mark in result.points) == steps
    assert accounts_at_next_close(store, iter(steps), CONFIG) == result


def test_sell_surcharge_only_on_filled_exit():
    from poc.research.lab_archive import _metrics

    observations = tuple(
        CloseObservation(
            PointKey("SYNTH-A", BASE + n * DAY),
            CloseStep(BASE + n * DAY + MINUTE, str(n)),
            1,
            price,
        )
        for n, price in enumerate((110, 95, 96))
    )
    ledger = account_close_observations(observations, CONFIG, sell_surcharge=5)
    assert [(p.trade_units, p.fee, p.cash, p.equity) for p in ledger.points] == [
        (0, 0, 1000, 1000),
        (1, 2, 903, 998),
        (-1, 7, 992, 992),
    ]
    blocked = account_close_observations(
        observations, CONFIG, sell_surcharge=5, eligibility=((True, True),) * 2 + ((True, False),)
    )
    assert (blocked.points[-1].trade_units, blocked.points[-1].fee, blocked.total_fees) == (0, 0, 2)
    rows = [
        {
            "ref": p.step.snapshot_id,
            "price": p.close_ticks,
            "fill_units": p.trade_units,
            "fee": p.fee,
            "order_units": p.trade_units,
            "next_target": int(p.close_ticks >= CONFIG.threshold_ticks),
            "units": p.units,
            "cash": p.cash,
            "equity": p.equity,
        }
        for p in ledger.points
    ]
    window = {
        "initial_cash": 1000,
        "sessions": 3,
        "rows": rows,
        "fees": 9,
        "net_return": "-1/125",
        "max_drawdown": "1/125",
    }
    assert _metrics(window, ["0", "1", "2"], 2, 1000, 1, 5)["completed_trades"] == 1
    with pytest.raises(ValueError, match="invalid ledger fill"):
        _metrics(window, ["0", "1", "2"], 2, 1000, 1)
    for invalid in (-1, 1001, True):
        with pytest.raises(ValueError, match="sell surcharge"):
            account_close_observations(observations, CONFIG, sell_surcharge=invalid)


def test_no_trade_and_open_terminal_position_are_not_implicit_liquidations(store):
    untouched = accounts_at_next_close(store, schedule(store, [99, 98]), CONFIG)
    assert [point.equity for point in untouched.points] == [1000, 1000]
    assert untouched.total_fees == untouched.total_return == untouched.max_drawdown == 0
    held = accounts_at_next_close(store, schedule(store, [100, 105, 130, 122]), CONFIG)
    assert [point.equity for point in held.points] == [1000, 998, 1023, 1015]
    assert held.points[-1].units == 1
    assert held.total_fees == 2
    assert held.total_return == Fraction(15, 1000)
    assert held.max_drawdown == Fraction(8, 1023)


def test_rejects_mismatched_future_or_stale_snapshot_and_missing_address(store):
    (step,) = schedule(store, [111])
    for time in (step.decision_time - MINUTE, step.decision_time + MINUTE):
        with pytest.raises(NotAvailable, match="exact decision"):
            accounts_at_next_close(store, [CloseStep(time, step.snapshot_id)], CONFIG)
    with pytest.raises(KeyError):
        accounts_at_next_close(store, [CloseStep(step.decision_time, "0" * 64)], CONFIG)


@pytest.mark.parametrize("delay", [DAY, DAY + MINUTE])
def test_signal_at_or_after_next_close_event_cannot_fill_retroactively(store, delay):
    steps = schedule(store, [110, 112], first_lag=delay)
    with pytest.raises(NotAvailable, match="strictly precede"):
        accounts_at_next_close(store, steps, CONFIG)


def test_rejects_duplicate_events_mixed_versions_and_mixed_symbols(store):
    a, b = schedule(store, [110, 111])
    _, version2 = schedule(store, [110, 111], version=2)
    _, symbol2 = schedule(store, [110, 111], symbol="SYNTH-OTHER")
    with pytest.raises(NotAvailable, match="strictly precede"):
        accounts_at_next_close(store, [a, b, b], CONFIG)
    for other in (version2, symbol2):
        with pytest.raises(ValueError, match="one fixture symbol"):
            accounts_at_next_close(store, [a, other], CONFIG)


def test_t_plus_one_blocks_same_day_sell_when_constraints_enabled(store):
    moments = [
        (BASE, 110),
        (BASE + timedelta(hours=1), 110),
        (BASE + timedelta(hours=2), 90),
        (BASE + timedelta(hours=3), 90),
        (BASE + timedelta(days=1), 90),
    ]
    rows = []
    for event_time, price in moments:
        key = PointKey("SYNTH-A", event_time)
        available = event_time + MINUTE
        rows.append(CloseRevision(key, available, available, price))
    source = SyntheticCloseVersion(dataset_version=1, batches=[SyntheticBatch(tuple(rows))])
    steps = tuple(
        CloseStep(row.available_at, store.save(source.freeze((row.key,), as_of=row.available_at)))
        for row in rows
    )
    flags = [(True, True)] * len(steps)
    constrained = accounts_at_next_close(store, steps, CONFIG, eligibility=flags)
    assert [mark.trade_units for mark in constrained.points] == [0, 1, 0, 0, -1]
    assert [mark.units for mark in constrained.points] == [0, 1, 1, 1, 0]
    unconstrained = accounts_at_next_close(store, steps, CONFIG)
    assert [mark.trade_units for mark in unconstrained.points] == [0, 1, 0, -1, 0]


def test_rejects_expensive_trade_without_leverage(store):
    steps = schedule(store, [110, 111])
    with pytest.raises(ValueError, match="borrow cash"):
        accounts_at_next_close(store, steps, FixedThreshold(112, 100, 2))
    exact = accounts_at_next_close(store, steps, FixedThreshold(113, 100, 2))
    assert exact.points[-1].cash == 0
    assert exact.points[-1].equity == 111


@pytest.mark.parametrize(
    "prices", [[110, 115, 96, 90, 120], [99, 98], [100, 105, 130, 122], [100], [100, 99, 100, 99]]
)
def test_batch_and_event_exact_reconciliation(store, prices):
    from poc.backtest.synthetic_batch_accounting import reconcile

    steps = schedule(store, prices)
    assert reconcile(store, steps, CONFIG) == accounts_at_next_close(store, steps, CONFIG)


def test_batch_rejects_lookahead_and_borrowing(store):
    from poc.backtest.synthetic_batch_accounting import batch_accounting

    with pytest.raises(NotAvailable):
        batch_accounting(store, schedule(store, [110, 112], first_lag=DAY), CONFIG)
    with pytest.raises(ValueError, match="borrow cash"):
        batch_accounting(store, schedule(store, [110, 111]), FixedThreshold(112, 100, 2))


def test_reconciliation_rejects_difference(store, monkeypatch):
    from dataclasses import replace

    from poc.backtest import synthetic_batch_accounting as batch

    steps = schedule(store, [110, 115])
    actual = accounts_at_next_close(store, steps, CONFIG)
    monkeypatch.setattr(
        batch, "accounts_at_next_close", lambda *args: replace(actual, total_fees=999)
    )
    with pytest.raises(ValueError, match="total_fees"):
        batch.reconcile(store, steps, CONFIG)
