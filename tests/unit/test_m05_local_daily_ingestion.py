from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from poc.data.local_daily import (
    LocalDailyRejected,
    evaluate_local_daily,
    freeze_local_daily,
    read_daily_csv,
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
