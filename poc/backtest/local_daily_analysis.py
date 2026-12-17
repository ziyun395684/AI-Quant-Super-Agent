"""Local parameter search and bootstrap resampling on the fixed-close fixture.

Mechanism only: both analyses reuse ``run_local_close_backtest`` on the same local
daily export. Results are local synthetic evidence for BT-009/BT-011, not formal
acceptance; the chosen threshold is reported as a mechanical ranking, never adopted.
"""

from __future__ import annotations

import itertools
import json
import random
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold

MAX_BOOTSTRAP_SAMPLES = 10_000


class AnalysisRejected(ValueError):
    """The requested local analysis input cannot be evaluated faithfully."""


@dataclass(frozen=True, slots=True)
class ParameterSearchPoint:
    threshold_ticks: int
    trades: int
    total_fees: int
    total_return: Fraction
    max_drawdown: Fraction


@dataclass(frozen=True, slots=True)
class ParameterSearchResult:
    config: FixedThreshold
    rows: tuple[ParameterSearchPoint, ...]
    best: ParameterSearchPoint


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    config: FixedThreshold
    seed: int
    samples: int
    base_total_return: Fraction
    p05: Fraction
    p50: Fraction
    p95: Fraction
    positive_cases: int


def _positive_thresholds(values: object) -> tuple[int, ...]:
    if not isinstance(values, tuple) or any(
        type(value) is not int or value <= 0 for value in values
    ):
        raise AnalysisRejected("thresholds must be a non-empty tuple of positive integers")
    ordered = tuple(sorted(set(values)))
    if not ordered:
        raise AnalysisRejected("thresholds must be a non-empty tuple of positive integers")
    return ordered


def run_local_parameter_search(
    csv_path: Path,
    *,
    store_path: Path,
    config: FixedThreshold,
    thresholds: tuple[int, ...],
    start: datetime | None = None,
    end: datetime | None = None,
) -> ParameterSearchResult:
    """Rerun the fixture over a threshold grid and rank mechanically by total return."""
    if not isinstance(config, FixedThreshold):
        raise AnalysisRejected("a FixedThreshold config is required")
    grid = _positive_thresholds(thresholds)
    rows: list[ParameterSearchPoint] = []
    for threshold in grid:
        result = run_local_close_backtest(
            csv_path,
            store_path=store_path,
            config=FixedThreshold(config.initial_cash, threshold, config.fee_per_change),
            start=start,
            end=end,
        )
        rows.append(
            ParameterSearchPoint(
                threshold,
                sum(1 for point in result.points if point.trade_units != 0),
                result.total_fees,
                result.total_return,
                result.max_drawdown,
            )
        )
    best = max(rows, key=lambda row: (row.total_return, -row.threshold_ticks))
    return ParameterSearchResult(config, tuple(rows), best)


