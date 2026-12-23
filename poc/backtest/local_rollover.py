"""Local synthetic contract rollover mechanics with next-close execution.

A roll is decided after the close of a declared decision day (both contract closes
are then observable) and executed at the close of the next common trading day: the
old contract is closed and the same units are opened in the new contract.  Only
local synthetic or locally exported daily bars are used; there is no real futures
contract, exchange calendar, margin or contract multiplier here, so this is a
local mechanism slice rather than BT-006 formal acceptance.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256

from poc.replay.synthetic_matching import SyntheticBar

ROLLOVER_FORMAT = "aqs-local-rollover-v1"
SHANGHAI = timezone(timedelta(hours=8))


class RolloverRejected(ValueError):
    """The supplied bars cannot form an honest next-close rollover without guessing."""


@dataclass(frozen=True, slots=True)
class LocalRolloverResult:
    old_contract: str
    new_contract: str
    decision_day: str
    execution_day: str
    units: int
    fee_per_leg: int
    decision_old_close: Decimal
    decision_new_close: Decimal
    old_exit_price: Decimal
    new_entry_price: Decimal
    price_difference: Decimal
    cash_flow_before_fees: Decimal
    total_fees: int
    net_cash_flow: Decimal


def _parse_day(value: object) -> date:
    if not isinstance(value, str):
        raise RolloverRejected("decision_day must be YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value.strip())
    except ValueError as exc:
        raise RolloverRejected("decision_day must be YYYY-MM-DD") from exc
    if value.strip() != parsed.isoformat():
        raise RolloverRejected("decision_day must be YYYY-MM-DD")
    return parsed


def _day(bar: SyntheticBar) -> date:
    return bar.available_at.astimezone(SHANGHAI).date()


def _index_bars(bars: object, label: str) -> tuple[str, dict[date, SyntheticBar]]:
    if isinstance(bars, str | bytes) or not isinstance(bars, Sequence):
        raise RolloverRejected(f"{label} bars must be a sequence")
    if not bars:
        raise RolloverRejected(f"{label} bars must not be empty")
    if any(not isinstance(bar, SyntheticBar) for bar in bars):
        raise RolloverRejected(f"{label} bars must be SyntheticBar items")
    instrument = bars[0].instrument
    if any(bar.instrument != instrument for bar in bars):
        raise RolloverRejected(f"{label} bars must use one contract")
    indexed: dict[date, SyntheticBar] = {}
    previous: datetime | None = None
    for bar in bars:
        if previous is not None and bar.available_at <= previous:
            raise RolloverRejected(f"{label} bars must be strictly ordered by available_at")
        previous = bar.available_at
        day = _day(bar)
        if day in indexed:
            raise RolloverRejected(f"{label} bars contain duplicate trading day {day.isoformat()}")
        indexed[day] = bar
    return instrument, indexed


def next_roll_session(old_days, new_days, decision: date) -> date:
    """Both contracts must be observable on decision and execution dates."""
    if decision not in old_days or decision not in new_days:
        raise RolloverRejected(f"decision day {decision.isoformat()} is not a common trading day")
    later_common = sorted(day for day in old_days & new_days if day > decision)
    if not later_common:
        raise RolloverRejected("no common trading day after decision day")
    return later_common[0]


def simulate_contract_rollover(
    old_bars: Sequence[SyntheticBar],
    new_bars: Sequence[SyntheticBar],
    *,
    decision_day: str,
    units: int = 1,
    fee_per_leg: int = 0,
) -> LocalRolloverResult:
    """Close ``old_bars`` and open ``new_bars`` at the next common close after decision day."""
    old_contract, old_index = _index_bars(old_bars, "old")
    new_contract, new_index = _index_bars(new_bars, "new")
    if old_contract == new_contract:
        raise RolloverRejected("old and new contracts must differ")
    decision = _parse_day(decision_day)
    if type(units) is not int or units <= 0 or units > 1_000_000_000:
        raise RolloverRejected("units must be a positive integer")
    if type(fee_per_leg) is not int or fee_per_leg < 0 or fee_per_leg > 1_000_000_000:
        raise RolloverRejected("fee_per_leg must be a non-negative integer")
    execution = next_roll_session(old_index.keys(), new_index.keys(), decision)

    decision_old = old_index[decision].close
    decision_new = new_index[decision].close
    old_exit = old_index[execution].close
    new_entry = new_index[execution].close
    price_difference = new_entry - old_exit
    cash_flow_before_fees = (old_exit - new_entry) * units
    total_fees = fee_per_leg * 2
    net_cash_flow = cash_flow_before_fees - total_fees
    return LocalRolloverResult(
        old_contract=old_contract,
        new_contract=new_contract,
        decision_day=decision.isoformat(),
        execution_day=execution.isoformat(),
        units=units,
        fee_per_leg=fee_per_leg,
        decision_old_close=decision_old,
        decision_new_close=decision_new,
        old_exit_price=old_exit,
        new_entry_price=new_entry,
        price_difference=price_difference,
        cash_flow_before_fees=cash_flow_before_fees,
        total_fees=total_fees,
        net_cash_flow=net_cash_flow,
    )


def rollover_evidence(result: LocalRolloverResult) -> bytes:
    """Canonical bytes describing one local rollover result."""
    if not isinstance(result, LocalRolloverResult):
        raise RolloverRejected("result must be a LocalRolloverResult")
    payload = {
        "format": ROLLOVER_FORMAT,
        "old_contract": result.old_contract,
        "new_contract": result.new_contract,
        "decision_day": result.decision_day,
        "execution_day": result.execution_day,
        "units": result.units,
        "fee_per_leg": result.fee_per_leg,
        "decision_closes": [str(result.decision_old_close), str(result.decision_new_close)],
        "execution_prices": [str(result.old_exit_price), str(result.new_entry_price)],
        "price_difference": str(result.price_difference),
        "cash_flow_before_fees": str(result.cash_flow_before_fees),
        "total_fees": result.total_fees,
        "net_cash_flow": str(result.net_cash_flow),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")


def rollover_digest(result: LocalRolloverResult) -> str:
    return sha256(rollover_evidence(result)).hexdigest()


def render_rollover_markdown(result: LocalRolloverResult) -> str:
    if not isinstance(result, LocalRolloverResult):
        raise RolloverRejected("result must be a LocalRolloverResult")
    lines = [
        "## 合约换月（本地合成机制）",
        "",
        (
            "基于本地合成/日线导出的双合约日线序列：换月信号在决策日收盘观察，"
            "在下一共同交易日收盘平旧开新（不使用执行日之后的数据）；"
            "按本地夹具口径（价格×单位，未乘合约乘数），不含真实期货合约、交易所规则或保证金，"
            "不构成 BT-006 正式验收。"
        ),
        "",
        f"- 旧合约 → 新合约：`{result.old_contract}` → `{result.new_contract}`",
        f"- 决策日 / 执行日：{result.decision_day} / {result.execution_day}",
        (f"- 决策日收盘：旧 {result.decision_old_close} / 新 {result.decision_new_close}"),
        (f"- 执行日收盘：旧平仓价 {result.old_exit_price} / 新开仓价 {result.new_entry_price}"),
        (
            f"- 单位：{result.units}；单腿费用：{result.fee_per_leg}；"
            f"两腿合计费用：{result.total_fees}"
        ),
        f"- 价差（新开仓价 − 旧平仓价）：{result.price_difference}",
        f"- 换月前现金净变化：{result.cash_flow_before_fees}",
        f"- 扣费后净现金变化：{result.net_cash_flow}",
        "",
        f"换月证据摘要：`{rollover_digest(result)}`",
        "",
    ]
    return "\n".join(lines)
