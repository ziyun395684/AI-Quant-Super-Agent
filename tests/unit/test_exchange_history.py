"""T37. Offline tests use invented payloads, never a website or a user file."""

from datetime import date
from decimal import Decimal

import pytest

from poc.data.exchange_history import Archive, check_rows, match_tdx, validate_url
from poc.data.tdx_futures_daily import TdxFuturesBar

DAY = date(2026, 11, 10)
URL = "https://www.shfe.com.cn/data/tradedata/future/dailydata/kx20261110.dat"
ROW = {
    "day": DAY.isoformat(),
    "contract": "RB2701",
    "open": "100",
    "high": "104",
    "low": "99",
    "close": "103",
    "settlement": "101",
    "volume": 520,
    "open_interest": 370,
}


@pytest.mark.parametrize(
    "url",
    [
        "https://dce.com.cn/sample",
        "https://czce.com.cn/sample",
        URL.replace("https:", "http:"),
        URL.replace(".cn/", ".cn.invalid/"),
        URL.replace("www.", "x@www."),
        URL + "#anything",
        URL.replace(".cn/", ".cn:1444/"),
        URL.replace("data/", "../"),
        URL.replace("data/", "%2e%2e/"),
        URL + "\n",
        URL.replace("www.shfe", "other.shfe"),
    ],
)
def test_public_origin_only(url):
    with pytest.raises(ValueError):
        validate_url(url)


@pytest.mark.parametrize(
    "row",
    [
        {"day": "2026-11-09"},
        {"contract": "RBL9"},
        {"contract": "RB2713"},
        {"low": "108"},
        {"close": "NaN"},
        {"open": "0"},
        {"volume": True},
        {"open_interest": -1},
        {"settlement": None},
        {"high": "1e100000"},
    ],
)
def test_refuse_invalid_quote(row):
    with pytest.raises(ValueError):
        check_rows([ROW | row], DAY)


def test_missing_or_duplicated_day():
    for rows in ([], [ROW, ROW]):
        with pytest.raises(ValueError):
            check_rows(rows, DAY)
    assert check_rows([ROW], DAY) == [ROW]


def test_local_quantity_mapping_requires_exact_exchange_pair():
    bar = TdxFuturesBar(DAY, *map(Decimal, ("100", "104", "99", "103")), 370, 520, Decimal(101))
    assert match_tdx(ROW, bar) == "OI_VOLUME"
    assert match_tdx(ROW | {"volume": 370, "open_interest": 520}, bar) == "VOLUME_OI"
    for fault in (
        {"close": "101"},
        {"day": "2026-11-09"},
        {"volume": 519},
        {"settlement": "103"},
    ):
        with pytest.raises(ValueError):
            match_tdx(ROW | fault, bar)


def test_publish_only_after_validation_and_pin_previous(tmp_path):
    calls = []

    def download(url):
        calls.append(url)
        return str(len(calls)).encode()

    a = Archive(tmp_path, online=True)
    a.download = download

    def build(read):
        return {"v": read(URL).decode()}

    first = a.update("SHFE", DAY, build)
    assert a.update("SHFE", DAY, build) == first and len(calls) == 1

    def interrupted(read):
        read(URL)
        raise ValueError("bad other feed")

    with pytest.raises(ValueError, match="bad other"):
        a.update("SHFE", DAY, interrupted, refresh=True)
    offline = Archive(tmp_path)
    assert offline.update("SHFE", DAY, build) == first
    last = a.update("SHFE", DAY, build, refresh=True)
    assert first != last and offline.replay(first, build) == {"v": "1"}
    obj = next(p for p in (tmp_path / "objects").iterdir() if p.read_bytes() == b"3")
    obj.write_bytes(b"replaced")
    with pytest.raises(ValueError):
        offline.update("SHFE", DAY, build)
    with pytest.raises(ValueError):
        offline.update("SHFE", DAY.replace(day=11), build)
    assert len(calls) == 3


def test_wrong_origin_cannot_reach_network(tmp_path):
    archive = Archive(tmp_path, online=True)
    archive.download = lambda _: pytest.fail("must not be called")
    with pytest.raises(ValueError):
        archive.update("DCE", DAY, lambda read: read(URL))


def test_offline_reindex_pins_provenance(tmp_path):
    a = Archive(tmp_path, online=True)
    a.download = lambda _: b"42"
    first = a.update("SHFE", DAY, lambda read: read(URL).decode())
    offline = Archive(tmp_path)
    with pytest.raises(ValueError):
        offline.update("SHFE", DAY, lambda read: int(read(URL)))
    second = offline.reindex("SHFE", DAY, lambda read: int(read(URL)))
    assert second != first
    assert offline.record(second)["sources"] == offline.record(first)["sources"]
    with pytest.raises(ValueError):
        offline.reindex("SHFE", DAY, lambda read: None)
    assert offline.replay(first, lambda read: read(URL).decode()) == "42"
