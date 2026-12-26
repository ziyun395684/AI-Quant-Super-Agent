"""Exchange archive contracts including daily parameter effective dates."""

import json
from datetime import date

import pytest

from poc.data.shfe_daily import shfe_day

DAY = date(2026, 11, 10)


def reports():
    base = {"TRADINGDAY": "20261110", "INSTRUMENTID": "rb2701"}
    quote = {
        "PRODUCTCLASS": "1",
        "PRODUCTID": "rb_f",
        "PRODUCTGROUPID": "rb",
        "DELIVERYMONTH": "2701",
        "OPENPRICE": 99,
        "HIGHESTPRICE": 102,
        "LOWESTPRICE": 98,
        "CLOSEPRICE": 100,
        "SETTLEMENTPRICE": 101,
        "PRESETTLEMENTPRICE": 99,
        "VOLUME": 12,
        "OPENINTEREST": 17,
    }
    spec = base | {
        "COMMODITYID": "rb",
        "EXCHANGEID": "SHFE",
        "OPENDATE": "20260116",
        "EXPIREDATE": "20270115",
    }
    params = base | {"SPEC_LONGMARGINRATIO": "0.07", "SPEC_SHORTMARGINRATIO": "0.07"}
    fees = params | {
        "TRADEFEERATION": "0.0001",
        "TRADEFEEUNIT": "0",
        "DISCOUNTRATE": "1",
        "SETTLEMENTPRICE": "101",
    }
    limit = params | {"UPPER_VALUE": "0.05", "LOWER_VALUE": "0.05", "PRICE_LIMITS": ""}
    js = {
        "INSTRUMENTID": "rb2701",
        "PRODUCTID": "rb_f",
        "TRADEFEERATIO": 0.1,
        "TRADEFEEUNIT": 0,
        "SPECLONGMARGINRATIO": 0.07,
        "SPECSHORTMARGINRATIO": 0.07,
        "SETTLEMENTPRICE": 101,
    }
    data = {
        name: dict(
            report_date="20261110",
            update_date="20261110 16:00:00",
            o_code="0000",
            o_trade_day="8277",
            **{field: [row]},
        )
        for name, field, row in (
            ("kx", "o_curinstrument", quote),
            ("js", "o_cursor", js),
            ("ContractBaseInfo", "ContractBaseInfo", spec),
            ("Settlement", "Settlement", fees),
            ("ContractDailyTradeArgument", "ContractDailyTradeArgument", limit),
        )
    }
    data["kx"]["o_curinstrument"].append(quote | {"DELIVERYMONTH": "小计"})
    data["kx"].update(o_year="2026", o_month="11", o_day="10", o_weekday="二")
    data["kx"]["o_curinstrument"].append(
        quote | {"PRODUCTID": "总计", "PRODUCTGROUPID": "", "DELIVERYMONTH": ""}
    )
    data["kx"]["o_curproduct"] = [
        {"PRODUCTGROUPID": "rb", "VOLUME": 12},
        {"PRODUCTID": "总计", "PRODUCTGROUPID": "", "VOLUME": 12},
    ]
    return data


@pytest.mark.parametrize(
    "field",
    ["o_day", "weekday", "product", "all_volume", "all_interest", "products", "missing_total"],
)
def test_daily_identity_and_grand_totals(field):
    data = reports()
    d = data["kx"]
    rows = d["o_curinstrument"]
    if field == "o_day":
        d["o_day"] = "11"
    elif field == "weekday":
        d["o_weekday"] = "三"
    elif field == "product":
        rows[0]["PRODUCTCLASS"] = "2"
    elif field == "all_volume":
        rows[-1]["VOLUME"] += 1
    elif field == "all_interest":
        rows[-1]["OPENINTEREST"] += 1
    elif field == "products":
        d["o_curproduct"][-1]["VOLUME"] += 1
    else:
        rows.pop()
    with pytest.raises(ValueError):
        read(data)


