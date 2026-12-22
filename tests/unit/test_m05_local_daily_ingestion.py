from __future__ import annotations

import os
import subprocess
import sys
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from poc.data.local_daily import (
    LocalDailyRejected,
    evaluate_local_daily,
    freeze_local_daily,
    read_daily_csv,
)
from poc.data.local_daily_inventory import (
    BASELINE_ID,
    INVENTORY_FORMAT,
    LocalDailyInventoryRejected,
    LocalDailySourceConfig,
    inventory_local_daily,
    run_local_baseline,
)
from poc.data.synthetic_ohlcv import FrozenOHLCV

SHANGHAI = timezone(timedelta(hours=8))
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率\n"
ROWS = (
    "2021-01-04,600000,7.28,7.33,7.37,7.19,629069,606364960.0,2.46,0.14,0.01,0.21\n"
    "2021-01-05,600000,7.32,7.32,7.32,7.16,538592,517135744.0,2.18,-0.14,-0.01,0.18\n"
    "2021-01-06,600000,7.31,7.29,7.35,7.25,410000,299000000.0,1.36,-0.41,-0.03,0.14\n"
)


def write_csv(tmp_path: Path, rows: str = ROWS) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def test_daily_csv_freezes_into_content_addressed_pit_bars(tmp_path):
    path = write_csv(tmp_path)
    as_of = datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI)
    snapshots = freeze_local_daily(path, as_of=as_of, ingested_at=as_of)
    assert len(snapshots) == 3
    assert {snap.bar.instrument for snap in snapshots} == {"SYN_600000"}
    assert snapshots[0].bar.available_at == datetime(2021, 1, 4, 15, 0, tzinfo=SHANGHAI)
    assert snapshots[0].bar.close == Decimal("7.33")
    assert snapshots[0].bar.volume_lots == 629069

    first = snapshots[0]
    assert first.snapshot_id == first.snapshot_id
    assert first.dataset_version == 1
    assert FrozenOHLCV.decode(first.manifest()).snapshot_id == first.snapshot_id
    assert first.snapshot_id != snapshots[1].snapshot_id


def test_bars_are_not_visible_before_their_close(tmp_path):
    path = write_csv(tmp_path)
    early = datetime(2021, 1, 5, 10, 0, tzinfo=SHANGHAI)
    with pytest.raises(ValueError, match="unavailable at cutoff"):
        freeze_local_daily(path, as_of=early)


def test_off_tick_price_is_rejected(tmp_path):
    rows = ROWS.replace("7.32,7.32,7.32,7.16", "7.32,7.325,7.33,7.16")
    path = write_csv(tmp_path, rows)
    with pytest.raises(ValueError, match="off tick"):
        freeze_local_daily(path, as_of=datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI))


def test_inconsistent_or_missing_fields_are_rejected(tmp_path):
    path = write_csv(tmp_path, "2021-01-04,600000,7.28,7.33,7.10,7.19,629069,,,,,\n")
    with pytest.raises(LocalDailyRejected, match="OHLC range is inconsistent"):
        read_daily_csv(path)

    broken = tmp_path / "broken.csv"
    broken.write_text("日期,股票代码,开盘\n2021-01-04,600000,7.28\n", encoding="utf-8")
    with pytest.raises(LocalDailyRejected, match="date, code, OHLC"):
        read_daily_csv(broken)

    bad_code = write_csv(tmp_path, "2021-01-04,60000X,7.28,7.33,7.37,7.19,1,,,,\n")
    with pytest.raises(LocalDailyRejected, match="six digits"):
        read_daily_csv(bad_code)


REAL_CSV = Path(r"D:\操盘\_bt\data\600000.csv")


@pytest.mark.skipif(not REAL_CSV.is_file(), reason="local daily export is not present")
def test_local_export_freezes_end_to_end():
    snapshots = freeze_local_daily(
        REAL_CSV,
        as_of=datetime(2026, 12, 14, 18, 0, tzinfo=SHANGHAI),
        ingested_at=datetime(2026, 12, 14, 18, 0, tzinfo=SHANGHAI),
    )
    assert len(snapshots) > 500
    assert all(snap.bar.instrument == "SYN_600000" for snap in snapshots)


def test_local_daily_quality_scores_the_export_with_lineage(tmp_path):
    path = write_csv(tmp_path)
    as_of = datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI)
    report = evaluate_local_daily(path, as_of=as_of)
    assert report.score == Decimal("100.00")
    assert report.disposition == "ADMISSION_CANDIDATE"
    assert report.formal_use_allowed is False
    assert report.reasons == ()


