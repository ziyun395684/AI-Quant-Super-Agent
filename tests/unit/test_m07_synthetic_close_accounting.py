from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from fractions import Fraction

import pytest

from poc.backtest.stock_daily_execution import (
    CorporateAction,
    DailyBar,
    EngineDivergence,
    ExecutionRejected,
    FillPolicy,
    MarketRules,
    PositionLots,
    compare_engine_results,
    execution_summary,
    reconcile_engines,
    run_baselines,
    run_batch_engine,
    run_event_engine,
    simple_rule_strategy,
)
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


T11_TZ = timezone(timedelta(hours=8))


def _t11_bar(
    index,
    close_ticks,
    *,
    open_ticks=None,
    feature_ticks=None,
    volume_lots=100_000,
    symbol="600000",
    is_st=False,
):
    day = date(2024, 1, 2) + timedelta(days=index)
    open_at = datetime(2024, 1, 2, 9, 30, tzinfo=T11_TZ) + timedelta(days=index)
    close_at = datetime(2024, 1, 2, 15, 0, tzinfo=T11_TZ) + timedelta(days=index)
    return DailyBar(
        day=day,
        symbol=symbol,
        open_at=open_at,
        close_at=close_at,
        open_ticks=close_ticks if open_ticks is None else open_ticks,
        close_ticks=close_ticks,
        feature_close_ticks=close_ticks if feature_ticks is None else feature_ticks,
        volume_lots=volume_lots,
        is_st=is_st,
    )


def _t11_bars(prices, **kwargs):
    return tuple(_t11_bar(index, price, **kwargs) for index, price in enumerate(prices))


def _t11_rules(**overrides):
    values = {
        "version": "v33-t11-rules",
        "lot_size": 1,
        "commission_rate": Fraction(0),
        "commission_min_ticks": 7,
        "stamp_duty_rate": Fraction(0),
        "transfer_fee_rate": Fraction(0),
        "slippage_ticks": 0,
        "max_volume_participation": Fraction(1),
        "t_plus_one": True,
        "partial_fills": False,
    }
    values.update(overrides)
    return MarketRules(**values)


@pytest.mark.parametrize(
    ("prices", "equity", "fees", "fills", "completed", "outcome", "pending_side"),
    [
        ([1000, 1020, 1010, 1050], 10026, 14, 2, 1, "FLAT", "BUY"),
        ([1000, 1020, 1010, 990], 9966, 14, 2, 1, "FLAT", None),
        ([1000, 1000, 1000, 1000], 10000, 0, 0, 0, "NO_FILL", None),
        ([1000, 1020, 1010], 9993, 7, 1, 0, "OPEN_POSITION", "SELL"),
    ],
)
def test_v33_t11_f3_manual_goldens_and_next_close(
    prices, equity, fees, fills, completed, outcome, pending_side
):
    result = run_event_engine(
        _t11_bars(prices),
        _t11_rules(),
        simple_rule_strategy(1011),
        initial_cash_ticks=10000,
        baseline="F3",
    )
    assert result.final_equity_ticks == equity
    assert result.days[-1].equity_ticks == equity
    assert result.total_fees_ticks == fees
    assert len(result.fills) == fills
    assert result.completed_trades == completed
    assert result.no_fill is (fills == 0)
    assert result.baseline_outcome == outcome
    actual_pending = result.pending_orders[0].side if result.pending_orders else None
    assert actual_pending == pending_side
    if prices == [1000, 1020, 1010, 1050]:
        assert result.days[2].fills[0].side == "BUY"
        assert result.days[2].fills[0].price_ticks == 1010
        assert result.days[3].fills[0].side == "SELL"
        assert result.days[3].fills[0].price_ticks == 1050
        assert result.days[3].fills[0].lots == 1


