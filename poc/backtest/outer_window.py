"""T21 paired synthetic stock scoring on one sealed sequence of daily closes."""

from fractions import Fraction

INITIAL_CASH = 10_000
BPS = 10_000
ENGINE = "SYNTHETIC_ONE_UNIT_NEXT_CLOSE_BPS_V1"


def score_paired_accounts(
    prices: tuple[int, ...], *, threshold: int, holding: int, cost_bps: int
) -> dict:
    """Score a positive daily change rule plus two predetermined controls.

    One tick-denominated unit, no borrowing, no shorting. Each side pays the
    declared basis points rounded up to a tick. The calendar length is sealed
    before observing prices. The fixed exit is scheduled at entry; an entry
    without enough sessions to exit is never submitted. Buy-and-hold submits
    after the first close and schedules its exit at the last close.
    """
    if (
        type(prices) is not tuple
        or any(type(p) is not int or p <= 0 for p in prices)
        or type(threshold) is not int
        or threshold < 0
        or type(holding) is not int
        or holding < 1
        or len(prices) < 2 + 1 + holding
        or type(cost_bps) is not int
        or not 0 <= cost_bps < BPS
    ):
        raise ValueError("invalid daily closes, cost or next-close holding rule")
    last = len(prices) - 1

    def account(rule: str) -> dict:
        cash = peak = INITIAL_CASH
        units = target = fees = orders = fills = completed = 0
        exit_index = None
        drawdown = Fraction(0)
        rows = []
        for i, price in enumerate(prices):
            order = target - units
            fill = order
            fee = (abs(order) * price * cost_bps + BPS - 1) // BPS
            reason = None
            if order > 0 and cash < price + fee:
                fill = fee = 0
                reason = "INSUFFICIENT_CASH"
            if fill > 0:
                exit_index = last if rule == "buy_hold" else i + holding
            if fill < 0:
                completed += 1
                exit_index = None
            orders += abs(order)
            fills += abs(fill)
            fees += fee
            cash -= fill * price + fee
            units += fill
            equity = cash + units * price
            peak = max(peak, equity)
            drawdown = max(drawdown, Fraction(peak - equity, peak))

            target = 0
            if units:
                target = int(i + 1 != exit_index)
            elif rule == "buy_hold":
                target = int(i == 0)
            elif rule == "strategy" and i:
                previous = prices[i - 1]
                if price > previous and (price - previous) * BPS >= threshold * previous:
                    if i + 1 + holding <= last:
                        target = 1
                    elif reason is None:
                        reason = "HOLDING_CROSSES_BOUNDARY"
            rows.append(
                {
                    "index": i,
                    "price": price,
                    "units": units,
                    "fill_units": fill,
                    "order_units": order,
                    "next_target": target,
                    "reason": reason,
                    "fee": fee,
                    "cash": cash,
                    "equity": equity,
                }
            )
        if units or target:
            raise ValueError("holding or order crosses a sealed window")
        return {
            "rule": rule,
            "sessions": len(prices),
            "initial_cash": INITIAL_CASH,
            "rows": rows,
            "orders": orders,
            "fills": fills,
            "completed_trades": completed,
            "fees": fees,
            "net_return": str(Fraction(cash - INITIAL_CASH, INITIAL_CASH)),
            "gross_return": str(Fraction(cash + fees - INITIAL_CASH, INITIAL_CASH)),
            "max_drawdown": str(drawdown),
        }

    return {
        **account("strategy"),
        "engine": ENGINE,
        "threshold_bps": threshold,
        "holding": holding,
        "cost_bps": cost_bps,
        "baselines": {name: account(name) for name in ("buy_hold", "cash")},
        "market_executability": "NOT_EVALUATED",
        "limitations": ["SYNTHETIC_CLOSE_ONLY", "NO_VOLUME_OR_MARKET_RULE_HISTORY"],
    }