def test_local_daily_quality_flags_missing_session_and_unauthorized_source(tmp_path):
    path = write_csv(tmp_path)
    as_of = datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI)
    expected = tuple(datetime(2021, 1, day, 15, 0, tzinfo=SHANGHAI) for day in (4, 5, 6, 7, 8))
    report = evaluate_local_daily(path, as_of=as_of, expected_sessions=expected)
    assert report.completeness == Decimal("60.00")
    assert report.disposition == "EXPLORATORY_ONLY"

    denied = evaluate_local_daily(path, as_of=as_of, source_authorized=False)
    assert denied.disposition == "QUARANTINED"
    assert "UNAUTHORIZED_SOURCE" in denied.hard_vetoes


@pytest.mark.skipif(not REAL_CSV.is_file(), reason="local daily export is not present")
def test_real_tencent_export_passes_local_quality_engine():
    bars = read_daily_csv(REAL_CSV)
    as_of = max(bar.available_at for bar in bars)
    report = evaluate_local_daily(REAL_CSV, as_of=as_of)
    assert report.disposition == "ADMISSION_CANDIDATE"
    assert report.formal_use_allowed is False


def _t16_rows(count: int, code: str, *, base: Decimal) -> str:
    lines = ["日期,股票代码,开盘,收盘,最高,最低,成交量\n"]
    day = date(2021, 1, 4)
    for index in range(count):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        close = base + Decimal(index % 7) * Decimal("0.10")
        opened = close
        high = close + Decimal("0.10")
        low = close - Decimal("0.05")
        lines.append(f"{day.isoformat()},{code},{opened},{close},{high},{low},{1000 + index}\n")
        day += timedelta(days=1)
    return "".join(lines)


def _t16_write_daily(
    root: Path, code: str, *, rows: int = 130, base: Decimal = Decimal("10.00")
) -> Path:
    path = root / f"{code}.csv"
    path.write_text(_t16_rows(rows, code, base=base), encoding="utf-8")
    return path


def _t16_reference_files(root: Path) -> None:
    (root / "coverage.csv").write_text("code,last,first,n\n000001,2026-12-14,1991-04-03,1\n")
    (root / "universe.csv").write_text("code,name,status\n000001,平安银行,上市\n")
    (root / "calib_q.csv").write_text("code,date,peak,bottom,q\n000001,2025-12-22,1,0.9,0.1\n")
    (root / "fetch_failed.csv").write_text("code,reason\n900949,fail\n")
    (root / "raw_300534.csv").write_text("date,open,close,high,low,volume\n2021-01-04,1,1,1,1,1\n")


def _t16_config(root: Path, **overrides: object) -> LocalDailySourceConfig:
    return LocalDailySourceConfig(source_id="HOST_TENCENT_DAILY", data_root=root, **overrides)


