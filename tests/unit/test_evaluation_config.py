"""Tests for configurable evaluation defaults (JSON config + runtime injection)."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from poc.data.local_daily import evaluate_local_daily
from poc.data.synthetic_quality import (
    ADMISSION_CANDIDATE_THRESHOLD,
    EXPLORATORY_THRESHOLD,
    WEIGHTS,
)
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_CONFIG,
    EvaluationConfigError,
    config_digest,
    load_evaluation_config,
    render_provisional_defaults_markdown,
)

CSV = (
    "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
)


def _write_config(tmp_path, doc):
    path = tmp_path / "eval.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def test_load_default_config_file_matches_builtin(tmp_path):
    root = Path(__file__).resolve().parents[2]
    shipped = root / "config" / "evaluation_defaults.json"
    cfg = load_evaluation_config(shipped)
    assert cfg.strategy == DEFAULT_CONFIG.strategy
    assert cfg.weights == DEFAULT_CONFIG.weights
    assert cfg.data_quality == DEFAULT_CONFIG.data_quality
    assert cfg.return_normalization == DEFAULT_CONFIG.return_normalization
    assert cfg.drawdown_normalization == DEFAULT_CONFIG.drawdown_normalization
    assert config_digest(cfg) == config_digest(DEFAULT_CONFIG)


def test_load_partial_config_fills_defaults(tmp_path):
    cfg = load_evaluation_config(_write_config(tmp_path, {"strategy": {"min_completed_trades": 9}}))
    assert cfg.strategy.min_completed_trades == 9
    assert cfg.strategy.max_drawdown_pct == DEFAULT_CONFIG.strategy.max_drawdown_pct
    assert cfg.weights == DEFAULT_CONFIG.weights
    assert cfg.data_quality.admission_candidate == ADMISSION_CANDIDATE_THRESHOLD


def test_load_config_overrides_all_sections(tmp_path):
    cfg = load_evaluation_config(
        _write_config(
            tmp_path,
            {
                "strategy": {"min_total_return_pct": "5", "max_drawdown_pct": "10"},
                "weights": {
                    **{k: "10" for k in WEIGHTS if k != "completeness"},
                    "completeness": "30",
                },
                "data_quality": {"admission_candidate": "90", "exploratory": "70"},
                "return_normalization": {"worst": "2", "best": "18"},
            },
        )
    )
    assert cfg.strategy.min_total_return_pct == Decimal(5)
    assert cfg.weights["completeness"] == Decimal(30)
    assert cfg.data_quality.exploratory == Decimal(70)
    assert cfg.return_normalization.worst == Decimal(2)
    assert cfg.drawdown_normalization == DEFAULT_CONFIG.drawdown_normalization
    assert config_digest(cfg) != config_digest(DEFAULT_CONFIG)


@pytest.mark.parametrize(
    "doc",
    [
        {"unknown_section": {}},
        {"strategy": {"bad_key": 1}},
        {"weights": {"completeness": "30"}},
        {"weights": {"not_a_dimension": "0"}},
        {"data_quality": {"admission_candidate": "50", "exploratory": "80"}},
        {"return_normalization": {"worst": "1", "best": "1"}},
        {"strategy": {"min_total_return_pct": "NaN"}},
    ],
)
def test_invalid_config_rejected(tmp_path, doc):
    with pytest.raises(EvaluationConfigError):
        load_evaluation_config(_write_config(tmp_path, doc))


def test_missing_config_file_rejected(tmp_path):
    with pytest.raises(EvaluationConfigError):
        load_evaluation_config(tmp_path / "missing.json")


def test_config_digest_stable_and_source_excluded(tmp_path):
    path = _write_config(tmp_path, {"strategy": {"min_completed_trades": 4}})
    cfg = load_evaluation_config(path)
    assert config_digest(cfg) == config_digest(cfg)
    from dataclasses import replace

    other = replace(cfg, source="another-source")
    assert config_digest(other) == config_digest(cfg)


def test_render_shows_effective_values_and_non_final(tmp_path):
    cfg = load_evaluation_config(
        _write_config(tmp_path, {"strategy": {"min_total_return_pct": "7"}})
    )
    report = render_provisional_defaults_markdown(cfg)
    assert "非最终" in report
    assert cfg.source in report
    assert "总收益率 ≥ 7%" in report
    assert config_digest(cfg) in report


def test_quality_uses_injected_weights_and_thresholds(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text(CSV, encoding="utf-8")
    from datetime import datetime
    from zoneinfo import ZoneInfo

    as_of = datetime(2021, 1, 7, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    default_report = evaluate_local_daily(csv, as_of=as_of)
    injected_report = evaluate_local_daily(
        csv,
        as_of=as_of,
        weights=DEFAULT_CONFIG.weights,
        admission_threshold=Decimal(95),
        exploratory_threshold=Decimal(70),
    )
    assert default_report.exploratory_threshold == EXPLORATORY_THRESHOLD
    assert injected_report.exploratory_threshold == Decimal(70)
    assert injected_report.score == default_report.score
    assert injected_report.disposition == default_report.disposition


def test_quality_rejects_invalid_injected_thresholds(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text(CSV, encoding="utf-8")
    from datetime import datetime
    from zoneinfo import ZoneInfo

    as_of = datetime(2021, 1, 7, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    with pytest.raises(ValueError):
        evaluate_local_daily(
            csv, as_of=as_of, exploratory_threshold=Decimal(50), admission_threshold=Decimal(50)
        )
    with pytest.raises(ValueError):
        evaluate_local_daily(
            csv,
            as_of=as_of,
            weights={"completeness": Decimal(30)},
        )
