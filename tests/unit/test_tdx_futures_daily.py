from __future__ import annotations

import csv
import os
import struct
import subprocess
import sys
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from poc.data.tdx_futures_daily import (
    FUTURES_CSV_HEADER,
    TdxFuturesRejected,
    TdxFuturesUnsupportedMarket,
    export_tdx_futures_csv,
    parse_tdx_futures_day,
    render_tdx_futures_inventory,
    scan_tdx_futures_dir,
    split_tdx_contract_name,
)

ROOT = Path(__file__).resolve().parents[2]


def _record(
    day: str,
    opened: float,
    high: float,
    low: float,
    closed: float,
    volume: int,
    open_interest: int,
    settlement: float | None = None,
) -> bytes:
    raw_settle = 0
    if settlement is not None:
        raw_settle = struct.unpack("<I", struct.pack("<f", settlement))[0]
    return struct.pack(
        "<I4f2iI",
        int(day.replace("-", "")),
        opened,
        high,
        low,
        closed,
        volume,
        open_interest,
        raw_settle,
    )


IF_ROWS = (
    _record("2026-12-15", 3902.4, 3929.4, 3900.8, 3914.2, 297345, 113407, 3919.0),
    _record("2026-12-16", 3893.2, 3936.0, 3883.4, 3917.0, 300138, 123568, 3920.4),
)


def _write(tmp_path: Path, name: str, *records: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(b"".join(records))
    return path


def test_parse_float32_ohlc_and_settlement_without_losing_tick_precision(tmp_path):
    path = _write(tmp_path, "47#IFL9.day", *IF_ROWS)
    series = parse_tdx_futures_day(path)
    assert (series.market_code, series.exchange, series.symbol) == ("47", "中金所", "IFL9")
    assert series.contract == "47#IFL9"
    assert series.is_main_continuous is True
    assert series.sha256 == sha256(IF_ROWS[0] + IF_ROWS[1]).hexdigest()
    assert len(series.bars) == 2

    first = series.bars[0]
    assert first.trading_day.isoformat() == "2026-12-15"
    assert first.open == Decimal("3902.40")
    assert first.high == Decimal("3929.40")
    assert first.low == Decimal("3900.80")
    assert first.close == Decimal("3914.20")
    assert (first.volume, first.open_interest) == (297345, 113407)
    assert first.settlement == Decimal("3919.00")

    second = series.bars[1]
    assert second.open == Decimal("3893.20")
    assert second.close == Decimal("3917.00")
    assert second.settlement == Decimal("3920.40")


def test_month_contract_without_settlement_field_is_supported(tmp_path):
    path = _write(
        tmp_path,
        "30#RB2701.day",
        _record("2026-12-15", 2953.0, 2960.0, 2940.0, 2946.0, 100, 50, None),
    )
    series = parse_tdx_futures_day(path)
    assert series.is_main_continuous is False
    assert series.exchange == "上期所"
    assert series.bars[0].settlement is None
    assert split_tdx_contract_name("30#RB2701.day") == ("30", "RB2701")


def test_unsupported_market_and_bad_file_names_are_rejected(tmp_path):
    path = _write(tmp_path, "42#T001.day", _record("2026-12-15", 1, 2, 1, 2, 0, 0))
    with pytest.raises(TdxFuturesUnsupportedMarket, match="unsupported exchange prefix 42"):
        parse_tdx_futures_day(path)
    with pytest.raises(TdxFuturesRejected, match="invalid TDX contract file name"):
        split_tdx_contract_name("600000.day")


def test_empty_or_truncated_files_are_rejected(tmp_path):
    empty = tmp_path / "29#AL9.day"
    empty.write_bytes(b"")
    with pytest.raises(TdxFuturesRejected, match="empty"):
        parse_tdx_futures_day(empty)
    truncated = tmp_path / "29#ALU9.day"
    truncated.write_bytes(IF_ROWS[0][:20])
    with pytest.raises(TdxFuturesRejected, match="multiple of 32"):
        parse_tdx_futures_day(truncated)


@pytest.mark.parametrize(
    ("records", "match"),
    [
        (
            (
                _record("2026-12-15", 10, 11, 9, 10.5, 1, 1),
                _record("2026-12-15", 10, 11, 9, 10.5, 1, 1),
            ),
            "strictly increasing",
        ),
        (
            (
                _record("2026-12-16", 10, 11, 9, 10.5, 1, 1),
                _record("2026-12-15", 10, 11, 9, 10.5, 1, 1),
            ),
            "strictly increasing",
        ),
        ((_record("2026-13-01", 10, 11, 9, 10.5, 1, 1),), "invalid trading date"),
        ((_record("2026-12-15", 10, 11, 9, 12, 1, 1),), "OHLC range is inconsistent"),
        ((_record("2026-12-15", 10, 11, 9, 10.5, -1, 1),), "must not be negative"),
        ((_record("2026-12-15", 10, 11, 9, 10.5, 1, -1),), "must not be negative"),
        ((_record("2026-12-15", 0, 11, 9, 10.5, 1, 1),), "positive finite price"),
    ],
)
def test_malformed_records_are_rejected(tmp_path, records, match):
    path = _write(tmp_path, "29#AL9.day", *records)
    with pytest.raises(TdxFuturesRejected, match=match):
        parse_tdx_futures_day(path)


def test_negative_settlement_field_is_rejected(tmp_path):
    negative_bits = struct.unpack("<I", struct.pack("<f", -1.0))[0]
    raw = struct.pack("<I4f2iI", 20261215, 10.0, 11.0, 9.0, 10.5, 1, 1, negative_bits)
    path = _write(tmp_path, "29#AL9.day", raw)
    with pytest.raises(TdxFuturesRejected, match="settlement field"):
        parse_tdx_futures_day(path)


def test_scan_collects_valid_series_and_reports_issues(tmp_path):
    _write(tmp_path, "29#AL9.day", IF_ROWS[0])
    _write(tmp_path, "30#RBL9.day", _record("2026-12-15", 2946.0, 2960.0, 2940.0, 2953.0, 5, 6))
    _write(tmp_path, "42#T001.day", _record("2026-12-15", 1, 2, 1, 2, 0, 0))
    _write(
        tmp_path,
        "29#BBL9.day",
        _record("2026-12-15", 120.0, 118.0, 117.0, 119.0, 1, 1),
    )
    (tmp_path / "notes.txt").write_text("ignore me", encoding="utf-8")

    scan = scan_tdx_futures_dir(tmp_path)
    assert scan.files_seen == 4
    assert len(scan.series) == 2
    assert scan.bar_count == 2
    assert len(scan.main_continuous) == 2
    assert len(scan.main_continuous_issues) == 1
    kinds = {issue.file_name: issue.kind for issue in scan.issues}
    assert kinds == {"42#T001.day": "unsupported_market", "29#BBL9.day": "invalid_data"}

    report = render_tdx_futures_inventory(scan)
    assert "可用：2 个；跳过：2 个" in report
    assert "主力连续（代码以 L9 结尾）：3 个中 2 个可用" in report
    assert "非期货/不支持的扩展市场：1 个（前缀 42）" in report
    assert "29#BBL9.day" in report


def test_export_writes_utf8_csv_with_contract_columns(tmp_path):
    path = _write(tmp_path, "47#IFL9.day", *IF_ROWS)
    series = parse_tdx_futures_day(path)
    out_dir = tmp_path / "out"
    written = export_tdx_futures_csv(series, out_dir)
    assert written.name == "47_IFL9.csv"
    with written.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert tuple(rows[0]) == FUTURES_CSV_HEADER
    assert rows[1] == [
        "2026-12-15",
        "47#IFL9",
        "中金所",
        "3902.40",
        "3929.40",
        "3900.80",
        "3914.20",
        "297345",
        "113407",
        "3919.00",
    ]
    assert rows[2] == [
        "2026-12-16",
        "47#IFL9",
        "中金所",
        "3893.20",
        "3936.00",
        "3883.40",
        "3917.00",
        "300138",
        "123568",
        "3920.40",
    ]


def test_export_omits_settlement_for_older_records(tmp_path):
    path = _write(
        tmp_path,
        "30#RB2701.day",
        _record("2026-12-15", 2953.0, 2960.0, 2940.0, 2946.0, 100, 50, None),
    )
    written = export_tdx_futures_csv(parse_tdx_futures_day(path), tmp_path / "out")
    rows = list(csv.reader(written.read_text(encoding="utf-8").splitlines()))
    assert rows[1][-1] == ""


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_futures_import.py"),
            *args,
        ],
        capture_output=True,
        check=False,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _fixture_dir(tmp_path: Path) -> Path:
    source = tmp_path / "lday"
    source.mkdir()
    _write(source, "29#AL9.day", *IF_ROWS)
    _write(source, "30#RB2701.day", _record("2026-12-15", 2946, 2960, 2940, 2953, 5, 6))
    _write(
        source,
        "29#BBL9.day",
        _record("2026-12-15", 120.0, 118.0, 117.0, 119.0, 1, 1),
    )
    _write(source, "42#T001.day", _record("2026-12-15", 1, 2, 1, 2, 0, 0))
    return source


