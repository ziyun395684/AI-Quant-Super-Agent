import json
import os
from datetime import date, datetime, timedelta
from fractions import Fraction

import pytest

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.local_daily import SHANGHAI, read_daily_csv
from poc.data.research_windows import validate_scan_sessions
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.data.universe_snapshot import build_universe_snapshot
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


_UNIVERSE_HEADER = (
    "日期,股票代码,开盘,收盘,最高,最低,成交量,dataset_version,known_at,status,成分资格\n"
)


def _universe_sessions(count=305):
    result = []
    current = date(2025, 1, 2)
    while len(result) < count:
        if current.weekday() < 5:
            result.append(datetime(current.year, current.month, current.day, 15, tzinfo=SHANGHAI))
        current += timedelta(days=1)
    return tuple(result)


def _price_cents(index, day_index):
    return 1_000 + ((index + day_index) % 5) * 100


def _price_text(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def _universe_row(
    code,
    day,
    price,
    *,
    volume="100",
    version=1,
    known=None,
    status="",
    constituent="",
):
    stamp = known if known is not None else day.isoformat()
    return f"{day.date()},{code},{price},{price},{price},{price},{volume},{version},{stamp},{status},{constituent}\n"


def _universe_fixture(tmp_path):
    sessions = _universe_sessions()
    shard_count = 5
    primary_shards = []
    for shard_index in range(shard_count):
        start = shard_index * 61
        end = min(start + 61, len(sessions))
        rows = []
        for day_index in range(start, end):
            day = sessions[day_index]
            for index in range(1, 34):
                code = f"{600000 + index:06d}"
                if code == "600006" and day_index < 200:
                    continue
                if code == "600005" and day_index > 250:
                    continue
                if code in ("600001", "600009") and day_index == 10:
                    rows.append(_universe_row(code, day, "bad"))
                    continue
                price = _price_text(_price_cents(index, day_index))
                if code == "600004" and day_index == 50:
                    rows.append(_universe_row(code, day, price, volume="0"))
                    continue
                if code == "600005" and day_index == 250:
                    rows.append(_universe_row(code, day, price, status="退市"))
                    continue
                if code == "600007" and day_index == 100:
                    rows.append(_universe_row(code, day, price, version=1))
                    rows.append(
                        _universe_row(
                            code,
                            day,
                            _price_text(_price_cents(index, day_index) + 100),
                            version=2,
                            known=(day + timedelta(hours=1)).isoformat(),
                        )
                    )
                    continue
                rows.append(_universe_row(code, day, price))
                if code == "600008" and day_index == 150:
                    rows.append(_universe_row(code, day, price))
        path = tmp_path / f"primary_{shard_index}.csv"
        path.write_text(_UNIVERSE_HEADER + "".join(rows), encoding="utf-8")
        primary_shards.append(path)

    backup_bad = tmp_path / "backup_bad.csv"
    backup_bad.write_text("not,a,valid,header\n1,2,3,4\n", encoding="utf-8")
    backup_s1 = tmp_path / "backup_s1.csv"
    backup_s1.write_text(
        _UNIVERSE_HEADER
        + "".join(
            _universe_row("600001", day, _price_text(_price_cents(1, day_index)))
            for day_index, day in enumerate(sessions)
        ),
        encoding="utf-8",
    )
    backup_s2 = tmp_path / "backup_s2.csv"
    backup_s2.write_text(
        _UNIVERSE_HEADER
        + _universe_row(
            "600002",
            sessions[20],
            _price_text(_price_cents(2, 20) + 100),
        ),
        encoding="utf-8",
    )
    backup_s9 = tmp_path / "backup_s9.csv"
    backup_s9.write_text(
        _UNIVERSE_HEADER + _universe_row("600009", sessions[10], "bad"),
        encoding="utf-8",
    )
    cross_s3 = tmp_path / "cross_s3.csv"
    cross_s3.write_text(
        _UNIVERSE_HEADER
        + "".join(
            _universe_row("600003", day, _price_text(_price_cents(3, day_index)))
            for day_index, day in enumerate(sessions)
        ),
        encoding="utf-8",
    )
    cross_s10 = tmp_path / "cross_s10.csv"
    cross_s10.write_text(
        _UNIVERSE_HEADER
        + "".join(
            _universe_row(
                "600010",
                day,
                _price_text(_price_cents(10, day_index) + (100 if day_index == 5 else 0)),
            )
            for day_index, day in enumerate(sessions)
        ),
        encoding="utf-8",
    )
    return (
        sessions,
        tuple(primary_shards),
        (backup_bad, backup_s1, backup_s2, backup_s9),
        (cross_s3, cross_s10),
    )


def test_v33_t10_universe_snapshot_point_in_time_shards_and_scan_view(tmp_path):
    sessions, primary, backup, cross = _universe_fixture(tmp_path)
    output_dir = tmp_path / "universe"
    final = build_universe_snapshot(
        primary,
        calendar=sessions,
        as_of=sessions[-1],
        backup_shards=backup,
        cross_check_shards=cross,
        output_dir=output_dir,
        measure_memory=True,
    )
    by_symbol = {member.symbol: member for member in final.members}
    records = {(record.session, record.symbol): record for record in final.records}
    excluded = {item.symbol: item.reason for item in final.exclusions}

    assert final.format == "aqs-universe-snapshot-v1" and final.dataset_version == 1
    assert final.calendar == sessions
    assert len(final.members) == 30 and final.raw_denominator == 34
    assert len(final.members) + len(final.exclusions) == final.raw_denominator
    assert {symbol for symbol in excluded if not symbol.startswith("file:")} == {
        "SH.600002",
        "SH.600009",
        "SH.600010",
    }
    assert excluded["SH.600002"] == "SOURCE_CONFLICT"
    assert excluded["SH.600009"] == "INVALID_DATA"
    assert excluded["SH.600010"] == "SOURCE_CONFLICT"
    assert any(
        symbol.startswith("file:BACKUP:backup_bad.csv") and reason.startswith("BAD_SOURCE:BACKUP")
        for symbol, reason in excluded.items()
    )
    assert any(
        failure.role == "BACKUP"
        and failure.file == "backup_bad.csv"
        and "missing required fields: date, code, open, close" in failure.reason
        for failure in final.source_failures
    )
    assert final.duplicate_rows == 1
    assert final.first_usable == sessions[0] and final.last_usable == sessions[-1]
    assert final.peak_memory_bytes is not None and final.peak_memory_bytes > 0
    assert len(final.bronze_refs) == 11
    assert all(len(ref) == 64 for ref in final.bronze_refs)
    assert len(final.silver_shards) == 305
    assert all(len(shard.digest) == 64 for shard in final.silver_shards)
    assert len(final.gold_ref) == 64 and len(final.pit_digest) == 64

    fallback = by_symbol["SH.600001"]
    assert fallback.source_roles == ("BACKUP",) and fallback.sources == ("BACKUP",)
    assert fallback.first_available == sessions[0] and fallback.last_available == sessions[-1]
    first_bar = records[(sessions[0], "SH.600001")]
    assert first_bar.raw_code == "600001" and first_bar.market == "SH"
    assert first_bar.timezone == "UTC+08:00"
    assert first_bar.bronze_ref is not None and first_bar.snapshot_ref is not None
    assert first_bar.silver_ref is not None

    delisted = by_symbol["SH.600005"]
    assert delisted.last_available == sessions[250]
    assert len(delisted.eligible_sessions) == 250
    assert records[(sessions[250], "SH.600005")].state == "DELISTED"
    assert records[(sessions[250], "SH.600005")].eligible is False
    assert records[(sessions[251], "SH.600005")].state == "DELISTED"
    assert records[(sessions[251], "SH.600005")].constituent is False

    suspended = records[(sessions[50], "SH.600004")]
    assert suspended.state == "SUSPENDED" and suspended.eligible is False
    assert suspended.constituent is True
    assert records[(sessions[51], "SH.600004")].eligible is True

    added = by_symbol["SH.600006"]
    assert added.first_available == sessions[200]
    assert records[(sessions[199], "SH.600006")].state == "NOT_YET_LISTED"
    assert records[(sessions[199], "SH.600006")].constituent is False
    assert records[(sessions[200], "SH.600006")].eligible is True

    revised = records[(sessions[100], "SH.600007")]
    assert revised.dataset_version == 2
    assert str(revised.close_price) == _price_text(_price_cents(7, 100) + 100)
    assert revised.known_at == sessions[100] + timedelta(hours=1)
    assert by_symbol["SH.600007"].versions == (1, 2)
    assert records[(sessions[150], "SH.600008")].dataset_version == 1

    manifest = json.loads((output_dir / "gold" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["gold_ref"] == final.gold_ref
    assert manifest["pit_digest"] == final.pit_digest
    assert manifest["dataset_version"] == 1
    assert len(list((output_dir / "silver").glob("*.jsonl"))) == 305

    window = (sessions[302], sessions[303], sessions[304])
    symbols = ("SH.600001", "SH.600003", "SH.600004", "SH.600006", "SH.600008")
    view = final.scan_view(window, symbols)
    assert view.sessions == window and view.symbols == tuple(sorted(symbols))
    assert len(view.records) == 15 and len(view.digest) == 64
    assert all(record.eligible for record in view.records)
    reordered = build_universe_snapshot(
        tuple(reversed(primary)),
        calendar=sessions,
        as_of=sessions[-1],
        backup_shards=tuple(reversed(backup)),
        cross_check_shards=tuple(reversed(cross)),
    )
    assert reordered.gold_ref == final.gold_ref
    assert reordered.scan_view(window, symbols).digest == view.digest

    with pytest.raises(ValueError, match="not eligible"):
        final.scan_view(window, ("SH.600005",))
    too_many = tuple(f"SH.{600000 + index:06d}" for index in range(1, 18))
    with pytest.raises(ValueError, match="unique"):
        final.scan_view(window, too_many)
    with pytest.raises(ValueError, match="ordered sessions"):
        final.scan_view((sessions[303], sessions[304]), ("SH.600001",))
    with pytest.raises(ValueError, match="unauthorized session"):
        final.scan_view(
            (sessions[303], sessions[304], sessions[304] + timedelta(days=1)),
            ("SH.600001",),
        )
    with pytest.raises(ValueError, match="newer than the decision cutoff"):
        validate_scan_sessions(
            sessions,
            (sessions[302], sessions[303], sessions[304]),
            as_of=sessions[303],
        )

    early_cutoff = sessions[100]
    early = build_universe_snapshot(
        primary,
        calendar=sessions,
        as_of=early_cutoff,
        backup_shards=backup,
        cross_check_shards=cross,
    )
    early_symbols = {member.symbol for member in early.members}
    assert len(early.members) == 29 and early.raw_denominator == 33
    assert "SH.600006" not in early_symbols
    early_record = {(record.session, record.symbol): record for record in early.records}[
        (sessions[100], "SH.600007")
    ]
    assert early_record.dataset_version == 1
    assert str(early_record.close_price) == _price_text(_price_cents(7, 100))
    early_view = early.scan_view(
        (sessions[98], sessions[99], sessions[100]),
        ("SH.600001", "SH.600003", "SH.600004", "SH.600007", "SH.600008"),
    )
    revised_snapshot = build_universe_snapshot(
        primary,
        calendar=sessions,
        as_of=sessions[100] + timedelta(hours=1),
        backup_shards=backup,
        cross_check_shards=cross,
    )
    revised_record = {
        (record.session, record.symbol): record for record in revised_snapshot.records
    }[(sessions[100], "SH.600007")]
    assert revised_record.dataset_version == 2
    assert revised_record.known_at == sessions[100] + timedelta(hours=1)
    assert (
        revised_snapshot.scan_view(
            (sessions[98], sessions[99], sessions[100]),
            ("SH.600001", "SH.600003", "SH.600004", "SH.600007", "SH.600008"),
        ).digest
        != early_view.digest
    )

    future = tmp_path / "future.csv"
    future_rows = []
    for day_index in (101, 102, 304):
        day = sessions[day_index]
        for code, index in (("600001", 1), ("600006", 6), ("600007", 7)):
            future_rows.append(
                _universe_row(code, day, _price_text(_price_cents(index, day_index)))
            )
    future_rows.append(
        _universe_row(
            "600007",
            sessions[100],
            _price_text(_price_cents(7, 100) + 200),
            version=3,
            known=(early_cutoff + timedelta(hours=2)).isoformat(),
        )
    )
    future.write_text(_UNIVERSE_HEADER + "".join(future_rows), encoding="utf-8")
    after_future = build_universe_snapshot(
        tuple(reversed((*primary, future))),
        calendar=sessions,
        as_of=early_cutoff,
        backup_shards=tuple(reversed(backup)),
        cross_check_shards=tuple(reversed(cross)),
    )
    assert after_future.pit_digest == early.pit_digest
    assert after_future.records == early.records
    assert after_future.members == early.members
    assert after_future.exclusions == early.exclusions
    assert after_future.gold_ref != early.gold_ref
    assert (
        after_future.scan_view(
            (sessions[98], sessions[99], sessions[100]),
            ("SH.600001", "SH.600003", "SH.600004", "SH.600007", "SH.600008"),
        ).digest
        == early_view.digest
    )


def test_v33_t10_market_prefixed_code_is_preserved(tmp_path):
    path = tmp_path / "prefixed.csv"
    path.write_text(
        _HEADER + "2026-01-05,SH600000,10.00,10.10,10.20,9.90,100\n",
        encoding="utf-8",
    )
    bars = read_daily_csv(path)
    assert [bar.instrument for bar in bars] == ["SYN_600000"]
