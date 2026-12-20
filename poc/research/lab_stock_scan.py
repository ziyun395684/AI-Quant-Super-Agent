"""Bounded point-in-time stock screening over private synthetic LAB exports."""

import csv
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import DecimalException
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from itertools import pairwise
from pathlib import Path

from poc.data.local_daily import freeze_daily_csv
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.data.synthetic_quality import QualityContext, evaluate_quality
from poc.security.sandbox_artifacts import ArtifactRejected
from poc.security.sandbox_fixture_staging import read_staged_file

_CODE = re.compile(r"[0-9]{6}")


@dataclass(frozen=True, slots=True)
class StockOpportunity:
    symbol: str
    as_of: datetime
    snapshot_refs: tuple[str, ...]
    data_digest: str
    opportunity_id: str
    close_change: Fraction
    volume_change: Fraction
    absolute_return_change: Fraction
    breakout: str
    reason: str
    quality: dict


@dataclass(frozen=True, slots=True)
class StockScan:
    candidates: tuple[StockOpportunity, ...]
    excluded: tuple[tuple[str, str], ...]


def scan_lab_stocks(
    root: Path,
    symbols: tuple[str, ...],
    *,
    sessions: tuple[datetime, ...],
    as_of: datetime,
    store: FrozenOHLCVStore,
    backup_root: Path | None = None,
    top_k: int = 3,
    max_sessions: int = 3,
) -> StockScan:
    """Use only the host's symbol allowlist and explicitly supplied close times."""
    if type(max_sessions) is not int or not 3 <= max_sessions <= 24:
        raise ValueError("invalid LAB window limit")
    if type(top_k) is not int or not 1 <= top_k <= 16:
        raise ValueError("LAB candidate limit must be 1–16")
    if (
        type(symbols) is not tuple
        or not 1 <= len(symbols) <= 16
        or any(not isinstance(code, str) or _CODE.fullmatch(code) is None for code in symbols)
        or len(set(symbols)) != len(symbols)
    ):
        raise ValueError("LAB stock allowlist must have 1–16 unique six-digit codes")
    if (
        not isinstance(as_of, datetime)
        or as_of.utcoffset() is None
        or type(sessions) is not tuple
        or not 3 <= len(sessions) <= max_sessions
        or any(not isinstance(day, datetime) or day.utcoffset() is None for day in sessions)
        or any(a >= b for a, b in pairwise(sessions))
        or sessions[-1] > as_of
    ):
        raise ValueError("LAB requires three ordered, timezone-aware sessions at or before cutoff")
    # ponytail: a trusted host stages a private static directory; not a hostile shared mount.
    roots = (root,) if backup_root is None else (root, backup_root)
    if any(
        not folder.is_dir() or folder.resolve(strict=True) != folder.absolute() for folder in roots
    ):
        raise ValueError("LAB source root must be a private directory without aliases")
    if backup_root is not None and root.samefile(backup_root):
        raise ValueError("LAB source roots must be distinct")
    as_of = as_of.astimezone(UTC)
    candidates: list[StockOpportunity] = []
    excluded: list[tuple[str, str]] = []
    for symbol in sorted(symbols):
        failures = {}
        batches = {}
        for source, folder in zip(("PRIMARY", "BACKUP"), roots, strict=False):
            try:
                raw = read_staged_file(folder / f"{symbol}.csv", 1024 * 1024)
                snapshots = freeze_daily_csv(
                    StringIO(raw.decode("utf-8-sig"), newline=""), as_of=as_of
                )
                if any(item.bar.instrument != f"SYN_{symbol}" for item in snapshots):
                    raise ValueError("symbol mismatch")
                window = {item.bar.event_time: item for item in snapshots}
                if any(session not in window for session in sessions):
                    failures[source] = "MISSING_SESSION"
                    continue
                selected = tuple(window[session] for session in sessions)
                if any(item.bar.volume_lots == 0 for item in selected):
                    failures[source] = "ZERO_VOLUME"
                    continue
                batches[source] = selected
            except FileNotFoundError:
                failures[source] = "MISSING_FILE"
            except (ArtifactRejected, OSError, ValueError, DecimalException, csv.Error):
                failures[source] = "INVALID_DATA"
        if not batches:
            excluded.append((symbol, failures["PRIMARY"]))
            continue
        if len(batches) == 2 and batches["PRIMARY"] != batches["BACKUP"]:
            excluded.append((symbol, "SOURCE_CONFLICT"))
            continue
        source, frozen = next(iter(batches.items()))
        selected = tuple(snapshot.bar for snapshot in frozen)
        lineage = sha256("".join(snapshot.snapshot_id for snapshot in frozen).encode()).hexdigest()
        report = evaluate_quality(
            frozen,
            QualityContext(sessions, as_of, source, True, lineage, timedelta(0)),
            batch_id=f"LAB-{symbol}-{source}",
        )
        if report.disposition == "QUARANTINED":
            excluded.append((symbol, "QUALITY_QUARANTINED"))
            continue
        quality = {
            "source": source,
            "source_failures": failures,
            "cross_checked": len(batches) == 2,
            "batch_digest": report.batch_digest,
            "score": str(report.score),
            "disposition": report.disposition,
            "report_version": report.report_version,
        }
        # Store errors must propagate: no candidate can reference an unwritten snapshot.
        refs = tuple(store.save(snapshot) for snapshot in frozen)
        digest = sha256(":".join(refs).encode()).hexdigest()
        first, middle, last = selected[0], selected[-2], selected[-1]
        a, b, c = (Fraction(bar.close) for bar in (first, middle, last))
        move = c / a - 1
        absolute_return_change = abs(c / b - 1) - abs(b / a - 1)
        breakout = (
            "ABOVE"
            if last.close > max(bar.high for bar in selected[:-1])
            else "BELOW"
            if last.close < min(bar.low for bar in selected[:-1])
            else "WITHIN"
        )
        volume = Fraction(last.volume_lots, first.volume_lots) - 1
        reason = "CLOSE_RISE" if move > 0 else "CLOSE_FALL" if move < 0 else "CLOSE_FLAT"
        opportunity_id = sha256(f"lab-stock-scan-v1:{symbol}:{digest}".encode()).hexdigest()
        candidates.append(
            StockOpportunity(
                symbol,
                as_of,
                refs,
                digest,
                opportunity_id,
                move,
                volume,
                absolute_return_change,
                breakout,
                reason,
                quality,
            )
        )
    return StockScan(
        tuple(sorted(candidates, key=lambda c: (-abs(c.close_change), c.symbol))[:top_k]),
        tuple(excluded),
    )
