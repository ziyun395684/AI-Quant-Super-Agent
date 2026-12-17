"""Parameter-sensitivity and cost-stress reruns of the local close fixture.

Each scenario reruns ``run_local_close_backtest`` on the same local daily export.
The report is local mechanism evidence only: it does not pick a winning threshold
or satisfy the formal DEL-006 robustness and stress acceptance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold

DEFAULT_FEE_MULTIPLIERS = (1, 2, 5)


class RobustnessRejected(ValueError):
    """The requested scenario grid cannot be evaluated faithfully."""


@dataclass(frozen=True, slots=True)
class RobustnessScenario:
    kind: str
    label: str
    config: FixedThreshold
    trades: int
    total_fees: int
    total_return: Fraction
    max_drawdown: Fraction


@dataclass(frozen=True, slots=True)
class RobustnessResult:
    config: FixedThreshold
    scenarios: tuple[RobustnessScenario, ...]


def _positive_ints(values: object, label: str) -> tuple[int, ...]:
    if not isinstance(values, tuple) or any(
        type(value) is not int or value <= 0 for value in values
    ):
        raise RobustnessRejected(f"{label} must be a non-empty tuple of positive integers")
    ordered = tuple(sorted(set(values)))
    if not ordered:
        raise RobustnessRejected(f"{label} must be a non-empty tuple of positive integers")
    return ordered


def _default_thresholds(base: int) -> tuple[int, ...]:
    return (max(1, base // 2), base, base * 2)


def _scenario(
    kind: str,
    label: str,
    config: FixedThreshold,
    csv_path: Path,
    store_path: Path,
    start: datetime | None,
    end: datetime | None,
) -> RobustnessScenario:
    result = run_local_close_backtest(
        csv_path, store_path=store_path, config=config, start=start, end=end
    )
    trades = sum(1 for point in result.points if point.trade_units != 0)
    return RobustnessScenario(
        kind, label, config, trades, result.total_fees, result.total_return, result.max_drawdown
    )


def run_local_robustness(
    csv_path: Path,
    *,
    store_path: Path,
    config: FixedThreshold,
    thresholds: tuple[int, ...] | None = None,
    fee_multipliers: tuple[int, ...] = DEFAULT_FEE_MULTIPLIERS,
    start: datetime | None = None,
    end: datetime | None = None,
) -> RobustnessResult:
    """Rerun the base case, a threshold grid and fee multipliers on the same bars."""
    if not isinstance(config, FixedThreshold):
        raise RobustnessRejected("a FixedThreshold config is required")
    grid = _positive_ints(
        _default_thresholds(config.threshold_ticks) if thresholds is None else thresholds,
        "thresholds",
    )
    multipliers = _positive_ints(fee_multipliers, "fee multipliers")
    scenarios = [_scenario("base", "基准", config, csv_path, store_path, start, end)]
    for threshold in grid:
        if threshold == config.threshold_ticks:
            continue
        scenario_config = FixedThreshold(config.initial_cash, threshold, config.fee_per_change)
        scenarios.append(
            _scenario(
                "threshold",
                f"阈值 {threshold} 跳",
                scenario_config,
                csv_path,
                store_path,
                start,
                end,
            )
        )
    for multiplier in multipliers:
        if multiplier == 1:
            continue
        scenario_config = FixedThreshold(
            config.initial_cash, config.threshold_ticks, config.fee_per_change * multiplier
        )
        scenarios.append(
            _scenario(
                "fee",
                f"费用 ×{multiplier}",
                scenario_config,
                csv_path,
                store_path,
                start,
                end,
            )
        )
    return RobustnessResult(config, tuple(scenarios))


def robustness_evidence(result: RobustnessResult) -> bytes:
    """Canonical bytes for hashing the robustness report facts."""
    payload = {
        "base": {
            "initial_cash": result.config.initial_cash,
            "threshold_ticks": result.config.threshold_ticks,
            "fee_per_change": result.config.fee_per_change,
        },
        "scenarios": [
            {
                "kind": scenario.kind,
                "threshold_ticks": scenario.config.threshold_ticks,
                "fee_per_change": scenario.config.fee_per_change,
                "trades": scenario.trades,
                "total_fees": scenario.total_fees,
                "total_return": str(scenario.total_return),
                "max_drawdown": str(scenario.max_drawdown),
            }
            for scenario in result.scenarios
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def robustness_digest(result: RobustnessResult) -> str:
    return sha256(robustness_evidence(result)).hexdigest()


def _percent(value: Fraction) -> str:
    return f"{float(value):.2%} ({value.numerator}/{value.denominator})"


def render_local_robustness_markdown(result: RobustnessResult) -> str:
    lines = [
        "## 稳健性与压力（本地合成夹具）",
        "",
        (
            "对同一本地日线导出的固定收盘夹具重跑阈值敏感性与费用压力场景；"
            "结果为本地合成机制证据，不是正式 DEL-006 稳健性/压力验收，也不自动判定合格阈值。"
        ),
        "",
        (
            f"基准配置：{result.config.initial_cash} / {result.config.threshold_ticks} / "
            f"{result.config.fee_per_change}"
        ),
        "",
        "| 场景 | 阈值(跳) | 单次费用 | 成交节点 | 累计手续费 | 总收益率 | 最大回撤 |",
        "|---|---|---|---|---|---|---|",
    ]
    for scenario in result.scenarios:
        lines.append(
            f"| {scenario.label} | {scenario.config.threshold_ticks} | "
            f"{scenario.config.fee_per_change} | {scenario.trades} | {scenario.total_fees} | "
            f"{_percent(scenario.total_return)} | {_percent(scenario.max_drawdown)} |"
        )
    lines.append("")
    return "\n".join(lines)
