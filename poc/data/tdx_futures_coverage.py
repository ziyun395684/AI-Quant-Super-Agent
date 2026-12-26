"""Local, read-only TDX coverage. A daily file cannot certify a trading contract.

Only the caller's authorized directory may be inspected. The resulting matrix
contains local identifiers and date ranges and must stay in ignored storage.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from poc.data.tdx_futures_daily import (
    EXCHANGES,
    TDX_FUTURES_DAILY_FORMAT,
    TdxFuturesRejected,
    _decode_tdx_futures_day,
    split_tdx_contract_name,
)

# These require independent, dated evidence. No .day column supplies them.
_UNVERIFIED = (
    "expiry_chain",
    "sessions",
    "night_assignment",
    "settlement",
    "roll",
    "multiplier",
    "tick",
    "margin",
    "fees",
    "trading_limits",
    "effective_dates",
)
_DAY = timedelta(days=1)


def _kind(symbol: str) -> str:
    if "-" in symbol:
        return "compound"
    if re.fullmatch(r"[A-Z]+L9", symbol):
        return "main_continuous"
    if re.fullmatch(r"[A-Z]+L8", symbol):
        return "index_like"
    if re.fullmatch(r"[A-Z]+L[0-9]", symbol):
        return "other_continuous_like"
    if re.fullmatch(r"[A-Z]+[0-9]{4}", symbol) and 1 <= int(symbol[-2:]) <= 12:
        return "expiry_candidate"
    return "ambiguous"


def _ranges(days: list[date]) -> list[list[str]]:
    """Inclusive runs of observed civil dates. No inference about exchange sessions."""
    intervals = []
    previous = None
    for day in days:
        if previous is None or day - previous != _DAY:
            intervals.append([day.isoformat(), day.isoformat()])
        else:
            intervals[-1][1] = day.isoformat()
        previous = day
    return intervals


def _reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_nlink, info.st_size, info.st_mtime_ns


def _inventory(root: Path) -> dict[str, tuple[int, ...]]:
    if ".." in root.parts:
        raise TdxFuturesRejected("invalid source boundary")
    for parent in (*reversed(root.parents), root):
        info = parent.lstat()
        if _reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise TdxFuturesRejected("invalid directory boundary")
    files = {}
    for path in sorted(root.iterdir()):
        if path.suffix.lower() != ".day":
            continue
        info = path.lstat()
        if _reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise TdxFuturesRejected("invalid file boundary")
        files[path.name] = _identity(info)
    return files


def _read(path: Path, key: tuple[int, ...]) -> bytes:
    with path.open("rb") as handle:
        if _identity(os.fstat(handle.fileno())) != key:
            raise TdxFuturesRejected("source changed before read")
        raw = handle.read()
        if len(raw) != key[3] or _identity(os.fstat(handle.fileno())) != key:
            raise TdxFuturesRejected("source changed during read")
        return raw


def inspect_tdx_futures(directory: Path) -> dict:
    """Verify inventory and file contents across the scan, without exporting any bars."""
    try:
        return _inspect(directory.absolute())
    except OSError as exc:
        raise TdxFuturesRejected("source unavailable or changed") from exc


def _inspect(root: Path) -> dict:
    snapshot = _inventory(root)
    files = {}
    candidates = {}
    by_market = defaultdict(set)
    for name, key in snapshot.items():
        try:
            market, symbol = split_tdx_contract_name(name)
        except TdxFuturesRejected:
            files[name] = {"reject": "invalid_name"}
            continue
        if market not in EXCHANGES:
            files[name] = {"reject": "unsupported_market"}
            continue
        raw = _read(root / name, key)
        kind = _kind(symbol)
        row = files[name] = {
            "market": market,
            "exchange": EXCHANGES[market],
            "kind": kind,
            "sha256": sha256(raw).hexdigest(),
            "bytes": len(raw),
            "mtime_ns": key[-1],
        }
        try:
            series = _decode_tdx_futures_day(root / name, raw, market, symbol, EXCHANGES[market])
        except TdxFuturesRejected:
            row["reject"] = "invalid_data"
            continue
        days = [bar.trading_day for bar in series.bars]
        absent = [bar.trading_day for bar in series.bars if bar.settlement is None]
        row.update(
            first=days[0].isoformat(),
            last=days[-1].isoformat(),
            observations=len(days),
            dates=_ranges(days),
            trailing_absent=_ranges(absent),
            absent_count=len(absent),
            calendar_gaps=[
                [(left + _DAY).isoformat(), (right - _DAY).isoformat()]
                for left, right in pairwise(days)
                if right - left > _DAY
            ],
        )
        if kind == "expiry_candidate":
            candidates[name] = days
            by_market[market].update(days)
            row["reject"] = "unverified_contract_and_rules"
        else:
            row["reject"] = kind

    if snapshot != _inventory(root):
        raise TdxFuturesRejected("directory changed during scan")
    for name, row in files.items():
        if (
            "sha256" in row
            and sha256(_read(root / name, snapshot[name])).hexdigest() != row["sha256"]
        ):
            raise TdxFuturesRejected("content changed during scan")
    if snapshot != _inventory(root):
        raise TdxFuturesRejected("directory changed during verification")

    for name, days in candidates.items():
        peers = by_market[files[name]["market"]].difference(days)
        files[name]["peer_only"] = _ranges(sorted(d for d in peers if days[0] < d < days[-1]))
    version = [(name, row.get("sha256")) for name, row in files.items()]
    return {
        "format": TDX_FUTURES_DAILY_FORMAT,
        "source_digest": sha256(json.dumps(version, sort_keys=True).encode()).hexdigest(),
        "files": files,
        "expiry_candidates": len(candidates),
        "observed_by_market": {m: _ranges(sorted(ds)) for m, ds in by_market.items()},
        "rejections": dict(Counter(item["reject"] for item in files.values())),
        "unverified": list(_UNVERIFIED),
        "tradable": [],
        "historical_ledger": "NOT_RUN",
        "blocker": "B12",
    }