def test_v33_t11_next_open_counterexample_and_closed_policies():
    bars = (_t11_bar(0, 1000), _t11_bar(1, 900, open_ticks=800))
    result = run_event_engine(bars, _t11_rules(), lambda view: 1, initial_cash_ticks=10000)
    assert result.days[0].fills == ()
    assert [fill.price_ticks for fill in result.days[1].fills] == [900]
    event = result.orders[0]
    assert event.side == "BUY"
    assert event.price_ticks == 900
    assert event.signal_visible_at == bars[0].close_at
    assert event.earliest_fill_at == bars[1].close_at
    assert event.attempt_day == bars[1].day
    assert event.submitted_day == bars[0].day
    assert event.signal_visible_at < event.earliest_fill_at
    assert bars[1].open_ticks == 800 and bars[0].close_ticks == 1000
    with pytest.raises(ExecutionRejected, match="closed"):
        run_event_engine(
            bars,
            _t11_rules(),
            lambda view: 1,
            initial_cash_ticks=10000,
            fill_policy=FillPolicy.NEXT_OPEN_V1,
        )
    with pytest.raises(ExecutionRejected, match="closed"):
        run_event_engine(
            bars,
            _t11_rules(),
            lambda view: 1,
            initial_cash_ticks=10000,
            fill_policy="NEXT_OPEN_V1",
        )


def test_v33_t11_restricted_feature_view_and_raw_execution_price():
    bars = (
        _t11_bar(0, 1000, feature_ticks=1000),
        _t11_bar(1, 900, open_ticks=800, feature_ticks=400),
    )
    views = []

    def strategy(view):
        views.append(view)
        assert not hasattr(view, "close_ticks")
        assert not hasattr(view, "open_ticks")
        return 1 if view.feature_price_ticks >= 400 else 0

    result = run_event_engine(bars, _t11_rules(), strategy, initial_cash_ticks=10000)
    assert [view.feature_price_ticks for view in views] == [1000, 400]
    assert [view.visible_at for view in views] == [bar.close_at for bar in bars]
    assert result.days[1].fills[0].price_ticks == 900
    assert result.days[1].fills[0].price_ticks != bars[1].feature_close_ticks


def test_v33_t11_costs_min_fee_slippage_and_share_unit():
    rules = _t11_rules(
        commission_rate=Fraction(1, 1000),
        commission_min_ticks=5,
        stamp_duty_rate=Fraction(1, 2000),
        transfer_fee_rate=Fraction(1, 100000),
        slippage_ticks=1,
    )
    result = run_event_engine(
        _t11_bars([1000, 1050, 1070, 1030]),
        rules,
        lambda view: 1 if view.feature_price_ticks < 1060 else 0,
        initial_cash_ticks=100000,
    )
    assert [fill.price_ticks for fill in result.fills] == [1051, 1029]
    assert [fill.fee_ticks for fill in result.fills] == [5, 6]
    assert result.total_fees_ticks == 11
    assert result.final_equity_ticks == 99967
    lots = run_event_engine(
        _t11_bars([1000, 1000]),
        _t11_rules(lot_size=100, commission_min_ticks=5),
        lambda view: 1,
        initial_cash_ticks=200000,
    )
    assert lots.days[-1].units == 100
    assert lots.days[1].fills[0].lots == 1
    assert lots.days[1].fills[0].shares == 100
    assert lots.total_fees_ticks == 5


def test_v33_t11_suspension_limit_rejections_retry_and_pending_orders():
    suspended = run_event_engine(
        (
            _t11_bar(0, 1000, volume_lots=100),
            _t11_bar(1, 1000, volume_lots=0),
            _t11_bar(2, 1000, volume_lots=100),
        ),
        _t11_rules(),
        lambda view: 1,
        initial_cash_ticks=10000,
    )
    assert [event.status for event in suspended.orders] == ["REJECTED", "FILLED"]
    assert suspended.orders[0].reason == "SUSPENDED"
    assert suspended.orders[0].attempt_day == date(2024, 1, 3)
    assert suspended.orders[1].attempt_day == date(2024, 1, 4)
    assert suspended.days[1].fills == ()
    assert len(suspended.days[2].fills) == 1
    assert suspended.pending_orders == ()

    limit_up = run_event_engine(
        _t11_bars([1000, 1100, 1000]),
        _t11_rules(),
        lambda view: 1,
        initial_cash_ticks=10000,
    )
    assert [event.status for event in limit_up.orders] == ["REJECTED", "FILLED"]
    assert limit_up.orders[0].reason == "LIMIT_UP"
    assert limit_up.days[1].fills == ()
    assert limit_up.days[2].fills[0].price_ticks == 1000

    limit_down = run_event_engine(
        _t11_bars([1000, 1020, 1010, 909, 950]),
        _t11_rules(),
        simple_rule_strategy(1011),
        initial_cash_ticks=10000,
    )
    assert [event.status for event in limit_down.orders] == [
        "FILLED",
        "REJECTED",
        "FILLED",
    ]
    assert [event.attempt_day for event in limit_down.orders] == [
        date(2024, 1, 4),
        date(2024, 1, 5),
        date(2024, 1, 6),
    ]
    assert limit_down.orders[1].reason == "LIMIT_DOWN"
    assert limit_down.days[3].fills == ()
    assert limit_down.days[4].fills[0].price_ticks == 950


