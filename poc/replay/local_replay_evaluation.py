"""Automatic evaluation report for the local synthetic replay account (SIM-011).

The report summarises one replay ledger account (fills, fees, realised and
unrealised PnL, equity) from the local SQLite fixture and applies the provisional
TBD-006 gates. It is local synthetic evidence only: not formal SIM-011
acceptance, not a real account statement, and not a performance guarantee.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from poc.data.local_daily import read_daily_csv
from poc.replay.synthetic_ledger import SyntheticAccountLedger
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_CONFIG,
    EvaluationConfig,
    evaluate_strategy_metrics,
)


class ReplayEvaluationRejected(ValueError):
    """The replay account cannot be evaluated faithfully from the given inputs."""


@dataclass(frozen=True, slots=True)
class ReplayTrade:
    sequence: int
    fill_id: str
    instrument: str
    side: str
    quantity: int
    price: Decimal
    fee: Decimal
    cash_delta: Decimal
    realized_delta: Decimal


@dataclass(frozen=True, slots=True)
class ReplayEvaluation:
    account_id: str
    initial_cash: Decimal
    cash: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    net_pnl: Decimal
    final_equity: Decimal
    reconciliation_residual: Decimal
    ledger_entries: int
    buy_count: int
    sell_count: int
    completed_trades: int
    total_fees: Decimal
    fee_ratio: Decimal
    valuation_source: str
    observed_max_drawdown_pct: Decimal | None
    verdict: str
    reasons: tuple[str, ...]
    trades: tuple[ReplayTrade, ...]


def _account_id(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ReplayEvaluationRejected("synthetic account identifier required")
    return value


def _decimal(value: object, field: str) -> Decimal:
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ReplayEvaluationRejected(f"{field} must be a finite decimal") from exc
    if not result.is_finite():
        raise ReplayEvaluationRejected(f"{field} must be a finite decimal")
    return result


def _raw_trades(database: Path, account_id: str) -> tuple[ReplayTrade, ...]:
    with closing(sqlite3.connect(str(database), timeout=10)) as conn:
        rows = conn.execute(
            "SELECT sequence, fill_id, instrument, side, quantity, price, fee, "
            "cash_delta, realized_delta FROM synthetic_ledger_entries "
            "WHERE account_id=? ORDER BY sequence",
            (account_id,),
        ).fetchall()
    trades = []
    for (
        sequence,
        fill_id,
        instrument,
        side,
        quantity,
        price,
        fee,
        cash_delta,
        realized_delta,
    ) in rows:
        trades.append(
            ReplayTrade(
                sequence=int(sequence),
                fill_id=str(fill_id),
                instrument=str(instrument),
                side=str(side),
                quantity=int(quantity),
                price=_decimal(price, "price"),
                fee=_decimal(fee, "fee"),
                cash_delta=_decimal(cash_delta, "cash_delta"),
                realized_delta=_decimal(realized_delta, "realized_delta"),
            )
        )
    return tuple(trades)


def _closing_marks(
    csv_path: Path, positions: tuple[tuple[str, int, Decimal], ...]
) -> dict[str, Decimal]:
    last_close: dict[str, Decimal] = {}
    for bar in read_daily_csv(csv_path):
        last_close[bar.instrument] = bar.close
    marks: dict[str, Decimal] = {}
    for instrument, quantity, _ in positions:
        if quantity <= 0:
            continue
        price = last_close.get(instrument)
        if price is None or price <= 0:
            raise ReplayEvaluationRejected(
                f"no positive closing mark for open replay position {instrument}"
            )
        marks[instrument] = price
    return marks


def build_replay_evaluation(
    database: Path,
    account_id: str,
    *,
    csv_path: Path | None = None,
    observed_max_drawdown_pct: Decimal | str | None = None,
    config: EvaluationConfig = DEFAULT_CONFIG,
) -> ReplayEvaluation:
    """Evaluate one replay ledger account from its persisted entries only."""
    account = _account_id(account_id)
    if not isinstance(config, EvaluationConfig):
        raise TypeError("typed evaluation config required")
    path = Path(database)
    if not path.is_file():
        raise ReplayEvaluationRejected(f"replay database not found: {path}")
    ledger = SyntheticAccountLedger(path)
    try:
        snapshot = ledger.snapshot(account)
    except ValueError as exc:
        raise ReplayEvaluationRejected(f"replay account unavailable: {exc}") from exc
    trades = _raw_trades(path, account)
    if len(trades) != snapshot.ledger_entries:
        raise ReplayEvaluationRejected("ledger entry count does not match account snapshot")
    active = any(quantity for _, quantity, _ in snapshot.positions)
    if active:
        if csv_path is None:
            raise ReplayEvaluationRejected("open replay positions require a CSV for closing marks")
        valuation = ledger.value(account, _closing_marks(Path(csv_path), snapshot.positions))
        valuation_source = "closing-marks"
    else:
        valuation = ledger.value(account, {})
        valuation_source = "flat-account"

    total_fees = sum((trade.fee for trade in trades), Decimal(0))
    buy_count = sum(1 for trade in trades if trade.side == "BUY")
    sell_count = len(trades) - buy_count
    if snapshot.initial_cash <= 0:
        raise ReplayEvaluationRejected("initial cash must be positive")
    fee_ratio = (total_fees / snapshot.initial_cash).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )

    drawdown: Decimal | None = None
    if observed_max_drawdown_pct is not None:
        drawdown = _decimal(observed_max_drawdown_pct, "observed_max_drawdown_pct")
        if drawdown < 0 or drawdown > 100:
            raise ReplayEvaluationRejected("observed_max_drawdown_pct must be within 0..100")

    if drawdown is None:
        verdict = "UNEVALUATED"
        reasons: tuple[str, ...] = ("未提供最大回撤口径，评价门槛不判定（仅输出指标）",)
    else:
        total_return_pct = (valuation.net_pnl / snapshot.initial_cash * Decimal(100)).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        passed, failures = evaluate_strategy_metrics(
            total_return_pct=total_return_pct,
            max_drawdown_pct=drawdown,
            completed_trades=sell_count,
            thresholds=config.strategy,
        )
        verdict = "SATISFIED" if passed else "NOT_SATISFIED"
        reasons = failures

    return ReplayEvaluation(
        account_id=account,
        initial_cash=snapshot.initial_cash,
        cash=valuation.cash,
        realized_pnl=valuation.realized_pnl,
        unrealized_pnl=valuation.unrealized_pnl,
        net_pnl=valuation.net_pnl,
        final_equity=valuation.equity,
        reconciliation_residual=valuation.reconciliation_residual,
        ledger_entries=snapshot.ledger_entries,
        buy_count=buy_count,
        sell_count=sell_count,
        completed_trades=sell_count,
        total_fees=total_fees,
        fee_ratio=fee_ratio,
        valuation_source=valuation_source,
        observed_max_drawdown_pct=drawdown,
        verdict=verdict,
        reasons=reasons,
        trades=trades,
    )


def replay_evaluation_evidence(evaluation: ReplayEvaluation) -> bytes:
    payload = {
        "account_id": evaluation.account_id,
        "initial_cash": str(evaluation.initial_cash),
        "cash": str(evaluation.cash),
        "realized_pnl": str(evaluation.realized_pnl),
        "unrealized_pnl": str(evaluation.unrealized_pnl),
        "net_pnl": str(evaluation.net_pnl),
        "final_equity": str(evaluation.final_equity),
        "reconciliation_residual": str(evaluation.reconciliation_residual),
        "ledger_entries": evaluation.ledger_entries,
        "buy_count": evaluation.buy_count,
        "sell_count": evaluation.sell_count,
        "completed_trades": evaluation.completed_trades,
        "total_fees": str(evaluation.total_fees),
        "fee_ratio": str(evaluation.fee_ratio),
        "valuation_source": evaluation.valuation_source,
        "observed_max_drawdown_pct": (
            None
            if evaluation.observed_max_drawdown_pct is None
            else str(evaluation.observed_max_drawdown_pct)
        ),
        "verdict": evaluation.verdict,
        "reasons": list(evaluation.reasons),
        "trades": [
            {
                "sequence": trade.sequence,
                "fill_id": trade.fill_id,
                "instrument": trade.instrument,
                "side": trade.side,
                "quantity": trade.quantity,
                "price": str(trade.price),
                "fee": str(trade.fee),
                "cash_delta": str(trade.cash_delta),
                "realized_delta": str(trade.realized_delta),
            }
            for trade in evaluation.trades
        ],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def replay_evaluation_digest(evaluation: ReplayEvaluation) -> str:
    return sha256(replay_evaluation_evidence(evaluation)).hexdigest()


def render_replay_evaluation_markdown(
    evaluation: ReplayEvaluation, *, config: EvaluationConfig = DEFAULT_CONFIG
) -> str:
    gates = config.strategy
    source_text = (
        "closing-marks（CSV 最后收盘价）"
        if evaluation.valuation_source == "closing-marks"
        else "flat-account（空仓，仅现金）"
    )
    lines = [
        "## 模拟盘自动评价报告（本地合成）",
        "",
        (
            "本报告由本地回放账本（`poc/replay/synthetic_ledger.py`，NET_V2 十进制费率撮合）"
            "自动汇总生成。它不是正式 SIM-011 验收、不是真实账户对账，也不构成收益预测或绩效保证。"
        ),
        "",
        f"账户：{evaluation.account_id}；估值口径：{source_text}",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 初始资金 | {evaluation.initial_cash} |",
        f"| 现金 | {evaluation.cash} |",
        f"| 未实现盈亏 | {evaluation.unrealized_pnl} |",
        f"| 已实现盈亏 | {evaluation.realized_pnl} |",
        f"| 净盈亏 | {evaluation.net_pnl} |",
        f"| 期末权益 | {evaluation.final_equity} |",
        f"| 对账残差 | {evaluation.reconciliation_residual} |",
        f"| 账本条目数 | {evaluation.ledger_entries} |",
        f"| 买入 / 卖出笔数 | {evaluation.buy_count} / {evaluation.sell_count} |",
        f"| 完成交易（卖出笔数） | {evaluation.completed_trades} |",
        f"| 累计费用 | {evaluation.total_fees} |",
        f"| 费用占初始资金 | {evaluation.fee_ratio:.6f} |",
        "",
        "### 评价门槛（TBD-006 非最终默认，可配置）",
        "",
        (
            f"- 门槛：总收益率 ≥ {gates.min_total_return_pct}%；最大回撤 ≤ "
            f"{gates.max_drawdown_pct}%；完成交易 ≥ {gates.min_completed_trades} 笔"
        ),
        f"- 结论：{evaluation.verdict}",
        (
            f"- 观测最大回撤：{evaluation.observed_max_drawdown_pct}%"
            if evaluation.observed_max_drawdown_pct is not None
            else "- 观测最大回撤：未提供（调用方口径缺失，不判定）"
        ),
    ]
    if evaluation.reasons:
        lines.append(f"- 说明：{'；'.join(evaluation.reasons)}")
    lines.extend(["", "### 成交明细", ""])
    if evaluation.trades:
        lines.extend(
            [
                "| # | 标的 | 方向 | 数量 | 价格 | 费用 | 现金变动 | 已实现变动 |",
                "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for trade in evaluation.trades:
            lines.append(
                f"| {trade.sequence} | {trade.instrument} | {trade.side} | {trade.quantity} | "
                f"{trade.price} | {trade.fee} | {trade.cash_delta} | {trade.realized_delta} |"
            )
    else:
        lines.append("该账户尚无成交记录。")
    lines.extend(
        [
            "",
            (
                "边界：本地合成回放账本与占位评价门槛；不是正式 SIM-011 验收、不构成真实账户对账或"
                f"绩效保证。评价摘要：{replay_evaluation_digest(evaluation)}"
            ),
            "",
        ]
    )
    return "\n".join(lines)
