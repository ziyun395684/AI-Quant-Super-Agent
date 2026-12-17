from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from poc.data.local_daily import SHANGHAI
from poc.data.local_data_sources import (
    CONFIG_FORMAT,
    AllDataSourcesFailed,
    DataSourceConfig,
    DataSourceRejected,
    DataSourceSpec,
    LoadedDailySource,
    config_digest,
    config_to_payload,
    cross_check_sources,
    load_daily_source,
    load_data_source_config,
    load_with_fallback,
    parse_data_source_config,
    render_config_summary,
    render_cross_check,
    render_data_source_template,
    render_fallback_load,
)

ROOT = Path(__file__).resolve().parents[2]
ZH_HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率\n"
ZH_ROWS = (
    "2021-01-04,600000,7.28,7.33,7.37,7.19,629069,606364960.0,2.46,0.14,0.01,0.21\n"
    "2021-01-05,600000,7.32,7.32,7.32,7.16,538592,517135744.0,2.18,-0.14,-0.01,0.18\n"
    "2021-01-06,600000,7.31,7.29,7.35,7.25,410000,299000000.0,1.36,-0.41,-0.03,0.14\n"
)
EN_HEADER = "date,open,close,high,low,volume,turnover,amount,vwap\n"
EN_ROWS = (
    "2020-01-02,5.96,5.98,6.03,5.91,8888276.0,0.0297,52986000.0,5.96\n"
    "2020-01-03,6.0,6.04,6.15,5.92,9603426.0,0.0321,57876500.0,6.02\n"
    "2020-01-06,5.96,5.98,6.07,5.92,7301225.999999999,0.03,1.0,5.97\n"
)


def _zh_csv(tmp_path: Path, name: str = "600000.csv", rows: str = ZH_ROWS) -> Path:
    path = tmp_path / name
    path.write_text(ZH_HEADER + rows, encoding="utf-8")
    return path


def _en_csv(tmp_path: Path, name: str = "raw_300534.csv", rows: str = EN_ROWS) -> Path:
    path = tmp_path / name
    path.write_text(EN_HEADER + rows, encoding="utf-8")
    return path


def _spec(source_id: str, path: Path, *, source_format: str = "tencent_zh_csv") -> dict[str, str]:
    return {
        "source_id": source_id,
        "provider": "tencent",
        "format": source_format,
        "path": str(path),
    }


def _config(
    tmp_path: Path,
    *,
    backups: list[dict[str, str]] | None = None,
    cross_checks: list[dict[str, str]] | None = None,
    primary_path: Path | None = None,
) -> dict[str, object]:
    primary = primary_path if primary_path is not None else _zh_csv(tmp_path)
    return {
        "format": CONFIG_FORMAT,
        "primary": _spec("PRIMARY", primary),
        "backups": backups or [],
        "cross_checks": cross_checks or [],
    }


def _write_config(tmp_path: Path, payload: object, name: str = "sources.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_data_sources.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_template_is_valid_and_round_trips():
    payload = json.loads(render_data_source_template())
    config = parse_data_source_config(payload)
    assert config.primary.source_id == "TENCENT_PRIMARY"
    assert len(config.backups) == 1
    assert len(config.cross_checks) == 1
    assert config_to_payload(config) == payload
    assert config_digest(config) == config_digest(parse_data_source_config(payload))
    summary = render_config_summary(config)
    assert "主数据源：TENCENT_PRIMARY" in summary
    assert "备用数据源：1 个" in summary
    assert "交叉校验数据源：1 个" in summary


def test_parse_config_defaults_roles_and_digest_sensitivity(tmp_path):
    primary = _zh_csv(tmp_path)
    config = parse_data_source_config(
        {"format": CONFIG_FORMAT, "primary": _spec("PRIMARY", primary)}
    )
    assert config.backups == ()
    assert config.cross_checks == ()
    baseline = config_digest(config)

    with_backup = parse_data_source_config(_config(tmp_path, backups=[_spec("B1", primary)]))
    assert config_digest(with_backup) != baseline
    assert config_digest(with_backup) == config_digest(with_backup)

    changed_path = parse_data_source_config(
        {"format": CONFIG_FORMAT, "primary": _spec("PRIMARY", primary.parent / "other.csv")}
    )
    assert config_digest(changed_path) != baseline


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda _p: [], "must be an object"),
        (lambda _p: {"format": "wrong-v1", "primary": {}}, "format must be"),
        (lambda _p: {"format": CONFIG_FORMAT}, "requires a primary"),
        (lambda _p: {"format": CONFIG_FORMAT, "primary": {}, "extra": 1}, "unknown keys"),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": {**_spec("P", Path("a.csv")), "extra": "x"},
            },
            "unknown keys",
        ),
        (
            lambda _p: {"format": CONFIG_FORMAT, "primary": {"source_id": "P"}},
            "missing keys",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": {**_spec("P", Path("a.csv")), "format": "unknown"},
            },
            "unsupported format",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": {**_spec("P", Path("a.csv")), "source_id": "bad id"},
            },
            "source_id must match",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": {**_spec("P", Path("a.csv")), "path": "  "},
            },
            "path must be 1..4096",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": {**_spec("P", Path("a.csv")), "path": "a\x00b"},
            },
            "NUL",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": _spec("P", Path("a.csv")),
                "backups": "not-a-list",
            },
            "must be a list",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": _spec("P", Path("a.csv")),
                "backups": [_spec("p", Path("b.csv"))],
            },
            "duplicate source_id",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": _spec("P", Path("a.csv")),
                "backups": [_spec("B", Path("b.csv")), _spec("b", Path("c.csv"))],
            },
            "duplicate source_id",
        ),
        (
            lambda _p: {
                "format": CONFIG_FORMAT,
                "primary": _spec("P", Path("a.csv")),
                "cross_checks": [123],
            },
            "must be an object",
        ),
    ],
)
def test_parse_config_rejects_bad_shape(mutate, match):
    with pytest.raises(DataSourceRejected, match=match):
        parse_data_source_config(mutate(None))


