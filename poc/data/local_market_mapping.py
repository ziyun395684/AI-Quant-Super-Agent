"""Canonical market field and A-share symbol code mapping for local CSV sources.

Local exports differ in column language and symbol spelling.  This module maps both
Chinese Tencent headers and English headers to one canonical field set, normalizes
exchange-qualified symbols (``SH.600000``), and can read a local ``universe.csv``
(code/name/status).  It is a local mapping helper only and does not grant data rights.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

CANONICAL_FIELDS = ("date", "code", "open", "close", "high", "low", "volume")
OPTIONAL_FIELDS = (
    "amount",
    "turnover",
    "pct_change",
    "change",
    "amplitude",
)
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("date", "日期", "trade_date", "交易日期"),
    "code": ("code", "股票代码", "symbol", "ts_code", "标的代码"),
    "open": ("open", "开盘"),
    "close": ("close", "收盘"),
    "high": ("high", "最高"),
    "low": ("low", "最低"),
    "volume": ("volume", "vol", "成交量"),
    "amount": ("amount", "成交额"),
    "turnover": ("turnover", "换手率"),
    "pct_change": ("pct_change", "涨跌幅"),
    "change": ("change", "涨跌额"),
    "amplitude": ("amplitude", "振幅"),
}
_EXCHANGES = ("SH", "SZ", "BJ")
_SYMBOL_PREFIX = re.compile(r"^(SH|SZ|BJ)\.?(\d{6})$")
_SYMBOL_SUFFIX = re.compile(r"^(\d{6})\.(SH|SZ|BJ)$")
_SYMBOL_BARE = re.compile(r"^(\d{6})$")


class MappingRejected(ValueError):
    """Header or symbol cannot be mapped without guessing."""


@dataclass(frozen=True, slots=True)
class UniverseEntry:
    symbol: str
    code: str
    name: str
    status: str


def _alias_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for canonical, names in FIELD_ALIASES.items():
        for name in names:
            index[name.casefold()] = canonical
    return index


def map_field_names(
    header: Sequence[str], *, required: Sequence[str] = CANONICAL_FIELDS
) -> dict[str, str]:
    """Map source header columns to canonical field names; unknown columns are ignored."""
    if isinstance(header, str) or not isinstance(header, Sequence):
        raise MappingRejected("header must be a sequence of column names")
    index = _alias_index()
    mapping: dict[str, str] = {}
    for original in header:
        if not isinstance(original, str):
            raise MappingRejected("header column names must be text")
        column = original.strip()
        if not column:
            raise MappingRejected("header must not contain empty column names")
        canonical = index.get(column.casefold())
        if canonical is None:
            continue
        if canonical in mapping:
            raise MappingRejected(
                f"ambiguous columns for field {canonical}: {mapping[canonical]!r} and {column!r}"
            )
        mapping[canonical] = column
    missing = [field for field in required if field not in mapping]
    if missing:
        raise MappingRejected("missing required fields: " + ", ".join(missing))
    return mapping


def project_row(row: Mapping[str, str], mapping: Mapping[str, str]) -> dict[str, str]:
    """Extract mapped canonical fields from one source row."""
    if not isinstance(row, Mapping) or not isinstance(mapping, Mapping):
        raise MappingRejected("row and mapping must be mappings")
    result: dict[str, str] = {}
    for canonical, column in mapping.items():
        if not isinstance(column, str) or column not in row:
            raise MappingRejected(f"row is missing mapped column {column!r}")
        value = row[column]
        if not isinstance(value, str):
            raise MappingRejected(f"row column {column!r} must be text")
        result[str(canonical)] = value.strip()
    return result


def _infer_exchange(digits: str) -> str:
    head = digits[0]
    if head == "6":
        return "SH"
    if head in {"0", "2", "3"}:
        return "SZ"
    if head in {"4", "8"} or digits.startswith("92"):
        return "BJ"
    if digits.startswith("90"):
        return "SH"
    raise MappingRejected(f"cannot infer exchange from code {digits}")


def normalize_symbol(value: object) -> str:
    """Return canonical ``EXCHANGE.CODE`` for common A-share symbol spellings."""
    if not isinstance(value, str):
        raise MappingRejected("symbol must be text")
    raw = value.strip().upper()
    if not raw:
        raise MappingRejected("symbol must not be empty")
    match = _SYMBOL_PREFIX.fullmatch(raw)
    if match is not None:
        exchange, digits = match.group(1), match.group(2)
        return f"{exchange}.{digits}"
    match = _SYMBOL_SUFFIX.fullmatch(raw)
    if match is not None:
        digits, exchange = match.group(1), match.group(2)
        return f"{exchange}.{digits}"
    match = _SYMBOL_BARE.fullmatch(raw)
    if match is not None:
        digits = match.group(1)
        return f"{_infer_exchange(digits)}.{digits}"
    raise MappingRejected(f"invalid symbol: {value!r}")


def to_synthetic_instrument(value: object) -> str:
    """Return the existing ``SYN_<code>`` synthetic instrument used by local snapshots."""
    symbol = normalize_symbol(value)
    return "SYN_" + symbol.split(".", 1)[1]


def load_universe(path: Path) -> dict[str, UniverseEntry]:
    """Read a local ``code,name,status`` universe CSV keyed by canonical symbol."""
    if not isinstance(path, Path):
        raise MappingRejected("universe path must be pathlib.Path")
    try:
        handle = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise MappingRejected(f"cannot read universe CSV: {exc}") from exc
    entries: dict[str, UniverseEntry] = {}
    with handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or any(
            name not in reader.fieldnames for name in ("code", "name", "status")
        ):
            raise MappingRejected("universe CSV must carry code, name and status columns")
        for row_number, row in enumerate(reader, start=2):
            code = (row.get("code") or "").strip()
            name = (row.get("name") or "").strip()
            status = (row.get("status") or "").strip()
            if _SYMBOL_BARE.fullmatch(code) is None:
                raise MappingRejected(f"row {row_number}: code must be six digits")
            if not name or not status:
                raise MappingRejected(f"row {row_number}: name and status must not be empty")
            symbol = normalize_symbol(code)
            if symbol in entries:
                raise MappingRejected(f"duplicate universe symbol: {symbol}")
            entries[symbol] = UniverseEntry(symbol=symbol, code=code, name=name, status=status)
    if not entries:
        raise MappingRejected("universe CSV has no rows")
    return entries
