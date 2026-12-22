"""Local multi-source daily data configuration, unified loading, fallback and cross-check.

One primary source, ordered backups and optional cross-check sources are declared in a
canonical local JSON config.  Adapters normalize each supported local CSV dialect into
``SyntheticBar`` tuples; nothing here grants formal data authorization, replaces the PIT
snapshot gate or claims a real vendor integration.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from poc.data.local_daily import SHANGHAI, LocalDailyRejected, read_daily_csv
from poc.data.local_market_mapping import MappingRejected, to_synthetic_instrument
from poc.replay.synthetic_matching import SyntheticBar

CONFIG_FORMAT = "aqs-local-data-sources-v1"
SOURCE_FORMATS = ("tencent_zh_csv", "standard_en_csv")
_PRIMARY = "primary"
_BACKUP = "backup"
_LABEL = re.compile(r"[A-Za-z0-9._-]{1,48}")
_STD_REQUIRED = ("date", "open", "close", "high", "low", "volume")
_STD_CODE = re.compile(r"(?:^|_)((?:(?:SH|SZ|BJ)[._]?)?\d{6})$")
_SPEC_KEYS = frozenset({"source_id", "provider", "format", "path"})
_CONFIG_KEYS = frozenset({"format", "primary", "backups", "cross_checks"})


class DataSourceRejected(ValueError):
    """Local data-source configuration or source file violates the declared contract."""


class AllDataSourcesFailed(DataSourceRejected):
    """Every configured primary and backup source failed to load."""

    def __init__(self, failures: tuple[SourceFailure, ...]) -> None:
        self.failures = failures
        joined = "; ".join(f"{item.role} {item.source_id}: {item.reason}" for item in failures)
        super().__init__("all configured data sources failed: " + joined)


@dataclass(frozen=True, slots=True)
class DataSourceSpec:
    source_id: str
    provider: str
    format: str
    path: Path


@dataclass(frozen=True, slots=True)
class DataSourceConfig:
    primary: DataSourceSpec
    backups: tuple[DataSourceSpec, ...] = ()
    cross_checks: tuple[DataSourceSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadedDailySource:
    source_id: str
    format: str
    path: Path
    digest: str
    bars: tuple[SyntheticBar, ...]

    @property
    def bar_count(self) -> int:
        return len(self.bars)


@dataclass(frozen=True, slots=True)
class SourceFailure:
    role: str
    source_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class FallbackLoad:
    loaded: LoadedDailySource
    role: str
    failures: tuple[SourceFailure, ...]

    @property
    def used_fallback(self) -> bool:
        return self.role != _PRIMARY


@dataclass(frozen=True, slots=True)
class CrossCheckResult:
    cross_source_id: str
    compared_bars: int
    matched_bars: int
    mismatches: tuple[str, ...]
    missing_in_cross: tuple[str, ...]
    missing_in_primary: tuple[str, ...]
    error: str | None = None

    @property
    def ok(self) -> bool:
        return (
            self.error is None
            and not self.mismatches
            and not self.missing_in_cross
            and not self.missing_in_primary
            and self.compared_bars > 0
        )


def _clean_text(value: object, label: str, *, max_length: int = 48) -> str:
    if not isinstance(value, str):
        raise DataSourceRejected(f"{label} must be text")
    text = value.strip()
    if not text or len(text) > max_length:
        raise DataSourceRejected(f"{label} must be 1..{max_length} characters")
    if "\x00" in text:
        raise DataSourceRejected(f"{label} must not contain NUL bytes")
    return text


def _label(value: object, label: str) -> str:
    text = _clean_text(value, label)
    if _LABEL.fullmatch(text) is None:
        raise DataSourceRejected(f"{label} must match [A-Za-z0-9._-]{{1,48}}")
    return text


def _parse_spec(payload: object, label: str) -> DataSourceSpec:
    if not isinstance(payload, Mapping):
        raise DataSourceRejected(f"{label} must be an object")
    extras = sorted(str(key) for key in payload if key not in _SPEC_KEYS)
    if extras:
        raise DataSourceRejected(f"{label} has unknown keys: {', '.join(extras)}")
    missing = sorted(
        key for key in ("source_id", "provider", "format", "path") if key not in payload
    )
    if missing:
        raise DataSourceRejected(f"{label} is missing keys: {', '.join(missing)}")
    source_format = payload["format"]
    if source_format not in SOURCE_FORMATS:
        raise DataSourceRejected(f"{label} has unsupported format: {source_format!r}")
    path_text = _clean_text(payload["path"], f"{label} path", max_length=4096)
    return DataSourceSpec(
        source_id=_label(payload["source_id"], f"{label} source_id"),
        provider=_label(payload["provider"], f"{label} provider"),
        format=str(source_format),
        path=Path(path_text),
    )


def _parse_list(payload: object, label: str) -> tuple[DataSourceSpec, ...]:
    if not isinstance(payload, list | tuple):
        raise DataSourceRejected(f"{label} must be a list")
    return tuple(
        _parse_spec(item, f"{label}[{index}]") for index, item in enumerate(payload, start=1)
    )


def parse_data_source_config(payload: object) -> DataSourceConfig:
    """Validate one decoded JSON config object; unknown keys or duplicates are rejected."""
    if not isinstance(payload, Mapping):
        raise DataSourceRejected("data source config must be an object")
    extras = sorted(str(key) for key in payload if key not in _CONFIG_KEYS)
    if extras:
        raise DataSourceRejected(f"data source config has unknown keys: {', '.join(extras)}")
    if payload.get("format") != CONFIG_FORMAT:
        raise DataSourceRejected(f"data source config format must be {CONFIG_FORMAT!r}")
    if "primary" not in payload:
        raise DataSourceRejected("data source config requires a primary source")
    primary = _parse_spec(payload["primary"], "primary")
    backups = _parse_list(payload.get("backups", []), "backups")
    cross_checks = _parse_list(payload.get("cross_checks", []), "cross_checks")
    seen: dict[str, str] = {}
    for role, spec in (
        (_PRIMARY, primary),
        *((_BACKUP, item) for item in backups),
        *(("cross_check", item) for item in cross_checks),
    ):
        key = spec.source_id.casefold()
        if key in seen:
            raise DataSourceRejected(
                f"duplicate source_id {spec.source_id!r} in {role} and {seen[key]}"
            )
        seen[key] = role
    return DataSourceConfig(primary=primary, backups=backups, cross_checks=cross_checks)


def config_to_payload(config: DataSourceConfig) -> dict[str, object]:
    """Return the canonical JSON-compatible payload of one validated config."""

    def spec_payload(spec: DataSourceSpec) -> dict[str, str]:
        return {
            "source_id": spec.source_id,
            "provider": spec.provider,
            "format": spec.format,
            "path": spec.path.as_posix(),
        }

    return {
        "format": CONFIG_FORMAT,
        "primary": spec_payload(config.primary),
        "backups": [spec_payload(item) for item in config.backups],
        "cross_checks": [spec_payload(item) for item in config.cross_checks],
    }


def config_digest(config: DataSourceConfig) -> str:
    canonical = json.dumps(
        config_to_payload(config), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_data_source_config(path: Path) -> DataSourceConfig:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DataSourceRejected(f"cannot read data source config: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataSourceRejected(f"data source config is not valid JSON: {exc.msg}") from exc
    return parse_data_source_config(payload)


def render_data_source_template() -> str:
    """Example config; placeholder paths are not checked until actual loading."""
    payload = {
        "format": CONFIG_FORMAT,
        "primary": {
            "source_id": "TENCENT_PRIMARY",
            "provider": "tencent",
            "format": "tencent_zh_csv",
            "path": "D:/data/600000.csv",
        },
        "backups": [
            {
                "source_id": "TENCENT_BACKUP",
                "provider": "tencent",
                "format": "tencent_zh_csv",
                "path": "D:/data/backup/600000.csv",
            }
        ],
        "cross_checks": [
            {
                "source_id": "LOCAL_CROSSCHECK",
                "provider": "tencent",
                "format": "standard_en_csv",
                "path": "D:/data/cross/raw_300534.csv",
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _std_decimal(value: str, column: str, row: int) -> Decimal:
    try:
        price = Decimal((value or "").strip())
    except InvalidOperation as exc:
        raise DataSourceRejected(f"row {row}: {column} is not a decimal price") from exc
    if not price.is_finite() or price <= 0:
        raise DataSourceRejected(f"row {row}: {column} must be positive")
    return price


def _std_date(value: str, row: int) -> datetime:
    try:
        date = datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise DataSourceRejected(f"row {row}: date must be YYYY-MM-DD") from exc
    return datetime(date.year, date.month, date.day, 15, 0, tzinfo=SHANGHAI)


def _std_instrument(path: Path) -> str:
    match = _STD_CODE.search(path.stem)
    if match is None:
        raise DataSourceRejected(
            "standard CSV filename must end with a six-digit code or market-prefixed code"
        )
    try:
        return to_synthetic_instrument(match.group(1))
    except MappingRejected as exc:
        raise DataSourceRejected(
            "standard CSV filename must end with a six-digit code or market-prefixed code"
        ) from exc


def _read_standard_en_csv(path: Path) -> tuple[SyntheticBar, ...]:
    """Read English-column daily CSV; the six-digit instrument code comes from the filename."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or any(
            name not in reader.fieldnames for name in _STD_REQUIRED
        ):
            raise DataSourceRejected(
                "standard CSV must carry date, open, close, high, low and volume columns"
            )
        instrument = _std_instrument(path)
        bars: list[SyntheticBar] = []
        for row_number, row in enumerate(reader, start=2):
            available = _std_date(row["date"], row_number)
            opened = _std_decimal(row["open"], "open", row_number)
            closed = _std_decimal(row["close"], "close", row_number)
            high = _std_decimal(row["high"], "high", row_number)
            low = _std_decimal(row["low"], "low", row_number)
            if high < max(opened, closed) or low > min(opened, closed) or high < low:
                raise DataSourceRejected(f"row {row_number}: OHLC range is inconsistent")
            try:
                volume = Decimal((row["volume"] or "").strip())
            except InvalidOperation as exc:
                raise DataSourceRejected(f"row {row_number}: volume must be numeric") from exc
            if not volume.is_finite() or volume < 0:
                raise DataSourceRejected(f"row {row_number}: volume must be a nonnegative integer")
            # Exports written from float columns carry tiny binary artifacts (e.g. .999999999).
            rounded = volume.to_integral_value(rounding=ROUND_HALF_UP)
            if abs(volume - rounded) > Decimal("0.000001"):
                raise DataSourceRejected(f"row {row_number}: volume must be a nonnegative integer")
            bars.append(
                SyntheticBar(
                    instrument, available, available, opened, high, low, closed, int(rounded)
                )
            )
    if not bars:
        raise DataSourceRejected("standard CSV has no bars")
    return tuple(bars)


