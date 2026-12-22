"""Adverse, deterministic executions of a frozen synthetic training strategy.

One call is one scenario. Nothing here discovers or retunes a rule, accesses an
outer sample, or infers real-world capacity from synthetic closes.
"""

from fractions import Fraction
from itertools import pairwise

from poc.backtest.outer_window import BPS, ENGINE, INITIAL_CASH

STOCK_STRESS_VERSION = "LAB_STOCK_STRESS_V1"
STOCK_STRESS_CASES = (
    "double_fee",
    "slippage",
    "delay",
    "liquidity",
    "parameter_low",
    "parameter_high",
    "market_shock",
)


def _regimes(rows: list[dict]) -> dict:
    """Ex post P&L attribution by direction. Not available to the signal."""
    result = {key: {"sessions": 0, "pnl_ticks": None} for key in ("up", "down", "flat")}
    for prev, row in pairwise(rows):
        change = row["price"] - prev["price"]
        bucket = result["up" if change > 0 else "down" if change < 0 else "flat"]
        bucket["sessions"] += 1
        bucket["pnl_ticks"] = (bucket["pnl_ticks"] or 0) + row["equity"] - prev["equity"]
    return result


def stock_stress_case(
    case: str, prices: tuple[int, ...], *, threshold: int, holding: int, cost_bps: int
) -> dict:
    """Execute one registered training diagnostic. Count submitted orders only at execution.

    A delay shifts entry and its prescheduled exit one close later, never
    extending a holding beyond the slice. In the thin-book proxy every odd
    entry misses, with exits unconstrained. A synthetic step shock cuts prices
    20% from session four on. Adverse fills use one tick, floored at one.
    Fees round up on the actual execution price, separately for each side.
    """
    if (
        type(case) is not str
        or case not in STOCK_STRESS_CASES
        or type(prices) is not tuple
        or any(type(p) is not int or p < 1 for p in prices)
        or type(threshold) is not int
        or threshold < 0
        or type(holding) is not int
        or holding < 1
        or len(prices) < holding + 3
        or type(cost_bps) is not int
        or not 0 <= cost_bps < BPS
    ):
        raise ValueError("invalid synthetic stock stress input")

    level = threshold + {"parameter_low": -1, "parameter_high": 1}.get(case, 0)
    rate = cost_bps * (2 if case == "double_fee" else 1)
    lag = 2 if case == "delay" else 1
    slip = int(case == "slippage")
    report = {
        "version": STOCK_STRESS_VERSION,
        "engine": ENGINE,
        "case": case,
        "market_executability": "NOT_EVALUATED",
        "limitations": ["TRAINING_ONLY", "NO_VOLUME_OR_MARKET_RULE_HISTORY"],
        "parameters": {
            "threshold_bps": level,
            "holding": holding,
            "cost_bps": rate,
            "entry_lag": lag,
            "adverse_ticks": slip,
            "reject_odd_entries": case == "liquidity",
            "shock_from_index": 3 if case == "market_shock" else None,
            "shock_bps": -2000 if case == "market_shock" else 0,
        },
        "initial_cash": INITIAL_CASH,
    }
    unavailable = None
    if level < 0:
        unavailable = "NO_LOWER_NEIGHBOR"
    elif rate >= BPS:
        unavailable = "FEE_OUTSIDE_ENGINE_DOMAIN"
    elif case == "double_fee" and rate == 0:
        unavailable = "ZERO_BASE_FEE"
    if unavailable:
        return {
            **report,
            "status": "NOT_EVALUATED",
            "reason": unavailable,
            "triggered": False,
            "rows": [],
            "regimes": _regimes([]),
            "orders": None,
            "fills": None,
            "completed_trades": None,
            "fees": None,
            "slippage_ticks": None,
            "gross_return": None,
            "net_return": None,
            "max_drawdown": None,
        }

    # Schedule from information at this close. No price after i enters the decision.
    previous = entry = exit_at = signal = None
    cash = peak = INITIAL_CASH
    orders = fills = entries = fees = slippage = units = completed = 0
    drawdown = Fraction(0)
    triggered = level != threshold
    rows = []
    for i, raw in enumerate(prices):
        price = max(1, raw * 4 // 5) if case == "market_shock" and i >= 3 else raw
        order = int(entry == i) - int(exit_at == i)
        origin = signal if order else None
        reason = None
        fill = order
        fee = adverse = 0
        executed = None
        if price != raw:
            triggered = True
        if order:
            if case in ("double_fee", "delay", "slippage"):
                triggered = True
            orders += 1
            entry = exit_at = None
            quoted = max(1, price + slip * order)
            charge = (quoted * rate + BPS - 1) // BPS
            if order > 0:
                entries += 1
                if case == "liquidity" and entries % 2:
                    reason = "LIQUIDITY_REJECTED"
                    triggered = True
                elif cash < quoted + charge:
                    reason = "INSUFFICIENT_CASH"
            if reason:
                fill = 0
            else:
                executed = quoted
                fee = charge
                adverse = abs(quoted - price)
                cash -= fill * executed + fee
                fees += fee
                slippage += adverse
                units += fill
                fills += 1
                if fill > 0:
                    exit_at = i + holding
                else:
                    completed += 1

        equity = cash + units * price
        peak = max(peak, equity)
        drawdown = max(drawdown, Fraction(peak - equity, peak))
        if (
            not units
            and entry is None
            and previous is not None
            and price > previous
            and (price - previous) * BPS >= level * previous
        ):
            if i + lag + holding < len(prices):
                entry = i + lag
                signal = i
            elif reason is None:
                reason = "HOLDING_CROSSES_BOUNDARY"
        rows.append(
            {
                "index": i,
                "price": price,
                "raw_price": raw,
                "signal_index": origin,
                "entry_due": entry,
                "exit_due": exit_at,
                "order_units": order,
                "fill_units": fill,
                "fill_price": executed,
                "reason": reason,
                "fee": fee,
                "slippage_ticks": adverse,
                "cash": cash,
                "units": units,
                "equity": equity,
            }
        )
        previous = price
    if units or entry is not None or exit_at is not None:
        raise ValueError("stress order would cross the training boundary")

    reason = None
    if not completed:
        reason = "NO_COMPLETED_TRADE"
    elif not triggered:
        reason = "NO_STRESS_TRIGGER"
    net = cash - INITIAL_CASH
    return {
        **report,
        "status": "NOT_EVALUATED" if reason else "EVALUATED",
        "reason": reason,
        "triggered": triggered,
        "rows": rows,
        "regimes": _regimes(rows),
        "orders": orders,
        "fills": fills,
        "completed_trades": completed,
        "fees": fees,
        "slippage_ticks": slippage,
        "gross_return": str(Fraction(net + fees + slippage, INITIAL_CASH)),
        "net_return": str(Fraction(net, INITIAL_CASH)),
        "max_drawdown": str(drawdown),
    }
