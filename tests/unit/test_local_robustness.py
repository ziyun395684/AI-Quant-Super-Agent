from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from poc.backtest.local_daily_close import LocalBacktestRejected, run_local_close_backtest
from poc.backtest.local_daily_robustness import (
    RobustnessRejected,
    render_local_robustness_markdown,
    robustness_digest,
    run_local_robustness,
)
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


def test_base_and_stress_scenarios_match_direct_fixture(tmp_path):
    csv = _write_csv(tmp_path)
    store = tmp_path / "research.sqlite3"

    result = run_local_robustness(
        csv, store_path=store, config=CONFIG, thresholds=(10, 20, 40), fee_multipliers=(1, 2, 5)
    )

    assert [scenario.label for scenario in result.scenarios] == [
        "基准",
        "阈值 10 跳",
        "阈值 40 跳",
        "费用 ×2",
        "费用 ×5",
    ]
    base = result.scenarios[0]
    direct = run_local_close_backtest(csv, store_path=store, config=CONFIG)
    assert base.total_return == direct.total_return
    assert base.total_fees == direct.total_fees
    assert base.max_drawdown == direct.max_drawdown
    assert base.trades == sum(1 for point in direct.points if point.trade_units != 0)
    assert base.trades >= 1
    fee_scenario = result.scenarios[-1]
    assert fee_scenario.config.fee_per_change == 500
    assert fee_scenario.total_return <= base.total_return


def test_default_threshold_grid_and_stable_digest(tmp_path):
    csv = _write_csv(tmp_path)
    first = run_local_robustness(csv, store_path=tmp_path / "a.sqlite3", config=CONFIG)
    second = run_local_robustness(csv, store_path=tmp_path / "b.sqlite3", config=CONFIG)

    assert [scenario.label for scenario in first.scenarios] == [
        "基准",
        "阈值 10 跳",
        "阈值 40 跳",
        "费用 ×2",
        "费用 ×5",
    ]
    assert robustness_digest(first) == robustness_digest(second)


def test_invalid_grid_and_short_history_rejected(tmp_path):
    csv = _write_csv(tmp_path)
    store = tmp_path / "research.sqlite3"
    with pytest.raises(RobustnessRejected):
        run_local_robustness(csv, store_path=store, config=CONFIG, thresholds=())
    with pytest.raises(RobustnessRejected):
        run_local_robustness(csv, store_path=store, config=CONFIG, thresholds=(0, 20))
    with pytest.raises(RobustnessRejected):
        run_local_robustness(csv, store_path=store, config=CONFIG, fee_multipliers=(0, 2))
    with pytest.raises(RobustnessRejected):
        run_local_robustness(csv, store_path=store, config=CONFIG, thresholds=(True,))
    short_csv = tmp_path / "short.csv"
    short_csv.write_text(
        HEADER + "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n", encoding="utf-8"
    )
    with pytest.raises(LocalBacktestRejected):
        run_local_robustness(short_csv, store_path=store, config=CONFIG)


def test_markdown_states_local_boundary_and_scenarios(tmp_path):
    csv = _write_csv(tmp_path)
    result = run_local_robustness(csv, store_path=tmp_path / "r.sqlite3", config=CONFIG)

    text = render_local_robustness_markdown(result)

    assert text.startswith("## 稳健性与压力（本地合成夹具）")
    assert "| 基准 | 20 | 100 |" in text
    assert "| 费用 ×2 | 20 | 200 |" in text
    assert "| 阈值 40 跳 | 40 | 100 |" in text
    assert "不是正式 DEL-006" in text
    assert "自动判定合格阈值" in text


def test_cli_robustness_flag_appends_section(tmp_path):
    csv = _write_csv(tmp_path)
    database = tmp_path / "cli.sqlite"
    report_path = tmp_path / "reports" / "cli.md"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_research.py"),
            "--csv",
            str(csv),
            "--database",
            str(database),
            "--protocol-id",
            "SYNTH-ROBUST-1",
            "--attempt-id",
            "SYNTH-ROBUST-ATTEMPT-1",
            "--initial-cash",
            "1000000",
            "--threshold-ticks",
            "20",
            "--fee-per-change",
            "100",
            "--report",
            str(report_path),
            "--robustness",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "结果：COMPLETED" in completed.stdout
    assert "稳健性证据摘要：" in completed.stdout
    text = report_path.read_text(encoding="utf-8")
    assert "## 稳健性与压力（本地合成夹具）" in text
    assert "SYNTH-ROBUST-1" in text