_ADAPTERS: dict[str, Callable[[Path], tuple[SyntheticBar, ...]]] = {
    "tencent_zh_csv": read_daily_csv,
    "standard_en_csv": _read_standard_en_csv,
}


def load_daily_source(spec: DataSourceSpec) -> LoadedDailySource:
    """Dispatch one configured source to its adapter and record its file digest."""
    if not isinstance(spec, DataSourceSpec):
        raise DataSourceRejected("data source spec required")
    adapter = _ADAPTERS.get(spec.format)
    if adapter is None:
        raise DataSourceRejected(f"unsupported source format: {spec.format}")
    try:
        payload = spec.path.read_bytes()
    except OSError as exc:
        raise DataSourceRejected(f"cannot read source file: {exc}") from exc
    try:
        bars = adapter(spec.path)
    except LocalDailyRejected as exc:
        raise DataSourceRejected(str(exc)) from exc
    return LoadedDailySource(
        source_id=spec.source_id,
        format=spec.format,
        path=spec.path,
        digest=hashlib.sha256(payload).hexdigest(),
        bars=bars,
    )


def load_with_fallback(config: DataSourceConfig) -> FallbackLoad:
    """Load the primary source, otherwise the first loadable backup in configured order."""
    if not isinstance(config, DataSourceConfig):
        raise DataSourceRejected("data source config required")
    attempts: list[tuple[str, DataSourceSpec]] = [(_PRIMARY, config.primary)]
    attempts.extend((_BACKUP, item) for item in config.backups)
    failures: list[SourceFailure] = []
    for role, spec in attempts:
        try:
            loaded = load_daily_source(spec)
        except DataSourceRejected as exc:
            failures.append(SourceFailure(role=role, source_id=spec.source_id, reason=str(exc)))
            continue
        return FallbackLoad(loaded=loaded, role=role, failures=tuple(failures))
    raise AllDataSourcesFailed(tuple(failures))


