"""Bounded point-in-time stock screening over private synthetic LAB exports."""

import csv
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, DecimalException
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from itertools import pairwise
from pathlib import Path
from statistics import median

from poc.data.local_daily import freeze_daily_csv
from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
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
    screening: dict | None = None


def _validate_window(symbols, sessions, as_of, top_k, max_sessions):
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
    stratified: bool = False,
) -> StockScan:
    """Use only the host's symbol allowlist and explicitly supplied close times."""
    _validate_window(symbols, sessions, as_of, top_k, max_sessions)
    if type(stratified) is not bool:
        raise ValueError("expected a boolean stratification flag")
    if store is None:
        raise ValueError("live scanning requires a snapshot store")
    # ponytail: a trusted host stages a private static directory; not a hostile shared mount.
    roots = (root,) if backup_root is None else (root, backup_root)
    if any(
        not folder.is_dir() or folder.resolve(strict=True) != folder.absolute() for folder in roots
    ):
        raise ValueError("LAB source root must be a private directory without aliases")
    if backup_root is not None and root.samefile(backup_root):
        raise ValueError("LAB source roots must be distinct")
    as_of = as_of.astimezone(UTC)
    inputs = {
        symbol: {
            source: _read_window(folder, symbol, sessions, as_of)
            for source, folder in zip(("PRIMARY", "BACKUP"), roots, strict=False)
        }
        for symbol in sorted(symbols)
    }
    return _evaluate(inputs, sessions, as_of, top_k, stratified, store)


def _read_window(folder, symbol, sessions, as_of):
    try:
        raw = read_staged_file(folder / f"{symbol}.csv", 1024 * 1024)
        snapshots = freeze_daily_csv(StringIO(raw.decode("utf-8-sig"), newline=""), as_of=as_of)
        if any(item.bar.instrument != f"SYN_{symbol}" for item in snapshots):
            raise ValueError("symbol mismatch")
        window = {item.bar.event_time: item for item in snapshots}
        return tuple(window.get(session) for session in sessions)
    except FileNotFoundError:
        return "MISSING_FILE"
    except (ArtifactRejected, OSError, ValueError, DecimalException, csv.Error):
        return "INVALID_DATA"


def _evaluate(inputs, sessions, as_of, top_k, stratified, store):
    """Use identical source resolution, quality and ranking for live and frozen scans."""
    candidates: list[StockOpportunity] = []
    excluded: list[tuple[str, str]] = []
    accepted = {}
    for symbol in sorted(inputs):
        failures = {}
        batches = {}
        for source in ("PRIMARY", "BACKUP"):
            if source not in inputs[symbol]:
                continue
            rows = inputs[symbol][source]
            if isinstance(rows, str):
                failures[source] = rows
            elif None in rows:
                failures[source] = "MISSING_SESSION"
            elif any(item.bar.volume_lots == 0 for item in rows):
                failures[source] = "ZERO_VOLUME"
            else:
                batches[source] = rows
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
        refs = tuple(store.save(x) if store is not None else x.snapshot_id for x in frozen)
        if stratified:
            accepted[symbol] = frozen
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
    ranked = sorted(candidates, key=lambda c: (-abs(c.close_change), c.symbol))
    if not stratified:
        return StockScan(tuple(ranked[:top_k]), tuple(excluded))
    return _stratify(inputs, sessions, as_of, top_k, ranked, accepted, excluded)


_PERIOD = 5
_DEFINITIONS = {
    "trend": "sign of last close / first close - 1",
    "volatility": (
        "mean absolute consecutive close change / first close. HIGH above pool median, FLAT at zero"
    ),
    "liquidity": "mean daily volume in lots",
    "relative_strength": "window return minus median return of eligible peers",
    "divergence": "opposing signs of window close and volume changes",
    "market_state": "eligible pool advance/decline breadth and individual trend",
    "periods": "non-overlapping five-session OHLCV blocks from first authorized session",
    "selection": (
        "least represented joint stratum then marginal coverage, ties by absolute return "
        "then symbol. Retain rank if all fit"
    ),
}