@pytest.mark.parametrize("fault", ["missing", "volume", "interest", "totals", "wrong_code"])
def test_reject_truncated_or_mixed_report(fault):
    data = reports()
    quotes = data["kx"]["o_curinstrument"]
    if fault == "missing":
        quotes.pop()
    elif fault == "totals":
        data["kx"]["o_curproduct"][0]["VOLUME"] += 1
    elif fault == "wrong_code":
        quotes[0]["DELIVERYMONTH"] = "2O01"
        quotes.append(quotes[1] | {"DELIVERYMONTH": "2701"})
    else:
        quotes[1]["VOLUME" if fault == "volume" else "OPENINTEREST"] += 1
    with pytest.raises(ValueError):
        read(data)


def read(data):
    return shfe_day(DAY, lambda url: json.dumps(data[url.split("/")[-1][:-12]]).encode())


def test_terms_units():
    data = read(reports())
    assert data["rows"][0]["contract"] == "RB2701"
    assert data["rows"][0]["open_interest"] == 17
    assert data["rules"]["RB2701"]["fee"] == "0.0001"
    assert data["sequence"] == 8277


def test_exchange_can_raise_settlement_requirement_after_trading():
    data = reports()
    data["Settlement"]["Settlement"][0]["SPEC_LONGMARGINRATIO"] = "0.1"
    data["js"]["o_cursor"][0]["SPECLONGMARGINRATIO"] = 0.1
    terms = read(data)["rules"]["RB2701"]
    assert terms["intraday_long"] == "0.07" and terms["long"] == "0.1"
    assert terms["intraday_short"] == terms["short"] == "0.07"


def test_separate_tas_rows_cannot_supply_expiry_quotes():
    data = reports()
    data["kx"]["o_curinstrument"].append(
        {"DELIVERYMONTH": "2701", "PRODUCTID": "sc_tas", "PRODUCTGROUPID": "sc_tas", "VOLUME": ""}
    )
    assert len(read(data)["rows"]) == 1


def test_exchange_for_physical_is_not_an_expiry_quote():
    data = reports()
    data["kx"]["o_curinstrument"].append(
        {
            "PRODUCTID": "snefp",
            "PRODUCTCLASS": "5",
            "PRODUCTGROUPID": "sn",
            "DELIVERYMONTH": "efp",
            "VOLUME": 70,
            "OPENINTEREST": "",
        }
    )
    assert len(read(data)["rows"]) == 1


@pytest.mark.parametrize(
    "name,field",
    [
        ("Settlement", {"TRADEFEERATION": "0.1"}),
        ("Settlement", {"DISCOUNTRATE": ""}),
        ("Settlement", {"SETTLEMENTPRICE": "100"}),
        ("Settlement", {"SPEC_LONGMARGINRATIO": "0.17"}),
        ("ContractBaseInfo", {"TRADINGDAY": "20261010"}),
        ("ContractBaseInfo", {"EXPIREDATE": "20270215"}),
        ("ContractDailyTradeArgument", {"UPPER_VALUE": "0"}),
        ("ContractDailyTradeArgument", {"PRICE_LIMITS": "special"}),
        ("ContractBaseInfo", {"EXCHANGEID": "INE"}),
        ("ContractBaseInfo", {"OPENDATE": "20261201"}),
    ],
)
def test_mismatched_sources(name, field):
    data = reports()
    data[name][name][0].update(field)
    with pytest.raises(ValueError):
        read(data)


def test_duplicate_quote_wrong_response_day_and_not_yet_published():
    data = reports()
    data["kx"]["o_curinstrument"] *= 2
    with pytest.raises(ValueError):
        read(data)
    for bad in (
        {"report_date": "20261111"},
        {"update_date": "20261111 16:00:00"},
        {"o_code": "1234"},
    ):
        data = reports()
        data["js"].update(bad)
        with pytest.raises(ValueError):
            read(data)