def test_v33_t16_inventory_discovers_root_six_digit_csv_and_rejects_non_market(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    _t16_write_daily(root, "600000")
    _t16_write_daily(root, "600001", base=Decimal("20.00"))
    (root / "600002.csv").write_text(
        "日期,股票代码,开盘,收盘,最高,最低,成交量\n2021-01-04,600002,7.28,7.33,7.10,7.19,1000\n",
        encoding="utf-8",
    )
    _t16_reference_files(root)
    nested = root / "daily"
    nested.mkdir()
    (nested / "600003.pkl").write_bytes(b"must never be deserialized")
    config = _t16_config(root, authorization_scope="LOCAL_READ_ONLY_TEST")

    report = inventory_local_daily(config)

    assert report["format"] == INVENTORY_FORMAT
    assert report["source"]["source_id"] == "HOST_TENCENT_DAILY"
    assert report["source"]["data_root"] == str(root)
    assert report["counts"] == {
        "root_csv_files": 8,
        "accepted_files": 2,
        "accepted_symbols": 2,
        "rejected_files": 6,
    }
    assert report["valid_symbols"] == ["600000", "600001"]
    reasons = {item["name"]: item["reason"] for item in report["rejected"]}
    assert reasons["coverage.csv"] == "NON_MARKET_REFERENCE:coverage"
    assert reasons["universe.csv"] == "NON_MARKET_REFERENCE:universe"
    assert reasons["calib_q.csv"] == "NON_MARKET_CALIBRATION_RESULT:calib_q"
    assert reasons["fetch_failed.csv"] == "NON_MARKET_FAILURE_LIST:fetch_failed"
    assert reasons["raw_300534.csv"] == "FILENAME_NOT_SIX_DIGIT_CODE"
    assert reasons["600002.csv"].startswith("PARSE_REJECTED:")
    assert all(item["name"] != "600003.pkl" for item in report["files"])
    assert (nested / "600003.pkl").read_bytes() == b"must never be deserialized"
    assert report["snapshot"]["version"].startswith("sha256:")
    assert report["snapshot"]["accepted_files"] == 2
    assert report["coverage"]["first_date"] == "2021-01-04"
    assert report["coverage"]["per_symbol"]["600000"]["rows"] == 130
    with pytest.raises(LocalDailyInventoryRejected, match="source_id"):
        LocalDailySourceConfig(source_id="bad id", data_root=root)
    with pytest.raises(LocalDailyInventoryRejected, match="not a directory"):
        inventory_local_daily(LocalDailySourceConfig(data_root=root / "missing"))


def test_v33_t16_quality_report_fields_and_separation_labels(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    _t16_write_daily(root, "600000")
    _t16_write_daily(root, "600001", base=Decimal("20.00"))
    _t16_reference_files(root)

    report = inventory_local_daily(_t16_config(root, authorization_scope="HOST_LOCAL_READ"))
    assert report["counts"]["root_csv_files"] == 7
    assert report["counts"]["accepted_symbols"] == 2
    assert report["rejected"]
    assert report["coverage"]["first_date"] <= report["coverage"]["last_date"]
    assert report["pit"]["strict_pit"] is False
    assert "no publication timestamp" in report["pit"]["availability_assumption"].lower()
    assert len(report["pit"]["limitations"]) >= 2
    labels = report["labels"]
    assert labels == {
        "real_historical_data": True,
        "synthetic_execution_rules": True,
        "data_kind": "REAL_HISTORICAL",
        "execution_rules": "SYNTHETIC",
        "authorization_scope": "HOST_LOCAL_READ",
        "model_source": "NONE",
        "qualification": "EXPLORATORY",
        "formal_use_allowed": False,
        "research_eligible": False,
        "b05_status": "OPEN",
        "b05_satisfied": False,
    }


def test_v33_t16_baseline_rule_and_disjoint_windows_pass(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    # Different row counts make the old per-symbol half split overlap globally:
    # 600000 would train through session 70 while 600001 validation starts at session 66.
    _t16_write_daily(root, "600000", rows=140)
    _t16_write_daily(root, "600001", rows=130, base=Decimal("20.00"))
    config = _t16_config(root)
    inventory = inventory_local_daily(config)

    result = run_local_baseline(config, inventory=inventory, min_window_sessions=60)

    assert result["verdict"] == "PASS"
    assert result["verdict_reasons"] == []
    assert result["rule"]["id"] == BASELINE_ID
    assert result["rule"]["version"] == "v2"
    assert result["rule"]["split_rule"] == "GLOBAL_COMMON_CALENDAR_HALF_SPLIT_V2"
    assert result["rule"]["candidate_pool"] == "ALL_ACCEPTED_ROOT_SIX_DIGIT_CSV_SORTED_BY_CODE"
    assert "no performance-based screening" in result["rule"]["selection"]
    assert result["rule"]["min_window_sessions"] == 60
    assert result["pool"]["codes"] == ["600000", "600001"]
    windows = result["windows"]
    train = windows["train"]
    validation = windows["validation"]
    assert windows["split_date"] == validation["first_date"]
    assert windows["common_sessions"] == 130
    assert windows["train_common_sessions"] == 65
    assert windows["validation_common_sessions"] == 65
    assert train["globally_disjoint"] is True and validation["globally_disjoint"] is True
    assert train["sufficient"] is True and validation["sufficient"] is True
    assert train["symbols"]["600000"]["sessions"] == 65
    assert train["symbols"]["600001"]["sessions"] == 65
    assert validation["symbols"]["600000"]["sessions"] == 75
    assert validation["symbols"]["600001"]["sessions"] == 65
    assert train["last_date"] < validation["first_date"]
    for window in ("train", "validation"):
        ledger = result["ledger"][window]
        assert ledger["trade_count"] == 2
        assert Decimal(ledger["total_fees"]) > 0
        assert {trade["code"] for trade in ledger["trades"]} == {"600000", "600001"}
        assert len({trade["entry_close"] for trade in ledger["trades"]}) == 2
        for trade in ledger["trades"]:
            assert trade["status"] == "FILLED"
            assert trade["entry_date"] < trade["exit_date"]
            assert Decimal(trade["units"]) > 0
    assert result["ledger_digest"].startswith("sha256:")


def test_v33_t16_baseline_waits_when_pool_or_windows_are_insufficient(tmp_path):
    one = tmp_path / "one"
    one.mkdir()
    _t16_write_daily(one, "600000")
    (one / "coverage.csv").write_text("code,last,first,n\n")
    single = run_local_baseline(_t16_config(one), initial_cash=Decimal("1000000.00"))
    assert single["verdict"] == "WAIT_EXT"
    assert single["verdict_reasons"] == ["INSUFFICIENT_POOL:1"]
    assert single["windows"]["common_sessions"] == 130
    assert single["windows"]["train"]["symbols"]["600000"]["sessions"] == 65
    assert single["ledger"] is None
    assert single["ledger_digest"] is None

    short = tmp_path / "short"
    short.mkdir()
    _t16_write_daily(short, "600000", rows=80)
    _t16_write_daily(short, "600001", rows=80, base=Decimal("20.00"))
    incomplete = run_local_baseline(_t16_config(short), min_window_sessions=60)
    assert incomplete["verdict"] == "WAIT_EXT"
    assert "INSUFFICIENT_TRAIN_WINDOW" in incomplete["verdict_reasons"]
    assert "INSUFFICIENT_VALIDATION_WINDOW" in incomplete["verdict_reasons"]
    assert incomplete["windows"]["common_sessions"] == 80
    assert incomplete["windows"]["split_date"] == incomplete["windows"]["validation"]["first_date"]
    assert incomplete["windows"]["train"]["symbols"]["600000"]["sessions"] == 40
    assert incomplete["windows"]["train"]["globally_disjoint"] is True
    assert incomplete["ledger"] is None
    assert incomplete["ledger_digest"] is None


def test_v33_t16_baseline_waits_when_common_sessions_are_insufficient(tmp_path):
    root = tmp_path / "data"
    root.mkdir()

    def business_day(index: int) -> date:
        week, weekday = divmod(index, 5)
        return date(2021, 1, 4) + timedelta(weeks=week) + timedelta(days=weekday)

    # A has business days 0..119; B has the same 40 common days (40..79) plus
    # disjoint days before and after them. The common calendar splits 20/20,
    # yet each symbol has 60 sessions in train and 60 in validation.
    a_dates = [business_day(index) for index in range(120)]
    b_dates = [
        *(business_day(index) for index in range(-40, 0)),
        *(business_day(index) for index in range(40, 80)),
        *(business_day(index) for index in range(120, 160)),
    ]
    for code, dates, base in (
        ("600000", a_dates, Decimal("10.00")),
        ("600001", b_dates, Decimal("20.00")),
    ):
        lines = ["日期,股票代码,开盘,收盘,最高,最低,成交量\n"]
        for index, day in enumerate(dates):
            close = base + Decimal(index % 7) * Decimal("0.10")
            lines.append(
                f"{day.isoformat()},{code},{close},{close},{close + Decimal('0.10')},"
                f"{close - Decimal('0.05')},{1000 + index}\n"
            )
        (root / f"{code}.csv").write_text("".join(lines), encoding="utf-8")

    result = run_local_baseline(_t16_config(root), min_window_sessions=60)

    assert result["verdict"] == "WAIT_EXT"
    assert result["verdict_reasons"] == [
        "INSUFFICIENT_COMMON_TRAIN_SESSIONS",
        "INSUFFICIENT_COMMON_VALIDATION_SESSIONS",
    ]
    assert result["ledger"] is None
    assert result["ledger_digest"] is None
    windows = result["windows"]
    assert windows["common_sessions"] == 40
    assert windows["train_common_sessions"] == 20
    assert windows["validation_common_sessions"] == 20
    for side in ("train", "validation"):
        window = windows[side]
        assert window["globally_disjoint"] is True
        assert window["symbols"]["600000"]["sessions"] == 60
        assert window["symbols"]["600001"]["sessions"] == 60
        assert window["symbols_sufficient"] is True
        assert window["common_sessions"] == 20
        assert window["common_sufficient"] is False
        assert window["sufficient"] is False


def test_v33_t16_baseline_rejects_inventory_that_is_not_the_full_root_pool(tmp_path):
    full_root = tmp_path / "full"
    full_root.mkdir()
    _t16_write_daily(full_root, "600000")
    _t16_write_daily(full_root, "600001", base=Decimal("20.00"))
    _t16_write_daily(full_root, "600002", base=Decimal("30.00"))
    preferred_root = tmp_path / "preferred"
    preferred_root.mkdir()
    _t16_write_daily(preferred_root, "600000")
    _t16_write_daily(preferred_root, "600001", base=Decimal("20.00"))
    config = _t16_config(full_root)
    full_inventory = inventory_local_daily(config)
    preferred_inventory = inventory_local_daily(_t16_config(preferred_root))
    assert full_inventory["valid_symbols"] == ["600000", "600001", "600002"]
    assert preferred_inventory["valid_symbols"] == ["600000", "600001"]

    with pytest.raises(LocalDailyInventoryRejected, match="does not match full data_root scan"):
        run_local_baseline(config, inventory=preferred_inventory)

    changed_hash = deepcopy(full_inventory)
    changed_hash["files"][0]["sha256"] = "0" * 64
    with pytest.raises(LocalDailyInventoryRejected, match="does not match full data_root scan"):
        run_local_baseline(config, inventory=changed_hash)

    changed_snapshot = deepcopy(full_inventory)
    changed_snapshot["snapshot"]["version"] = "sha256:" + "0" * 64
    with pytest.raises(LocalDailyInventoryRejected, match="does not match full data_root scan"):
        run_local_baseline(config, inventory=changed_snapshot)

    changed_format = deepcopy(full_inventory)
    changed_format["format"] = "unknown-inventory-format"
    with pytest.raises(LocalDailyInventoryRejected, match="does not match full data_root scan"):
        run_local_baseline(config, inventory=changed_format)

    result = run_local_baseline(config, inventory=full_inventory)
    assert result["verdict"] == "PASS"
    assert result["pool"]["codes"] == ["600000", "600001", "600002"]


def test_v33_t16_baseline_ledger_digest_reproducible_on_same_snapshot(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    _t16_write_daily(root, "600000")
    _t16_write_daily(root, "600001", base=Decimal("20.00"))
    config = _t16_config(root)

    first_inventory = inventory_local_daily(config)
    first = run_local_baseline(config, inventory=first_inventory)
    second_inventory = inventory_local_daily(config)
    second = run_local_baseline(config, inventory=second_inventory)

    assert first["verdict"] == second["verdict"] == "PASS"
    assert first == second
    assert first["snapshot"] == second_inventory["snapshot"]
    assert first["ledger_digest"] == second["ledger_digest"]

    changed = _t16_write_daily(root, "600000", base=Decimal("11.00"))
    assert changed.is_file()
    third = run_local_baseline(config, inventory=inventory_local_daily(config))
    assert third["snapshot"]["version"] != first["snapshot"]["version"]
    assert third["ledger_digest"] != first["ledger_digest"]


def test_v33_t16_b05_open_keeps_result_exploratory(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    _t16_write_daily(root, "600000")
    _t16_write_daily(root, "600001", base=Decimal("20.00"))
    result = run_local_baseline(_t16_config(root, authorization_scope="LOCAL_READ_ONLY_TEST"))

    assert result["verdict"] == "PASS"
    labels = result["labels"]
    assert labels["data_kind"] == "REAL_HISTORICAL"
    assert labels["execution_rules"] == "SYNTHETIC"
    assert labels["authorization_scope"] == "LOCAL_READ_ONLY_TEST"
    assert labels["model_source"] == "NONE"
    assert labels["qualification"] == "EXPLORATORY"
    assert labels["formal_use_allowed"] is False
    assert labels["research_eligible"] is False
    assert labels["b05_status"] == "OPEN"
    assert labels["b05_satisfied"] is False


def test_v33_t16_script_prints_reproduction_command_and_versions(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    _t16_write_daily(root, "600000")
    _t16_write_daily(root, "600001", base=Decimal("20.00"))
    out = tmp_path / "out"
    code_root = Path(__file__).resolve().parents[2]
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(code_root / "scripts" / "inspect_local_daily.py"),
        "--data-root",
        str(root),
        "--source-id",
        "HOST_TENCENT_DAILY",
        "--authorization-scope",
        "LOCAL_READ_ONLY_TEST",
        "--out-dir",
        str(out),
    ]
    process = subprocess.run(
        command,
        cwd=code_root,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONUTF8": "1"},
    )

    assert process.returncode == 0, process.stderr
    assert "reproduction_command=" in process.stdout
    assert "--source-id HOST_TENCENT_DAILY" in process.stdout
    assert "--authorization-scope LOCAL_READ_ONLY_TEST" in process.stdout
    assert "python=" in process.stdout
    assert "code_head=" in process.stdout
    assert "rule_id=PRE_REGISTERED_EQUAL_WEIGHT_BUY_AND_HOLD_V2" in process.stdout
    assert "rule_version=v2" in process.stdout
    assert "split_rule=GLOBAL_COMMON_CALENDAR_HALF_SPLIT_V2" in process.stdout
    assert "ledger_digest=sha256:" in process.stdout
    assert (out / "inventory.json").is_file()
    assert (out / "baseline-ledger.json").is_file()