def _closed_periods(frozen):
    """The supplied trading calendar defines the anchor and each required close."""
    periods = []
    for offset in range(0, len(frozen) - _PERIOD + 1, _PERIOD):
        block = frozen[offset : offset + _PERIOD]
        bars = [x.bar for x in block]
        periods.append(
            {
                "start": bars[0].event_time.isoformat(),
                "end": bars[-1].event_time.isoformat(),
                "visible_at": max(x.ingested_at for x in block).isoformat(),
                "open": str(bars[0].open),
                "high": str(max(b.high for b in bars)),
                "low": str(min(b.low for b in bars)),
                "close": str(bars[-1].close),
                "volume_lots": sum(b.volume_lots for b in bars),
                "snapshot_refs": [x.snapshot_id for x in block],
            }
        )
    if not periods:
        return periods, "INSUFFICIENT_HISTORY"
    return periods, "UNCLOSED_PERIOD" if len(frozen) % _PERIOD else None


def _mean_move(frozen):
    closes = [Fraction(x.bar.close) for x in frozen]
    return sum(abs(b - a) for a, b in pairwise(closes)) / ((len(closes) - 1) * closes[0])


def _facts(item, frozen, peers, breadth, move, middle):
    reasons = {}
    trend = {"CLOSE_RISE": "UP", "CLOSE_FALL": "DOWN", "CLOSE_FLAT": "FLAT"}[item.reason]
    volatility = "FLAT" if move == 0 else "HIGH" if move > middle else "LOW"
    if not move:
        reasons["volatility"] = "CONSTANT_CLOSE"
    if not item.close_change:
        reasons["trend"] = "UNCHANGED_CLOSE"
    if peers:
        relative = str(item.close_change - median(peers))
        state = f"{breadth}_{trend}"
    else:
        relative = state = "UNKNOWN"
        reasons.update(relative_strength="NO_PEERS", market_state="NO_PEERS")
    divergence = "NO_SIGNAL"
    if item.close_change * item.volume_change < 0:
        divergence = "PRICE_UP_VOLUME_DOWN" if item.close_change > 0 else "PRICE_DOWN_VOLUME_UP"
    else:
        reasons["divergence"] = "NO_OPPOSITE_MOVES"
    periods, period_reason = _closed_periods(frozen)
    return {
        "features": {
            "trend": trend,
            "volatility": volatility,
            "liquidity": str(Fraction(sum(x.bar.volume_lots for x in frozen), len(frozen))),
            "relative_strength": relative,
            "divergence": divergence,
            "market_state": state,
        },
        "reasons": reasons,
        "stratum": f"{volatility}:{state}",
        "data_digest": item.data_digest,
        "mean_absolute_move": str(move),
        "close_change": str(item.close_change),
        "volume_change": str(item.volume_change),
        "snapshot_refs": list(item.snapshot_refs),
        "quality": item.quality,
        "periods": periods,
        "period_reason": period_reason,
    }


def _sample(ranked, facts, top_k):
    if len(ranked) <= top_k:
        return tuple(ranked)
    counts, volatility, market = Counter(), Counter(), Counter()
    remaining = ranked.copy()
    selected = []

    def priority(item):
        row = facts[item.symbol]
        values = row["features"]
        marginal_count = volatility[values["volatility"]] + market[values["market_state"]]
        return counts[row["stratum"]], marginal_count

    while len(selected) < top_k:
        item = min(remaining, key=priority)
        remaining.remove(item)
        selected.append(item)
        row = facts[item.symbol]
        counts[row["stratum"]] += 1
        volatility[row["features"]["volatility"]] += 1
        market[row["features"]["market_state"]] += 1
    return tuple(selected)