def test_load_config_file_errors_and_success(tmp_path):
    payload = _config(tmp_path)
    path = _write_config(tmp_path, payload)
    config = load_data_source_config(path)
    assert config.primary.source_id == "PRIMARY"

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(DataSourceRejected, match="not valid JSON"):
        load_data_source_config(broken)

    list_file = tmp_path / "list.json"
    list_file.write_text("[]", encoding="utf-8")
    with pytest.raises(DataSourceRejected, match="must be an object"):
        load_data_source_config(list_file)

    with pytest.raises(DataSourceRejected, match="cannot read"):
        load_data_source_config(tmp_path / "missing.json")


def test_tencent_adapter_unified_load_and_digest(tmp_path):
    path = _zh_csv(tmp_path)
    spec = DataSourceSpec("PRIMARY", "tencent", "tencent_zh_csv", path)
    loaded = load_daily_source(spec)
    assert loaded.source_id == "PRIMARY"
    assert loaded.format == "tencent_zh_csv"
    assert loaded.bar_count == 3
    assert loaded.digest == hashlib.sha256(path.read_bytes()).hexdigest()
    assert loaded.bars[0].instrument == "SYN_600000"
    assert loaded.bars[0].close == Decimal("7.33")


def test_standard_adapter_loads_english_csv_and_infers_code(tmp_path):
    path = _en_csv(tmp_path)
    spec = DataSourceSpec("CROSS", "tencent", "standard_en_csv", path)
    loaded = load_daily_source(spec)
    assert loaded.bar_count == 3
    assert {bar.instrument for bar in loaded.bars} == {"SYN_300534"}
    assert str(loaded.bars[0].close) == "5.98"
    assert loaded.bars[0].volume_lots == 8888276
    assert loaded.bars[2].volume_lots == 7301226
    assert loaded.bars[0].available_at.astimezone(SHANGHAI).hour == 15


def test_standard_adapter_rejects_bad_files(tmp_path):
    no_code = _en_csv(tmp_path, name="daily.csv")
    with pytest.raises(DataSourceRejected, match="six-digit code"):
        load_daily_source(DataSourceSpec("S", "tencent", "standard_en_csv", no_code))

    bad_header = tmp_path / "raw_300534.csv"
    bad_header.write_text("date,open,close\n2020-01-02,5.0,5.1\n", encoding="utf-8")
    with pytest.raises(DataSourceRejected, match="date, open, close"):
        load_daily_source(DataSourceSpec("S", "tencent", "standard_en_csv", bad_header))

    bad_ohlc = _en_csv(tmp_path, rows="2020-01-02,5.96,5.98,5.90,6.10,100.0,,,,,\n")
    with pytest.raises(DataSourceRejected, match="OHLC range is inconsistent"):
        load_daily_source(DataSourceSpec("S", "tencent", "standard_en_csv", bad_ohlc))

    bad_volume = _en_csv(tmp_path, rows="2020-01-02,5.96,5.98,6.03,5.91,100.5,,,,,\n")
    with pytest.raises(DataSourceRejected, match="nonnegative integer"):
        load_daily_source(DataSourceSpec("S", "tencent", "standard_en_csv", bad_volume))

    bad_price = _en_csv(tmp_path, rows="2020-01-02,5.96,5.98,6.03,-5.91,100,,,,,\n")
    with pytest.raises(DataSourceRejected, match="must be positive"):
        load_daily_source(DataSourceSpec("S", "tencent", "standard_en_csv", bad_price))

    empty = tmp_path / "empty_300534.csv"
    empty.write_text(EN_HEADER, encoding="utf-8")
    with pytest.raises(DataSourceRejected, match="no bars"):
        load_daily_source(DataSourceSpec("S", "tencent", "standard_en_csv", empty))