def _bar_key(bar: SyntheticBar) -> str:
    day = bar.event_time.astimezone(SHANGHAI).date().isoformat()
    return f"{bar.instrument}@{day}"


def _index_bars(bars: tuple[SyntheticBar, ...], label: str) -> dict[str, SyntheticBar]:
    indexed: dict[str, SyntheticBar] = {}
    for bar in bars:
        key = _bar_key(bar)
        if key in indexed:
            raise DataSourceRejected(f"{label} has duplicate bar: {key}")
        indexed[key] = bar
    return indexed


def _compare_sources(primary: LoadedDailySource, cross: LoadedDailySource) -> CrossCheckResult:
    primary_bars = _index_bars(primary.bars, primary.source_id)
    cross_bars = _index_bars(cross.bars, cross.source_id)
    common = sorted(primary_bars.keys() & cross_bars.keys())
    mismatches: list[str] = []
    matched = 0
    for key in common:
        left = primary_bars[key]
        right = cross_bars[key]
        diffs = [
            f"{field} {getattr(left, field)} != {getattr(right, field)}"
            for field in ("open", "high", "low", "close", "volume_lots")
            if getattr(left, field) != getattr(right, field)
        ]
        if diffs:
            mismatches.append(f"{key}: " + ", ".join(diffs))
        else:
            matched += 1
    return CrossCheckResult(
        cross_source_id=cross.source_id,
        compared_bars=len(common),
        matched_bars=matched,
        mismatches=tuple(mismatches),
        missing_in_cross=tuple(sorted(primary_bars.keys() - cross_bars.keys())),
        missing_in_primary=tuple(sorted(cross_bars.keys() - primary_bars.keys())),
    )