def _stratify(inputs, sessions, as_of, top_k, ranked, accepted, excluded):
    moves = {key: _mean_move(batch) for key, batch in accepted.items()}
    middle = median(moves.values()) if moves else None
    net = sum((item.close_change > 0) - (item.close_change < 0) for item in ranked)
    breadth = "ADVANCE" if net > 0 else "DECLINE" if net < 0 else "BALANCED"
    evidence = {
        symbol: {
            source: rows
            if isinstance(rows, str)
            else [x.manifest().decode("ascii") if x is not None else None for x in rows]
            for source, rows in sources.items()
        }
        for symbol, sources in inputs.items()
    }
    facts = {}
    for item in ranked:
        symbol = item.symbol
        peers = [x.close_change for x in ranked if x.symbol != symbol]
        row = _facts(item, accepted[symbol], peers, breadth, moves[symbol], middle)
        row["manifests"] = evidence[symbol][item.quality["source"]]
        facts[symbol] = row
    selected = _sample(ranked, facts, top_k)
    names = [c.symbol for c in selected]
    strata = {}
    for symbol, row in facts.items():
        chosen = symbol in names
        row["reason"] = "SELECTED" if chosen else "STRATUM_LIMIT"
        counts = strata.setdefault(row["stratum"], {"eligible_count": 0, "selected_count": 0})
        counts["eligible_count"] += 1
        counts["selected_count"] += int(chosen)
    for symbol, reason in excluded:
        facts[symbol] = {"reason": reason, "periods": [], "period_reason": reason}
    return StockScan(
        selected,
        tuple(excluded),
        {
            "schema": "StockScreening.v1",
            "pool": sorted(inputs),
            "top_k": top_k,
            "as_of": as_of.isoformat(),
            "sessions": [d.astimezone(UTC).isoformat() for d in sessions],
            "definitions": _DEFINITIONS.copy(),
            "inputs": evidence,
            "symbols": facts,
            "coverage": {
                "pool_count": len(inputs),
                "eligible_count": len(ranked),
                "selected_count": len(selected),
                "unselected_count": len(ranked) - len(selected),
                "excluded_count": len(excluded),
                "strata": strata,
            },
            "excluded": dict(excluded),
            "selected": names,
        },
    )


def _decode_source(rows, symbol, sessions, as_of):
    if isinstance(rows, str) and rows in ("MISSING_FILE", "INVALID_DATA"):
        return rows
    if not isinstance(rows, list) or len(rows) != len(sessions):
        raise ValueError("invalid frozen scan source")
    items = []
    for raw, day in zip(rows, sessions, strict=True):
        if raw is None:
            items.append(None)
            continue
        item = FrozenOHLCV.decode(raw.encode("ascii"))
        if (
            item.bar.instrument != f"SYN_{symbol}"
            or item.as_of != as_of
            or item.bar.event_time != day
            or item.bar.available_at != day
            or item.dataset_version > 2**31 - 1
            or item.tick_size != Decimal("0.01")
        ):
            raise ValueError("invalid frozen daily observation")
        items.append(item)
    return tuple(items)


def verify_screening(
    screening: dict, *, sessions: tuple[datetime, ...], as_of: datetime, top_k: int
) -> StockScan:
    """Recompute from canonical point-in-time manifests, without any store or CSV access."""
    try:
        symbols = tuple(screening["pool"])
        _validate_window(symbols, sessions, as_of, top_k, 24)
        source_names = set(screening["inputs"][symbols[0]])
        if source_names not in ({"PRIMARY"}, {"PRIMARY", "BACKUP"}):
            raise ValueError("unknown frozen source")
        inputs = {}
        for symbol in symbols:
            sources = screening["inputs"][symbol]
            if set(sources) != source_names:
                raise ValueError("inconsistent frozen source scope")
            inputs[symbol] = {
                source: _decode_source(rows, symbol, sessions, as_of)
                for source, rows in sources.items()
            }
        result = _evaluate(inputs, sessions, as_of.astimezone(UTC), top_k, True, None)
        # Strict JSON comparison also rejects integer-to-boolean/float substitution.
        if json.dumps(screening, sort_keys=True, allow_nan=False) != json.dumps(
            result.screening, sort_keys=True, allow_nan=False
        ):
            raise ValueError("frozen screening mismatch")
        return result
    except (
        KeyError,
        AttributeError,
        TypeError,
        OverflowError,
        DecimalException,
        RecursionError,
    ) as exc:
        raise ValueError("invalid frozen screening") from exc