def test_load_daily_source_rejects_unknown_format_and_missing_file(tmp_path):
    spec = DataSourceSpec("S", "vendor", "mystery", tmp_path / "x.csv")
    with pytest.raises(DataSourceRejected, match="unsupported source format"):
        load_daily_source(spec)

    missing = DataSourceSpec("S", "tencent", "tencent_zh_csv", tmp_path / "missing.csv")
    with pytest.raises(DataSourceRejected, match="cannot read source file"):
        load_daily_source(missing)

    with pytest.raises(DataSourceRejected, match="spec required"):
        load_daily_source("not-a-spec")  # type: ignore[arg-type]


def test_load_with_fallback_primary_success_no_failures(tmp_path):
    path = _zh_csv(tmp_path)
    config = parse_data_source_config(_config(tmp_path, backups=[_spec("B1", path)]))
    result = load_with_fallback(config)
    assert result.used_fallback is False
    assert result.role == "primary"
    assert result.loaded.source_id == "PRIMARY"
    assert result.failures == ()
    rendered = render_fallback_load(result)
    assert "已加载数据源：PRIMARY" in rendered
    assert "回退记录：无" in rendered


def test_load_with_fallback_uses_first_loadable_backup_in_order(tmp_path):
    backup_ok = _zh_csv(tmp_path, name="backup_ok.csv")
    backup_later = _zh_csv(tmp_path, name="backup_later.csv")
    payload = _config(
        tmp_path,
        primary_path=tmp_path / "missing_primary.csv",
        backups=[
            _spec("BROKEN_BACKUP", tmp_path / "missing_backup.csv"),
            _spec("BACKUP_OK", backup_ok),
            _spec("BACKUP_LATER", backup_later),
        ],
    )
    config = parse_data_source_config(payload)
    result = load_with_fallback(config)
    assert result.used_fallback is True
    assert result.role == "backup"
    assert result.loaded.source_id == "BACKUP_OK"
    assert [failure.source_id for failure in result.failures] == ["PRIMARY", "BROKEN_BACKUP"]
    assert [failure.role for failure in result.failures] == ["primary", "backup"]
    rendered = render_fallback_load(result)
    assert "角色：backup" in rendered
    assert "加载失败与回退：" in rendered
    assert "primary PRIMARY" in rendered


def test_load_with_fallback_all_failed_raises_with_failures(tmp_path):
    payload = _config(
        tmp_path,
        primary_path=tmp_path / "no_primary.csv",
        backups=[_spec("NO_BACKUP", tmp_path / "no_backup.csv")],
    )
    config = parse_data_source_config(payload)
    with pytest.raises(AllDataSourcesFailed) as caught:
        load_with_fallback(config)
    assert [failure.source_id for failure in caught.value.failures] == ["PRIMARY", "NO_BACKUP"]
    assert "NO_BACKUP" in str(caught.value)

    with pytest.raises(DataSourceRejected, match="config required"):
        load_with_fallback("bad")  # type: ignore[arg-type]


def test_cross_check_identical_sources_ok(tmp_path):
    primary = _zh_csv(tmp_path, name="primary.csv")
    cross = _zh_csv(tmp_path, name="cross.csv")
    config = parse_data_source_config(
        _config(tmp_path, primary_path=primary, cross_checks=[_spec("CROSS", cross)])
    )
    results = cross_check_sources(config)
    assert len(results) == 1
    result = results[0]
    assert result.ok is True
    assert result.cross_source_id == "CROSS"
    assert (result.compared_bars, result.matched_bars) == (3, 3)
    assert result.mismatches == ()
    assert result.missing_in_cross == ()
    assert result.missing_in_primary == ()
    rendered = render_cross_check(results)
    assert "交叉校验 CROSS：一致" in rendered