def cross_check_sources(
    config: DataSourceConfig, *, primary: LoadedDailySource | None = None
) -> tuple[CrossCheckResult, ...]:
    """Compare the primary source against every cross-check source bar by bar."""
    if not isinstance(config, DataSourceConfig):
        raise DataSourceRejected("data source config required")
    loaded_primary = load_daily_source(config.primary) if primary is None else primary
    results: list[CrossCheckResult] = []
    for spec in config.cross_checks:
        try:
            loaded = load_daily_source(spec)
            results.append(_compare_sources(loaded_primary, loaded))
        except DataSourceRejected as exc:
            results.append(
                CrossCheckResult(
                    cross_source_id=spec.source_id,
                    compared_bars=0,
                    matched_bars=0,
                    mismatches=(),
                    missing_in_cross=(),
                    missing_in_primary=(),
                    error=str(exc),
                )
            )
    return tuple(results)


def render_config_summary(config: DataSourceConfig) -> str:
    lines = [
        f"配置摘要：{config_digest(config)}",
        f"主数据源：{config.primary.source_id}（{config.primary.format}，{config.primary.path}）",
        f"备用数据源：{len(config.backups)} 个",
    ]
    for index, spec in enumerate(config.backups, start=1):
        lines.append(f"- 备用{index}：{spec.source_id}（{spec.format}，{spec.path}）")
    lines.append(f"交叉校验数据源：{len(config.cross_checks)} 个")
    for index, spec in enumerate(config.cross_checks, start=1):
        lines.append(f"- 交叉{index}：{spec.source_id}（{spec.format}，{spec.path}）")
    return "\n".join(lines) + "\n"


def render_fallback_load(result: FallbackLoad) -> str:
    lines = [
        f"已加载数据源：{result.loaded.source_id}（角色：{result.role}，格式：{result.loaded.format}）",
        f"日线数量：{result.loaded.bar_count}",
        f"文件摘要：{result.loaded.digest}",
    ]
    if result.failures:
        lines.append("加载失败与回退：")
        lines.extend(
            f"- {failure.role} {failure.source_id}：{failure.reason}" for failure in result.failures
        )
    else:
        lines.append("回退记录：无（主数据源直接成功）")
    return "\n".join(lines) + "\n"


def render_cross_check(results: tuple[CrossCheckResult, ...]) -> str:
    if not results:
        return "未配置交叉校验数据源。\n"
    lines: list[str] = []
    for result in results:
        if result.error is not None:
            lines.append(f"交叉校验 {result.cross_source_id}：加载失败（{result.error}）")
            continue
        verdict = "一致" if result.ok else "不一致"
        lines.append(
            f"交叉校验 {result.cross_source_id}：{verdict}（比对 {result.compared_bars} 根，"
            f"一致 {result.matched_bars} 根，差异 {len(result.mismatches)} 根，"
            f"主源缺失 {len(result.missing_in_primary)} 根，"
            f"校验源缺失 {len(result.missing_in_cross)} 根）"
        )
        lines.extend(f"- 差异：{item}" for item in result.mismatches)
        lines.extend(f"- 校验源缺失：{item}" for item in result.missing_in_cross)
        lines.extend(f"- 主源缺失：{item}" for item in result.missing_in_primary)
    return "\n".join(lines) + "\n"
