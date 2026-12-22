"""Point-in-time research universe built from sharded Chinese-column daily CSVs.

Bronze keeps each source shard's digest, Silver normalizes visible rows into day
shards, and Gold holds the frozen snapshot (including explicit per-session states).
This is local synthetic/authorized-development evidence only; it grants no data
license and does not read user market directories on its own.
"""

from __future__ import annotations

import csv
import hashlib
import json
import tracemalloc
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from poc.data.local_daily import (
    SHANGHAI,
    LocalDailyRejected,
    _instrument,
    _price,
    _trading_day,
)
from poc.data.local_market_mapping import MappingRejected, map_field_names, normalize_symbol
from poc.data.research_windows import validate_scan_sessions
from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.replay.synthetic_matching import SyntheticBar

UNIVERSE_FORMAT = "aqs-universe-snapshot-v1"
UNIVERSE_DATASET_VERSION = 1
_TIMEZONE_LABEL = str(SHANGHAI)
_REQUIRED_FIELDS = ("date", "code", "open", "close", "high", "low", "volume")
_OPTIONAL_ALIASES = {
    "dataset_version": ("dataset_version",),
    "known_at": ("known_at",),
    "status": ("status", "上市状态", "状态"),
    "constituent": ("constituent", "成分资格", "是否成分"),
}
_STATUS_ALIASES = {
    "上市": "LISTED",
    "正常": "LISTED",
    "listed": "LISTED",
    "停牌": "SUSPENDED",
    "suspended": "SUSPENDED",
    "退市": "DELISTED",
    "delisted": "DELISTED",
}
_TRUE = frozenset({"1", "true", "yes", "y", "是"})
_FALSE = frozenset({"0", "false", "no", "n", "否"})


class UniverseRejected(ValueError):
    """The supplied shards cannot form a traceable point-in-time universe."""


class _HeaderError(ValueError):
    pass


class _RowRejected(Exception):
    def __init__(self, symbol: str | None, reason: str) -> None:
        super().__init__(reason)
        self.symbol = symbol
        self.reason = reason


