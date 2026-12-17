from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from poc.data.local_incremental import (
    IncrementalIngestRejected,
    bar_digest,
    ingest_local_daily_incremental,
    render_incremental_result,
)
from poc.data.synthetic_ohlcv import FrozenOHLCVStore

ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = timezone(timedelta(hours=8))
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS = (
    "2021-01-04,600000,7.28,7.33,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.32,7.32,7.16,538592\n"
    "2021-01-06,600000,7.31,7.29,7.35,7.25,410000\n"
)
NEXT_ROW = "2021-01-07,600000,7.30,7.40,7.42,7.28,420000\n"
AS_OF = datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI)
LATER = datetime(2021, 1, 7, 15, 0, tzinfo=SHANGHAI)


def _write_csv(path: Path, rows: str) -> Path:
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_incremental.py"),
            *args,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _counts(db: Path) -> tuple[int, int]:
    with sqlite3.connect(db) as conn:
        days = conn.execute("SELECT COUNT(*) FROM local_ingest_days").fetchone()[0]
        snapshots = conn.execute("SELECT COUNT(*) FROM synthetic_ohlcv").fetchone()[0]
    return days, snapshots


def test_first_ingest_freezes_and_persists_snapshots(tmp_path):
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    db = tmp_path / "pit.sqlite3"
    result = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)

    assert result.source_id == "TENCENT_DAILY_CSV"
    assert result.new_bar_count == 3
    assert result.skipped_bar_count == 0
    assert len(result.records) == 1
    record = result.records[0]
    assert record.instrument == "SYN_600000"
    assert record.new_days == ("2021-01-04", "2021-01-05", "2021-01-06")
    assert record.watermark_before is None
    assert record.watermark_after == "2021-01-06"
    assert len(record.snapshot_ids) == 3
    assert _counts(db) == (3, 3)

    store = FrozenOHLCVStore(db)
    first = store.get(record.snapshot_ids[0], decision_time=AS_OF)
    assert first.bar.instrument == "SYN_600000"
    assert first.bar.close == Decimal("7.33")
    assert first.as_of == AS_OF.astimezone(UTC)


def test_reingest_is_idempotent_even_with_later_cutoff(tmp_path):
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    db = tmp_path / "pit.sqlite3"
    first = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    again = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    later = ingest_local_daily_incremental(csv, database_path=db, as_of=LATER)

    assert again.new_bar_count == 0
    assert again.skipped_bar_count == 3
    assert again.records[0].snapshot_ids == ()
    assert again.records[0].watermark_before == "2021-01-06"
    assert again.records[0].watermark_after == "2021-01-06"
    assert later.new_bar_count == 0
    assert later.skipped_bar_count == 3
    assert _counts(db) == (3, 3)
    assert first.records[0].snapshot_ids == first.records[0].snapshot_ids
    assert FrozenOHLCVStore(db).get(first.records[0].snapshot_ids[0], decision_time=AS_OF)


def test_appending_new_day_advances_watermark_only_for_new_bars(tmp_path):
    db = tmp_path / "pit.sqlite3"
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    first = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    _write_csv(csv, ROWS + NEXT_ROW)
    second = ingest_local_daily_incremental(csv, database_path=db, as_of=LATER)

    assert second.new_bar_count == 1
    assert second.skipped_bar_count == 3
    record = second.records[0]
    assert record.new_days == ("2021-01-07",)
    assert record.watermark_before == "2021-01-06"
    assert record.watermark_after == "2021-01-07"
    assert _counts(db) == (4, 4)
    store = FrozenOHLCVStore(db)
    assert store.get(first.records[0].snapshot_ids[0], decision_time=AS_OF).bar.close == Decimal(
        "7.33"
    )
    assert store.get(record.snapshot_ids[0], decision_time=LATER).bar.close == Decimal("7.40")


def test_revision_conflict_rejects_whole_ingest_without_writing(tmp_path):
    db = tmp_path / "pit.sqlite3"
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    revised = (
        ROWS.replace(
            "2021-01-06,600000,7.31,7.29,7.35,7.25,410000",
            "2021-01-06,600000,7.31,7.30,7.35,7.25,410000",
        )
        + NEXT_ROW
    )
    _write_csv(csv, revised)
    with pytest.raises(
        IncrementalIngestRejected, match="conflicting revision for SYN_600000@2021-01-06"
    ):
        ingest_local_daily_incremental(csv, database_path=db, as_of=LATER)
    assert _counts(db) == (3, 3)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT MAX(day) FROM local_ingest_days").fetchone()[0] == "2021-01-06"


def test_duplicate_day_and_cutoff_and_freeze_errors_are_rejected(tmp_path):
    db = tmp_path / "pit.sqlite3"
    duplicate = _write_csv(
        tmp_path / "dup.csv",
        "2021-01-04,600000,7.28,7.33,7.37,7.19,629069\n"
        "2021-01-04,600000,7.28,7.34,7.37,7.19,629069\n",
    )
    with pytest.raises(IncrementalIngestRejected, match="duplicate bar within CSV"):
        ingest_local_daily_incremental(duplicate, database_path=db, as_of=AS_OF)

    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    early = datetime(2021, 1, 5, 15, 0, tzinfo=SHANGHAI)
    with pytest.raises(IncrementalIngestRejected, match="unavailable at cutoff"):
        ingest_local_daily_incremental(csv, database_path=db, as_of=early)

    off_tick = _write_csv(
        tmp_path / "off_tick.csv",
        "2021-01-04,600000,7.28,7.325,7.37,7.19,629069\n",
    )
    with pytest.raises(IncrementalIngestRejected, match="cannot freeze SYN_600000@2021-01-04"):
        ingest_local_daily_incremental(off_tick, database_path=db, as_of=AS_OF)

    broken = tmp_path / "broken.csv"
    broken.write_text("日期,股票代码,开盘\n2021-01-04,600000,7.28\n", encoding="utf-8")
    with pytest.raises(IncrementalIngestRejected, match="date, code, OHLC"):
        ingest_local_daily_incremental(broken, database_path=db, as_of=AS_OF)
    assert _counts(db) == (0, 0)