def test_cli_list_reports_inventory(tmp_path):
    source = _fixture_dir(tmp_path)
    result = _cli("--source-dir", str(source), "--list")
    assert result.returncode == 0, result.stderr
    assert "可用：2 个；跳过：2 个" in result.stdout
    assert "主力连续（代码以 L9 结尾）：2 个中 1 个可用" in result.stdout


def test_cli_export_main_exports_valid_and_flags_invalid(tmp_path):
    source = _fixture_dir(tmp_path)
    out_dir = tmp_path / "out"
    result = _cli("--source-dir", str(source), "--export-main", "--out-dir", str(out_dir))
    assert result.returncode == 2
    assert "已导出 1 个 CSV" in result.stdout
    assert "未导出异常文件 1 个" in result.stdout
    assert "29#BBL9.day" in result.stdout
    assert (out_dir / "29_AL9.csv").exists()
    assert not (out_dir / "29_BBL9.csv").exists()


def test_cli_contracts_export_and_error_paths(tmp_path):
    source = _fixture_dir(tmp_path)
    out_dir = tmp_path / "out"
    ok = _cli(
        "--source-dir",
        str(source),
        "--contracts",
        "30#RB2701,47#MISSING",
        "--out-dir",
        str(out_dir),
    )
    assert ok.returncode == 2
    assert "未找到合约 47#MISSING" in ok.stderr
    assert not out_dir.exists()

    ok = _cli("--source-dir", str(source), "--contracts", "30#RB2701", "--out-dir", str(out_dir))
    assert ok.returncode == 0, ok.stderr
    assert (out_dir / "30_RB2701.csv").exists()
    assert "已导出 1 个 CSV" in ok.stdout

    bad = _cli("--source-dir", str(source), "--contracts", "29#BBL9", "--out-dir", str(out_dir))
    assert bad.returncode == 2
    assert "无法导出" in bad.stderr

    unsupported = _cli(
        "--source-dir", str(source), "--contracts", "42#T001", "--out-dir", str(out_dir)
    )
    assert unsupported.returncode == 2
    assert "无法导出" in unsupported.stderr

    no_action = _cli("--source-dir", str(source))
    assert no_action.returncode == 2
    assert "exactly one of" in no_action.stderr