def test_cross_check_reports_field_mismatches(tmp_path):
    primary = _zh_csv(tmp_path, name="primary.csv")
    altered = ZH_ROWS.replace(
        "2021-01-05,600000,7.32,7.32,7.32,7.16,538592",
        "2021-01-05,600000,7.32,7.40,7.45,7.16,500000",
    )
    cross = _zh_csv(tmp_path, name="cross.csv", rows=altered)
    config = parse_data_source_config(
        _config(tmp_path, primary_path=primary, cross_checks=[_spec("CROSS", cross)])
    )
    results = cross_check_sources(config)
    result = results[0]
    assert result.ok is False
    assert (result.compared_bars, result.matched_bars) == (3, 2)
    assert len(result.mismatches) == 1
    detail = result.mismatches[0]
    assert "SYN_600000@2021-01-05" in detail
    assert "close 7.32 != 7.40" in detail
    assert "volume_lots 538592 != 500000" in detail
    rendered = render_cross_check(results)
    assert "交叉校验 CROSS：不一致" in rendered
    assert "- 差异：" in rendered


def test_cross_check_reports_missing_and_extra_bars(tmp_path):
    primary = _zh_csv(tmp_path, name="primary.csv")
    cross_rows = (
        "2021-01-04,600000,7.28,7.33,7.37,7.19,629069,606364960.0,2.46,0.14,0.01,0.21\n"
        "2021-01-07,600000,7.35,7.31,7.36,7.24,400000,290000000.0,1.20,0.20,0.01,0.10\n"
    )
    cross = _zh_csv(tmp_path, name="cross.csv", rows=cross_rows)
    config = parse_data_source_config(
        _config(tmp_path, primary_path=primary, cross_checks=[_spec("CROSS", cross)])
    )
    result = cross_check_sources(config)[0]
    assert result.ok is False
    assert (result.compared_bars, result.matched_bars) == (1, 1)
    assert result.missing_in_cross == ("SYN_600000@2021-01-05", "SYN_600000@2021-01-06")
    assert result.missing_in_primary == ("SYN_600000@2021-01-07",)
    rendered = render_cross_check((result,))
    assert "- 校验源缺失：SYN_600000@2021-01-05" in rendered
    assert "- 主源缺失：SYN_600000@2021-01-07" in rendered


def test_cross_check_records_load_failure_and_no_cross_checks(tmp_path):
    payload = _config(
        tmp_path,
        primary_path=_zh_csv(tmp_path),
        cross_checks=[_spec("BROKEN_CROSS", tmp_path / "missing_cross.csv")],
    )
    config = parse_data_source_config(payload)
    result = cross_check_sources(config)[0]
    assert result.ok is False
    assert result.error is not None
    assert "cannot read source file" in result.error
    assert render_cross_check((result,)).startswith("交叉校验 BROKEN_CROSS：加载失败")

    empty_config = parse_data_source_config(_config(tmp_path))
    assert cross_check_sources(empty_config) == ()
    assert render_cross_check(()) == "未配置交叉校验数据源。\n"


def test_cross_check_rejects_duplicate_bars_and_honours_preloaded_primary(tmp_path):
    duplicate_rows = ZH_ROWS + (
        "2021-01-06,600000,7.31,7.30,7.35,7.25,410000,299000000.0,1.36,-0.41,-0.03,0.14\n"
    )
    primary = _zh_csv(tmp_path, name="dup_primary.csv", rows=duplicate_rows)
    cross = _zh_csv(tmp_path, name="cross.csv")
    config = parse_data_source_config(
        _config(tmp_path, primary_path=primary, cross_checks=[_spec("CROSS", cross)])
    )
    result = cross_check_sources(config)[0]
    assert result.ok is False
    assert result.error is not None
    assert "duplicate bar" in result.error

    clean_primary = _zh_csv(tmp_path, name="clean_primary.csv")
    clean_config = parse_data_source_config(
        _config(tmp_path, primary_path=clean_primary, cross_checks=[_spec("CROSS", cross)])
    )
    loaded = load_daily_source(clean_config.primary)
    # Preloaded primary is used as-is when it differs from the configured file.
    fake_primary = LoadedDailySource(
        source_id="PRELOADED",
        format="tencent_zh_csv",
        path=clean_primary,
        digest="0" * 64,
        bars=(
            replace(loaded.bars[0], close=loaded.bars[0].close + Decimal("0.01")),
            *loaded.bars[1:],
        ),
    )
    mismatched = cross_check_sources(clean_config, primary=fake_primary)[0]
    assert mismatched.ok is False
    assert len(mismatched.mismatches) == 1
    with pytest.raises(DataSourceRejected, match="config required"):
        cross_check_sources("bad")  # type: ignore[arg-type]