def test_v33_t11_partial_fills_volume_cash_and_share_units():
    volume_bars = (
        _t11_bar(0, 1000, volume_lots=2),
        _t11_bar(1, 1000, volume_lots=2),
        _t11_bar(2, 1000, volume_lots=2),
    )
    partial = run_event_engine(
        volume_bars,
        _t11_rules(max_volume_participation=Fraction(1, 2), partial_fills=True),
        lambda view: 2,
        initial_cash_ticks=10000,
    )
    assert [event.status for event in partial.orders] == ["PARTIAL", "FILLED"]
    assert [event.reason for event in partial.orders] == ["VOLUME_LIMIT", None]
    assert [fill.lots for fill in partial.fills] == [1, 1]
    assert partial.days[-1].units == 2
    assert partial.pending_orders == ()
    rejected = run_event_engine(
        volume_bars,
        _t11_rules(max_volume_participation=Fraction(1, 2)),
        lambda view: 2,
        initial_cash_ticks=10000,
    )
    assert [event.status for event in rejected.orders] == ["REJECTED", "REJECTED"]
    assert [event.reason for event in rejected.orders] == ["VOLUME_LIMIT", "VOLUME_LIMIT"]
    assert rejected.fills == ()
    assert rejected.pending_orders[0].remaining_lots == 2

    cash_partial = run_event_engine(
        _t11_bars([1000, 1000, 1000]),
        _t11_rules(partial_fills=True),
        lambda view: 2,
        initial_cash_ticks=1500,
    )
    assert [event.status for event in cash_partial.orders] == ["PARTIAL", "REJECTED"]
    assert [event.reason for event in cash_partial.orders] == [
        "INSUFFICIENT_CASH",
        "INSUFFICIENT_CASH",
    ]
    assert cash_partial.fills[0].lots == 1
    assert cash_partial.days[-1].units == 1
    assert cash_partial.pending_orders[0].remaining_lots == 1
    no_cash = run_event_engine(
        _t11_bars([1000, 1010]),
        _t11_rules(),
        lambda view: 1,
        initial_cash_ticks=1000,
    )
    assert no_cash.orders[0].status == "REJECTED"
    assert no_cash.orders[0].reason == "INSUFFICIENT_CASH"
    assert no_cash.fills == ()


def test_v33_t11_t_plus_one_and_corporate_action_ledger():
    inventory = PositionLots()
    day1, day2 = date(2024, 1, 2), date(2024, 1, 3)
    inventory.buy(day1, 100)
    assert inventory.sellable(day1) == 0
    with pytest.raises(ExecutionRejected, match="T\\+1"):
        inventory.sell(day1, 100)
    assert inventory.sellable(day2) == 100
    inventory.sell(day2, 100)
    assert inventory.total == 0

    bars = (
        _t11_bar(0, 1000),
        _t11_bar(1, 1020),
        _t11_bar(2, 505),
        _t11_bar(3, 525),
    )
    result = run_event_engine(
        bars,
        _t11_rules(),
        lambda view: 1,
        initial_cash_ticks=10000,
        corporate_actions={
            bars[2].day: CorporateAction(
                cash_dividend_ticks_per_share=10, split_ratio=Fraction(2, 1)
            )
        },
    )
    assert result.corporate_actions[0].day == bars[2].day
    assert result.corporate_actions[0].units_before == 1
    assert result.corporate_actions[0].units_after == 2
    assert result.corporate_actions[0].dividend_ticks == 10
    assert result.days[2].split_units == 1
    assert result.days[2].dividend_ticks == 10
    assert result.days[2].units == 2
    assert result.days[2].fills == ()
    assert result.days[3].fills[0].side == "SELL"
    assert result.days[3].fills[0].price_ticks == 525
    assert result.final_equity_ticks == 10026
    assert result.total_fees_ticks == 14
    with pytest.raises(ExecutionRejected, match="fractional"):
        run_event_engine(
            bars,
            _t11_rules(),
            lambda view: 1,
            initial_cash_ticks=10000,
            corporate_actions={bars[2].day: CorporateAction(split_ratio=Fraction(3, 2))},
        )


