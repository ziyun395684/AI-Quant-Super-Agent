"""Read-only importer for TDX extension-market futures daily files.

The Tongdaxin client downloads futures daily bars to
``<install>/vipdoc/ds/lday/<market>#<symbol>.day`` (for example ``29#AL9.day``).
Each record is 32 bytes: trading date (uint32, ``YYYYMMDD``), open/high/low/close
(float32), volume (int32), open interest (int32) and a trailing four-byte field
that newer records fill with a settlement-price-like float32 bits (older
records leave it zero).  This adapter only reads files the user has already
downloaded locally; it does not fetch quotes, repair suspicious bars or change
the existing research/backtest pipeline.
"""

from __future__ import annotations

import csv
import math
import re
import struct
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

TDX_FUTURES_DAILY_FORMAT = "aqs-tdx-futures-daily-v1"
RECORD_BYTES = 32
_RECORD = struct.Struct("<I4f2iI")
_FLOAT = struct.Struct("<f")
_CONTRACT_NAME = re.compile(r"^([0-9]{2})#([A-Z0-9][A-Z0-9-]*)\.day$")
EXCHANGES: dict[str, str] = {
    "28": "郑商所",
    "29": "大商所",
    "30": "上期所",
    "47": "中金所",
    "66": "广期所",
}
FUTURES_CSV_HEADER = (
    "日期",
    "合约代码",
    "交易所",
    "开盘",
    "最高",
    "最低",
    "收盘",
    "成交量",
    "持仓量",
    "结算价",
)


class TdxFuturesRejected(ValueError):
    """The supplied TDX futures file cannot be read without guessing."""


class TdxFuturesUnsupportedMarket(TdxFuturesRejected):
    """The file belongs to a TDX extension market that is not a futures exchange."""


@dataclass(frozen=True, slots=True)
class TdxFuturesBar:
    trading_day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    open_interest: int
    settlement: Decimal | None


@dataclass(frozen=True, slots=True)
class TdxFuturesSeries:
    source: Path
    market_code: str
    exchange: str
    symbol: str
    contract: str
    sha256: str
    bars: tuple[TdxFuturesBar, ...]

    @property
    def is_main_continuous(self) -> bool:
        return self.symbol.endswith("L9")


@dataclass(frozen=True, slots=True)
class TdxFuturesScanIssue:
    file_name: str
    kind: str
    reason: str


@dataclass(frozen=True, slots=True)
class TdxFuturesScan:
    source_dir: Path
    series: tuple[TdxFuturesSeries, ...]
    issues: tuple[TdxFuturesScanIssue, ...]

    @property
    def files_seen(self) -> int:
        return len(self.series) + len(self.issues)

    @property
    def bar_count(self) -> int:
        return sum(len(item.bars) for item in self.series)

    @property
    def main_continuous(self) -> tuple[TdxFuturesSeries, ...]:
        return tuple(item for item in self.series if item.is_main_continuous)

    @property
    def main_continuous_issues(self) -> tuple[TdxFuturesScanIssue, ...]:
        return tuple(
            issue
            for issue in self.issues
            if issue.file_name.endswith("L9.day") and "#" in issue.file_name
        )


def split_tdx_contract_name(file_name: str) -> tuple[str, str]:
    """Return ``(market_code, symbol)`` parsed from ``<market>#<symbol>.day``."""
    match = _CONTRACT_NAME.fullmatch(file_name)
    if match is None:
        raise TdxFuturesRejected(f"invalid TDX contract file name: {file_name}")
    return match.group(1), match.group(2)


def _trading_day(raw: int, *, row: int) -> date:
    year, month, day = raw // 10000, (raw // 100) % 100, raw % 100
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise TdxFuturesRejected(f"row {row}: invalid trading date {raw}") from exc


def _price(value: float, *, row: int, field: str) -> Decimal:
    if not math.isfinite(value) or value <= 0:
        raise TdxFuturesRejected(f"row {row}: {field} must be a positive finite price")
    price = Decimal(f"{value:.2f}")
    if price <= 0:
        raise TdxFuturesRejected(f"row {row}: {field} rounds to zero")
    return price


def _settlement(raw_bits: int, *, row: int) -> Decimal | None:
    if raw_bits == 0:
        return None
    value = _FLOAT.unpack(struct.pack("<I", raw_bits))[0]
    if not math.isfinite(value) or value <= 0:
        raise TdxFuturesRejected(f"row {row}: trailing settlement field is not a positive float")
    return Decimal(f"{value:.2f}")


def parse_tdx_futures_day(path: Path) -> TdxFuturesSeries:
    """Parse one ``vipdoc/ds/lday/*.day`` file into validated daily bars."""
    file_name = path.name
    market_code, symbol = split_tdx_contract_name(file_name)
    exchange = EXCHANGES.get(market_code)
    if exchange is None:
        raise TdxFuturesUnsupportedMarket(f"unsupported exchange prefix {market_code}")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise TdxFuturesRejected(f"cannot read {file_name}: {exc}") from exc
    return _decode_tdx_futures_day(path, raw, market_code, symbol, exchange)


