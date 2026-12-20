import os
from datetime import datetime, timedelta
from fractions import Fraction

import pytest

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.lab_stock_scan import scan_lab_stocks

_HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
_SESSIONS = tuple(datetime(2026, 1, day, 15, tzinfo=SHANGHAI) for day in (5, 6, 7))
_CODES = ("000001", "000002", "000003")


def export(root, symbol, closes):
    path = root / f"{symbol}.csv"
    rows = [
        f"{when.date()},{symbol},{price},{price},{price},{price},{volume}\n"
        for when, price, volume in zip(_SESSIONS, closes, (100, 110, 120), strict=True)
    ]
    path.write_text(_HEADER + "".join(rows), encoding="utf-8")
    return path


def test_point_in_time_candidates_and_fixed_accounting(tmp_path):
    root = tmp_path / "authorized"
    root.mkdir()
    rising = export(root, "000001", ("10.00", "10.50", "11.00"))
    falling = export(root, "000002", ("11.00", "10.50", "10.00"))
    export(root, "000003", ("10.00", "bad", "11.00"))
    export(root, "000004", ("10.00", "10.00", "10.00"))  # Not part of the allowlist.
    store = FrozenOHLCVStore(tmp_path / "ohlcv.db")

    def scan():
        return scan_lab_stocks(root, _CODES, sessions=_SESSIONS, as_of=_SESSIONS[-1], store=store)

    result = scan()
    up, down = result.candidates
    assert [(c.symbol, c.reason, c.close_change) for c in (up, down)] == [
        ("000001", "CLOSE_RISE", Fraction(1, 10)),
        ("000002", "CLOSE_FALL", Fraction(-1, 11)),
    ]
    assert result.excluded == (("000003", "INVALID_DATA"),)
    assert up.volume_change == down.volume_change == Fraction(1, 5)
    assert (up.breakout, down.breakout) == ("ABOVE", "BELOW")
    assert up.absolute_return_change == Fraction(1, 21) - Fraction(1, 20)
    assert down.absolute_return_change == Fraction(1, 21) - Fraction(1, 22)
    assert up.data_digest != down.data_digest and up.opportunity_id != down.opportunity_id
    assert len(up.snapshot_refs) == 3
    saved = [store.get(ref, decision_time=_SESSIONS[-1]) for ref in up.snapshot_refs]
    with pytest.raises(ValueError, match="newer than decision"):
        store.get(up.snapshot_refs[-1], decision_time=_SESSIONS[-1] - timedelta(seconds=1))

    baseline = run_local_close_backtest(
        rising,
        store_path=tmp_path / "close.db",
        config=FixedThreshold(10_000, 1_000, 7),
        end=_SESSIONS[-1],
    )
    assert [item.close_ticks for item in baseline.points] == [int(x.bar.close * 100) for x in saved]
    assert [(p.trade_units, p.units, p.fee, p.cash, p.equity) for p in baseline.points] == [
        (0, 0, 0, 10_000, 10_000),
        (1, 1, 7, 8_943, 9_993),
        (0, 1, 0, 8_943, 10_043),
    ]
    assert baseline.total_fees == 7 and baseline.total_return == Fraction(43, 10_000)
    for path, code, price in ((rising, "000001", "20"), (falling, "000002", "bad")):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"2026-01-08,{code},{price},{price},{price},{price},999\n")
    assert scan() == result


def test_missing_duplicate_and_misattributed_bar_exclusion(tmp_path):
    missing = export(tmp_path, "000001", (10, 10, 10))
    lines = missing.read_text(encoding="utf-8").splitlines(keepends=True)
    missing.write_text("".join(lines[:3]), encoding="utf-8")
    duplicate = export(tmp_path, "000002", (10, 10, 10))
    lines = duplicate.read_text(encoding="utf-8").splitlines(keepends=True)
    duplicate.write_text("".join([*lines, lines[1]]), encoding="utf-8")
    export(tmp_path, "000004", (10, 10, 10)).rename(tmp_path / "000003.csv")
    store = FrozenOHLCVStore(tmp_path / "ohlcv.db")
    result = scan_lab_stocks(tmp_path, _CODES, sessions=_SESSIONS, as_of=_SESSIONS[-1], store=store)
    assert not result.candidates
    assert result.excluded == (
        ("000001", "MISSING_SESSION"),
        ("000002", "INVALID_DATA"),
        ("000003", "INVALID_DATA"),
    )