def test_v33_t11_batch_event_reconcile_and_first_difference():
    for prices in (
        [1000, 1020, 1010, 1050],
        [1000, 1000, 1000, 1000],
        [1000, 1020, 1010, 909, 950],
    ):
        bars = _t11_bars(prices)
        event = run_event_engine(
            bars, _t11_rules(), simple_rule_strategy(1011), initial_cash_ticks=10000
        )
        batch = run_batch_engine(
            bars, _t11_rules(), simple_rule_strategy(1011), initial_cash_ticks=10000
        )
        assert batch == event
        assert (
            reconcile_engines(
                bars, _t11_rules(), simple_rule_strategy(1011), initial_cash_ticks=10000
            )
            == event
        )
    event = run_event_engine(
        _t11_bars([1000, 1020, 1010, 1050]),
        _t11_rules(),
        simple_rule_strategy(1011),
        initial_cash_ticks=10000,
    )
    batch = run_batch_engine(
        _t11_bars([1000, 1020, 1010, 1050]),
        _t11_rules(),
        simple_rule_strategy(1011),
        initial_cash_ticks=10000,
    )
    changed = replace(batch.days[2], fees_ticks=batch.days[2].fees_ticks + 1)
    tampered = replace(batch, days=batch.days[:2] + (changed,) + batch.days[3:])
    with pytest.raises(EngineDivergence) as exc:
        compare_engine_results(tampered, event)
    assert exc.value.day == changed.day
    assert exc.value.field == "fees_ticks"
    assert changed.day.isoformat() in str(exc.value)
    assert "fees_ticks" in str(exc.value)


def test_v33_t11_three_baselines_and_frozen_summary():
    bars = _t11_bars([1000, 1020, 1010, 1050])
    rules = _t11_rules()
    result = run_baselines(bars, rules, initial_cash_ticks=10000, hold_lots=1, threshold_ticks=1011)
    assert set(result) == {"CASH", "PRE_FIXED_HOLDING", "SIMPLE_RULE"}
    for item in result.values():
        assert item.rules == rules
        assert item.policy is FillPolicy.NEXT_CLOSE
        assert len(item.days) == len(bars)
        assert [day.day for day in item.days] == [bar.day for bar in bars]
        assert item.days[0].cash_ticks == 10000
    assert result["CASH"].final_equity_ticks == 10000
    assert result["CASH"].no_fill and result["CASH"].total_fees_ticks == 0
    assert result["PRE_FIXED_HOLDING"].final_equity_ticks == 10023
    assert result["PRE_FIXED_HOLDING"].total_fees_ticks == 7
    assert len(result["PRE_FIXED_HOLDING"].fills) == 1
    assert result["SIMPLE_RULE"].final_equity_ticks == 10026
    assert result["SIMPLE_RULE"].total_fees_ticks == 14
    assert result["SIMPLE_RULE"].completed_trades == 1
    summary = execution_summary(
        bars, rules, initial_cash_ticks=10000, hold_lots=1, threshold_ticks=1011
    )
    assert summary["policy"] == FillPolicy.NEXT_CLOSE.value
    assert summary["baselines"]["CASH"]["outcome"] == "NO_FILL"
    assert summary["baselines"]["PRE_FIXED_HOLDING"]["final_equity_ticks"] == 10023
    assert summary["baselines"]["SIMPLE_RULE"]["final_equity_ticks"] == 10026
    assert summary["evidence_class"] == "EXPLORATORY"
    assert "INSTITUTIONAL_COST_BASIS_MISSING" in summary["limitations"]
    assert summary["digest"].startswith("sha256:")
    assert len(summary["digest"]) == 71
    assert (
        execution_summary(bars, rules, initial_cash_ticks=10000, hold_lots=1, threshold_ticks=1011)
        == summary
    )
    with pytest.raises(ExecutionRejected, match="cost basis"):
        MarketRules(
            version="missing-cost",
            lot_size=1,
            commission_rate=None,
            commission_min_ticks=7,
            stamp_duty_rate=Fraction(0),
            transfer_fee_rate=Fraction(0),
            slippage_ticks=0,
            max_volume_participation=Fraction(1),
            t_plus_one=True,
            partial_fills=False,
        )
