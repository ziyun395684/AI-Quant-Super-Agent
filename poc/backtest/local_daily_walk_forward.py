"""Walk-forward out-of-sample evaluation of the fixed close fixture on local daily bars.

The threshold is chosen on the training window only and then applied unchanged to
the following test window, whose bars are never visible to the selection step. This
is a local synthetic mechanism slice toward BT-007/BT-008; it is not a formal gate
or a qualification.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.lab_stock_evaluation import score_window
from poc.backtest.local_daily_close import build_close_version, run_local_close_backtest
from poc.backtest.outer_study import OuterStudy, execute_study
from poc.backtest.outer_study import reconcile_study as _reconcile
from poc.backtest.synthetic_close_accounting import FixedThreshold


class WalkForwardRejected(ValueError):
    """The local bars and rolling window settings cannot form a walk-forward fold."""


@dataclass(frozen=True, slots=True)
class WalkForwardFold:
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    selected_threshold_ticks: int
    train_return: Fraction
    test_return: Fraction


@dataclass(frozen=True, slots=True)
class WalkForwardResult:
    config: FixedThreshold
    train_days: int
    test_days: int
    thresholds: tuple[int, ...]
    folds: tuple[WalkForwardFold, ...]

    @property
    def oos_returns(self) -> tuple[Fraction, ...]:
        return tuple(fold.test_return for fold in self.folds)


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def walk_forward_evidence(result: WalkForwardResult) -> bytes:
    """Canonical bytes for hashing the walk-forward evidence (candidate G4 artifact)."""
    payload = {
        "config": {
            "initial_cash": result.config.initial_cash,
            "fee_per_change": result.config.fee_per_change,
        },
        "train_days": result.train_days,
        "test_days": result.test_days,
        "thresholds": list(result.thresholds),
        "folds": [
            {
                "train_start": _utc(fold.train_start),
                "train_end": _utc(fold.train_end),
                "test_start": _utc(fold.test_start),
                "test_end": _utc(fold.test_end),
                "selected_threshold_ticks": fold.selected_threshold_ticks,
                "train_return": str(fold.train_return),
                "test_return": str(fold.test_return),
            }
            for fold in result.folds
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def _validate(train_days: int, test_days: int, thresholds: tuple[int, ...]) -> tuple[int, ...]:
    if type(train_days) is not int or type(test_days) is not int:
        raise WalkForwardRejected("window sizes must be integers")
    if train_days < 2 or test_days < 2:
        raise WalkForwardRejected("training and test windows need at least two trading days")
    if not isinstance(thresholds, tuple) or any(type(x) is not int or x <= 0 for x in thresholds):
        raise WalkForwardRejected("thresholds must be a non-empty tuple of positive integers")
    ordered = tuple(sorted(set(thresholds)))
    if not ordered:
        raise WalkForwardRejected("at least one threshold is required")
    return ordered


def _threshold_config(config: FixedThreshold, threshold: int) -> FixedThreshold:
    return FixedThreshold(
        initial_cash=config.initial_cash,
        threshold_ticks=threshold,
        fee_per_change=config.fee_per_change,
    )


def run_walk_forward(
    csv_path: Path,
    *,
    store_path: Path,
    config: FixedThreshold,
    train_days: int,
    test_days: int,
    thresholds: tuple[int, ...],
) -> WalkForwardResult:
    """Select a threshold on each training window and score the next test window.

    Folds roll forward by ``test_days`` so test windows never overlap; the schema is
    rejected when fewer than one full fold fits in the exported bars.
    """
    ordered = _validate(train_days, test_days, thresholds)
    _, schedule = build_close_version(csv_path)
    folds: list[WalkForwardFold] = []
    start = 0
    total = len(schedule)
    while start + train_days + test_days <= total:
        train_idx = range(start, start + train_days)
        test_idx = range(start + train_days, start + train_days + test_days)
        train_start, train_end = schedule[train_idx[0]][1], schedule[train_idx[-1]][1]
        test_start_dt, test_end_dt = schedule[test_idx[0]][1], schedule[test_idx[-1]][1]
        if not train_end < test_start_dt:
            raise WalkForwardRejected("test window must start strictly after the training window")
        best_threshold: int | None = None
        best_return: Fraction | None = None
        for threshold in ordered:
            train = run_local_close_backtest(
                csv_path,
                store_path=store_path,
                config=_threshold_config(config, threshold),
                start=train_start,
                end=train_end,
            )
            if best_return is None or train.total_return > best_return:
                best_threshold, best_return = threshold, train.total_return
        assert best_threshold is not None and best_return is not None
        test = run_local_close_backtest(
            csv_path,
            store_path=store_path,
            config=_threshold_config(config, best_threshold),
            start=test_start_dt,
            end=test_end_dt,
        )
        folds.append(
            WalkForwardFold(
                train_start,
                train_end,
                test_start_dt,
                test_end_dt,
                best_threshold,
                best_return,
                test.total_return,
            )
        )
        start += test_days
    if not folds:
        raise WalkForwardRejected("not enough trading days for one walk-forward fold")
    return WalkForwardResult(config, train_days, test_days, ordered, tuple(folds))


def walk_forward_digest(result: WalkForwardResult) -> str:
    return sha256(walk_forward_evidence(result)).hexdigest()


def _percent(value: Fraction) -> str:
    return f"{float(value):.2%} ({value.numerator}/{value.denominator})"


def render_walk_forward_markdown(result: WalkForwardResult) -> str:
    lines = [
        "## 样本外 Walk-Forward（本地合成夹具）",
        "",
        (
            "在每个训练窗口只用训练段选择阈值，再原样应用到紧接的测试段；测试段互不重叠。"
            "结果为本地合成机制证据，不是正式 BT-007/BT-008 验收，也不自动判定合格阈值。"
        ),
        "",
        (
            f"训练 / 测试交易日：{result.train_days} / {result.test_days}；候选阈值（跳）："
            + "、".join(str(threshold) for threshold in result.thresholds)
        ),
        "",
        "| 训练起 | 训练止 | 测试起 | 测试止 | 选定阈值(跳) | 训练收益 | 测试收益 |",
        "|---|---|---|---|---|---|---|",
    ]
    for fold in result.folds:
        lines.append(
            f"| {fold.train_start.date()} | {fold.train_end.date()} | {fold.test_start.date()} | "
            f"{fold.test_end.date()} | {fold.selected_threshold_ticks} | "
            f"{_percent(fold.train_return)} | {_percent(fold.test_return)} |"
        )
    oos = result.oos_returns
    mean = sum(oos, Fraction(0)) / len(oos)
    positive = sum(1 for value in oos if value > 0)
    lines.extend(
        [
            "",
            (
                f"- 样本外测试折数：{len(oos)}；平均测试收益：{_percent(mean)}；"
                f"正收益折数：{positive}/{len(oos)}"
            ),
            f"- 样本外证据摘要：`{walk_forward_digest(result)}`",
            "",
        ]
    )
    return "\n".join(lines)


def reconcile_study(protocol_id: str, *, ledger_path: Path, execution_path: Path) -> dict:
    """Verify the registered study without another scoring run."""
    return _reconcile(protocol_id, ledger_path=ledger_path, execution_path=execution_path)


def run_outer_study(study: OuterStudy, *, ledger_path: Path, execution_path: Path) -> dict:
    """Register, fit, seal and score disjoint synthetic stock folds under one trial budget."""
    return execute_study(
        study, ledger_path=ledger_path, execution_path=execution_path, score=score_window
    )