def parameter_search_evidence(result: ParameterSearchResult) -> bytes:
    payload = {
        "initial_cash": result.config.initial_cash,
        "fee_per_change": result.config.fee_per_change,
        "best_threshold_ticks": result.best.threshold_ticks,
        "rows": [
            {
                "threshold_ticks": row.threshold_ticks,
                "trades": row.trades,
                "total_fees": row.total_fees,
                "total_return": str(row.total_return),
                "max_drawdown": str(row.max_drawdown),
            }
            for row in result.rows
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def parameter_search_digest(result: ParameterSearchResult) -> str:
    return sha256(parameter_search_evidence(result)).hexdigest()


def _daily_returns(result) -> tuple[Fraction, ...]:
    equities = [result.config.initial_cash, *(point.equity for point in result.points)]
    returns: list[Fraction] = []
    for previous, current in itertools.pairwise(equities):
        if previous <= 0:
            raise AnalysisRejected("equity must stay positive")
        returns.append(Fraction(current - previous, previous))
    if not returns:
        raise AnalysisRejected("not enough equity points for bootstrap")
    return tuple(returns)


def _quantile(sorted_values: list[Fraction], q: Fraction) -> Fraction:
    index = int(q * (len(sorted_values) - 1))
    return sorted_values[index]


def run_local_bootstrap(
    csv_path: Path,
    *,
    store_path: Path,
    config: FixedThreshold,
    seed: int = 0,
    samples: int = 200,
    start: datetime | None = None,
    end: datetime | None = None,
) -> BootstrapResult:
    """Bootstrap daily equity returns with a fixed seed; deterministic and local-only."""
    if not isinstance(config, FixedThreshold):
        raise AnalysisRejected("a FixedThreshold config is required")
    if type(seed) is not int or seed < 0:
        raise AnalysisRejected("bootstrap seed must be a non-negative integer")
    if type(samples) is not int or not 1 <= samples <= MAX_BOOTSTRAP_SAMPLES:
        raise AnalysisRejected(f"bootstrap samples must be between 1 and {MAX_BOOTSTRAP_SAMPLES}")
    base = run_local_close_backtest(
        csv_path, store_path=store_path, config=config, start=start, end=end
    )
    returns = _daily_returns(base)
    rng = random.Random(seed)
    outcomes: list[Fraction] = []
    for _ in range(samples):
        growth = Fraction(1)
        for _ in range(len(returns)):
            growth *= 1 + returns[rng.randrange(len(returns))]
        outcomes.append(growth - 1)
    ordered = sorted(outcomes)
    return BootstrapResult(
        config,
        seed,
        samples,
        base.total_return,
        _quantile(ordered, Fraction(1, 20)),
        _quantile(ordered, Fraction(1, 2)),
        _quantile(ordered, Fraction(19, 20)),
        sum(1 for value in outcomes if value > 0),
    )


def bootstrap_evidence(result: BootstrapResult) -> bytes:
    payload = {
        "initial_cash": result.config.initial_cash,
        "threshold_ticks": result.config.threshold_ticks,
        "fee_per_change": result.config.fee_per_change,
        "seed": result.seed,
        "samples": result.samples,
        "base_total_return": str(result.base_total_return),
        "p05": str(result.p05),
        "p50": str(result.p50),
        "p95": str(result.p95),
        "positive_cases": result.positive_cases,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def bootstrap_digest(result: BootstrapResult) -> str:
    return sha256(bootstrap_evidence(result)).hexdigest()


def _percent(value: Fraction) -> str:
    return f"{float(value):.2%} ({value.numerator}/{value.denominator})"


def render_parameter_search_markdown(result: ParameterSearchResult) -> str:
    lines = [
        "## 参数搜索（本地合成夹具）",
        "",
        (
            "对同一本地日线导出的固定收盘夹具按阈值网格重跑并按总收益率机械排序；"
            "结果为本地合成机制证据，不是正式 BT-009 验收，所选阈值不自动采纳。"
        ),
        "",
        (
            f"基准配置：{result.config.initial_cash} / {result.config.fee_per_change}；"
            f"机械排序首位阈值：{result.best.threshold_ticks} 跳"
        ),
        "",
        "| 阈值(跳) | 成交节点 | 累计手续费 | 总收益率 | 最大回撤 |",
        "|---|---|---|---|---|",
    ]
    for row in result.rows:
        lines.append(
            f"| {row.threshold_ticks} | {row.trades} | {row.total_fees} | "
            f"{_percent(row.total_return)} | {_percent(row.max_drawdown)} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_bootstrap_markdown(result: BootstrapResult) -> str:
    lines = [
        "## 蒙特卡洛重采样（本地合成夹具）",
        "",
        (
            "对同一本地日线夹具的日权益收益做固定种子 bootstrap 重采样；"
            "结果为本地合成机制证据，不是正式 BT-011 验收，也不构成收益预测。"
        ),
        "",
        (
            f"种子：{result.seed}；重采样：{result.samples} 次；"
            f"基准总收益率：{_percent(result.base_total_return)}"
        ),
        "",
        "| 分位 | 总收益率 |",
        "|---|---|",
        f"| 5% | {_percent(result.p05)} |",
        f"| 50% | {_percent(result.p50)} |",
        f"| 95% | {_percent(result.p95)} |",
        "",
        f"正收益样本：{result.positive_cases} / {result.samples}",
        "",
    ]
    return "\n".join(lines)