def _decode_tdx_futures_day(
    path: Path, raw: bytes, market_code: str, symbol: str, exchange: str
) -> TdxFuturesSeries:
    """Decode the same bytes used to fingerprint a checked source handle."""
    if not raw:
        raise TdxFuturesRejected("futures daily file is empty")
    if len(raw) % RECORD_BYTES:
        raise TdxFuturesRejected(f"file size {len(raw)} is not a multiple of {RECORD_BYTES} bytes")
    bars: list[TdxFuturesBar] = []
    previous_day: date | None = None
    for index in range(len(raw) // RECORD_BYTES):
        row = index + 1
        (
            day_raw,
            open_raw,
            high_raw,
            low_raw,
            close_raw,
            volume,
            open_interest,
            settle_raw,
        ) = _RECORD.unpack_from(raw, index * RECORD_BYTES)
        trading_day = _trading_day(day_raw, row=row)
        if previous_day is not None and trading_day <= previous_day:
            raise TdxFuturesRejected(f"row {row}: trading days must be strictly increasing")
        previous_day = trading_day
        opened = _price(open_raw, row=row, field="open")
        high = _price(high_raw, row=row, field="high")
        low = _price(low_raw, row=row, field="low")
        closed = _price(close_raw, row=row, field="close")
        if high < max(opened, closed) or low > min(opened, closed):
            raise TdxFuturesRejected(f"row {row}: OHLC range is inconsistent")
        if volume < 0 or open_interest < 0:
            raise TdxFuturesRejected(f"row {row}: volume and open interest must not be negative")
        bars.append(
            TdxFuturesBar(
                trading_day=trading_day,
                open=opened,
                high=high,
                low=low,
                close=closed,
                volume=volume,
                open_interest=open_interest,
                settlement=_settlement(settle_raw, row=row),
            )
        )
    return TdxFuturesSeries(
        source=path,
        market_code=market_code,
        exchange=exchange,
        symbol=symbol,
        contract=f"{market_code}#{symbol}",
        sha256=sha256(raw).hexdigest(),
        bars=tuple(bars),
    )


def scan_tdx_futures_dir(source_dir: Path) -> TdxFuturesScan:
    """Parse every ``*.day`` file in a TDX futures directory, collecting issues."""
    if not source_dir.is_dir():
        raise TdxFuturesRejected(f"source directory does not exist: {source_dir}")
    series: list[TdxFuturesSeries] = []
    issues: list[TdxFuturesScanIssue] = []
    for path in sorted(source_dir.glob("*.day")):
        try:
            series.append(parse_tdx_futures_day(path))
        except TdxFuturesUnsupportedMarket as exc:
            issues.append(TdxFuturesScanIssue(path.name, "unsupported_market", str(exc)))
        except TdxFuturesRejected as exc:
            issues.append(TdxFuturesScanIssue(path.name, "invalid_data", str(exc)))
    series.sort(key=lambda item: (item.market_code, item.symbol))
    return TdxFuturesScan(source_dir=source_dir, series=tuple(series), issues=tuple(issues))


def futures_csv_name(series: TdxFuturesSeries) -> str:
    return f"{series.market_code}_{series.symbol}.csv"


def write_tdx_futures_csv(series: TdxFuturesSeries, path: Path) -> Path:
    """Write one parsed contract as a UTF-8 CSV with normalized ``YYYY-MM-DD`` dates."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(FUTURES_CSV_HEADER)
        for bar in series.bars:
            writer.writerow(
                (
                    bar.trading_day.isoformat(),
                    series.contract,
                    series.exchange,
                    format(bar.open, "f"),
                    format(bar.high, "f"),
                    format(bar.low, "f"),
                    format(bar.close, "f"),
                    bar.volume,
                    bar.open_interest,
                    "" if bar.settlement is None else format(bar.settlement, "f"),
                )
            )
    return path


def export_tdx_futures_csv(series: TdxFuturesSeries, out_dir: Path) -> Path:
    return write_tdx_futures_csv(series, out_dir / futures_csv_name(series))


def render_tdx_futures_inventory(scan: TdxFuturesScan) -> str:
    lines = [
        f"通达信期货日线清单：{scan.source_dir}",
        f"扫描文件：{scan.files_seen} 个；可用：{len(scan.series)} 个；跳过：{len(scan.issues)} 个",
        f"可用记录：{scan.bar_count:,} 条",
    ]
    if scan.series:
        days = [bar.trading_day for item in scan.series for bar in item.bars]
        lines.append(f"日期范围：{min(days).isoformat()} ~ {max(days).isoformat()}")
        by_market: dict[str, list[TdxFuturesSeries]] = {}
        for item in scan.series:
            by_market.setdefault(item.market_code, []).append(item)
        lines.append("市场分布：")
        for code in sorted(by_market):
            items = by_market[code]
            bars = sum(len(item.bars) for item in items)
            mains = sum(1 for item in items if item.is_main_continuous)
            lines.append(
                f"  - {code} {items[0].exchange}：{len(items)} 个文件，{bars:,} 条，"
                f"主力连续 {mains} 个"
            )
    main_seen = len(scan.main_continuous) + len(scan.main_continuous_issues)
    lines.append(f"主力连续（代码以 L9 结尾）：{main_seen} 个中 {len(scan.main_continuous)} 个可用")
    if scan.issues:
        unsupported = [issue for issue in scan.issues if issue.kind == "unsupported_market"]
        invalid = [issue for issue in scan.issues if issue.kind != "unsupported_market"]
        lines.append("跳过明细：")
        if unsupported:
            prefixes = sorted({issue.reason.rsplit(" ", 1)[-1] for issue in unsupported})
            lines.append(
                f"  - 非期货/不支持的扩展市场：{len(unsupported)} 个（前缀 {'、'.join(prefixes)}）"
            )
        for issue in invalid:
            lines.append(f"  - 数据异常：{issue.file_name}：{issue.reason}")
    return "\n".join(lines) + "\n"