def test_multi_instrument_csv_tracks_watermarks_per_instrument(tmp_path):
    csv = _write_csv(
        tmp_path / "multi.csv",
        "2021-01-04,600000,7.28,7.33,7.37,7.19,629069\n"
        "2021-01-05,600000,7.32,7.32,7.32,7.16,538592\n"
        "2021-01-05,000001,19.10,19.35,19.40,19.00,123456\n",
    )
    db = tmp_path / "pit.sqlite3"
    result = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    assert [record.instrument for record in result.records] == ["SYN_000001", "SYN_600000"]
    assert result.new_bar_count == 3
    by_instrument = {record.instrument: record for record in result.records}
    assert by_instrument["SYN_000001"].watermark_after == "2021-01-05"
    assert by_instrument["SYN_600000"].watermark_after == "2021-01-05"
    assert by_instrument["SYN_600000"].new_days == ("2021-01-04", "2021-01-05")
    assert _counts(db) == (3, 3)


def test_source_id_isolation_and_validation_errors(tmp_path):
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    db = tmp_path / "pit.sqlite3"
    first = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF, source_id="SRC_A")
    second = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF, source_id="SRC_B")
    assert first.new_bar_count == 3
    assert second.new_bar_count == 3
    assert _counts(db) == (6, 3)

    with pytest.raises(IncrementalIngestRejected, match="invalid source_id"):
        ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF, source_id="bad id")
    with pytest.raises(IncrementalIngestRejected, match="timezone-aware"):
        ingest_local_daily_incremental(csv, database_path=db, as_of=datetime(2021, 1, 6, 15, 0))
    with pytest.raises(IncrementalIngestRejected, match="positive decimal"):
        ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF, tick_size=Decimal(0))
    with pytest.raises(IncrementalIngestRejected, match="pathlib.Path"):
        ingest_local_daily_incremental(str(csv), database_path=db, as_of=AS_OF)  # type: ignore[arg-type]


def test_bar_digest_is_stable_and_sensitive(tmp_path):
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    result = ingest_local_daily_incremental(csv, database_path=tmp_path / "a.sqlite3", as_of=AS_OF)
    assert len(result.records[0].snapshot_ids) == 3
    from poc.data.local_daily import read_daily_csv

    bars = read_daily_csv(csv)
    assert bar_digest(bars[0]) == bar_digest(bars[0])
    assert bar_digest(bars[0]) != bar_digest(bars[1])


def test_render_incremental_result_summarizes_counts_and_watermarks(tmp_path):
    db = tmp_path / "pit.sqlite3"
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    first = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    text = render_incremental_result(first)
    assert text.startswith("增量更新：TENCENT_DAILY_CSV（新增 3 根，跳过 0 根）")
    assert "- SYN_600000：水位 无 → 2021-01-06，新增 3 根，跳过 0 根" in text
    assert "新增交易日：2021-01-04, 2021-01-05, 2021-01-06" in text

    again = ingest_local_daily_incremental(csv, database_path=db, as_of=AS_OF)
    again_text = render_incremental_result(again)
    assert "新增 0 根，跳过 3 根" in again_text
    assert "新增交易日" not in again_text


def test_cli_incremental_first_rerun_append_and_errors(tmp_path):
    db = tmp_path / "cli.sqlite3"
    csv = _write_csv(tmp_path / "600000.csv", ROWS)
    first = _cli("--csv", str(csv), "--database", str(db), "--as-of", "2021-01-06")
    assert first.returncode == 0, first.stderr
    assert "增量更新：TENCENT_DAILY_CSV（新增 3 根，跳过 0 根）" in first.stdout

    again = _cli("--csv", str(csv), "--database", str(db), "--as-of", "2021-01-06")
    assert again.returncode == 0, again.stderr
    assert "新增 0 根，跳过 3 根" in again.stdout

    _write_csv(csv, ROWS + NEXT_ROW)
    appended = _cli(
        "--csv",
        str(csv),
        "--database",
        str(db),
        "--as-of",
        "2021-01-07T15:00:00+08:00",
    )
    assert appended.returncode == 0, appended.stderr
    assert "新增 1 根，跳过 3 根" in appended.stdout
    assert "水位 2021-01-06 → 2021-01-07" in appended.stdout

    revised = _write_csv(
        tmp_path / "revised.csv",
        ROWS.replace(
            "2021-01-06,600000,7.31,7.29,7.35,7.25,410000",
            "2021-01-06,600000,7.31,7.30,7.35,7.25,410000",
        )
        + NEXT_ROW,
    )
    rejected = _cli(
        "--csv",
        str(revised),
        "--database",
        str(db),
        "--as-of",
        "2021-01-07T15:00:00+08:00",
    )
    assert rejected.returncode == 2
    assert "conflicting revision" in rejected.stderr

    bad_date = _cli("--csv", str(csv), "--database", str(db), "--as-of", "not-a-date")
    assert bad_date.returncode == 2
    assert "invalid --as-of" in bad_date.stderr

    missing = _cli(
        "--csv",
        str(tmp_path / "missing.csv"),
        "--database",
        str(db),
        "--as-of",
        "2021-01-06",
    )
    assert missing.returncode == 2
    assert "错误：" in missing.stderr
