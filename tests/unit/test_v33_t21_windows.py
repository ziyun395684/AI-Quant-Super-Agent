"""T21 synthetic stock calendars, next-close accounting and independent controls."""

import json
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from poc.backtest import lab_stock_evaluation as evaluation
from poc.data import research_windows as windows

DAYS = tuple(datetime(2020, 1, 3, 7, tzinfo=UTC) + timedelta(days=i) for i in range(100))
PLAN = {"train": 6, "validation": 5, "outer": 7, "holding": 2, "embargo": 1}
RULE = {"threshold": 100, "holding": 2, "cost_bps": 10}


def test_v33_t21_disjoint_retraining_and_purge_count_sessions_even_across_weekends():
    days = tuple(day for day in DAYS if day.weekday() < 5)
    folds = windows.outer_windows(days, **PLAN)
    assert folds == tuple(
        {
            "train": days[i : i + 6],
            "validation": days[i + 9 : i + 14],
            "outer": days[i + 17 : i + 24],
        }
        for i in (0, 27)
    )
    assert windows.outer_windows(DAYS[:78], **PLAN)[2]["outer"] == DAYS[71:78]
    assert len(windows.outer_windows(DAYS[:77], **PLAN)) == 2
    assert windows.outer_windows(DAYS[:23], **PLAN) == ()
    assert windows.outer_windows((), **PLAN) == ()


@pytest.mark.parametrize(
    "override",
    [{"train": 4}, {"outer": 4}, {"validation": 4}, {"holding": True}, {"embargo": -1}],
)
def test_v33_t21_reject_dependency_and_holding_overrun(override):
    with pytest.raises(ValueError):
        windows.outer_windows(DAYS, **(PLAN | override))


@pytest.mark.parametrize(
    "last",
    [DAYS[-2], DAYS[5], DAYS[-1].replace(tzinfo=None), DAYS[-1].replace(minute=1)],
)
def test_v33_t21_reject_misaligned_day_even_in_unused_tail(last):
    with pytest.raises(ValueError):
        windows.outer_windows(DAYS[:-1] + (last,), **PLAN)


def test_v33_t21_reserved_sessions_do_not_enter_development_or_each_other():
    usable = DAYS[:78]
    assert windows.outer_windows(
        usable, comparison=DAYS[81:88], g6=DAYS[91:], **PLAN
    ) == windows.outer_windows(usable, **PLAN)
    for comparison, g6 in ((DAYS[77:], ()), ((), DAYS[2:]), (DAYS[81:93], DAYS[91:])):
        with pytest.raises(ValueError):
            windows.outer_windows(usable, comparison=comparison, g6=g6, **PLAN)


def test_v33_t21_next_close_golden_accounting_and_both_controls():
    prices = (1000, 1010, 1020, 990, 1050)
    score = evaluation.score_window(prices, **RULE)
    assert json.loads(json.dumps(score)) == score
    assert score["initial_cash"] == 10_000
    assert [r["fill_units"] for r in score["rows"]] == [0, 0, 1, 0, -1]
    assert [r["equity"] for r in score["rows"]] == [10000, 10000, 9998, 9968, 10026]
    assert (score["fees"], score["fills"], score["completed_trades"]) == (4, 2, 1)
    assert Fraction(score["net_return"]) == Fraction(26, 10_000)
    assert Fraction(score["gross_return"]) == Fraction(30, 10_000)
    assert Fraction(score["max_drawdown"]) == Fraction(32, 10_000)
    assert score["sample"] == {
        "daily_intervals": 4,
        "nonoverlapping_holding_intervals": 1,
        "window_count": 1,
        "independent_observations": None,
        "dependence": "NOT_EVALUATED",
    }
    hold = score["baselines"]["buy_hold"]
    assert [r["fill_units"] for r in hold["rows"]] == [0, 1, 0, 0, -1]
    assert Fraction(hold["net_return"]) == Fraction(36, 10_000)
    cash = score["baselines"]["cash"]
    assert (cash["net_return"], cash["fees"], cash["fills"]) == ("0", 0, 0)
    for result in (score, hold, cash):
        balance = result["initial_cash"]
        position = target = 0
        for i, (row, price) in enumerate(zip(result["rows"], prices, strict=True)):
            assert row["index"] == i and row["price"] == price
            assert row["order_units"] == target - position == row["fill_units"]
            position += row["fill_units"]
            balance -= row["fill_units"] * price + row["fee"]
            assert (row["cash"], row["units"], row["equity"]) == (
                balance,
                position,
                balance + position * price,
            )
            target = row["next_target"]
        assert position == target == 0


def test_v33_t21_reject_late_entry_without_forcing_a_sale_or_using_future_data():
    score = evaluation.score_window((100, 100, 110, 120, 130), **RULE)
    assert score["fills"] == score["fees"] == 0
    assert score["rows"][2]["reason"] == "HOLDING_CROSSES_BOUNDARY"
    up = evaluation.score_window((100, 102, 109, 110, 140), **RULE)
    down = evaluation.score_window((100, 102, 109, 110, 20), **RULE)
    assert up["rows"][:-1] == down["rows"][:-1]
    assert up["net_return"] != down["net_return"]


def test_v33_t21_no_flat_entry_at_zero_threshold_and_no_margin():
    zero = RULE | {"threshold": 0}
    flat = evaluation.score_window((100,) * 9, **zero)
    assert (flat["fills"], flat["completed_trades"], flat["fees"]) == (0, 0, 0)
    costly = evaluation.score_window((80, 100, 10000, 20, 21), **RULE)
    assert costly["rows"][2]["reason"] == "INSUFFICIENT_CASH"
    assert costly["fills"] == 0 and costly["net_return"] == "0"


@pytest.mark.parametrize("holding", [1, 2, 3, 7])
def test_v33_t21_repeated_entries_respect_fixed_holding_and_terminate_flat(holding):
    prices = tuple(range(100, 133))
    score = evaluation.score_window(prices, threshold=1, holding=holding, cost_bps=0)
    changes = [(row["index"], row["fill_units"]) for row in score["rows"] if row["fill_units"]]
    expected = [
        item
        for buy in range(2, len(prices) - holding, holding + 1)
        for item in ((buy, 1), (buy + holding, -1))
    ]
    assert changes == expected
    assert score["gross_return"] == score["net_return"]
    assert Fraction(score["net_return"]) == Fraction(holding * len(expected) // 2, 10000)


@pytest.mark.parametrize(
    "prices,override",
    [
        ((100,) * 4, {}),
        ((0,) * 5, {}),
        ((True,) * 5, {}),
        ((1,) * 5, {"holding": 0}),
        ((1,) * 5, {"threshold": -1}),
        ((1,) * 5, {"cost_bps": 10000}),
        ((1,) * 5, {"cost_bps": False}),
    ],
)
def test_v33_t21_invalid_account_inputs(prices, override):
    with pytest.raises(ValueError):
        evaluation.score_window(prices, **(RULE | override))
