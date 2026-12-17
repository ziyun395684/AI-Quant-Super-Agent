"""Side-by-side local backtest and simulated-replay performance summary.

The two paths deliberately keep different accounting contracts: the M07 fixed
close fixture uses integer-cent marks with a fixed per-change fee, while the M09
replay uses the decimal NET_V2 ledger with 0.1% matching fees. The comparison
therefore reports both sides with an explicit non-equivalence boundary and never
asserts that the numbers agree. It is local synthetic evidence for SIM-010, not
formal acceptance, a performance guarantee, or any real account statement.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.local_daily import read_daily_csv
from poc.replay.local_daily_replay import run_local_replay
from poc.replay.synthetic_ledger import SyntheticAccountLedger


class ComparisonRejected(ValueError):
    """The two local paths cannot be compared faithfully for the given input."""


@dataclass(frozen=True, slots=True)
class BacktestSide:
    trades: int
    total_fees: int
    total_return: Fraction
    max_drawdown: Fraction
    final_equity: int


@dataclass(frozen=True, slots=True)
class ReplaySide:
    completion_digest: str
    ledger_entries: int
    total_fees: Decimal
    net_pnl: Decimal
    final_equity: Decimal
    open_positions: int


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    protocol_id: str
    threshold_ticks: int
    initial_cash: int
    backtest: BacktestSide
    replay: ReplaySide


def _positive_cash(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ComparisonRejected(f"{field} must be a positive integer amount")
    return value


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ComparisonRejected(f"{field} must be a synthetic identifier")
    return value


def _protocol(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,63}", value) is None:
        raise ComparisonRejected("protocol_id must be an upper-case token")
    return value


def _replay_fees(database: Path, account_id: str) -> Decimal:
    with closing(sqlite3.connect(str(database), timeout=10)) as conn:
        rows = conn.execute(
            "SELECT fee FROM synthetic_ledger_entries WHERE account_id=? ORDER BY sequence",
            (account_id,),
        ).fetchall()
    total = Decimal(0)
    for (fee,) in rows:
        try:
            total += Decimal(fee)
        except (InvalidOperation, ValueError) as exc:
            raise ComparisonRejected("replay ledger carries a malformed fee") from exc
    return total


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
        if instrument not in last_close or last_close[instrument] <= 0:
            raise ComparisonRejected("no positive closing mark for an open replay position")
        marks[instrument] = last_close[instrument]
    return marks


def compare_local_backtest_replay(
    csv_path: Path,
    *,
    database: Path,
    config: FixedThreshold,
    run_id: str,
    account_id: str,
    threshold_ticks: int,
    initial_cash: int,
    protocol_id: str,
    start: datetime | None = None,
    end: datetime | None = None,
) -> ComparisonResult:
    """Run both local paths on one CSV and return their independent summaries."""
    if not isinstance(config, FixedThreshold):
        raise ComparisonRejected("a FixedThreshold config is required")
    if type(threshold_ticks) is not int or threshold_ticks <= 0:
        raise ComparisonRejected("threshold_ticks must be a positive integer")
    if threshold_ticks != config.threshold_ticks:
        raise ComparisonRejected("threshold_ticks must match the backtest config")
    cash = _positive_cash(initial_cash, "initial_cash")
    if cash != config.initial_cash:
        raise ComparisonRejected("initial_cash must match the backtest config")
    _identifier(run_id, "run_id")
    _identifier(account_id, "account_id")
    pid = _protocol(protocol_id)

    backtest = run_local_close_backtest(
        csv_path, store_path=database, config=config, start=start, end=end
    )
    completion = run_local_replay(
        csv_path,
        database=database,
        run_id=run_id,
        account_id=account_id,
        initial_cash=str(cash),
        threshold_ticks=threshold_ticks,
        start=start,
        end=end,
    )

    ledger = SyntheticAccountLedger(database)
    snapshot = ledger.snapshot(account_id)
    valuation = ledger.value(account_id, _closing_marks(csv_path, snapshot.positions))
    backtest_side = BacktestSide(
        trades=sum(1 for point in backtest.points if point.trade_units != 0),
        total_fees=backtest.total_fees,
        total_return=backtest.total_return,
        max_drawdown=backtest.max_drawdown,
        final_equity=backtest.points[-1].equity if backtest.points else cash,
    )
    replay_side = ReplaySide(
        completion_digest=completion,
        ledger_entries=snapshot.ledger_entries,
        total_fees=_replay_fees(database, account_id),
        net_pnl=valuation.net_pnl,
        final_equity=valuation.equity,
        open_positions=sum(1 for _, quantity, _ in snapshot.positions if quantity),
    )
    return ComparisonResult(pid, threshold_ticks, cash, backtest_side, replay_side)


def comparison_evidence(result: ComparisonResult) -> bytes:
    payload = {
        "protocol_id": result.protocol_id,
        "threshold_ticks": result.threshold_ticks,
        "initial_cash": result.initial_cash,
        "backtest": {
            "trades": result.backtest.trades,
            "total_fees": result.backtest.total_fees,
            "total_return": str(result.backtest.total_return),
            "max_drawdown": str(result.backtest.max_drawdown),
            "final_equity": result.backtest.final_equity,
        },
        "replay": {
            "completion_digest": result.replay.completion_digest,
            "ledger_entries": result.replay.ledger_entries,
            "total_fees": str(result.replay.total_fees),
            "net_pnl": str(result.replay.net_pnl),
            "final_equity": str(result.replay.final_equity),
            "open_positions": result.replay.open_positions,
        },
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def comparison_digest(result: ComparisonResult) -> str:
    return sha256(comparison_evidence(result)).hexdigest()


def _percent(value: Fraction) -> str:
    return f"{float(value):.2%} ({value.numerator}/{value.denominator})"


def render_comparison_markdown(result: ComparisonResult) -> str:
    return "\n".join(
        [
            "## 回测与模拟盘表现对比（本地合成）",
            "",
            (
                "同一本地日线导出分别经 M07 固定收盘夹具与 M09 回放账本记账。"
                "两条链路会计口径不同：回测为整数分币刻度、每次变动固定费用、下一收盘成交、"
                "未接真实撮合；回放为 NET_V2 十进制费率（0.1%）撮合、T+1 与涨跌停约束。"
                "下表仅并列记录各自确定性指标，不构成一致性断言，数值不可直接对等或相减解释。"
            ),
            "",
            f"协议：{result.protocol_id}；阈值：{result.threshold_ticks} 跳；初始资金：{result.initial_cash}",
            "",
            "| 指标 | 回测夹具 | 回放账本 |",
            "|---|---|---|",
            f"| 成交笔数/账本条目 | {result.backtest.trades} | {result.replay.ledger_entries} |",
            f"| 累计费用 | {result.backtest.total_fees} 分（整数） | {result.replay.total_fees} 元（十进制） |",
            f"| 总收益率/净盈亏 | {_percent(result.backtest.total_return)} | {result.replay.net_pnl} 元 |",
            f"| 最大回撤 | {_percent(result.backtest.max_drawdown)} | 未提供（回放无权益峰值口径） |",
            f"| 期末权益 | {result.backtest.final_equity} 分（整数） | {result.replay.final_equity} 元（十进制） |",
            f"| 期末持仓 | 未按标的汇总 | {result.replay.open_positions} 个标的 |",
            "",
            (
                "边界：本地合成夹具与账本，不是正式 SIM-010 回测/模拟盘一致性验收；"
                "不构成收益预测、绩效保证或任何真实账户对账。回放完成摘要："
                f"{result.replay.completion_digest}"
            ),
            "",
        ]
    )
