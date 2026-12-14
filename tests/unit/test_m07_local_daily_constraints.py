from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from poc.backtest.local_daily_constraints import (
    ConstraintRejected,
    TPlusOneInventory,
    Tradability,
    classify_day,
    classify_local_daily,
    limit_band,
    limit_prices,
    trading_date,
)

SHANGHAI = timezone(timedelta(hours=8))
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率\n"


def write_csv(tmp_path: Path, rows: str) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def test_limit_band_and_one_cent_rounding():
    assert limit_band("600000") == Decimal("0.10")
    assert limit_band("300750") == Decimal("0.20")
    assert limit_band("688981") == Decimal("0.20")
    assert limit_band("830799") == Decimal("0.30")
    assert limit_band("600000", is_st=True) == Decimal("0.05")

    assert limit_prices("600000", 1000) == (900, 1100)
    assert limit_prices("600000", 733) == (660, 806)
    # 7.35 * 1.10 = 8.085 -> half-up to 8.09; * 0.90 = 6.615 -> 6.62
    assert limit_prices("600000", 735) == (662, 809)
    with pytest.raises(ConstraintRejected, match="previous close"):
        limit_prices("600000", 0)


def test_suspension_and_limit_states_decide_side_eligibility():
    suspended = classify_day("600000", 1000, 1000, 0)
    assert suspended is Tradability.SUSPENDED
    assert not suspended.buyable and not suspended.sellable

    up = classify_day("600000", 1000, 1100, 100)
    assert up is Tradability.LIMIT_UP
    assert not up.buyable and up.sellable

    down = classify_day("600000", 1000, 900, 100)
    assert down is Tradability.LIMIT_DOWN
    assert down.buyable and not down.sellable

    normal = classify_day("600000", 1000, 1050, 100)
    assert normal is Tradability.NORMAL
    assert normal.buyable and normal.sellable

    # First listed day has no previous close -> no limit classification.
    assert classify_day("600000", None, 5000, 100) is Tradability.NORMAL


def test_t_plus_one_blocks_same_day_sale_and_sells_oldest_first():
    inventory = TPlusOneInventory()
    day1, day2, day3 = date(2021, 1, 4), date(2021, 1, 5), date(2021, 1, 6)
    inventory.buy(day1, 100)
    assert inventory.sellable(day1) == 0
    with pytest.raises(ConstraintRejected, match="T\\+1"):
        inventory.sell(day1, 10)

    inventory.buy(day2, 30)
    assert inventory.sellable(day2) == 100
    inventory.sell(day2, 80)
    assert inventory.sellable(day2) == 20
    assert inventory.total == 50

    assert inventory.sellable(day3) == 50
    inventory.sell(day3, 50)
    assert inventory.total == 0
    with pytest.raises(ConstraintRejected, match="positive integer"):
        inventory.buy(day3, 0)


def test_first_day_has_no_limits_and_trading_date_uses_shanghai():
    moment = datetime(2021, 1, 4, 15, 0, tzinfo=SHANGHAI)
    assert trading_date(moment) == date(2021, 1, 4)
    with pytest.raises(ConstraintRejected, match="timezone-aware"):
        trading_date(datetime(2021, 1, 4, 15, 0))


def test_classify_local_daily_marks_limit_close_and_suspension(tmp_path):
    path = write_csv(
        tmp_path,
        "2021-01-04,600000,7.30,7.30,7.30,7.30,100,1000.0,0,0,0,0\n"
        "2021-01-05,600000,8.03,8.03,8.03,8.03,100,1000.0,0,10,0.73,0\n"
        "2021-01-06,600000,8.03,8.03,8.03,8.03,0,0.0,0,0,0,0\n"
        "2021-01-07,600000,7.23,7.23,7.23,7.23,100,1000.0,0,-10,-0.8,0\n",
    )
    statuses = classify_local_daily(path)
    assert [s.tradability for s in statuses] == [
        Tradability.NORMAL,
        Tradability.LIMIT_UP,
        Tradability.SUSPENDED,
        Tradability.LIMIT_DOWN,
    ]
    assert statuses[0].lower_limit_ticks is None and statuses[0].upper_limit_ticks is None
    assert (statuses[1].lower_limit_ticks, statuses[1].upper_limit_ticks) == (657, 803)
    assert (statuses[3].lower_limit_ticks, statuses[3].upper_limit_ticks) == (723, 883)


REAL_CSV = Path(r"D:\操盘\_bt\data\600000.csv")


@pytest.mark.skipif(not REAL_CSV.is_file(), reason="local daily export is not present")
def test_real_export_has_no_unclassified_days():
    statuses = classify_local_daily(REAL_CSV)
    assert len(statuses) > 1000
    assert all(s.tradability in set(Tradability) for s in statuses)
    for status in statuses:
        if status.tradability is Tradability.LIMIT_UP:
            assert (
                status.close_ticks == status.upper_limit_ticks
                or status.close_ticks > status.upper_limit_ticks
            )
