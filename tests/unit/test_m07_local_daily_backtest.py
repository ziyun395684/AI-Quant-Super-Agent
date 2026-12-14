from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from poc.backtest.local_daily_close import (
    LocalBacktestRejected,
    close_ticks,
    run_local_close_backtest,
)
from poc.backtest.synthetic_close_accounting import FixedThreshold

SHANGHAI = timezone(timedelta(hours=8))
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率\n"
ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069,606364960.0,2.46,0.14,0.01,0.21\n"
    "2021-01-05,600000,7.32,7.32,7.32,7.16,538592,517135744.0,2.18,-0.14,-0.01,0.18\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000,299000000.0,1.36,-0.41,-0.03,0.14\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000,281000000.0,1.20,-0.50,-0.04,0.12\n"
)


def write_csv(tmp_path: Path, rows: str = ROWS) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def test_prices_convert_to_integer_cent_ticks():
    assert close_ticks(Decimal("7.33")) == 733
    with pytest.raises(LocalBacktestRejected, match="one-cent tick"):
        close_ticks(Decimal("7.335"))


def test_fixture_trades_the_next_close_over_local_bars(tmp_path):
    path = write_csv(tmp_path)
    config = FixedThreshold(initial_cash=1_000_000, threshold_ticks=735, fee_per_change=100)
    result = run_local_close_backtest(path, store_path=tmp_path / "snapshots.sqlite", config=config)

    assert len(result.points) == 4
    first, second, third, fourth = result.points
    # Day one only records the close; nothing has traded yet.
    assert (first.trade_units, first.units, first.equity) == (0, 0, 1_000_000)
    # Closes 730 and 732 stay below 735, so the fixture still holds no units.
    assert (second.units, third.units) == (0, 0)
    # Day three closes above the threshold, so day four buys one unit at 720 plus fee.
    assert (fourth.units, fourth.trade_units, fourth.fee) == (1, 1, 100)
    assert fourth.cash == 1_000_000 - 720 - 100
    assert result.total_fees == 100


def test_signal_above_threshold_buys_at_the_next_close(tmp_path):
    path = write_csv(tmp_path)
    config = FixedThreshold(initial_cash=1_000_000, threshold_ticks=730, fee_per_change=100)
    result = run_local_close_backtest(path, store_path=tmp_path / "snapshots.sqlite", config=config)

    second, third = result.points[1], result.points[2]
    assert (second.units, second.trade_units, second.fee) == (1, 1, 100)
    assert second.cash == 1_000_000 - 732 - 100
    assert (third.units, third.trade_units, third.fee) == (1, 0, 0)
    assert result.total_fees == 100


def test_limit_up_day_blocks_the_pending_buy(tmp_path):
    path = tmp_path / "limit_up.csv"
    path.write_text(
        HEADER + "2025-01-02,600000,10.00,10.00,10.00,10.00,1000,10000\n"
        "2025-01-03,600000,11.00,11.00,11.00,11.00,1000,11000\n"
        "2025-01-06,600000,10.90,10.90,10.90,10.90,1000,10900\n",
        encoding="utf-8",
    )
    config = FixedThreshold(initial_cash=1_000_000, threshold_ticks=1000, fee_per_change=100)
    result = run_local_close_backtest(path, store_path=tmp_path / "s.sqlite", config=config)

    first, limit_up, normal = result.points
    assert (first.units, first.trade_units) == (0, 0)
    # 11.00 is exactly +10% over 10.00, so the planned buy at the limit-up close is skipped.
    assert (limit_up.units, limit_up.trade_units, limit_up.fee) == (0, 0, 0)
    assert (normal.units, normal.trade_units, normal.fee) == (1, 1, 100)
    assert normal.cash == 1_000_000 - 1090 - 100


def test_limit_down_day_blocks_the_pending_sell(tmp_path):
    path = tmp_path / "limit_down.csv"
    path.write_text(
        HEADER + "2025-01-02,600000,10.00,10.00,10.00,10.00,1000,10000\n"
        "2025-01-03,600000,11.00,11.00,11.00,11.00,1000,11000\n"
        "2025-01-06,600000,9.90,9.90,9.90,9.90,1000,9900\n"
        "2025-01-07,600000,8.91,8.91,8.91,8.91,1000,8910\n"
        "2025-01-08,600000,9.00,9.00,9.00,9.00,1000,9000\n",
        encoding="utf-8",
    )
    config = FixedThreshold(initial_cash=1_000_000, threshold_ticks=1050, fee_per_change=100)
    result = run_local_close_backtest(path, store_path=tmp_path / "s.sqlite", config=config)

    _, _, bought, blocked, sold = result.points
    assert (bought.units, bought.trade_units) == (1, 1)
    assert (blocked.units, blocked.trade_units, blocked.fee) == (1, 0, 0)
    assert (sold.units, sold.trade_units, sold.fee) == (0, -1, 100)
    assert sold.cash == 1_000_000 - 990 - 100 + 900 - 100


def test_window_and_minimum_history_are_enforced(tmp_path):
    path = write_csv(tmp_path)
    config = FixedThreshold(initial_cash=1_000_000, threshold_ticks=735, fee_per_change=0)
    window_start = datetime(2021, 1, 5, 15, 0, tzinfo=SHANGHAI)
    window_end = datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI)
    result = run_local_close_backtest(
        path,
        store_path=tmp_path / "snapshots.sqlite",
        config=config,
        start=window_start,
        end=window_end,
    )
    assert [point.step.decision_time for point in result.points] == [window_start, window_end]

    with pytest.raises(LocalBacktestRejected, match="at least two"):
        run_local_close_backtest(
            path,
            store_path=tmp_path / "snapshots.sqlite",
            config=config,
            start=window_end,
            end=window_end,
        )


REAL_CSV = Path(r"D:\操盘\_bt\data\600000.csv")


@pytest.mark.skipif(not REAL_CSV.is_file(), reason="local daily export is not present")
def test_real_export_runs_through_the_fixture(tmp_path):
    config = FixedThreshold(initial_cash=1_000_000, threshold_ticks=800, fee_per_change=1)
    result = run_local_close_backtest(
        REAL_CSV,
        store_path=tmp_path / "snapshots.sqlite",
        config=config,
        start=datetime(2025, 1, 2, 15, 0, tzinfo=SHANGHAI),
        end=datetime(2025, 7, 1, 15, 0, tzinfo=SHANGHAI),
    )
    assert 100 < len(result.points) < 130
    assert result.points[0].key.symbol == "SYNTH-600000"
    final = result.points[-1]
    assert result.total_return == Fraction(final.equity - config.initial_cash, config.initial_cash)
