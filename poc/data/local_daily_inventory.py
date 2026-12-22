"""Read-only inventory and fixed-baseline ledger for the local Tencent daily CSV root.

HOST task T16.  Only root-level six-digit-code CSV files are market data; reference
tables (coverage/universe/calib_q/failure lists) and other CSV names are rejected with
an explicit reason.  Files are never modified, downloaded or uploaded.  Real historical
prices are separated from synthetic execution rules; model source is NONE and formal
qualification stays EXPLORATORY while B05 is open.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from itertools import pairwise
from pathlib import Path

from poc.data.local_daily import LocalDailyRejected, read_daily_csv

INVENTORY_FORMAT = "aqs-local-daily-inventory-v1"
LEDGER_FORMAT = "aqs-local-daily-baseline-ledger-v1"
DEFAULT_SOURCE_ID = "TENCENT_DAILY_CSV"
DEFAULT_AUTHORIZATION_SCOPE = "USER_AUTHORIZED_LOCAL_DEVELOPMENT_READ_ONLY"
MIN_WINDOW_SESSIONS = 60
BASELINE_ID = "PRE_REGISTERED_EQUAL_WEIGHT_BUY_AND_HOLD_V2"
BASELINE_VERSION = "v2"
SPLIT_RULE_ID = "GLOBAL_COMMON_CALENDAR_HALF_SPLIT_V2"
INITIAL_CASH = Decimal("1000000.00")
COMMISSION_RATE = Decimal("0.0001")
MIN_COMMISSION = Decimal("5.00")
LOT_SIZE = 100

_SIX_DIGIT = re.compile(r"^\d{6}\.csv$")
_SOURCE_ID = re.compile(r"[A-Za-z0-9._-]{1,48}")
_NON_MARKET = {
    "coverage.csv": "NON_MARKET_REFERENCE:coverage",
    "universe.csv": "NON_MARKET_REFERENCE:universe",
    "calib_q.csv": "NON_MARKET_CALIBRATION_RESULT:calib_q",
    "fetch_failed.csv": "NON_MARKET_FAILURE_LIST:fetch_failed",
}


class LocalDailyInventoryRejected(ValueError):
    """The local source configuration or directory cannot be inventoried safely."""


@dataclass(frozen=True, slots=True)
class LocalDailySourceConfig:
    """Local source identity bound to an already-authorized read-only directory."""

    source_id: str = DEFAULT_SOURCE_ID
    data_root: Path = Path(".")
    provider: str = "TENCENT"
    authorization_scope: str = DEFAULT_AUTHORIZATION_SCOPE

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_root", Path(self.data_root))
        if _SOURCE_ID.fullmatch(self.source_id) is None:
            raise LocalDailyInventoryRejected("source_id must match [A-Za-z0-9._-]{1,48}")
        for label in ("provider", "authorization_scope"):
            value = getattr(self, label)
            if not isinstance(value, str) or not value.strip() or len(value) > 96:
                raise LocalDailyInventoryRejected(f"{label} must be 1..96 characters")
            if "\x00" in value:
                raise LocalDailyInventoryRejected(f"{label} must not contain NUL bytes")


def local_daily_labels(config: LocalDailySourceConfig) -> dict[str, object]:
    """Separation labels; B05 stays open so no research-level qualification is emitted."""
    return {
        "real_historical_data": True,
        "synthetic_execution_rules": True,
        "data_kind": "REAL_HISTORICAL",
        "execution_rules": "SYNTHETIC",
        "authorization_scope": config.authorization_scope,
        "model_source": "NONE",
        "qualification": "EXPLORATORY",
        "formal_use_allowed": False,
        "research_eligible": False,
        "b05_status": "OPEN",
        "b05_satisfied": False,
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record(path: Path, *, status: str, reason: str | None, **fields: object) -> dict[str, object]:
    return {
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": _sha256(path),
        "code": None,
        "rows": 0,
        "first_date": None,
        "last_date": None,
        "status": status,
        "reason": reason,
        **fields,
    }


def _inspect_csv(path: Path) -> dict[str, object]:
    if _SIX_DIGIT.fullmatch(path.name) is None:
        reason = _NON_MARKET.get(path.name, "FILENAME_NOT_SIX_DIGIT_CODE")
        return _record(path, status="REJECTED", reason=reason)
    code = path.stem
    try:
        bars = read_daily_csv(path)
    except LocalDailyRejected as exc:
        return _record(path, status="REJECTED", reason=f"PARSE_REJECTED:{exc}", code=code)
    if len({bar.instrument for bar in bars}) != 1 or bars[0].instrument != f"SYN_{code}":
        return _record(path, status="REJECTED", reason="CODE_DOES_NOT_MATCH_FILENAME", code=code)
    days = [bar.available_at.date() for bar in bars]
    if any(previous >= current for previous, current in pairwise(days)):
        return _record(path, status="REJECTED", reason="DATES_NOT_STRICTLY_INCREASING", code=code)
    return _record(
        path,
        status="ACCEPTED",
        reason=None,
        code=code,
        rows=len(bars),
        first_date=days[0].isoformat(),
        last_date=days[-1].isoformat(),
    )


def inventory_local_daily(config: LocalDailySourceConfig) -> dict[str, object]:
    """Inventory root-level CSV files without recursion, pkl reads or file changes."""
    root = config.data_root
    if not root.is_dir():
        raise LocalDailyInventoryRejected(f"data root is not a directory: {root}")
    csv_files = sorted(
        (path for path in root.iterdir() if path.is_file() and path.suffix.lower() == ".csv"),
        key=lambda path: path.name,
    )
    files = [_inspect_csv(path) for path in csv_files]
    accepted = [item for item in files if item["status"] == "ACCEPTED"]
    rejected = [item for item in files if item["status"] == "REJECTED"]
    valid_symbols = sorted(str(item["code"]) for item in accepted)
    version_payload = "\n".join(
        f"{item['name']}:{item['sha256']}"
        for item in sorted(files, key=lambda x: str(x["name"]))
        if item["status"] == "ACCEPTED"
    )
    aggregate = hashlib.sha256(version_payload.encode("utf-8")).hexdigest()
    first_dates = [str(item["first_date"]) for item in accepted]
    last_dates = [str(item["last_date"]) for item in accepted]
    return {
        "format": INVENTORY_FORMAT,
        "task_id": "T16",
        "source": {
            "source_id": config.source_id,
            "provider": config.provider,
            "data_root": str(root),
            "discovery": "ROOT_LEVEL_CSV_ONLY_NO_RECURSION_NO_PKL",
        },
        "counts": {
            "root_csv_files": len(files),
            "accepted_files": len(accepted),
            "accepted_symbols": len(valid_symbols),
            "rejected_files": len(rejected),
        },
        "valid_symbols": valid_symbols,
        "files": files,
        "rejected": [
            {
                "name": item["name"],
                "reason": item["reason"],
                "bytes": item["bytes"],
                "sha256": item["sha256"],
            }
            for item in rejected
        ],
        "coverage": {
            "first_date": min(first_dates) if first_dates else None,
            "last_date": max(last_dates) if last_dates else None,
            "per_symbol": {
                str(item["code"]): {
                    "rows": item["rows"],
                    "first_date": item["first_date"],
                    "last_date": item["last_date"],
                }
                for item in accepted
            },
        },
        "snapshot": {
            "format": "aqs-local-daily-snapshot-v1",
            "version": f"sha256:{aggregate}",
            "accepted_files": len(accepted),
            "accepted_bytes": sum(int(item["bytes"]) for item in accepted),
            "digest_scope": "sorted accepted root CSV name:sha256",
        },
        "pit": {
            "strict_pit": False,
            "availability_assumption": (
                "Historical CSV has no publication timestamp; each bar is assumed available "
                "at 15:00 Asia/Shanghai on its trading date (close)."
            ),
            "limitations": [
                "Source CSV carries no publication/ingest time; PIT availability is an assumption, not a strict reconstruction.",
                "Current universe/listing status cannot reconstruct historical constituents or delistings.",
                "Export snapshot time and vendor revision history are unknown.",
            ],
        },
        "labels": local_daily_labels(config),
    }


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _fee(notional: Decimal) -> Decimal:
    return max(MIN_COMMISSION, _money(notional * COMMISSION_RATE))


def _buy(allocation: Decimal, price: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    if allocation <= 0 or price <= 0:
        return Decimal(0), Decimal(0), Decimal(0)
    lots = int((allocation / (price * LOT_SIZE)).to_integral_value(rounding=ROUND_DOWN))
    while lots > 0:
        units = Decimal(lots * LOT_SIZE)
        notional = price * units
        fee = _fee(notional)
        if notional + fee <= allocation:
            return units, notional, fee
        lots -= 1
    return Decimal(0), Decimal(0), Decimal(0)


def _window_ledger(bars_by_code: dict[str, tuple], *, initial_cash: Decimal) -> dict[str, object]:
    pool_size = Decimal(len(bars_by_code))
    allocation = _money(initial_cash / pool_size)
    unallocated = initial_cash - allocation * pool_size
    trades = []
    final_cash_total = Decimal(0)
    total_fees = Decimal(0)
    for code in sorted(bars_by_code):
        bars = bars_by_code[code]
        entry_bar, exit_bar = bars[1], bars[-1]
        entry_price, exit_price = entry_bar.close, exit_bar.close
        units, entry_notional, buy_fee = _buy(allocation, entry_price)
        proceeds = exit_price * units
        sell_fee = _fee(proceeds) if units > 0 else Decimal(0)
        final_cash = allocation - entry_notional - buy_fee + proceeds - sell_fee
        status = "FILLED" if units > 0 else "SKIPPED_INSUFFICIENT_ALLOCATION"
        trades.append(
            {
                "code": code,
                "instrument": entry_bar.instrument,
                "status": status,
                "entry_date": entry_bar.available_at.date().isoformat(),
                "exit_date": exit_bar.available_at.date().isoformat(),
                "entry_close": str(entry_price),
                "exit_close": str(exit_price),
                "units": str(units),
                "allocation": str(allocation),
                "entry_notional": str(_money(entry_notional)),
                "buy_fee": str(_money(buy_fee)),
                "sell_fee": str(_money(sell_fee)),
                "final_cash": str(_money(final_cash)),
                "pnl": str(_money(final_cash - allocation)),
            }
        )
        final_cash_total += final_cash
        total_fees += buy_fee + sell_fee
    final_equity = _money(final_cash_total + unallocated)
    return {
        "initial_cash": str(initial_cash),
        "allocation_per_symbol": str(allocation),
        "unallocated_cash": str(_money(unallocated)),
        "final_equity": str(final_equity),
        "total_return": str(
            ((final_equity / initial_cash) - Decimal(1)).quantize(Decimal("0.000001"))
        ),
        "total_fees": str(_money(total_fees)),
        "trade_count": len(trades),
        "trades": trades,
    }


def _baseline_rule(min_window_sessions: int) -> dict[str, object]:
    return {
        "id": BASELINE_ID,
        "version": BASELINE_VERSION,
        "split_rule": SPLIT_RULE_ID,
        "candidate_pool": "ALL_ACCEPTED_ROOT_SIX_DIGIT_CSV_SORTED_BY_CODE",
        "selection": "NONE; no performance-based screening",
        "split": (
            "global common-calendar half split: sort the intersection of all accepted "
            "symbols' trading dates; first floor(m/2) common sessions are train and "
            "the remaining common sessions are validation; train dates < split_date "
            "and validation dates >= split_date; globally disjoint"
        ),
        "entry": "second session close of window (next close after first session signal)",
        "exit": "last session close of window",
        "execution_model": "SYNTHETIC_NEXT_CLOSE",
        "commission": "max(5.00 CNY, notional * 0.0001) per side, rounded half-up to cents",
        "lot_size": LOT_SIZE,
        "initial_cash_per_window_cny": str(INITIAL_CASH),
        "min_window_sessions": min_window_sessions,
    }


def _window_descriptor(
    parts: dict[str, tuple],
    minimum: int,
    *,
    side: str,
    split_date: str | None,
    common_sessions: int,
) -> dict[str, object]:
    symbols = {}
    for code, bars in sorted(parts.items()):
        symbols[code] = {
            "sessions": len(bars),
            "first_date": bars[0].available_at.date().isoformat() if bars else None,
            "last_date": bars[-1].available_at.date().isoformat() if bars else None,
        }
    nonempty = [bars for bars in parts.values() if bars]
    if side == "train":
        globally_disjoint = (
            bool(parts)
            and split_date is not None
            and all(
                bool(bars) and bars[-1].available_at.date().isoformat() < split_date
                for bars in parts.values()
            )
        )
    elif side == "validation":
        globally_disjoint = (
            bool(parts)
            and split_date is not None
            and all(
                bool(bars) and bars[0].available_at.date().isoformat() >= split_date
                for bars in parts.values()
            )
        )
    else:
        raise LocalDailyInventoryRejected(f"unknown window side: {side}")
    symbols_sufficient = (
        bool(nonempty)
        and globally_disjoint
        and all(len(bars) >= minimum for bars in parts.values())
    )
    common_sufficient = common_sessions >= minimum
    return {
        "side": side,
        "sufficient": symbols_sufficient and common_sufficient,
        "symbols_sufficient": symbols_sufficient,
        "common_sessions": common_sessions,
        "common_sufficient": common_sufficient,
        "globally_disjoint": globally_disjoint,
        "split_date": split_date,
        "min_window_sessions": minimum,
        "first_date": min(
            str(item["first_date"]) for item in symbols.values() if item["first_date"]
        )
        if nonempty
        else None,
        "last_date": max(str(item["last_date"]) for item in symbols.values() if item["last_date"])
        if nonempty
        else None,
        "symbols": symbols,
    }


def _ledger_digest(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _accepted_inventory_files(report: dict[str, object]) -> dict[str, tuple[str, str]]:
    files = report.get("files")
    if not isinstance(files, list):
        raise LocalDailyInventoryRejected("inventory does not match full data_root scan: files")
    accepted: dict[str, tuple[str, str]] = {}
    for item in files:
        if not isinstance(item, dict):
            raise LocalDailyInventoryRejected("inventory does not match full data_root scan: files")
        if item.get("status") != "ACCEPTED":
            continue
        name, code, digest = item.get("name"), item.get("code"), item.get("sha256")
        if (
            not isinstance(name, str)
            or not isinstance(code, str)
            or not isinstance(digest, str)
            or name in accepted
        ):
            raise LocalDailyInventoryRejected(
                "inventory does not match full data_root scan: accepted files and hashes"
            )
        accepted[name] = (code, digest)
    return accepted


def _require_inventory_matches_full_scan(
    report: dict[str, object], full_report: dict[str, object]
) -> None:
    prefix = "inventory does not match full data_root scan: "
    if not isinstance(report, dict) or report.get("format") != INVENTORY_FORMAT:
        raise LocalDailyInventoryRejected(prefix + "format")
    if report.get("snapshot") != full_report["snapshot"]:
        raise LocalDailyInventoryRejected(prefix + "snapshot")
    symbols = report.get("valid_symbols")
    full_symbols = full_report["valid_symbols"]
    if (
        not isinstance(symbols, list)
        or not all(isinstance(symbol, str) for symbol in symbols)
        or sorted(symbols) != full_symbols
    ):
        raise LocalDailyInventoryRejected(prefix + "accepted symbol set")
    if _accepted_inventory_files(report) != _accepted_inventory_files(full_report):
        raise LocalDailyInventoryRejected(prefix + "accepted files and hashes")


def run_local_baseline(
    config: LocalDailySourceConfig,
    *,
    inventory: dict[str, object] | None = None,
    min_window_sessions: int = MIN_WINDOW_SESSIONS,
    initial_cash: Decimal = INITIAL_CASH,
) -> dict[str, object]:
    """Run the pre-registered equal-weight hold baseline on disjoint train/validation windows.

    The accepted pool is always rebuilt from a full root inventory.  A caller-supplied
    inventory is only an assertion that must match that full scan; a subset or altered
    inventory is rejected instead of becoming the candidate pool.
    PASS requires at least two accepted symbols, at least min_window_sessions common
    calendar sessions in each window, and both windows long enough for every accepted
    symbol.  Otherwise the result is WAIT_EXT with no ledger digest; no fake rows or
    substituted data are created.
    """
    if min_window_sessions < 2:
        raise LocalDailyInventoryRejected("min_window_sessions must be at least 2")
    if initial_cash <= 0 or not initial_cash.is_finite():
        raise LocalDailyInventoryRejected("initial_cash must be positive and finite")
    report = inventory_local_daily(config)
    if inventory is not None:
        _require_inventory_matches_full_scan(inventory, report)
    codes = list(report["valid_symbols"])
    record_by_code = {
        str(item["code"]): item for item in report["files"] if item["status"] == "ACCEPTED"
    }
    bars_by_code: dict[str, tuple] = {}
    for code in codes:
        item = record_by_code[code]
        path = config.data_root / str(item["name"])
        if _sha256(path) != item["sha256"]:
            raise LocalDailyInventoryRejected(f"source file changed since inventory: {code}")
        bars_by_code[code] = read_daily_csv(path)
    common_dates = (
        set.intersection(
            *({bar.available_at.date() for bar in bars} for bars in bars_by_code.values())
        )
        if bars_by_code
        else set()
    )
    common_calendar = sorted(common_dates)
    common_sessions = len(common_calendar)
    split_index = common_sessions // 2
    train_common_sessions = split_index
    validation_common_sessions = common_sessions - split_index
    split_day = common_calendar[split_index] if common_calendar else None
    split_date = split_day.isoformat() if split_day is not None else None
    train_parts: dict[str, tuple] = {}
    validation_parts: dict[str, tuple] = {}
    for code, bars in sorted(bars_by_code.items()):
        if split_day is None:
            train_parts[code] = ()
            validation_parts[code] = ()
        else:
            train_parts[code] = tuple(bar for bar in bars if bar.available_at.date() < split_day)
            validation_parts[code] = tuple(
                bar for bar in bars if bar.available_at.date() >= split_day
            )
    train = _window_descriptor(
        train_parts,
        min_window_sessions,
        side="train",
        split_date=split_date,
        common_sessions=train_common_sessions,
    )
    validation = _window_descriptor(
        validation_parts,
        min_window_sessions,
        side="validation",
        split_date=split_date,
        common_sessions=validation_common_sessions,
    )
    windows = {
        "split": "global common-calendar half split; no global overlap",
        "split_rule": SPLIT_RULE_ID,
        "split_date": split_date,
        "common_sessions": common_sessions,
        "train_common_sessions": train_common_sessions,
        "validation_common_sessions": validation_common_sessions,
        "min_window_sessions": min_window_sessions,
        "train": train,
        "validation": validation,
    }
    rule = _baseline_rule(min_window_sessions)
    labels = local_daily_labels(config)
    reasons = []
    if len(codes) < 2:
        reasons.append(f"INSUFFICIENT_POOL:{len(codes)}")
    if not train["symbols_sufficient"]:
        reasons.append("INSUFFICIENT_TRAIN_WINDOW")
    elif not train["common_sufficient"]:
        reasons.append("INSUFFICIENT_COMMON_TRAIN_SESSIONS")
    if not validation["symbols_sufficient"]:
        reasons.append("INSUFFICIENT_VALIDATION_WINDOW")
    elif not validation["common_sufficient"]:
        reasons.append("INSUFFICIENT_COMMON_VALIDATION_SESSIONS")
    result: dict[str, object] = {
        "format": LEDGER_FORMAT,
        "task_id": "T16",
        "source_id": config.source_id,
        "snapshot": report["snapshot"],
        "rule": rule,
        "labels": labels,
        "verdict": "WAIT_EXT" if reasons else "PASS",
        "verdict_reasons": reasons,
        "pool": {
            "candidate_count": len(codes),
            "codes": codes,
            "candidate_pool": rule["candidate_pool"],
        },
        "windows": windows,
        "ledger": None,
        "ledger_digest": None,
        "ledger_digest_scope": (
            "sha256 over canonical JSON (sort_keys, compact) of "
            "format, task_id, source_id, snapshot, rule, labels, pool, windows, ledger"
        ),
    }
    if reasons:
        return result
    ledger = {
        "train": _window_ledger(train_parts, initial_cash=initial_cash),
        "validation": _window_ledger(validation_parts, initial_cash=initial_cash),
    }
    binding = {
        "format": LEDGER_FORMAT,
        "task_id": "T16",
        "source_id": config.source_id,
        "snapshot": report["snapshot"],
        "rule": rule,
        "labels": labels,
        "pool": result["pool"],
        "windows": windows,
        "ledger": ledger,
    }
    result["ledger"] = ledger
    result["ledger_digest"] = _ledger_digest(binding)
    return result
