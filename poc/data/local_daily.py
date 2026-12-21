"""Load the user-provided A-share daily CSV bars into frozen PIT OHLCV snapshots.

The files live outside the repository (see docs/DATA-SOURCES.md); this adapter only
reads them. A bar becomes available at the close of its own trading day, so nothing
from a later day can leak into an earlier decision.
"""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from typing import TextIO

from poc.data.local_market_mapping import MappingRejected, to_synthetic_instrument
from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.data.synthetic_quality import QualityContext, QualityReport, evaluate_quality
from poc.replay.synthetic_matching import SyntheticBar

SHANGHAI = timezone(timedelta(hours=8))
TENCENT_DAILY_SOURCE_ID = "TENCENT_DAILY_CSV"
_PRICES = ("开盘", "收盘", "最高", "最低")
_REQUIRED = ("日期", "股票代码", *_PRICES, "成交量")


class LocalDailyRejected(ValueError):
    """The supplied CSV cannot be frozen without inventing or leaking market data."""


def _price(value: str, *, column: str, row: int) -> Decimal:
    try:
        price = Decimal(value.strip())
    except InvalidOperation as exc:
        raise LocalDailyRejected(f"row {row}: {column} is not a decimal price") from exc
    if not price.is_finite() or price <= 0:
        raise LocalDailyRejected(f"row {row}: {column} must be positive")
    return price


def _trading_day(value: str, *, row: int) -> datetime:
    try:
        date = datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise LocalDailyRejected(f"row {row}: date must be YYYY-MM-DD") from exc
    return datetime(date.year, date.month, date.day, 15, 0, tzinfo=SHANGHAI)


def _instrument(code: str) -> str:
    try:
        return to_synthetic_instrument(code)
    except MappingRejected as exc:
        raise LocalDailyRejected("stock code must be six digits or market-prefixed") from exc