def test_backup_and_conflict_do_not_replace_old_snapshot(tmp_path):
    primary, backup = tmp_path / "primary", tmp_path / "backup"
    primary.mkdir()
    backup.mkdir()
    export(backup, "000001", (10, 10, 11))
    store = FrozenOHLCVStore(tmp_path / "ohlcv.db")
    opts = {"sessions": _SESSIONS, "as_of": _SESSIONS[-1], "store": store, "backup_root": backup}
    first = scan_lab_stocks(primary, ("000001",), **opts).candidates[0]
    assert first.quality["source"] == "BACKUP"
    assert first.quality["source_failures"] == {"PRIMARY": "MISSING_FILE"}
    export(primary, "000001", (10, 10, 12))
    assert scan_lab_stocks(primary, ("000001",), **opts).excluded == (
        ("000001", "SOURCE_CONFLICT"),
    )
    export(backup, "000001", (10, 10, 12))
    revised = scan_lab_stocks(primary, ("000001",), **opts).candidates[0]
    assert revised.quality["source"] == "PRIMARY" and revised.quality["cross_checked"]
    assert revised.quality["batch_digest"] != first.quality["batch_digest"]
    assert store.get(first.snapshot_refs[-1], decision_time=_SESSIONS[-1]).bar.close == 11
    assert store.get(revised.snapshot_refs[-1], decision_time=_SESSIONS[-1]).bar.close == 12


def test_revision_is_invisible_until_known_and_cannot_become_a_same_close_fill(tmp_path):
    from poc.backtest.lab_stock_backtest import evaluate_window
    from poc.data.local_daily import LocalDailyRejected, read_daily_csv

    path = export(tmp_path, "000001", (10, 10, 11))
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = [f"{row},1,{close.isoformat()}" for row, close in zip(lines[1:], _SESSIONS, strict=True)]
    known = _SESSIONS[-1] + timedelta(hours=1)
    revision = f"{_SESSIONS[-1].date()},000001,12,12,12,12,120,2,{known.isoformat()}"
    header = lines[0] + ",dataset_version,known_at\n"
    path.write_text(header + "\n".join(rows), encoding="utf-8")
    store = FrozenOHLCVStore(tmp_path / "ohlcv.db")

    def scan(cutoff):
        return scan_lab_stocks(tmp_path, ("000001",), sessions=_SESSIONS, as_of=cutoff, store=store)

    first = scan(_SESSIONS[-1])
    path.write_text(header + "\n".join([revision, *rows]), encoding="utf-8")
    assert scan(_SESSIONS[-1]) == first
    latest = scan(known).candidates[0]
    batch = tuple(store.get(ref, decision_time=known) for ref in latest.snapshot_refs)
    assert (batch[-1].bar.close, batch[-1].dataset_version, batch[-1].ingested_at) == (12, 2, known)
    assert store.get(first.candidates[0].snapshot_refs[-1], decision_time=known).bar.close == 11
    with pytest.raises(ValueError, match="newer than decision"):
        store.get(latest.snapshot_refs[-1], decision_time=_SESSIONS[-1])
    with pytest.raises(ValueError, match="same-close"):
        evaluate_window("", batch, symbol="000001", config=FixedThreshold(10_000, 1, 7))
    with pytest.raises(LocalDailyRejected, match="PIT freezing"):
        read_daily_csv(path)
    path.write_text(header + "\n".join([revision, *rows, revision]), encoding="utf-8")
    assert scan(_SESSIONS[-1]) == first
    assert scan(known).excluded == (("000001", "INVALID_DATA"),)


def test_paths_and_future_window_are_rejected(tmp_path):
    root = tmp_path / "allowlisted"
    root.mkdir()
    source = export(tmp_path, "000001", (10, 10, 10))
    os.link(source, root / source.name)
    store = FrozenOHLCVStore(tmp_path / "ohlcv.db")
    opts = {"sessions": _SESSIONS, "as_of": _SESSIONS[-1], "store": store}
    result = scan_lab_stocks(root, ("000001", "000002"), **opts)
    assert result.excluded == (("000001", "INVALID_DATA"), ("000002", "MISSING_FILE"))
    with pytest.raises(ValueError, match="allowlist"):
        scan_lab_stocks(root, ("../000001",), **opts)
    with pytest.raises(ValueError, match="cutoff"):
        scan_lab_stocks(root, ("000001",), **dict(opts, as_of=_SESSIONS[-2]))