def test_cli_template_and_argument_errors(tmp_path):
    template = _cli("--print-template")
    assert template.returncode == 0, template.stderr
    assert json.loads(template.stdout)["format"] == CONFIG_FORMAT

    no_action = _cli("--config", str(tmp_path / "x.json"))
    assert no_action.returncode == 2
    assert "exactly one action flag is required" in no_action.stderr

    two_actions = _cli("--print-template", "--validate")
    assert two_actions.returncode == 2
    assert "exactly one action flag is required" in two_actions.stderr

    missing_config = _cli("--validate")
    assert missing_config.returncode == 2
    assert "--config is required" in missing_config.stderr


def test_cli_validate_load_cross_check_and_failures(tmp_path):
    primary = _zh_csv(tmp_path, name="primary.csv")
    cross = _zh_csv(tmp_path, name="cross.csv")
    good_payload = _config(
        tmp_path,
        primary_path=primary,
        backups=[_spec("MISSING_BACKUP", tmp_path / "missing_backup.csv")],
        cross_checks=[_spec("CROSS", cross)],
    )
    good_config = _write_config(tmp_path, good_payload)

    validated = _cli("--config", str(good_config), "--validate")
    assert validated.returncode == 0, validated.stderr
    assert "配置摘要：" in validated.stdout
    assert "主数据源：PRIMARY" in validated.stdout
    assert "备用数据源：1 个" in validated.stdout

    loaded = _cli("--config", str(good_config), "--load")
    assert loaded.returncode == 0, loaded.stderr
    assert "已加载数据源：PRIMARY" in loaded.stdout
    assert "日线数量：3" in loaded.stdout

    checked = _cli("--config", str(good_config), "--cross-check")
    assert checked.returncode == 0, checked.stderr
    assert "交叉校验 CROSS：一致" in checked.stdout

    fallback_payload = _config(
        tmp_path,
        primary_path=tmp_path / "missing_primary.csv",
        backups=[_spec("BACKUP_OK", primary)],
    )
    fallback_config = _write_config(tmp_path, fallback_payload, name="fallback.json")
    fallback = _cli("--config", str(fallback_config), "--load")
    assert fallback.returncode == 0, fallback.stderr
    assert "已加载数据源：BACKUP_OK（角色：backup" in fallback.stdout
    assert "加载失败与回退：" in fallback.stdout

    all_broken = _write_config(
        tmp_path,
        _config(tmp_path, primary_path=tmp_path / "none.csv"),
        name="broken_all.json",
    )
    failed = _cli("--config", str(all_broken), "--load")
    assert failed.returncode == 2
    assert "错误：" in failed.stderr

    altered = ZH_ROWS.replace(
        "2021-01-06,600000,7.31,7.29,7.35,7.25,410000",
        "2021-01-06,600000,7.31,7.31,7.35,7.25,410000",
    )
    mismatch_cross = _zh_csv(tmp_path, name="mismatch_cross.csv", rows=altered)
    mismatch_payload = _config(
        tmp_path,
        primary_path=primary,
        cross_checks=[_spec("CROSS", mismatch_cross)],
    )
    mismatch_config = _write_config(tmp_path, mismatch_payload, name="mismatch.json")
    mismatch = _cli("--config", str(mismatch_config), "--cross-check")
    assert mismatch.returncode == 2
    assert "交叉校验 CROSS：不一致" in mismatch.stdout

    bad_config = tmp_path / "bad.json"
    bad_config.write_text("{oops", encoding="utf-8")
    invalid = _cli("--config", str(bad_config), "--validate")
    assert invalid.returncode == 2
    assert "错误：" in invalid.stderr


def test_standard_adapter_accepts_preloaded_dataclass_config(tmp_path):
    en_path = _en_csv(tmp_path)
    config = DataSourceConfig(
        primary=DataSourceSpec("PRIMARY", "tencent", "standard_en_csv", en_path)
    )
    result = load_with_fallback(config)
    assert result.loaded.source_id == "PRIMARY"
    assert result.loaded.bar_count == 3


REAL_EN_CSV = Path(r"D:\操盘\_bt\data\raw_300534.csv")


def test_standard_adapter_real_local_sample_when_present():
    if not REAL_EN_CSV.exists():
        pytest.skip("local English-column sample CSV not present")
    loaded = load_daily_source(
        DataSourceSpec("LOCAL_RAW", "tencent", "standard_en_csv", REAL_EN_CSV)
    )
    assert loaded.bar_count > 100
    assert {bar.instrument for bar in loaded.bars} == {"SYN_300534"}
