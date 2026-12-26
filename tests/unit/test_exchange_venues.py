"""T37 public day adapters. All prices and instruments below are synthetic fixtures."""

import json
from datetime import date, datetime

import pytest

from poc.data.exchange_venues import VENUES, UnquotedContracts, fetch_day

DAY = date(2026, 11, 10)
CZCE = "https://www.czce.com.cn/cn/DFSStaticFiles/Future/2026/20261110/FutureDataDaily.txt"
INE = "https://www.ine.cn/data/tradedata/future/dailydata/kx20261110.dat"


def report(*lines, day=DAY):
    title = f"郑州商品交易所期货每日行情表({day})"
    header = "合约代码|昨结算|今开盘|最高价|最低价|今收盘|今结算|涨跌1|涨跌2|成交量(手)|持仓量|增减量|成交额(万元)|交割结算价"
    return "\r\n".join([title, header, *lines]).encode()


def quote(code="AP701", vol="1,200", oi="61", prices="999|1,200.00|970|1,050.50"):
    return f"{code} |995|{prices}|1,012.30|0|0|{vol}|{oi}|0|0|"


def total(title, vol="1,200", oi="61"):
    return "|".join([title, *([""] * 8), vol, oi, "", "", ""])


def czce(**kw):
    return report(quote(**kw), total("小计"), total("总计"))


def ine():
    row = {
        "PRODUCTGROUPID": "sc",
        "PRODUCTID": "sc_f",
        "PRODUCTCLASS": "1",
        "DELIVERYMONTH": "2701",
        "OPENPRICE": 999,
        "HIGHESTPRICE": 1200,
        "LOWESTPRICE": 970,
        "CLOSEPRICE": 1050.50,
        "SETTLEMENTPRICE": 1012.30,
        "VOLUME": 1200,
        "OPENINTEREST": 61,
    }
    return {
        "report_date": "20261110",
        "update_date": "20261110 15:28:00",
        "o_code": "0000",
        "o_year": "2026",
        "o_month": "11",
        "o_day": "10",
        "o_curinstrument": [
            row,
            dict(row, DELIVERYMONTH="小计"),
            dict(row, PRODUCTID="总计", PRODUCTGROUPID="", DELIVERYMONTH=""),
            dict(row, PRODUCTID="sc_tas", PRODUCTCLASS="6"),
        ],
    }


def expected(cid):
    return {
        "contract": cid,
        "day": DAY.isoformat(),
        "open": "999",
        "high": "1200",
        "low": "970",
        "close": "1050.5",
        "settlement": "1012.3",
        "volume": 1200,
        "open_interest": 61,
    }


def test_venues_and_fixed_transport():
    assert isinstance(VENUES, tuple) and set(VENUES) == {"CZCE", "INE", "CFFEX", "DCE", "GFEX"}
    for v, url, data, cid in [
        ("CZCE", CZCE, czce(), "AP2701"),
        ("INE", INE, json.dumps(ine()).encode(), "SC2701"),
    ]:
        calls = []

        def read(url, calls=calls, payload=data):
            calls.append(url)
            return payload

        assert fetch_day(v, DAY, read) == [expected(cid)]
        assert calls == [url]


@pytest.mark.parametrize("venue", VENUES)
def test_refuse_non_evidence(venue):
    with pytest.raises(ValueError):
        fetch_day(venue, DAY, lambda u: b"<html>No data</html>")


@pytest.mark.parametrize(
    "venue,day",
    [("SHFE", DAY), ("ine", DAY), ("CZCE", datetime(2026, 11, 10)), ("INE", "20261110")],
)
def test_validate_before_reading(venue, day):
    with pytest.raises(ValueError):
        fetch_day(venue, day, lambda _: pytest.fail("must not read"))


def test_czce_decade_and_aggregates():
    raw = report(quote("SR001"), total("小计"), total("总计"), day=date(2029, 12, 5))
    assert fetch_day("CZCE", date(2029, 12, 5), lambda _: raw)[0]["contract"] == "SR3001"
    raw = report(quote("SR001"), total("小计"), total("总计"))
    with pytest.raises(ValueError):
        fetch_day("CZCE", DAY, lambda _: raw)


@pytest.mark.parametrize(
    "bad",
    [
        czce().replace(b"11-10", b"11-11"),
        czce().replace(b"1,200", b"12,00"),
        czce(code="AP7111"),
        czce(code="AP713"),
        czce(code="AP610"),
        czce(code="APL9"),
        czce(vol="1.2"),
        czce(oi="-1"),
        czce(prices="990|1,000|980|1010"),
        czce(prices="990||980|995"),
        czce().replace("今结算".encode(), "昨结算".encode()),
        czce().replace(b"1,012.30", b"0"),
        report(quote(), total("小计")),
        report(quote(), total("总计")),
        report(quote(), total("小计"), total("总计", "1199")),
        report(quote(), quote(), total("小计", "2400", "122"), total("总计", "2400", "122")),
    ],
)
def test_czce_reject_invalid_or_truncated(bad):
    with pytest.raises(ValueError):
        fetch_day("CZCE", DAY, lambda _: bad)


