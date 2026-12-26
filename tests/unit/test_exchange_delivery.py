"""T37 anti-lookahead and independent historical accounting."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from poc.backtest.exchange_ledger import account, audit, compare
from poc.data.exchange_delivery import DeliveryDay, join_calendar, rule_book

A = "RB2701"
B = "RB2705"


def tape():
    out = []
    for i in range(5):
        for c, base in ((A, 100), (B, 130)):
            out.append(
                DeliveryDay(
                    date(2026, 11, 2 + i),
                    c,
                    base + i,
                    base + i + 1,
                    base + i,
                    50,
                    300,
                    10,
                    1,
                    D(".07"),
                    D(".07"),
                    D(".0001"),
                    D(".05"),
                    D(".05"),
                )
            )
    return tuple(out)


def test_v33_t37_roll_and_two_engines():
    seq = ((A, 1), (B, -1), None, None, None)
    result = compare(tape(), seq, 10000000)
    assert [r.variation for r in result] == [0, 1000, -1000, 0, 0]
    assert result[1].margin == 7140
    assert [leg.contract for leg in result[2].legs] == [A, B]
    assert result[2].fees == 23 and result[2].slippage == 2000
    assert result[-1].position is None and result[-1].equity == 10000000 - 46 - 4000
    assert account(tape(), seq, 10000000) == audit(tape(), seq, 10000000)
    assert compare(tape()[:6], seq[:2] + (None,), 10000000) == result[:3]


@pytest.mark.parametrize(
    "change",
    [
        {"volume": 0},
        {"contract": "RBL9"},
        {"close": 105},
        {"tick": 0},
        {"settlement": 0},
        {"day": date(2026, 11, 9)},
        {"multiplier": 0},
        {"margin": D("0.0")},
    ],
)
def test_v33_t37_invalid_daily_book(change):
    rows = list(tape())
    rows[2] = replace(rows[2], **change)
    with pytest.raises(ValueError):
        compare(tuple(rows), ((A, 1), None, None, None, None), 10000000)


def test_v33_t37_cannot_trade_immediately_or_overdraw():
    for target in (
        ((A, 1), None, None, None, None),
        ((A, 2), None, None, None, None),
        (None,) * 4 + ((B, 1),),
    ):
        with pytest.raises(ValueError):
            compare(tape(), target, 7000)


def test_v33_t37_reconcile_daily_sequence_and_time():
    days = [
        {"sequence": 11, "published": "2026-10-30T16:03:00+08:00"},
        {"sequence": 12, "published": "2026-11-02T16:03:00+08:00"},
    ]
    assert join_calendar(days)[0].night == date(2026, 10, 30)
    for change in (
        {"sequence": 13},
        {"published": "2026-11-02T22:11:00+08:00"},
        {"published": "2026-11-03T16:11:00+08:00"},
    ):
        with pytest.raises(ValueError):
            join_calendar([days[0], days[1] | change])


def test_unrecognized_rules():
    with pytest.raises(ValueError):
        rule_book(lambda url: b"<html>no rules</html>")


def test_v33_t37_extended_window_keeps_two_disjoint_19_session_blocks():
    from poc.data.exchange_delivery import RESEARCH_DAYS

    assert len(RESEARCH_DAYS) == 39
    assert RESEARCH_DAYS[0] == date(2026, 10, 9)
    assert RESEARCH_DAYS[-1] == date(2026, 12, 2)
    reports = [
        {"published": f"{day}T16:00:00+08:00", "sequence": i} for i, day in enumerate(RESEARCH_DAYS)
    ]
    dates = join_calendar(reports)
    assert dates[0].night == RESEARCH_DAYS[0] and dates[18].day < dates[19].day
    with pytest.raises(ValueError):
        join_calendar(reports[:15] + reports[16:])
