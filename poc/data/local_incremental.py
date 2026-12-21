"""Local incremental ingestion of daily CSV exports into frozen PIT snapshots.

No network collection is performed: the caller provides an updated local CSV export.
Only days not seen before for the same ``source_id``/instrument are frozen and stored;
re-ingesting identical days is idempotent, while a changed bar on an already ingested
day is rejected as a conflicting revision without writing anything.  This is local
increment mechanism evidence, not a real vendor collector or DAT-006 formal acceptance.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from poc.data.local_daily import SHANGHAI, LocalDailyRejected, read_daily_csv
from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay.synthetic_matching import SyntheticBar

_SOURCE_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_DAYS_TABLE = (
    "CREATE TABLE IF NOT EXISTS local_ingest_days ("
    "source_id TEXT NOT NULL, instrument TEXT NOT NULL, day TEXT NOT NULL, "
    "bar_digest TEXT NOT NULL, snapshot_id TEXT NOT NULL, "
    "PRIMARY KEY (source_id, instrument, day))"
)


class IncrementalIngestRejected(ValueError):
    """The supplied CSV cannot be applied incrementally without inventing or overwriting data."""


@dataclass(frozen=True, slots=True)
class InstrumentIngestResult:
    instrument: str
    new_days: tuple[str, ...]
    snapshot_ids: tuple[str, ...]
    skipped_bars: int
    watermark_before: str | None
    watermark_after: str | None


@dataclass(frozen=True, slots=True)
class IncrementalIngestResult:
    source_id: str
    records: tuple[InstrumentIngestResult, ...]

    @property
    def new_bar_count(self) -> int:
        return sum(len(record.new_days) for record in self.records)

    @property
    def skipped_bar_count(self) -> int:
        return sum(record.skipped_bars for record in self.records)


def _day(bar: SyntheticBar) -> str:
    return bar.available_at.astimezone(SHANGHAI).date().isoformat()


def bar_digest(bar: SyntheticBar) -> str:
    payload = [
        bar.instrument,
        _day(bar),
        str(bar.open),
        str(bar.high),
        str(bar.low),
        str(bar.close),
        bar.volume_lots,
    ]
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def ingest_local_daily_incremental(
    csv_path: Path,
    *,
    database_path: Path,
    as_of: datetime,
    source_id: str = "TENCENT_DAILY_CSV",
    tick_size: Decimal = Decimal("0.01"),
) -> IncrementalIngestResult:
    """Append unseen daily bars to the frozen PIT store, skipping already ingested days."""
    if not isinstance(source_id, str) or _SOURCE_ID.fullmatch(source_id) is None:
        raise IncrementalIngestRejected("invalid source_id")
    if not isinstance(csv_path, Path) or not isinstance(database_path, Path):
        raise IncrementalIngestRejected("csv_path and database_path must be pathlib.Path")
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise IncrementalIngestRejected("as_of must be a timezone-aware datetime")
    if not isinstance(tick_size, Decimal) or not tick_size.is_finite() or tick_size <= 0:
        raise IncrementalIngestRejected("tick_size must be a positive decimal")
    try:
        bars = read_daily_csv(csv_path)
    except (LocalDailyRejected, OSError) as exc:
        raise IncrementalIngestRejected(str(exc)) from exc
    grouped: dict[str, list[SyntheticBar]] = {}
    for bar in bars:
        if bar.available_at > as_of:
            raise IncrementalIngestRejected(
                f"bar {bar.instrument}@{_day(bar)} is unavailable at cutoff"
            )
        grouped.setdefault(bar.instrument, []).append(bar)

    database_path.parent.mkdir(parents=True, exist_ok=True)
    store = FrozenOHLCVStore(database_path)
    with closing(sqlite3.connect(database_path)) as conn:
        conn.execute(_DAYS_TABLE)
        conn.commit()
        plans: list[
            tuple[
                str,
                dict[str, tuple[str, str]],
                list[tuple[str, str, FrozenOHLCV]],
                int,
            ]
        ] = []
        for instrument in sorted(grouped):
            existing = {
                day: (digest, snapshot_id)
                for day, digest, snapshot_id in conn.execute(
                    "SELECT day, bar_digest, snapshot_id FROM local_ingest_days "
                    "WHERE source_id = ? AND instrument = ?",
                    (source_id, instrument),
                )
            }
            ordered = sorted(grouped[instrument], key=lambda item: item.available_at)
            seen_digests: dict[str, str] = {}
            pending: list[tuple[str, str, FrozenOHLCV]] = []
            skipped = 0
            for bar in ordered:
                day = _day(bar)
                digest = bar_digest(bar)
                if day in seen_digests:
                    if seen_digests[day] != digest:
                        raise IncrementalIngestRejected(
                            f"duplicate bar within CSV: {instrument}@{day}"
                        )
                    skipped += 1
                    continue
                seen_digests[day] = digest
                stored = existing.get(day)
                if stored is not None:
                    if stored[0] != digest:
                        raise IncrementalIngestRejected(
                            f"conflicting revision for {instrument}@{day}: "
                            f"stored {stored[0][:12]} != incoming {digest[:12]}"
                        )
                    skipped += 1
                    continue
                try:
                    snapshot = FrozenOHLCV(1, as_of, as_of, bar, tick_size)
                except ValueError as exc:
                    raise IncrementalIngestRejected(
                        f"cannot freeze {instrument}@{day}: {exc}"
                    ) from exc
                pending.append((day, digest, snapshot))
            plans.append((instrument, existing, pending, skipped))

        for _instrument, _existing, pending, _skipped in plans:
            for _day_text, _digest, snapshot in pending:
                store.save(snapshot)

        records: list[InstrumentIngestResult] = []
        with conn:
            for instrument, existing, pending, skipped in plans:
                for day, digest, snapshot in pending:
                    conn.execute(
                        "INSERT INTO local_ingest_days "
                        "(source_id, instrument, day, bar_digest, snapshot_id) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (source_id, instrument, day, digest, snapshot.snapshot_id),
                    )
                known_days = set(existing) | {day for day, _, _ in pending}
                before = max(existing) if existing else None
                after = max(known_days) if known_days else before
                records.append(
                    InstrumentIngestResult(
                        instrument=instrument,
                        new_days=tuple(day for day, _, _ in pending),
                        snapshot_ids=tuple(snapshot.snapshot_id for _, _, snapshot in pending),
                        skipped_bars=skipped,
                        watermark_before=before,
                        watermark_after=after,
                    )
                )
    return IncrementalIngestResult(source_id=source_id, records=tuple(records))


def render_incremental_result(result: IncrementalIngestResult) -> str:
    lines = [
        (
            f"增量更新：{result.source_id}（新增 {result.new_bar_count} 根，"
            f"跳过 {result.skipped_bar_count} 根）"
        )
    ]
    for record in result.records:
        before = record.watermark_before or "无"
        after = record.watermark_after or "无"
        lines.append(
            f"- {record.instrument}：水位 {before} → {after}，"
            f"新增 {len(record.new_days)} 根，跳过 {record.skipped_bars} 根"
        )
        if record.new_days:
            lines.append(f"  新增交易日：{', '.join(record.new_days)}")
    return "\n".join(lines) + "\n"
