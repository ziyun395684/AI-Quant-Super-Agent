"""Transaction-cost stress tests of the local close fixture.

The stock_stress entry point separately runs T22 training-only execution diagnostics.
Each legacy scenario reruns ``run_local_close_backtest`` on the same local daily export
with a different fee multiplier, including zero fees when requested. The legacy
result is local mechanism evidence only: it covers the single fee dimension and does not
represent slippage, market impact or formal DEL-006/BT-010 acceptance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.stock_stress import STOCK_STRESS_CASES, STOCK_STRESS_VERSION, stock_stress_case
from poc.backtest.synthetic_close_accounting import FixedThreshold

COST_STRESS_FORMAT = "aqs-local-cost-stress-v1"
DEFAULT_COST_MULTIPLIERS = (0, 1, 2, 3, 5, 10)


class CostStressRejected(ValueError):
    """The requested cost stress grid cannot be evaluated faithfully."""


@dataclass(frozen=True, slots=True)
class CostStressScenario:
    multiplier: int
    label: str
    config: FixedThreshold
    trades: int
    total_fees: int
    total_return: Fraction
    max_drawdown: Fraction
    return_delta_vs_base: Fraction | None


@dataclass(frozen=True, slots=True)
class CostStressResult:
    config: FixedThreshold
    scenarios: tuple[CostStressScenario, ...]

    @property
    def profitable_multipliers(self) -> tuple[int, ...]:
        return tuple(item.multiplier for item in self.scenarios if item.total_return >= 0)

    @property
    def max_profitable_multiplier(self) -> int | None:
        profitable = self.profitable_multipliers
        return profitable[-1] if profitable else None

    @property
    def first_unprofitable_multiplier(self) -> int | None:
        for item in self.scenarios:
            if item.total_return < 0:
                return item.multiplier
        return None


def _multipliers(values: object) -> tuple[int, ...]:
    if not isinstance(values, tuple) or any(
        type(value) is not int or value < 0 for value in values
    ):
        raise CostStressRejected(
            "fee multipliers must be a non-empty tuple of nonnegative integers"
        )
    ordered = tuple(sorted(set(values)))
    if not ordered:
        raise CostStressRejected(
            "fee multipliers must be a non-empty tuple of nonnegative integers"
        )
    return ordered


def run_local_cost_stress(
    csv_path: Path,
    *,
    store_path: Path,
    config: FixedThreshold,
    multipliers: tuple[int, ...] = DEFAULT_COST_MULTIPLIERS,
    start: datetime | None = None,
    end: datetime | None = None,
) -> CostStressResult:
    """Rerun the same bars for every fee multiplier and summarize the cost cliff."""
    if not isinstance(config, FixedThreshold):
        raise CostStressRejected("a FixedThreshold config is required")
    grid = _multipliers(multipliers)
    outcomes: list[tuple[int, FixedThreshold, object]] = []
    for multiplier in grid:
        scenario_config = FixedThreshold(
            config.initial_cash, config.threshold_ticks, config.fee_per_change * multiplier
        )
        outcome = run_local_close_backtest(
            csv_path, store_path=store_path, config=scenario_config, start=start, end=end
        )
        outcomes.append((multiplier, scenario_config, outcome))
    base_return = next(
        (outcome.total_return for multiplier, _, outcome in outcomes if multiplier == 1), None
    )
    scenarios: list[CostStressScenario] = []
    for multiplier, scenario_config, outcome in outcomes:
        trades = sum(1 for point in outcome.points if point.trade_units != 0)
        delta = None if base_return is None else outcome.total_return - base_return
        scenarios.append(
            CostStressScenario(
                multiplier=multiplier,
                label=f"费用 ×{multiplier}",
                config=scenario_config,
                trades=trades,
                total_fees=outcome.total_fees,
                total_return=outcome.total_return,
                max_drawdown=outcome.max_drawdown,
                return_delta_vs_base=delta,
            )
        )
    return CostStressResult(config=config, scenarios=tuple(scenarios))


def cost_stress_evidence(result: CostStressResult) -> bytes:
    """Canonical bytes for hashing the cost stress report facts."""
    payload = {
        "format": COST_STRESS_FORMAT,
        "base": {
            "initial_cash": result.config.initial_cash,
            "threshold_ticks": result.config.threshold_ticks,
            "fee_per_change": result.config.fee_per_change,
        },
        "scenarios": [
            {
                "multiplier": item.multiplier,
                "fee_per_change": item.config.fee_per_change,
                "trades": item.trades,
                "total_fees": item.total_fees,
                "total_return": str(item.total_return),
                "max_drawdown": str(item.max_drawdown),
            }
            for item in result.scenarios
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def cost_stress_digest(result: CostStressResult) -> str:
    return sha256(cost_stress_evidence(result)).hexdigest()


def _percent(value: Fraction) -> str:
    return f"{float(value):.2%} ({value.numerator}/{value.denominator})"


def _delta_text(value: Fraction | None) -> str:
    if value is None:
        return "—（未含 ×1 基准）"
    sign = "+" if value > 0 else ""
    return f"{sign}{float(value):.2%} ({value.numerator}/{value.denominator})"


def _summary(result: CostStressResult) -> str:
    best = result.max_profitable_multiplier
    first = result.first_unprofitable_multiplier
    if best is None:
        text = "测试倍数内无盈利场景"
        if first is not None:
            text += f"（最低倍数 ×{first} 已亏损）"
        return text
    if first is None:
        return f"最高测试倍数 ×{best} 仍不亏损"
    return f"最高盈利倍数 ×{best}，首个亏损倍数 ×{first}"


def render_cost_stress_markdown(result: CostStressResult) -> str:
    lines = [
        "## 交易成本压力测试（本地合成夹具）",
        "",
        (
            "对同一本地日线导出的固定收盘夹具按手续费倍数逐点重跑（含零费用反事实）；"
            "仅覆盖单次手续费这一成本维度，不含滑点、冲击成本，也不构成正式 DEL-006/BT-010 验收。"
        ),
        "",
        (
            f"基准配置：{result.config.initial_cash} / {result.config.threshold_ticks} / "
            f"{result.config.fee_per_change}"
        ),
        "",
        f"压力结论：{_summary(result)}",
        "",
        "| 费用倍数 | 单次费用 | 成交节点 | 累计手续费 | 总收益率 | 相对基准收益变化 | 最大回撤 |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in result.scenarios:
        lines.append(
            f"| {item.label} | {item.config.fee_per_change} | {item.trades} | "
            f"{item.total_fees} | {_percent(item.total_return)} | "
            f"{_delta_text(item.return_delta_vs_base)} | {_percent(item.max_drawdown)} |"
        )
    lines.append("")
    return "\n".join(lines)


def stock_stress(prices: tuple[int, ...], *, threshold: int, holding: int, cost_bps: int) -> dict:
    """Run the complete fixed training grid. Summaries exclude unavailable scenarios."""
    cases = {
        key: stock_stress_case(key, prices, threshold=threshold, holding=holding, cost_bps=cost_bps)
        for key in STOCK_STRESS_CASES
    }
    returns = {
        key: Fraction(item["net_return"])
        for key, item in cases.items()
        if item["status"] == "EVALUATED"
    }
    return {
        "version": STOCK_STRESS_VERSION,
        "cases": cases,
        "summary": {
            "evaluated": len(returns),
            "worst_net_return": str(min(returns.values())) if returns else None,
            "loss_cases": [key for key, value in returns.items() if value < 0],
            "unavailable": [key for key in cases if key not in returns],
        },
    }