def read_daily_csv(path: Path) -> tuple[SyntheticBar, ...]:
    """Parse one exported daily CSV into bars; volumes stay in lots as exported."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return parse_daily_csv(handle)


def parse_daily_csv(handle: TextIO, *, as_of: datetime | None = None) -> tuple[SyntheticBar, ...]:
    """Parse unversioned exports; exclude future rows before evaluating values."""
    bars = tuple(bar for _, _, bar in _daily_rows(handle, as_of=as_of, allow_revisions=False))
    if not bars:
        raise LocalDailyRejected("daily CSV has no bars")
    return bars


def freeze_daily_csv(handle: TextIO, *, as_of: datetime) -> tuple[FrozenOHLCV, ...]:
    """Select only versions known by cutoff; reject ambiguous visible history."""
    histories: dict[tuple[str, datetime], dict[int, FrozenOHLCV]] = {}
    for version, known, bar in _daily_rows(handle, as_of=as_of, allow_revisions=True):
        history = histories.setdefault((bar.instrument, bar.event_time), {})
        if version in history:
            raise LocalDailyRejected("duplicate daily revision")
        history[version] = FrozenOHLCV(version, as_of, known, bar, Decimal("0.01"))
    result = []
    for history in histories.values():
        ordered = [history[version] for version in sorted(history)]
        if any(a.ingested_at >= b.ingested_at for a, b in pairwise(ordered)):
            raise LocalDailyRejected("daily revision knowledge times must increase")
        result.append(ordered[-1])
    if not result:
        raise LocalDailyRejected("daily CSV has no bars")
    return tuple(result)


def _daily_rows(
    handle: TextIO, *, as_of: datetime | None, allow_revisions: bool
) -> Iterator[tuple[int, datetime, SyntheticBar]]:
    if as_of is not None and as_of.utcoffset() is None:
        raise LocalDailyRejected("daily cutoff must be timezone-aware")
    reader = csv.DictReader(handle)
    if reader.fieldnames is None or any(reader.fieldnames.count(name) != 1 for name in _REQUIRED):
        raise LocalDailyRejected("daily CSV must carry date, code, OHLC and volume columns")
    revision_fields = ("dataset_version", "known_at")
    revisioned = any(name in reader.fieldnames for name in revision_fields)
    if revisioned and (
        not allow_revisions or any(reader.fieldnames.count(name) != 1 for name in revision_fields)
    ):
        raise LocalDailyRejected(
            "daily revision columns require PIT freezing and a complete header"
        )
    for row_number, row in enumerate(reader, start=2):
        available = _trading_day(row["日期"] or "", row=row_number)
        if as_of is not None and available > as_of:
            continue
        known, version = available, 1
        if revisioned:
            known = datetime.fromisoformat(row["known_at"] or "")
            if known.utcoffset() is None or known < available:
                raise LocalDailyRejected("daily revision knowledge time must be at or after close")
            if as_of is not None and known > as_of:
                continue
            version = int(row["dataset_version"] or "")
            if not 1 <= version <= 2**31 - 1:
                raise LocalDailyRejected("invalid daily revision version")
        if any(row[name] is None for name in _REQUIRED):
            raise LocalDailyRejected(f"row {row_number}: incomplete daily bar")
        instrument = _instrument(row["股票代码"].strip())
        opened, closed, high, low = (
            _price(row[name], column=name, row=row_number) for name in _PRICES
        )
        if high < max(opened, closed) or low > min(opened, closed) or high < low:
            raise LocalDailyRejected(f"row {row_number}: OHLC range is inconsistent")
        try:
            lots = int(row["成交量"].strip())
        except ValueError as exc:
            raise LocalDailyRejected(f"row {row_number}: volume must be integer lots") from exc
        if lots < 0:
            raise LocalDailyRejected(f"row {row_number}: volume must not be negative")
        yield (
            version,
            known,
            SyntheticBar(instrument, available, available, opened, high, low, closed, lots),
        )


def freeze_local_daily(
    path: Path,
    *,
    as_of: datetime,
    ingested_at: datetime | None = None,
    dataset_version: int = 1,
    tick_size: Decimal = Decimal("0.01"),
) -> tuple[FrozenOHLCV, ...]:
    """Freeze every bar in one CSV as a PIT snapshot; a bar is usable from its close."""
    bars = read_daily_csv(path)
    ingested = ingested_at or as_of
    return tuple(FrozenOHLCV(dataset_version, as_of, ingested, bar, tick_size) for bar in bars)


def evaluate_local_daily(
    path: Path,
    *,
    as_of: datetime,
    expected_sessions: tuple[datetime, ...] | None = None,
    source_id: str = TENCENT_DAILY_SOURCE_ID,
    source_authorized: bool = True,
    lineage_ref: str | None = None,
    max_ingest_lag: timedelta = timedelta(0),
    ingested_at: datetime | None = None,
    batch_id: str | None = None,
    report_version: int = 1,
    tick_size: Decimal = Decimal("0.01"),
    weights: dict[str, Decimal] | None = None,
    admission_threshold: Decimal | None = None,
    exploratory_threshold: Decimal | None = None,
) -> QualityReport:
    """Score one user-provided Tencent daily CSV with the local eight-dimension engine.

    Local development use of the Tencent export is authorized by the user (2026-12-14);
    formal release/re-distribution licensing stays unverified (B05).  When the original
    capture timestamp is unknown (``ingested_at`` omitted), each bar is scored as if it
    were ingested at its own close, so timeliness measures loading lag only.
    """
    bars = read_daily_csv(path)
    snapshots = (
        tuple(FrozenOHLCV(1, as_of, ingested_at, bar, tick_size) for bar in bars)
        if ingested_at is not None
        else tuple(FrozenOHLCV(1, as_of, bar.available_at, bar, tick_size) for bar in bars)
    )
    sessions = (
        tuple(sorted({bar.available_at for bar in bars}))
        if expected_sessions is None
        else expected_sessions
    )
    if lineage_ref is None:
        lineage_ref = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    instrument = bars[0].instrument
    code = instrument.removeprefix("SYN_")
    context = QualityContext(
        expected_sessions=sessions,
        decision_time=as_of,
        source_id=source_id,
        source_authorized=source_authorized,
        lineage_ref=lineage_ref,
        max_ingest_lag=max_ingest_lag,
        expected_instruments=frozenset({instrument}),
    )
    return evaluate_quality(
        snapshots,
        context,
        batch_id=batch_id or f"LOCAL-{code}-{as_of.astimezone(SHANGHAI).date().isoformat()}",
        report_version=report_version,
        weights=weights,
        admission_threshold=admission_threshold,
        exploratory_threshold=exploratory_threshold,
    )