def _canonical(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _digest_payload(payload: object) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class UniverseRecord:
    """One visible calendar session for one kept symbol, including state-only rows."""

    session: datetime
    symbol: str
    raw_code: str
    market: str
    timezone: str
    state: str
    constituent: bool
    eligible: bool
    open_price: Decimal | None
    high_price: Decimal | None
    low_price: Decimal | None
    close_price: Decimal | None
    volume_lots: int | None
    dataset_version: int
    known_at: datetime | None
    source_id: str
    source_role: str
    bronze_ref: str | None
    snapshot_ref: str | None
    silver_ref: str | None


@dataclass(frozen=True, slots=True)
class UniverseMember:
    symbol: str
    raw_code: str
    market: str
    timezone: str
    sources: tuple[str, ...]
    source_roles: tuple[str, ...]
    cross_checked: bool
    first_available: datetime
    last_available: datetime
    versions: tuple[int, ...]
    known_times: tuple[datetime, ...]
    eligible_sessions: tuple[datetime, ...]
    constituent_sessions: tuple[datetime, ...]
    bronze_refs: tuple[str, ...]
    silver_ref: str
    gold_ref: str


@dataclass(frozen=True, slots=True)
class UniverseExclusion:
    symbol: str
    reason: str


@dataclass(frozen=True, slots=True)
class UniverseSourceFailure:
    role: str
    source_id: str
    file: str
    reason: str


@dataclass(frozen=True, slots=True)
class UniverseShard:
    name: str
    digest: str


@dataclass(frozen=True, slots=True)
class UniverseScanView:
    sessions: tuple[datetime, ...]
    symbols: tuple[str, ...]
    records: tuple[UniverseRecord, ...]
    digest: str


@dataclass(frozen=True, slots=True)
class UniverseSnapshot:
    format: str
    dataset_version: int
    as_of: datetime
    calendar: tuple[datetime, ...]
    members: tuple[UniverseMember, ...]
    records: tuple[UniverseRecord, ...]
    exclusions: tuple[UniverseExclusion, ...]
    source_failures: tuple[UniverseSourceFailure, ...]
    raw_denominator: int
    duplicate_rows: int
    bronze_refs: tuple[str, ...]
    silver_shards: tuple[UniverseShard, ...]
    pit_digest: str
    gold_ref: str
    first_usable: datetime | None
    last_usable: datetime | None
    peak_memory_bytes: int | None = None

    def scan_view(
        self, sessions: tuple[datetime, ...], symbols: tuple[str, ...]
    ) -> UniverseScanView:
        """Return only the bounded, eligible slice a scan caller is allowed to see."""
        validate_scan_sessions(self.calendar, sessions, as_of=self.as_of)
        if (
            type(symbols) is not tuple
            or not 1 <= len(symbols) <= 16
            or any(not isinstance(symbol, str) for symbol in symbols)
            or len(set(symbols)) != len(symbols)
        ):
            raise ValueError("LAB scan symbols must be 1–16 unique canonical symbols")
        members = {member.symbol: member for member in self.members}
        unknown = sorted(symbol for symbol in symbols if symbol not in members)
        if unknown:
            raise ValueError("unknown scan symbol: " + ", ".join(unknown))
        positions = {day: index for index, day in enumerate(self.calendar)}
        canonical_sessions = tuple(self.calendar[positions[day]] for day in sessions)
        records = {(record.session, record.symbol): record for record in self.records}
        ordered_symbols = tuple(sorted(symbols))
        selected: list[UniverseRecord] = []
        for session in canonical_sessions:
            for symbol in ordered_symbols:
                record = records.get((session, symbol))
                if record is None or not record.eligible:
                    raise ValueError(f"symbol {symbol} is not eligible on {session.date()}")
                selected.append(record)
        payload = {
            "format": self.format,
            "dataset_version": self.dataset_version,
            "sessions": [session.isoformat() for session in canonical_sessions],
            "symbols": list(ordered_symbols),
            "records": [_record_payload(record) for record in selected],
        }
        return UniverseScanView(
            canonical_sessions, ordered_symbols, tuple(selected), _digest_payload(payload)
        )


@dataclass(frozen=True, slots=True)
class _Row:
    symbol: str
    raw_code: str
    market: str
    session: datetime
    state: str
    constituent: bool
    opened: Decimal
    high: Decimal
    low: Decimal
    closed: Decimal
    volume_lots: int
    dataset_version: int
    known_at: datetime
    source_id: str
    source_role: str
    bronze_ref: str
    snapshot_ref: str

    @property
    def content_key(self) -> tuple[object, ...]:
        return (
            self.state,
            self.constituent,
            self.opened,
            self.high,
            self.low,
            self.closed,
            self.volume_lots,
        )

    @property
    def identity(self) -> tuple[object, ...]:
        return (self.known_at, self.raw_code, self.content_key)


@dataclass(slots=True)
class _SourceResult:
    role: str
    source_id: str
    rows: dict[tuple[str, datetime], dict[int, _Row]]
    symbols: set[str]
    invalid_symbols: set[str]
    failures: list[UniverseSourceFailure]
    bronze_refs: list[str]
    duplicates: int
    unattributed: list[UniverseExclusion]


def _cell(row: Mapping[str, str | None], column: str | None) -> str:
    if column is None:
        return ""
    value = row.get(column)
    return value.strip() if isinstance(value, str) else ""


def _optional_columns(header: Sequence[str]) -> dict[str, str]:
    folded: dict[str, str] = {}
    for name in header:
        key = name.strip().casefold()
        if key in folded:
            raise _HeaderError(f"duplicate header column: {name}")
        folded[key] = name
    result: dict[str, str] = {}
    for canonical, aliases in _OPTIONAL_ALIASES.items():
        matches: list[str] = []
        for alias in aliases:
            column = folded.get(alias.casefold())
            if column is not None and column not in matches:
                matches.append(column)
        if len(matches) > 1:
            raise _HeaderError(f"ambiguous columns for {canonical}")
        if matches:
            result[canonical] = matches[0]
    return result


def _parse_row(
    row: Mapping[str, str | None],
    row_number: int,
    *,
    mapping: Mapping[str, str],
    optional: Mapping[str, str],
    source_id: str,
    role: str,
    bronze_ref: str,
    calendar_set: frozenset[datetime] | set[datetime],
    as_of: datetime,
    revisioned: bool,
) -> _Row | None:
    try:
        available = _trading_day(_cell(row, mapping["date"]), row=row_number)
    except LocalDailyRejected as exc:
        raise _RowRejected(None, str(exc)) from exc
    if available > as_of:
        return None
    raw_code = _cell(row, mapping["code"])
    try:
        symbol = normalize_symbol(raw_code)
    except MappingRejected as exc:
        raise _RowRejected(None, "invalid stock code") from exc
    if revisioned:
        try:
            known = datetime.fromisoformat(_cell(row, optional["known_at"]))
        except ValueError as exc:
            raise _RowRejected(symbol, "invalid known_at") from exc
        if known.utcoffset() is None or known < available:
            raise _RowRejected(symbol, "revision knowledge time must be at or after close")
        if known > as_of:
            return None
        try:
            version = int(_cell(row, optional["dataset_version"]))
        except ValueError as exc:
            raise _RowRejected(symbol, "invalid dataset_version") from exc
        if not 1 <= version <= 2**31 - 1:
            raise _RowRejected(symbol, "invalid dataset_version")
    else:
        known, version = available, 1
    if available not in calendar_set:
        raise _RowRejected(symbol, "session outside frozen calendar")
    status_text = _cell(row, optional.get("status"))
    status = _STATUS_ALIASES.get(status_text.casefold()) if status_text else "LISTED"
    if status is None:
        raise _RowRejected(symbol, "unknown listing status")
    state = (
        "DELISTED" if status == "DELISTED" else "SUSPENDED" if status == "SUSPENDED" else "ELIGIBLE"
    )
    constituent_default = status != "DELISTED"
    constituent_text = _cell(row, optional.get("constituent"))
    if constituent_text:
        folded = constituent_text.casefold()
        if folded in _TRUE:
            constituent = True
        elif folded in _FALSE:
            constituent = False
        else:
            raise _RowRejected(symbol, "invalid constituent flag")
    else:
        constituent = constituent_default
    if status == "DELISTED":
        constituent = False
    try:
        opened = _price(_cell(row, mapping["open"]), column="open", row=row_number)
        closed = _price(_cell(row, mapping["close"]), column="close", row=row_number)
        high = _price(_cell(row, mapping["high"]), column="high", row=row_number)
        low = _price(_cell(row, mapping["low"]), column="low", row=row_number)
    except LocalDailyRejected as exc:
        raise _RowRejected(symbol, str(exc)) from exc
    if high < max(opened, closed) or low > min(opened, closed) or high < low:
        raise _RowRejected(symbol, "OHLC range is inconsistent")
    try:
        lots = int(_cell(row, mapping["volume"]))
    except ValueError as exc:
        raise _RowRejected(symbol, "volume must be integer lots") from exc
    if lots < 0:
        raise _RowRejected(symbol, "volume must not be negative")
    if state == "ELIGIBLE" and lots == 0:
        state = "SUSPENDED"
    try:
        instrument = _instrument(raw_code)
        bar = SyntheticBar(instrument, available, available, opened, high, low, closed, lots)
        snapshot = FrozenOHLCV(version, known, known, bar, Decimal("0.01"))
    except (LocalDailyRejected, ValueError) as exc:
        raise _RowRejected(symbol, str(exc)) from exc
    return _Row(
        symbol=symbol,
        raw_code=raw_code,
        market=symbol.split(".", 1)[0],
        session=available,
        state=state,
        constituent=constituent,
        opened=opened,
        high=high,
        low=low,
        closed=closed,
        volume_lots=lots,
        dataset_version=version,
        known_at=known,
        source_id=source_id,
        source_role=role,
        bronze_ref=bronze_ref,
        snapshot_ref=snapshot.snapshot_id,
    )


def _parse_source(
    shards: tuple[Path, ...],
    *,
    role: str,
    source_id: str,
    calendar_set: frozenset[datetime] | set[datetime],
    as_of: datetime,
) -> _SourceResult:
    result = _SourceResult(role, source_id, {}, set(), set(), [], [], 0, [])
    for shard in shards:
        if not isinstance(shard, Path):
            raise UniverseRejected("shards must be a tuple of pathlib.Path")
        try:
            bronze_ref = _digest_file(shard)
        except OSError as exc:
            result.failures.append(
                UniverseSourceFailure(role, source_id, shard.name, f"cannot read shard: {exc}")
            )
            continue
        result.bronze_refs.append(bronze_ref)
        try:
            handle = shard.open("r", encoding="utf-8-sig", newline="")
        except (OSError, UnicodeDecodeError) as exc:
            result.failures.append(
                UniverseSourceFailure(role, source_id, shard.name, f"cannot open shard: {exc}")
            )
            continue
        with handle:
            try:
                reader = csv.DictReader(handle)
                header = reader.fieldnames
                if header is None:
                    raise _HeaderError("daily CSV has no header")
                mapping = map_field_names(header, required=_REQUIRED_FIELDS)
                optional = _optional_columns(header)
                if ("dataset_version" in optional) != ("known_at" in optional):
                    raise _HeaderError(
                        "daily revision columns require both dataset_version and known_at"
                    )
                revisioned = "dataset_version" in optional
            except (UnicodeDecodeError, csv.Error, MappingRejected, _HeaderError) as exc:
                result.failures.append(UniverseSourceFailure(role, source_id, shard.name, str(exc)))
                continue
            try:
                for row_number, row in enumerate(reader, start=2):
                    try:
                        parsed = _parse_row(
                            row,
                            row_number,
                            mapping=mapping,
                            optional=optional,
                            source_id=source_id,
                            role=role,
                            bronze_ref=bronze_ref,
                            calendar_set=calendar_set,
                            as_of=as_of,
                            revisioned=revisioned,
                        )
                    except _RowRejected as exc:
                        if exc.symbol is None:
                            result.unattributed.append(
                                UniverseExclusion(
                                    f"row:{source_id}:{shard.name}:{row_number}", exc.reason
                                )
                            )
                        else:
                            result.symbols.add(exc.symbol)
                            result.invalid_symbols.add(exc.symbol)
                        continue
                    if parsed is None:
                        continue
                    result.symbols.add(parsed.symbol)
                    key = (parsed.symbol, parsed.session)
                    history = result.rows.setdefault(key, {})
                    existing = history.get(parsed.dataset_version)
                    if existing is not None:
                        if existing.identity == parsed.identity:
                            result.duplicates += 1
                        else:
                            result.invalid_symbols.add(parsed.symbol)
                        continue
                    ordered = all(
                        not (
                            (version < parsed.dataset_version and other.known_at >= parsed.known_at)
                            or (
                                version > parsed.dataset_version
                                and other.known_at <= parsed.known_at
                            )
                        )
                        for version, other in history.items()
                    )
                    if not ordered:
                        result.invalid_symbols.add(parsed.symbol)
                        continue
                    history[parsed.dataset_version] = parsed
            except (csv.Error, UnicodeDecodeError) as exc:
                result.failures.append(
                    UniverseSourceFailure(role, source_id, shard.name, f"malformed shard: {exc}")
                )
    for symbol in sorted(result.invalid_symbols):
        result.failures.append(
            UniverseSourceFailure(role, source_id, f"symbol:{symbol}", "INVALID_DATA")
        )
    return result


def _by_symbol(
    rows: Mapping[tuple[str, datetime], dict[int, _Row]],
) -> dict[str, dict[datetime, _Row]]:
    grouped: dict[str, dict[datetime, _Row]] = {}
    for (symbol, session), history in rows.items():
        grouped.setdefault(symbol, {})[session] = history[max(history)]
    return grouped


def _silver_payload(record: UniverseRecord) -> dict[str, object]:
    return {
        "session": record.session.isoformat(),
        "symbol": record.symbol,
        "raw_code": record.raw_code,
        "market": record.market,
        "timezone": record.timezone,
        "state": record.state,
        "constituent": record.constituent,
        "eligible": record.eligible,
        "open": str(record.open_price),
        "high": str(record.high_price),
        "low": str(record.low_price),
        "close": str(record.close_price),
        "volume_lots": record.volume_lots,
        "dataset_version": record.dataset_version,
        "known_at": record.known_at.isoformat() if record.known_at is not None else None,
        "source_id": record.source_id,
        "source_role": record.source_role,
        "bronze_ref": record.bronze_ref,
        "snapshot_ref": record.snapshot_ref,
    }


def _record_payload(record: UniverseRecord) -> dict[str, object]:
    if record.silver_ref is None:
        return {
            "session": record.session.isoformat(),
            "symbol": record.symbol,
            "state": record.state,
            "constituent": record.constituent,
            "eligible": record.eligible,
            "silver_ref": None,
        }
    return {**_silver_payload(record), "silver_ref": record.silver_ref}


def _member_payload(member: UniverseMember) -> dict[str, object]:
    return {
        "symbol": member.symbol,
        "raw_code": member.raw_code,
        "market": member.market,
        "timezone": member.timezone,
        "sources": list(member.sources),
        "source_roles": list(member.source_roles),
        "cross_checked": member.cross_checked,
        "first_available": member.first_available.isoformat(),
        "last_available": member.last_available.isoformat(),
        "versions": list(member.versions),
        "known_times": [item.isoformat() for item in member.known_times],
        "eligible_sessions": [item.isoformat() for item in member.eligible_sessions],
        "constituent_sessions": [item.isoformat() for item in member.constituent_sessions],
        "bronze_refs": list(member.bronze_refs),
        "silver_ref": member.silver_ref,
        "gold_ref": member.gold_ref,
    }


def _make_bar_record(row: _Row, session: datetime) -> UniverseRecord:
    record = UniverseRecord(
        session=session,
        symbol=row.symbol,
        raw_code=row.raw_code,
        market=row.market,
        timezone=_TIMEZONE_LABEL,
        state=row.state,
        constituent=row.constituent,
        eligible=row.state == "ELIGIBLE" and row.constituent,
        open_price=row.opened,
        high_price=row.high,
        low_price=row.low,
        close_price=row.closed,
        volume_lots=row.volume_lots,
        dataset_version=row.dataset_version,
        known_at=row.known_at,
        source_id=row.source_id,
        source_role=row.source_role,
        bronze_ref=row.bronze_ref,
        snapshot_ref=row.snapshot_ref,
        silver_ref=None,
    )
    return replace(record, silver_ref=_digest_payload(_silver_payload(record)))


def _empty_source(role: str, source_id: str) -> _SourceResult:
    return _SourceResult(role, source_id, {}, set(), set(), [], [], 0, [])


def _build_universe_snapshot(
    primary_shards: tuple[Path, ...],
    *,
    calendar: tuple[datetime, ...],
    as_of: datetime,
    source_id: str,
    backup_shards: tuple[Path, ...],
    cross_check_shards: tuple[Path, ...],
    backup_source_id: str,
    cross_source_id: str,
    output_dir: Path | None,
) -> UniverseSnapshot:
    for label, shards in (
        ("primary_shards", primary_shards),
        ("backup_shards", backup_shards),
        ("cross_check_shards", cross_check_shards),
    ):
        if type(shards) is not tuple or any(not isinstance(item, Path) for item in shards):
            raise UniverseRejected(f"{label} must be a tuple of pathlib.Path")
    if not primary_shards:
        raise UniverseRejected("primary_shards must not be empty")
    if not isinstance(source_id, str) or not source_id.strip():
        raise UniverseRejected("source_id must be nonempty text")
    if not isinstance(backup_source_id, str) or not backup_source_id.strip():
        raise UniverseRejected("backup_source_id must be nonempty text")
    if not isinstance(cross_source_id, str) or not cross_source_id.strip():
        raise UniverseRejected("cross_source_id must be nonempty text")
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise UniverseRejected("as_of must be timezone-aware")
    if (
        type(calendar) is not tuple
        or not calendar
        or any(not isinstance(day, datetime) or day.utcoffset() is None for day in calendar)
        or any(left >= right for left, right in pairwise(calendar))
    ):
        raise UniverseRejected("frozen calendar must be timezone-aware and strictly increasing")
    visible_calendar = tuple(day for day in calendar if day <= as_of)
    if not visible_calendar:
        raise UniverseRejected("no calendar session is visible at cutoff")
    if output_dir is not None and not isinstance(output_dir, Path):
        raise UniverseRejected("output_dir must be pathlib.Path")
    calendar_set = set(calendar)

    primary = _parse_source(
        primary_shards,
        role="PRIMARY",
        source_id=source_id,
        calendar_set=calendar_set,
        as_of=as_of,
    )
    backup = (
        _parse_source(
            backup_shards,
            role="BACKUP",
            source_id=backup_source_id,
            calendar_set=calendar_set,
            as_of=as_of,
        )
        if backup_shards
        else _empty_source("BACKUP", backup_source_id)
    )
    cross = (
        _parse_source(
            cross_check_shards,
            role="CROSS_CHECK",
            source_id=cross_source_id,
            calendar_set=calendar_set,
            as_of=as_of,
        )
        if cross_check_shards
        else _empty_source("CROSS_CHECK", cross_source_id)
    )

    primary_rows = _by_symbol(primary.rows)
    backup_rows = _by_symbol(backup.rows)
    cross_rows = _by_symbol(cross.rows)
    symbols_union = primary.symbols | backup.symbols

    exclusions: list[UniverseExclusion] = []
    for source in (primary, backup, cross):
        for failure in source.failures:
            if failure.file.startswith("symbol:"):
                continue
            exclusions.append(
                UniverseExclusion(
                    f"file:{failure.source_id}:{failure.file}",
                    f"BAD_SOURCE:{failure.role}:{failure.reason}",
                )
            )
        exclusions.extend(source.unattributed)
    for symbol in sorted(cross.symbols - symbols_union):
        reason = "INVALID_DATA" if symbol in cross.invalid_symbols else "UNMATCHED_CROSS_CHECK"
        exclusions.append(UniverseExclusion(symbol, reason))

    members: list[UniverseMember] = []
    all_records: list[UniverseRecord] = []
    for symbol in sorted(symbols_union):
        primary_invalid = symbol in primary.invalid_symbols
        backup_invalid = symbol in backup.invalid_symbols
        if primary_invalid and backup_invalid:
            exclusions.append(UniverseExclusion(symbol, "INVALID_DATA"))
            continue
        p_rows = {} if primary_invalid else primary_rows.get(symbol, {})
        b_rows = {} if backup_invalid else backup_rows.get(symbol, {})
        if not p_rows and not b_rows:
            exclusions.append(UniverseExclusion(symbol, "INVALID_DATA"))
            continue
        chosen: dict[datetime, _Row] = {}
        conflict = False
        cross_checked = False
        sessions = set(p_rows) | set(b_rows)
        for session in sorted(sessions):
            primary_row = p_rows.get(session)
            backup_row = b_rows.get(session)
            if primary_row is not None and backup_row is not None:
                if primary_row.content_key != backup_row.content_key:
                    conflict = True
                    break
                chosen[session] = primary_row
                cross_checked = True
            elif primary_row is not None:
                chosen[session] = primary_row
            elif backup_row is not None:
                chosen[session] = backup_row
        if not conflict and (
            symbol in cross.invalid_symbols or symbol in cross_rows or symbol in cross.symbols
        ):
            c_rows = cross_rows.get(symbol)
            if (
                symbol in cross.invalid_symbols
                or c_rows is None
                or set(c_rows) != set(chosen)
                or any(
                    c_rows[session].content_key != row.content_key
                    for session, row in chosen.items()
                )
            ):
                conflict = True
        if conflict:
            exclusions.append(UniverseExclusion(symbol, "SOURCE_CONFLICT"))
            continue
        if not chosen:
            exclusions.append(UniverseExclusion(symbol, "INVALID_DATA"))
            continue

        first_session = min(chosen)
        delist_session = min(
            (session for session, row in chosen.items() if row.state == "DELISTED"),
            default=None,
        )
        member_records: list[UniverseRecord] = []
        for session in visible_calendar:
            row = chosen.get(session)
            if row is not None:
                record = _make_bar_record(row, session)
            else:
                if delist_session is not None and session > delist_session:
                    state, constituent = "DELISTED", False
                elif session < first_session:
                    state, constituent = "NOT_YET_LISTED", False
                else:
                    state, constituent = "MISSING", True
                record = UniverseRecord(
                    session=session,
                    symbol=symbol,
                    raw_code="",
                    market=symbol.split(".", 1)[0],
                    timezone=_TIMEZONE_LABEL,
                    state=state,
                    constituent=constituent,
                    eligible=False,
                    open_price=None,
                    high_price=None,
                    low_price=None,
                    close_price=None,
                    volume_lots=None,
                    dataset_version=0,
                    known_at=None,
                    source_id="",
                    source_role="",
                    bronze_ref=None,
                    snapshot_ref=None,
                    silver_ref=None,
                )
            member_records.append(record)
        bar_records = [record for record in member_records if record.silver_ref is not None]
        first_record = bar_records[0]
        member_gold_ref = _digest_payload([_record_payload(record) for record in member_records])
        member = UniverseMember(
            symbol=symbol,
            raw_code=first_record.raw_code,
            market=first_record.market,
            timezone=first_record.timezone,
            sources=tuple(sorted({record.source_id for record in bar_records})),
            source_roles=tuple(sorted({record.source_role for record in bar_records})),
            cross_checked=cross_checked,
            first_available=min(record.session for record in bar_records),
            last_available=max(record.session for record in bar_records),
            versions=tuple(sorted({record.dataset_version for record in bar_records})),
            known_times=tuple(
                sorted({record.known_at for record in bar_records if record.known_at is not None})
            ),
            eligible_sessions=tuple(record.session for record in member_records if record.eligible),
            constituent_sessions=tuple(
                record.session for record in member_records if record.constituent
            ),
            bronze_refs=tuple(
                sorted({record.bronze_ref for record in bar_records if record.bronze_ref})
            ),
            silver_ref=_digest_payload([_silver_payload(record) for record in bar_records]),
            gold_ref=member_gold_ref,
        )
        members.append(member)
        all_records.extend(member_records)

    exclusions.sort(key=lambda item: (item.symbol, item.reason))
    all_records.sort(key=lambda record: (record.session, record.symbol))
    failures = tuple(
        sorted(
            primary.failures + backup.failures + cross.failures,
            key=lambda item: (item.role, item.source_id, item.file, item.reason),
        )
    )
    raw_denominator = len(members) + len(exclusions)
    bronze_refs = tuple(sorted(set(primary.bronze_refs + backup.bronze_refs + cross.bronze_refs)))
    day_records: dict[str, list[UniverseRecord]] = {}
    for record in all_records:
        if record.silver_ref is not None:
            day = record.session.astimezone(SHANGHAI).date().isoformat()
            day_records.setdefault(day, []).append(record)
    silver_texts: dict[str, str] = {}
    silver_shards: list[UniverseShard] = []
    for day in sorted(day_records):
        lines = "".join(
            _canonical(_silver_payload(record)) + "\n"
            for record in sorted(day_records[day], key=lambda item: item.symbol)
        )
        silver_texts[day] = lines
        silver_shards.append(UniverseShard(day, hashlib.sha256(lines.encode("utf-8")).hexdigest()))
    eligible_sessions = [record.session for record in all_records if record.eligible]
    first_usable = min(eligible_sessions, default=None)
    last_usable = max(eligible_sessions, default=None)
    body = {
        "format": UNIVERSE_FORMAT,
        "dataset_version": UNIVERSE_DATASET_VERSION,
        "as_of": as_of.isoformat(),
        "calendar": [day.isoformat() for day in visible_calendar],
        "members": [_member_payload(member) for member in members],
        "records": [_record_payload(record) for record in all_records],
        "exclusions": [{"symbol": item.symbol, "reason": item.reason} for item in exclusions],
        "source_failures": [
            {
                "role": item.role,
                "source_id": item.source_id,
                "file": item.file,
                "reason": item.reason,
            }
            for item in failures
        ],
        "raw_denominator": raw_denominator,
        "duplicate_rows": primary.duplicates + backup.duplicates + cross.duplicates,
        "bronze_refs": list(bronze_refs),
        "silver_shards": [{"name": shard.name, "digest": shard.digest} for shard in silver_shards],
        "first_usable": first_usable.isoformat() if first_usable is not None else None,
        "last_usable": last_usable.isoformat() if last_usable is not None else None,
    }
    gold_ref = _digest_payload(body)
    pit_digest = _digest_payload(
        {
            "format": UNIVERSE_FORMAT,
            "dataset_version": UNIVERSE_DATASET_VERSION,
            "as_of": as_of.isoformat(),
            "calendar": [day.isoformat() for day in visible_calendar],
            "members": [_member_payload(member) for member in members],
            "records": [_record_payload(record) for record in all_records],
        }
    )
    if output_dir is not None:
        silver_dir = output_dir / "silver"
        gold_dir = output_dir / "gold"
        silver_dir.mkdir(parents=True, exist_ok=True)
        gold_dir.mkdir(parents=True, exist_ok=True)
        for day, text in silver_texts.items():
            (silver_dir / f"{day}.jsonl").write_text(text, encoding="utf-8")
        manifest = {"gold_ref": gold_ref, "pit_digest": pit_digest, **body}
        (gold_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
    return UniverseSnapshot(
        format=UNIVERSE_FORMAT,
        dataset_version=UNIVERSE_DATASET_VERSION,
        as_of=as_of,
        calendar=visible_calendar,
        members=tuple(members),
        records=tuple(all_records),
        exclusions=tuple(exclusions),
        source_failures=failures,
        raw_denominator=raw_denominator,
        duplicate_rows=primary.duplicates + backup.duplicates + cross.duplicates,
        bronze_refs=bronze_refs,
        silver_shards=tuple(silver_shards),
        pit_digest=pit_digest,
        gold_ref=gold_ref,
        first_usable=first_usable,
        last_usable=last_usable,
    )


def build_universe_snapshot(
    primary_shards: tuple[Path, ...],
    *,
    calendar: tuple[datetime, ...],
    as_of: datetime,
    source_id: str = "TENCENT_DAILY_CSV",
    backup_shards: tuple[Path, ...] = (),
    cross_check_shards: tuple[Path, ...] = (),
    backup_source_id: str = "BACKUP",
    cross_source_id: str = "CROSS_CHECK",
    output_dir: Path | None = None,
    measure_memory: bool = False,
) -> UniverseSnapshot:
    """Build a bounded-visibility research pool from local shard files.

    Reordering shards or appending rows known after ``as_of`` leaves earlier
    records, exclusions, scan views, and ``pit_digest`` unchanged.  ``output_dir`` optionally
    writes Silver day shards and the Gold manifest; digest refs always exist.
    """
    if measure_memory:
        tracemalloc.start()
    try:
        snapshot = _build_universe_snapshot(
            primary_shards,
            calendar=calendar,
            as_of=as_of,
            source_id=source_id,
            backup_shards=backup_shards,
            cross_check_shards=cross_check_shards,
            backup_source_id=backup_source_id,
            cross_source_id=cross_source_id,
            output_dir=output_dir,
        )
        if measure_memory:
            snapshot = replace(snapshot, peak_memory_bytes=tracemalloc.get_traced_memory()[1])
        return snapshot
    finally:
        if measure_memory:
            tracemalloc.stop()
