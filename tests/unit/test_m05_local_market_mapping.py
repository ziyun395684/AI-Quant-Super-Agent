from __future__ import annotations

from pathlib import Path

import pytest

from poc.data.local_market_mapping import (
    CANONICAL_FIELDS,
    MappingRejected,
    load_universe,
    map_field_names,
    normalize_symbol,
    project_row,
    to_synthetic_instrument,
)

ZH_HEADER = [
    "日期",
    "股票代码",
    "开盘",
    "收盘",
    "最高",
    "最低",
    "成交量",
    "成交额",
    "振幅",
    "涨跌幅",
    "涨跌额",
    "换手率",
]
EN_HEADER = ["date", "open", "close", "high", "low", "volume", "turnover", "amount", "vwap"]


def test_map_chinese_tencent_header_to_canonical_fields():
    mapping = map_field_names(ZH_HEADER)
    assert mapping == {
        "date": "日期",
        "code": "股票代码",
        "open": "开盘",
        "close": "收盘",
        "high": "最高",
        "low": "最低",
        "volume": "成交量",
        "amount": "成交额",
        "amplitude": "振幅",
        "pct_change": "涨跌幅",
        "change": "涨跌额",
        "turnover": "换手率",
    }
    assert tuple(mapping[field] for field in CANONICAL_FIELDS) == (
        "日期",
        "股票代码",
        "开盘",
        "收盘",
        "最高",
        "最低",
        "成交量",
    )


def test_map_english_header_case_insensitively_and_ignore_unknown_columns():
    mapping = map_field_names([" Date ", "Code", "OPEN", "Close", "High", "Low", "VOL", "vwap"])
    assert mapping == {
        "date": "Date",
        "code": "Code",
        "open": "OPEN",
        "close": "Close",
        "high": "High",
        "low": "Low",
        "volume": "VOL",
    }


def test_map_field_names_supports_required_subset():
    mapping = map_field_names(["trade_date", "收盘"], required=("date", "close"))
    assert mapping == {"date": "trade_date", "close": "收盘"}


def test_map_field_names_rejects_missing_ambiguous_and_bad_headers():
    with pytest.raises(MappingRejected, match="missing required fields: code"):
        map_field_names(["date", "open", "close", "high", "low", "volume"])
    with pytest.raises(MappingRejected, match="ambiguous columns for field date"):
        map_field_names(["日期", "date", "股票代码", "开盘", "收盘", "最高", "最低", "成交量"])
    with pytest.raises(MappingRejected, match="sequence of column names"):
        map_field_names("日期,股票代码")
    with pytest.raises(MappingRejected, match="must be text"):
        map_field_names(["日期", 123])
    with pytest.raises(MappingRejected, match="empty column names"):
        map_field_names(["日期", "  "])


def test_project_row_extracts_mapped_fields_and_rejects_bad_rows():
    mapping = map_field_names(
        ["日期", "股票代码", "开盘", "收盘", "最高", "最低", "成交量", "vwap"]
    )
    row = {
        "日期": " 2021-01-04 ",
        "股票代码": "600000",
        "开盘": "7.28",
        "收盘": "7.33",
        "最高": "7.37",
        "最低": "7.19",
        "成交量": "629069",
        "vwap": "7.30",
    }
    projected = project_row(row, mapping)
    assert projected["date"] == "2021-01-04"
    assert projected["code"] == "600000"
    assert projected["volume"] == "629069"
    assert "vwap" not in projected

    with pytest.raises(MappingRejected, match="missing mapped column"):
        project_row({"日期": "2021-01-04"}, mapping)
    with pytest.raises(MappingRejected, match="must be text"):
        project_row({**row, "日期": 20210104}, mapping)
    with pytest.raises(MappingRejected, match="must be mappings"):
        project_row("not-a-row", mapping)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("600000", "SH.600000"),
        (" sh600000 ", "SH.600000"),
        ("SH.600000", "SH.600000"),
        ("600000.SH", "SH.600000"),
        ("000001", "SZ.000001"),
        ("300750", "SZ.300750"),
        ("000001.sz", "SZ.000001"),
        ("SZ000001", "SZ.000001"),
        ("830799", "BJ.830799"),
        ("920001", "BJ.920001"),
        ("200002", "SZ.200002"),
        ("900901", "SH.900901"),
    ],
)
def test_normalize_symbol_spellings(raw, expected):
    assert normalize_symbol(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "60000", "6000000", "60000X", "HK.00700", "600000.SZ.SH", "abc", 600000, None],
)
def test_normalize_symbol_rejects_invalid_values(raw):
    with pytest.raises(MappingRejected):
        normalize_symbol(raw)


def test_to_synthetic_instrument_matches_existing_convention():
    assert to_synthetic_instrument("600000") == "SYN_600000"
    assert to_synthetic_instrument("000001.SZ") == "SYN_000001"
    assert to_synthetic_instrument("BJ830799") == "SYN_830799"


def test_load_universe_reads_and_validates_rows(tmp_path):
    path = tmp_path / "universe.csv"
    path.write_text(
        "code,name,status\n000001,平安银行,上市\n600000,浦发银行,上市\n830799,艾融软件,上市\n",
        encoding="utf-8",
    )
    entries = load_universe(path)
    assert list(entries) == ["SZ.000001", "SH.600000", "BJ.830799"]
    assert entries["SZ.000001"].name == "平安银行"
    assert entries["SH.600000"].status == "上市"

    bad_header = tmp_path / "bad_header.csv"
    bad_header.write_text("code,name\n000001,平安银行\n", encoding="utf-8")
    with pytest.raises(MappingRejected, match="code, name and status"):
        load_universe(bad_header)

    bad_code = tmp_path / "bad_code.csv"
    bad_code.write_text("code,name,status\n00001,平安银行,上市\n", encoding="utf-8")
    with pytest.raises(MappingRejected, match="row 2: code must be six digits"):
        load_universe(bad_code)

    duplicate = tmp_path / "duplicate.csv"
    duplicate.write_text(
        "code,name,status\n000001,平安银行,上市\n000001,重复,上市\n", encoding="utf-8"
    )
    with pytest.raises(MappingRejected, match="duplicate universe symbol: SZ.000001"):
        load_universe(duplicate)

    empty_fields = tmp_path / "empty_fields.csv"
    empty_fields.write_text("code,name,status\n000001,,上市\n", encoding="utf-8")
    with pytest.raises(MappingRejected, match="name and status must not be empty"):
        load_universe(empty_fields)

    empty = tmp_path / "empty.csv"
    empty.write_text("code,name,status\n", encoding="utf-8")
    with pytest.raises(MappingRejected, match="no rows"):
        load_universe(empty)

    with pytest.raises(MappingRejected, match="cannot read universe CSV"):
        load_universe(tmp_path / "missing.csv")
    with pytest.raises(MappingRejected, match="must be pathlib.Path"):
        load_universe(str(path))  # type: ignore[arg-type]


REAL_UNIVERSE = Path(r"D:\操盘\_bt\data\universe.csv")


def test_load_universe_real_local_sample_when_present():
    if not REAL_UNIVERSE.exists():
        pytest.skip("local universe.csv not present")
    entries = load_universe(REAL_UNIVERSE)
    assert len(entries) > 5000
    assert entries["SZ.000001"].name == "平安银行"
