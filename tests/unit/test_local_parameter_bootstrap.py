"""Local parameter search and bootstrap resampling on the fixed-close fixture."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from poc.backtest.local_daily_analysis import (
    AnalysisRejected,
    bootstrap_digest,
    parameter_search_digest,
    render_bootstrap_markdown,
    render_parameter_search_markdown,
    run_local_bootstrap,
    run_local_parameter_search,
)
from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=100)


def _write_csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + ROWS, encoding="utf-8")
    return path


def test_parameter_search_matches_direct_fixture(tmp_path):
    csv = _write_csv(tmp_path)
    store = tmp_path / "research.sqlite3"

    result = run_local_parameter_search(
        csv, store_path=store, config=CONFIG, thresholds=(40, 10, 20, 20)
    )

    assert [row.threshold_ticks for row in result.rows] == [10, 20, 40]
    direct = run_local_close_backtest(csv, store_path=store, config=CONFIG)
    base = next(row for row in result.rows if row.threshold_ticks == 20)
    assert base.total_return == direct.total_return
    assert base.total_fees == direct.total_fees
    assert base.max_drawdown == direct.max_drawdown
    assert base.trades == sum(1 for point in direct.points if point.trade_units != 0)
    expected = max(result.rows, key=lambda row: (row.total_return, -row.threshold_ticks))
    assert result.best == expected
    assert parameter_search_digest(result) == parameter_search_digest(result)
    markdown = render_parameter_search_markdown(result)
    assert "机械排序首位阈值" in markdown
    assert "不是正式 BT-009 验收" in markdown


@pytest.mark.parametrize(
    ("thresholds", "config"),
    [
        ((), CONFIG),
        ((0,), CONFIG),
        ((-1,), CONFIG),
        ((True,), CONFIG),
        ([10], CONFIG),
        ((10,), object()),
    ],
)
def test_parameter_search_rejects_invalid_input(tmp_path, thresholds, config):
    csv = _write_csv(tmp_path)
    with pytest.raises(AnalysisRejected):
        run_local_parameter_search(
            csv, store_path=tmp_path / "r.sqlite3", config=config, thresholds=thresholds
        )


def test_bootstrap_is_deterministic_and_seed_sensitive(tmp_path):
    csv = _write_csv(tmp_path)
    store = tmp_path / "research.sqlite3"

    first = run_local_bootstrap(csv, store_path=store, config=CONFIG, seed=7, samples=60)
    second = run_local_bootstrap(csv, store_path=store, config=CONFIG, seed=7, samples=60)
    other = run_local_bootstrap(csv, store_path=store, config=CONFIG, seed=8, samples=60)

    assert first == second
    assert bootstrap_digest(first) == bootstrap_digest(second)
    assert bootstrap_digest(first) != bootstrap_digest(other)
    direct = run_local_close_backtest(csv, store_path=store, config=CONFIG)
    assert first.base_total_return == direct.total_return
    assert first.p05 <= first.p50 <= first.p95
    assert 0 <= first.positive_cases <= first.samples
    markdown = render_bootstrap_markdown(first)
    assert "种子：7" in markdown
    assert "正收益样本：" in markdown
    assert f"/ {first.samples}" in markdown
    assert "不是正式 BT-011 验收" in markdown


@pytest.mark.parametrize(
    ("seed", "samples"),
    [
        (-1, 10),
        (True, 10),
        (0, 0),
        (0, 10_001),
        (0, True),
    ],
)
def test_bootstrap_rejects_invalid_input(tmp_path, seed, samples):
    csv = _write_csv(tmp_path)
    with pytest.raises(AnalysisRejected):
        run_local_bootstrap(
            csv,
            store_path=tmp_path / "r.sqlite3",
            config=CONFIG,
            seed=seed,
            samples=samples,
        )


def test_cli_appends_parameter_search_and_bootstrap_sections(tmp_path):
    csv = _write_csv(tmp_path)
    report = tmp_path / "report.md"
    command = [
        sys.executable,
        str(ROOT / "scripts" / "run_local_research.py"),
        "--csv",
        str(csv),
        "--database",
        str(tmp_path / "research.sqlite3"),
        "--protocol-id",
        "SYNTH-ANALYSIS",
        "--attempt-id",
        "SYNTH-ANALYSIS-ATTEMPT",
        "--parameter-search",
        "--bootstrap",
        "--bootstrap-seed",
        "3",
        "--bootstrap-samples",
        "40",
        "--report",
        str(report),
    ]
    completed = subprocess.run(
        command, check=False, capture_output=True, text=True, encoding="utf-8"
    )
    assert completed.returncode == 0, completed.stderr
    assert "参数搜索证据摘要：" in completed.stdout
    assert "重采样证据摘要：" in completed.stdout
    text = report.read_text(encoding="utf-8")
    assert "## 参数搜索（本地合成夹具）" in text
    assert "## 蒙特卡洛重采样（本地合成夹具）" in text
    assert "种子：3；重采样：40 次" in text
