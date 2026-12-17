from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from poc.backtest.local_cost_stress import (
    COST_STRESS_FORMAT,
    DEFAULT_COST_MULTIPLIERS,
    CostStressRejected,
    cost_stress_digest,
    cost_stress_evidence,
    render_cost_stress_markdown,
    run_local_cost_stress,
)
from poc.backtest.local_daily_close import LocalBacktestRejected, run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
RISING_ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.30,7.60,7.65,7.16,538592\n"
    "2021-01-06,600000,7.60,7.90,8.00,7.55,410000\n"
    "2021-01-07,600000,7.90,8.20,8.30,7.85,390000\n"
    "2021-01-08,600000,8.20,8.50,8.60,8.10,380000\n"
)
FALLING_ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
CROSSING = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=40)
ALL_PROFITABLE = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=5)
ALL_LOSS = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=100)


def _write_csv(tmp_path: Path, rows: str, name: str = "600000.csv") -> Path:
    path = tmp_path / name
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_research.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_scenarios_match_direct_fixture_and_zero_fee_counterfactual(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    store = tmp_path / "research.sqlite3"

    result = run_local_cost_stress(csv, store_path=store, config=CROSSING, multipliers=(0, 1, 2))

    assert [item.label for item in result.scenarios] == ["费用 ×0", "费用 ×1", "费用 ×2"]
    assert [item.config.fee_per_change for item in result.scenarios] == [0, 40, 80]
    direct = run_local_close_backtest(csv, store_path=store, config=CROSSING)
    base = result.scenarios[1]
    assert base.total_fees == direct.total_fees
    assert base.total_return == direct.total_return
    assert base.max_drawdown == direct.max_drawdown
    assert base.trades == sum(1 for point in direct.points if point.trade_units != 0)
    assert base.return_delta_vs_base == 0
    zero_fee = result.scenarios[0]
    assert zero_fee.total_fees == 0
    assert zero_fee.total_return > base.total_return
    assert zero_fee.return_delta_vs_base is not None
    assert zero_fee.return_delta_vs_base > 0


def test_default_multiplier_grid_and_stable_digest(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    first = run_local_cost_stress(csv, store_path=tmp_path / "a.sqlite3", config=CROSSING)
    second = run_local_cost_stress(csv, store_path=tmp_path / "b.sqlite3", config=CROSSING)

    assert [item.multiplier for item in first.scenarios] == list(DEFAULT_COST_MULTIPLIERS)
    assert cost_stress_digest(first) == cost_stress_digest(second)
    assert cost_stress_evidence(first) == cost_stress_evidence(second)


def test_evidence_is_canonical_json_with_format_and_facts(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    result = run_local_cost_stress(
        csv, store_path=tmp_path / "e.sqlite3", config=CROSSING, multipliers=(2, 1, 2)
    )
    assert [item.multiplier for item in result.scenarios] == [1, 2]
    payload = json.loads(cost_stress_evidence(result).decode("ascii"))
    assert payload["format"] == COST_STRESS_FORMAT
    assert payload["base"] == {
        "fee_per_change": 40,
        "initial_cash": 1_000_000,
        "threshold_ticks": 20,
    }
    assert [row["multiplier"] for row in payload["scenarios"]] == [1, 2]
    assert payload["scenarios"][0]["fee_per_change"] == 40
    assert payload["scenarios"][1]["fee_per_change"] == 80
    assert isinstance(payload["scenarios"][0]["total_return"], str)
    assert payload["scenarios"][0]["total_fees"] == 40


def test_digest_sensitive_to_fee_config_and_grid(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    base = run_local_cost_stress(
        csv, store_path=tmp_path / "s.sqlite3", config=CROSSING, multipliers=(1, 2)
    )
    other_fee = run_local_cost_stress(
        csv,
        store_path=tmp_path / "s.sqlite3",
        config=FixedThreshold(1_000_000, 20, 50),
        multipliers=(1, 2),
    )
    other_grid = run_local_cost_stress(
        csv, store_path=tmp_path / "s.sqlite3", config=CROSSING, multipliers=(1, 3)
    )
    assert cost_stress_digest(base) != cost_stress_digest(other_fee)
    assert cost_stress_digest(base) != cost_stress_digest(other_grid)


def test_summary_covers_all_profitable_crossing_and_all_unprofitable(tmp_path):
    rising = _write_csv(tmp_path, RISING_ROWS, name="rising.csv")
    falling = _write_csv(tmp_path, FALLING_ROWS, name="falling.csv")
    store = tmp_path / "summary.sqlite3"

    all_profitable = run_local_cost_stress(
        rising, store_path=store, config=ALL_PROFITABLE, multipliers=(0, 1, 10)
    )
    assert all_profitable.profitable_multipliers == (0, 1, 10)
    assert all_profitable.max_profitable_multiplier == 10
    assert all_profitable.first_unprofitable_multiplier is None
    assert "最高测试倍数 ×10 仍不亏损" in render_cost_stress_markdown(all_profitable)

    crossing = run_local_cost_stress(
        rising, store_path=store, config=CROSSING, multipliers=(0, 1, 2, 3, 5, 10)
    )
    assert crossing.profitable_multipliers == (0, 1, 2)
    assert crossing.max_profitable_multiplier == 2
    assert crossing.first_unprofitable_multiplier == 3
    crossing_text = render_cost_stress_markdown(crossing)
    assert "最高盈利倍数 ×2，首个亏损倍数 ×3" in crossing_text
    losing_scenario = next(item for item in crossing.scenarios if item.multiplier == 3)
    assert losing_scenario.return_delta_vs_base is not None
    assert losing_scenario.return_delta_vs_base < 0

    all_loss = run_local_cost_stress(
        falling, store_path=store, config=ALL_LOSS, multipliers=(0, 2, 5)
    )
    assert all_loss.profitable_multipliers == ()
    assert all_loss.max_profitable_multiplier is None
    assert all_loss.first_unprofitable_multiplier == 0
    assert all(item.return_delta_vs_base is None for item in all_loss.scenarios)
    loss_text = render_cost_stress_markdown(all_loss)
    assert "测试倍数内无盈利场景（最低倍数 ×0 已亏损）" in loss_text
    assert "—（未含 ×1 基准）" in loss_text


def test_invalid_inputs_and_short_history_rejected(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    store = tmp_path / "invalid.sqlite3"
    with pytest.raises(CostStressRejected, match="FixedThreshold"):
        run_local_cost_stress(csv, store_path=store, config="bad")  # type: ignore[arg-type]
    with pytest.raises(CostStressRejected, match="nonnegative integers"):
        run_local_cost_stress(csv, store_path=store, config=CROSSING, multipliers=())
    with pytest.raises(CostStressRejected, match="nonnegative integers"):
        run_local_cost_stress(csv, store_path=store, config=CROSSING, multipliers=(1, -2))
    with pytest.raises(CostStressRejected, match="nonnegative integers"):
        run_local_cost_stress(csv, store_path=store, config=CROSSING, multipliers=[1, 2])  # type: ignore[arg-type]
    with pytest.raises(CostStressRejected, match="nonnegative integers"):
        run_local_cost_stress(csv, store_path=store, config=CROSSING, multipliers=(True,))

    short_csv = tmp_path / "short.csv"
    short_csv.write_text(
        HEADER + "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n", encoding="utf-8"
    )
    with pytest.raises(LocalBacktestRejected):
        run_local_cost_stress(short_csv, store_path=store, config=CROSSING, multipliers=(1,))


def test_markdown_states_local_boundary_and_table(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    result = run_local_cost_stress(
        csv, store_path=tmp_path / "m.sqlite3", config=CROSSING, multipliers=(0, 1, 2, 3)
    )
    text = render_cost_stress_markdown(result)
    assert text.startswith("## 交易成本压力测试（本地合成夹具）")
    assert "不含滑点、冲击成本" in text
    assert "不构成正式 DEL-006/BT-010 验收" in text
    assert "压力结论：最高盈利倍数 ×2，首个亏损倍数 ×3" in text
    assert (
        "| 费用倍数 | 单次费用 | 成交节点 | 累计手续费 | 总收益率 | 相对基准收益变化 | 最大回撤 |"
        in text
    )
    assert "| 费用 ×0 | 0 |" in text
    assert "| 费用 ×1 | 40 |" in text
    assert "| 费用 ×2 | 80 |" in text
    assert "| 费用 ×3 | 120 |" in text


def test_cli_cost_stress_appends_report_section_and_validates_multipliers(tmp_path):
    csv = _write_csv(tmp_path, RISING_ROWS)
    database = tmp_path / "cli.sqlite3"
    report = tmp_path / "report.md"
    completed = _cli(
        "--csv",
        str(csv),
        "--database",
        str(database),
        "--protocol-id",
        "SYNTH-STRESS",
        "--attempt-id",
        "SYNTH-STRESS-ATTEMPT-1",
        "--initial-cash",
        "1000000",
        "--threshold-ticks",
        "20",
        "--fee-per-change",
        "40",
        "--report",
        str(report),
        "--cost-stress",
        "--cost-multipliers",
        "0,1,2,3",
    )
    assert completed.returncode == 0, completed.stderr
    assert "成本压力证据摘要：" in completed.stdout
    body = report.read_text(encoding="utf-8")
    assert "## 交易成本压力测试（本地合成夹具）" in body
    assert "压力结论：最高盈利倍数 ×2，首个亏损倍数 ×3" in body
    assert "| 费用 ×3 | 120 |" in body

    bad = _cli(
        "--csv",
        str(csv),
        "--database",
        str(tmp_path / "bad.sqlite3"),
        "--report",
        str(tmp_path / "bad.md"),
        "--cost-stress",
        "--cost-multipliers",
        "1,-2",
    )
    assert bad.returncode == 2
    assert "--cost-multipliers" in bad.stderr

    empty = _cli(
        "--csv",
        str(csv),
        "--database",
        str(tmp_path / "empty.sqlite3"),
        "--report",
        str(tmp_path / "empty.md"),
        "--cost-stress",
        "--cost-multipliers",
        "",
    )
    assert empty.returncode == 2
    assert "--cost-multipliers" in empty.stderr