def test_czce_no_prices_never_become_trades():
    raw = report(
        quote(),
        quote("AP703", "0", "3", "0|0|0|0"),
        total("小计", "1200", "64"),
        total("总计", "1200", "64"),
    )
    with pytest.warns(UnquotedContracts, match="AP2703"):
        assert fetch_day("CZCE", DAY, lambda _: raw) == [expected("AP2701")]


@pytest.mark.parametrize(
    "name,bad",
    [
        ("report_date", "20261109"),
        ("update_date", "20261110 14:59:59"),
        ("update_date", "20261111 15:10:00"),
        ("o_code", "1001"),
        ("o_year", "2025"),
        ("PRODUCTID", "rb_f"),
        ("PRODUCTGROUPID", "lu"),
        ("DELIVERYMONTH", "2713"),
        ("OPENPRICE", None),
        ("HIGHESTPRICE", "1e4"),
        ("VOLUME", True),
        ("OPENINTEREST", -1),
        ("SETTLEMENTPRICE", 0),
        ("OPENPRICE", ""),
        ("CLOSEPRICE", "NaN"),
    ],
)
def test_ine_reject_conflicts(name, bad):
    data = ine()
    (data if name in data else data["o_curinstrument"][0])[name] = bad
    with pytest.raises(ValueError):
        fetch_day("INE", DAY, lambda _: json.dumps(data).encode())


def test_ine_reject_duplicate_key_or_missing_delivery():
    d = ine()
    raw = json.dumps(d).replace('"VOLUME": 1200', '"VOLUME": 1,"VOLUME": 1200').encode()
    with pytest.raises(ValueError):
        fetch_day("INE", DAY, lambda _: raw)
    d["o_curinstrument"].pop(0)
    with pytest.raises(ValueError):
        fetch_day("INE", DAY, lambda _: json.dumps(d).encode())


def test_ine_blank_untraded_rows_are_explicitly_excluded():
    d = ine()
    rows = d["o_curinstrument"]
    rows.insert(
        1,
        dict(
            rows[0],
            DELIVERYMONTH="2702",
            VOLUME=0,
            OPENINTEREST=0,
            OPENPRICE="",
            HIGHESTPRICE="",
            LOWESTPRICE="",
        ),
    )
    with pytest.warns(UnquotedContracts, match="SC2702"):
        assert fetch_day("INE", DAY, lambda _: json.dumps(d).encode()) == [expected("SC2701")]


def test_no_silent_transport_fallback():
    def fail(url):
        raise OSError("reader stopped")

    with pytest.raises(OSError, match="reader stopped"):
        fetch_day("INE", DAY, fail)


@pytest.mark.parametrize("bad", ["duplicate", "wrong_volume", "missing_group", "other_kind"])
def test_ine_independent_product_table(bad):
    d = ine()
    summary = {"PRODUCTID": "sc_f", "PRODUCTGROUPID": "sc", "VOLUME": 1200}
    total_row = {"PRODUCTID": "总计", "PRODUCTGROUPID": "", "VOLUME": 1200}
    d["o_curproduct"] = [summary, total_row]
    assert fetch_day("INE", DAY, lambda _: json.dumps(d).encode()) == [expected("SC2701")]
    if bad == "duplicate":
        d["o_curproduct"].append(dict(summary))
    if bad == "wrong_volume":
        summary["VOLUME"] = 1201
    if bad == "missing_group":
        d["o_curproduct"].pop(0)
    if bad == "other_kind":
        summary["PRODUCTID"] = "sc_tas"
    with pytest.raises(ValueError):
        fetch_day("INE", DAY, lambda _: json.dumps(d).encode())


def test_options_and_unpriced_rows_do_not_create_futures():
    raw = report(
        quote("AP701C1000"),
        quote(),
        quote("AP703", "2", "1", "0|0|0|0"),
        total("小计", "1202", "62"),
        total("总计", "1202", "62"),
    )
    with pytest.warns(UnquotedContracts, match="volume>0"):
        assert fetch_day("CZCE", DAY, lambda _: raw) == [expected("AP2701")]
    d = ine()
    d["o_curinstrument"].append(dict(d["o_curinstrument"][0], PRODUCTCLASS="2", PRODUCTID="sc_o"))
    assert fetch_day("INE", DAY, lambda _: json.dumps(d).encode()) == [expected("SC2701")]


@pytest.mark.parametrize("venue", ["DCE", "CFFEX", "GFEX"])
def test_no_unverified_schema_or_cross_market_fallback(venue):
    with pytest.raises(ValueError, match="HTTPS"):
        fetch_day(venue, DAY, lambda _: czce())
