"""Load the user-provided A-share daily CSV bars into frozen PIT OHLCV snapshots.

The files live outside the repository (see docs/DATA-SOURCES.md); this adapter only
reads them. A bar becomes available at the close of its own trading day, so nothing
from a later day can leak into an earlier decision.
"""

from __future__ import annotations

import csv
import hashlib
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.data.synthetic_quality import QualityContext, QualityReport, evaluate_quality
from poc.replay.synthetic_matching import SyntheticBar

SHANGHAI = timezone(timedelta(hours=8))
TENCENT_DAILY_SOURCE_ID = "TENCENT_DAILY_CSV"
_PRICES = ("开盘", "收盘", "最高", "最低")
_REQUIRED = ("日期", "股票代码", *_PRICES, "成交量")
_CODE = re.compile(r"[0-9]{6}")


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
    if _CODE.fullmatch(code) is None:
        raise LocalDailyRejected("stock code must be six digits")
    return f"SYN_{code}"


def read_daily_csv(path: Path) -> tuple[SyntheticBar, ...]:
    """Parse one exported daily CSV into bars; volumes stay in lots as exported."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or any(name not in reader.fieldnames for name in _REQUIRED):
            raise LocalDailyRejected("daily CSV must carry date, code, OHLC and volume columns")
        bars: list[SyntheticBar] = []
        for row_number, row in enumerate(reader, start=2):
            instrument = _instrument(row["股票代码"].strip())
            available = _trading_day(row["日期"], row=row_number)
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
            bars.append(
                SyntheticBar(instrument, available, available, opened, high, low, closed, lots)
            )
    if not bars:
        raise LocalDailyRejected("daily CSV has no bars")
    return tuple(bars)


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
