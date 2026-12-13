from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.replay.synthetic_matching import (
    MatchingRejected,
    SyntheticBar,
    SyntheticLimitOrder,
    match_limit_order,
)

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
RUN = "0123456789abcdef0123456789abcdef"


def bar(**changes):
    values = dict(
        instrument="SYN_A",
        event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1),
        open=Decimal("10"), high=Decimal("11"), low=Decimal("9"), close=Decimal("10.5"),
        volume_lots=100,
    )
    values.update(changes)
    return SyntheticBar(**values)


def order(**changes):
    values = dict(
        run_id=RUN, ordinal=1, instrument="SYN_A", side="BUY",
        quantity_lots=10, limit_price=Decimal("10"), submitted_at=BASE,
    )
    values.update(changes)
    return SyntheticLimitOrder(**values)


def test_buy_limit_fills_at_limit_when_bar_trades_through():
    fill = match_limit_order(order(), bar(), replay_time=BASE + timedelta(minutes=1),
                             tick_size="0.01", fee_rate="0.001")
    assert fill is not None
    assert fill.fill_price == Decimal("10")
    assert fill.fee == Decimal("0.10000000")
    assert len(fill.fill_id) == 64


def test_buy_limit_gets_better_gap_open_price():
    fill = match_limit_order(order(limit_price="10.5"),
                             bar(open=Decimal("9.5"), low=Decimal("9"), close=Decimal("10")),
                             replay_time=BASE + timedelta(minutes=1), tick_size="0.01")
    assert fill is not None and fill.fill_price == Decimal("9.5")


def test_sell_limit_fills_at_limit_when_bar_trades_through():
    fill = match_limit_order(order(side="SELL", limit_price="10.5"),
                             bar(open=Decimal("10"), high=Decimal("11")),
                             replay_time=BASE + timedelta(minutes=1), tick_size="0.01")
    assert fill is not None and fill.fill_price == Decimal("10.5")


def test_sell_limit_gets_better_gap_open_price():
    fill = match_limit_order(order(side="SELL", limit_price="10"),
                             bar(open=Decimal("10.8"), high=Decimal("11")),
                             replay_time=BASE + timedelta(minutes=1), tick_size="0.01")
    assert fill is not None and fill.fill_price == Decimal("10.8")


def test_no_fill_when_limit_not_touched():
    assert match_limit_order(order(limit_price="8"), bar(), replay_time=BASE + timedelta(minutes=1),
                             tick_size="0.01") is None


def test_no_fill_when_bar_volume_is_insufficient():
    assert match_limit_order(order(quantity_lots=101), bar(volume_lots=100),
                             replay_time=BASE + timedelta(minutes=1), tick_size="0.01") is None


def test_future_unavailable_bar_is_rejected():
    with pytest.raises(MatchingRejected, match="not yet available"):
        match_limit_order(order(), bar(available_at=BASE + timedelta(minutes=2)),
                          replay_time=BASE + timedelta(minutes=1), tick_size="0.01")


def test_same_bar_matching_is_rejected():
    with pytest.raises(MatchingRejected, match="same-bar"):
        match_limit_order(order(submitted_at=BASE + timedelta(minutes=1)), bar(),
                          replay_time=BASE + timedelta(minutes=1), tick_size="0.01")


def test_invalid_ohlc_is_rejected():
    with pytest.raises(MatchingRejected, match="inconsistent OHLC"):
        bar(open=Decimal("12"), high=Decimal("11"))


def test_matching_is_deterministic():
    args = dict(replay_time=BASE + timedelta(minutes=1), tick_size="0.01", fee_rate="0.001")
    first = match_limit_order(order(), bar(), **args)
    second = match_limit_order(order(), bar(), **args)
    assert first == second
    assert first.fill_id == second.fill_id


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_off_tick_limit_rejected(side):
    with pytest.raises(MatchingRejected, match="tick"):
        match_limit_order(order(side=side, limit_price="10.005"), bar(), replay_time=BASE + timedelta(minutes=1), tick_size="0.01")


def test_off_tick_bar_rejected():
    with pytest.raises(MatchingRejected, match="tick"):
        match_limit_order(order(), bar(open="10.005"), replay_time=BASE + timedelta(minutes=1), tick_size="0.01")


def test_equivalent_timezones_produce_same_fill():
    from datetime import timezone
    zone = timezone(timedelta(hours=8))
    args = dict(replay_time=BASE + timedelta(minutes=1), tick_size="0.01")
    first = match_limit_order(order(), bar(), **args)
    second = match_limit_order(order(submitted_at=BASE.astimezone(zone)), bar(event_time=(BASE + timedelta(minutes=1)).astimezone(zone), available_at=(BASE + timedelta(minutes=1)).astimezone(zone)), **args)
    assert first == second
