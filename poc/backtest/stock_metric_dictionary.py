"""Descriptive metrics for one synthetic daily-close stock account (PRD 10.2).

All returns are fractions of capital. Annualization is descriptive, with simple
annual RF divided by the stated periods and no independence inference. Input
may be a prefix of a journal, including a position still marked at the close.
"""

from dataclasses import dataclass, field
from fractions import Fraction
from math import isfinite, sqrt
from statistics import mean, stdev

VERSION = "LAB_STOCK_DAILY_METRICS_V1"


@dataclass
class _Journal:
    initial: int
    equity: list[int] = field(default_factory=list)
    exposures: list[int] = field(default_factory=list)
    profits: list[int] = field(default_factory=list)
    durations: list[int] = field(default_factory=list)
    orders: int = 0
    fills: int = 0
    fees: int = 0
    turnover: int = 0
    units: int = 0


def _journal(score: dict) -> _Journal:
    if (
        not isinstance(score, dict)
        or type(score.get("initial_cash")) is not int
        or score["initial_cash"] <= 0
        or not isinstance(score.get("rows"), list)
        or not score["rows"]
    ):
        raise ValueError("expected a nonempty stock journal and positive starting cash")
    result = _Journal(score["initial_cash"])
    cash = result.initial
    target = entry = paid = 0
    if "cost_bps" in score and (
        type(score["cost_bps"]) is not int or not 0 <= score["cost_bps"] < 10000
    ):
        raise ValueError("invalid basis point cost")
    fields = [
        "index",
        "price",
        "order_units",
        "fill_units",
        "units",
        "next_target",
        "cash",
        "fee",
        "equity",
    ]
    for i, row in enumerate(score["rows"]):
        if not isinstance(row, dict) or any(type(row.get(k)) is not int for k in fields):
            raise ValueError("expected integer daily close account entries")
        price, order, fill, fee = row["price"], row["order_units"], row["fill_units"], row["fee"]
        if (
            row["index"] != i
            or price <= 0
            or fee < 0
            or order != target - result.units
            or fill not in (0, order)
            or (not fill and fee)
            or row["next_target"] not in (0, 1)
        ):
            raise ValueError("invalid next-close journal sequence")
        if "cost_bps" in score and fee != (abs(fill) * price * score["cost_bps"] + 9999) // 10000:
            raise ValueError("transaction fee mismatch")
        result.units += fill
        target = row["next_target"]
        cash -= price * fill + fee
        mark = result.units * price
        if cash < 0 or (result.units, cash, cash + mark) != (
            row["units"],
            row["cash"],
            row["equity"],
        ):
            raise ValueError("unreconciled units, cash or equity")
        result.equity.append(cash + mark)
        result.exposures.append(mark)
        result.fees += fee
        result.orders += abs(order)
        result.fills += abs(fill)
        result.turnover += abs(fill) * price
        if fill > 0:
            entry, paid = i, price + fee
        if fill < 0:
            result.profits.append(price - fee - paid)
            result.durations.append(i - entry)
    return result


class _Metrics(dict):
    def add(self, key, definition, value, unit, direction, n, denominator=1, reason=None):
        if isinstance(value, Fraction):
            value = float(value)
        if reason is not None:
            value = None
        if value is not None and not isfinite(value):
            raise ValueError("nonfinite metric")
        self[key] = {
            "definition": definition,
            "value": value,
            "unit": unit,
            "direction": direction,
            "observations": n,
            "denominator": denominator,
            "frequency": "DAILY_CLOSE",
            "status": "NOT_EVALUATED" if reason else "EVALUATED",
            "reason": reason,
            "version": VERSION,
        }


def _drawdowns(j: _Journal, metrics: _Metrics) -> Fraction:
    peak = worst_peak = j.initial
    depths = []
    duration = longest = trough = 0
    worst = Fraction(0)
    recovery = None
    for i, value in enumerate(j.equity):
        if value >= peak:
            if duration and recovery is None:
                recovery = i - trough
            peak = value
            duration = 0
        else:
            duration += 1
            longest = max(longest, duration)
        depth = Fraction(peak - value, peak)
        depths.append(depth)
        if depth > worst:
            worst = depth
            worst_peak = peak
            trough = i
            recovery = None
    n = len(depths)
    metrics.add(
        "max_drawdown",
        "Largest decline from running peak equity",
        worst,
        "ratio",
        "LOWER",
        n,
        worst_peak,
    )
    metrics.add(
        "average_drawdown",
        "Mean daily decline from peak including flat sessions",
        mean(depths),
        "ratio",
        "LOWER",
        n,
        n,
    )
    metrics.add(
        "drawdown_duration",
        "Longest consecutive run below the prior peak",
        longest,
        "sessions",
        "LOWER",
        n,
    )
    metrics.add(
        "recovery_time",
        "First deepest trough to recovery of its peak",
        recovery,
        "sessions",
        "LOWER",
        n,
        reason=("UNRECOVERED" if worst else "NO_DRAWDOWN") if recovery is None else None,
    )
    return worst


def _risk(
    j: _Journal, metrics: _Metrics, drawdown: Fraction, periods: int | None, rf: int | None
) -> None:
    n = len(j.equity) - 1
    positive = min(j.equity) > 0
    returns = (
        [Fraction(j.equity[i], j.equity[i - 1]) - 1 for i in range(1, n + 1)] if positive else []
    )
    reason = None if positive else "NONPOSITIVE_EQUITY"
    vol = stdev(returns) if len(returns) >= 2 else None
    metrics.add(
        "volatility",
        "Sample SD of close-to-close simple returns",
        vol,
        "daily ratio",
        "LOWER",
        n,
        max(n - 1, 0),
        reason or ("TOO_FEW_INTERVALS" if n < 2 else None),
    )
    metrics.add(
        "max_daily_loss",
        "Largest nonnegative close-to-close fractional loss",
        max(0, -min(returns)) if returns else None,
        "ratio",
        "LOWER",
        n,
        reason=reason or ("NO_INTERVALS" if not n else None),
    )
    tail = sorted((-r for r in returns), reverse=True)[: (n + 19) // 20] if n >= 20 else []
    missing_tail = reason or ("FEWER_THAN_20_INTERVALS" if not tail else None)
    metrics.add(
        "var_95",
        "Smallest loss in worst ceil(5% of intervals)",
        tail[-1] if tail else None,
        "daily ratio",
        "LOWER",
        n,
        n,
        missing_tail,
    )
    metrics.add(
        "cvar_95",
        "Mean loss in worst ceil(5% of intervals)",
        mean(tail) if tail else None,
        "daily ratio",
        "LOWER",
        n,
        len(tail),
        missing_tail,
    )

    if reason is None:
        if n < 2:
            reason = "TOO_FEW_INTERVALS"
        elif periods is None:
            reason = "MISSING_ANNUAL_FREQUENCY"
        elif rf is None:
            reason = "MISSING_RISK_FREE_RATE"
        elif not vol:
            reason = "ZERO_VOLATILITY"
    cagr = sharpe = sortino = omega = downside = loss = None
    annual_reason = reason
    if reason is None:
        try:
            cagr = (j.equity[-1] / j.initial) ** (periods / n) - 1
        except OverflowError:
            annual_reason = "ANNUALIZATION_OVERFLOW"
        excess = [r - Fraction(rf, periods * 10000) for r in returns]
        numerator = float(mean(excess)) * sqrt(periods)
        sharpe = numerator / vol
        downside = sqrt(mean(min(x, 0) ** 2 for x in excess))
        loss = -sum(min(x, 0) for x in excess)
        if downside:
            sortino = numerator / downside
        if loss:
            omega = sum(max(x, 0) for x in excess) / loss
    metrics.add(
        "annualized_return",
        "Compounded net return over stated annual periods",
        cagr,
        "annual ratio",
        "HIGHER",
        n,
        n,
        annual_reason,
    )
    metrics.add(
        "sharpe",
        "Mean excess over simple annual RF/N times sqrt(N) divided by sample SD",
        sharpe,
        "annual ratio",
        "HIGHER",
        n,
        vol,
        reason,
    )
    metrics.add(
        "calmar",
        "Compounded annual return divided by maximum drawdown",
        cagr / float(drawdown) if drawdown and cagr is not None else None,
        "ratio",
        "HIGHER",
        n,
        float(drawdown),
        annual_reason or ("ZERO_DRAWDOWN" if not drawdown else None),
    )
    missing_down = reason or ("NO_NEGATIVE_EXCESS" if not loss else None)
    metrics.add(
        "sortino",
        "Annualized excess over simple RF/N divided by RMS downside over all intervals",
        sortino,
        "annual ratio",
        "HIGHER",
        n,
        downside,
        missing_down,
    )
    metrics.add(
        "omega",
        "Positive excess sum over absolute negative excess at simple annual RF/N",
        omega,
        "ratio",
        "HIGHER",
        n,
        float(loss) if loss is not None else None,
        missing_down,
    )
    for key in ("annualized_return", "sharpe", "calmar", "sortino", "omega"):
        metrics[key].update(
            periods_per_year=periods, annual_rf_bps=rf, dependence="UNADJUSTED_DESCRIPTIVE"
        )


def _trades(j: _Journal, metrics: _Metrics) -> None:
    wins = [p for p in j.profits if p > 0]
    losses = [-p for p in j.profits if p < 0]
    count = len(j.profits)
    missing = None if count else "NO_COMPLETED_TRADES"
    run = longest = 0
    for profit in j.profits:
        run = run + 1 if profit < 0 else 0
        longest = max(longest, run)
    metrics.add(
        "completed_trades",
        "Number of round trips with both fills",
        count,
        "trades",
        "DESCRIPTIVE",
        count,
    )
    metrics.add("open_units", "Units marked at final close", j.units, "units", "DESCRIPTIVE", 1)
    metrics.add(
        "trade_expectancy",
        "Mean net PnL per completed round trip",
        mean(j.profits) if count else None,
        "ticks/trade",
        "HIGHER",
        count,
        count,
        missing,
    )
    metrics.add(
        "max_consecutive_losses",
        "Longest run of negative net trades",
        longest,
        "trades",
        "LOWER",
        count,
        reason=missing,
    )
    metrics.add(
        "holding_time",
        "Mean elapsed intervals between entry and exit",
        mean(j.durations) if count else None,
        "sessions",
        "DESCRIPTIVE",
        count,
        count,
        missing,
    )
    metrics.add(
        "win_rate",
        "Strictly positive completed trades over all completed trades",
        len(wins) / count if count else None,
        "ratio",
        "HIGHER",
        count,
        count,
        missing,
    )
    loss_reason = missing or ("NO_LOSSES" if not losses else None)
    metrics.add(
        "profit_factor",
        "Total profitable PnL over absolute losing PnL after fees",
        sum(wins) / sum(losses) if losses else None,
        "ratio",
        "HIGHER",
        count,
        sum(losses),
        loss_reason,
    )
    metrics.add(
        "payoff_ratio",
        "Mean profitable trade over mean absolute losing trade",
        mean(wins) / mean(losses) if wins and losses else None,
        "ratio",
        "HIGHER",
        count,
        mean(losses) if losses else None,
        loss_reason or ("NO_WINS" if not wins else None),
    )
    metrics.add(
        "fill_rate",
        "Filled units over submitted units",
        j.fills / j.orders if j.orders else None,
        "ratio",
        "HIGHER",
        j.orders,
        j.orders,
        "NO_ORDERS" if not j.orders else None,
    )
    n = len(j.equity)
    metrics.add(
        "turnover",
        "Two-sided traded notional over average daily equity",
        j.turnover / mean(j.equity),
        "ratio",
        "DESCRIPTIVE",
        n,
        mean(j.equity),
    )
    utilization = (
        mean(x / y for x, y in zip(j.exposures, j.equity, strict=True))
        if min(j.equity) > 0
        else None
    )
    metrics.add(
        "capital_utilization",
        "Mean daily position value as fraction of equity",
        utilization,
        "ratio",
        "DESCRIPTIVE",
        n,
        n,
        "NONPOSITIVE_EQUITY" if utilization is None else None,
    )
    for key, definition, unit, direction in (
        ("capacity", "Size supported under participation constraint", "units", "HIGHER"),
        ("slippage", "Fill price deviation from arrival reference", "bps", "LOWER"),
        ("liquidity", "Volume tradable under market rules", "units/session", "HIGHER"),
    ):
        metrics.add(
            key, definition, None, unit, direction, 0, None, "CLOSE_ONLY_NO_EXECUTION_DEPTH"
        )


def account_metrics(
    score: dict, *, periods_per_year: int | None = None, annual_rf_bps: int | None = None
) -> dict[str, dict]:
    """Reconcile a one-unit daily journal and report defined and unavailable metrics."""
    if (
        periods_per_year is not None
        and (type(periods_per_year) is not int or not 1 <= periods_per_year <= 366)
        or annual_rf_bps is not None
        and (type(annual_rf_bps) is not int or annual_rf_bps <= -10000)
    ):
        raise ValueError("expected positive daily frequency and annual risk-free basis points")
    j = _journal(score)
    metrics = _Metrics()
    worst = _drawdowns(j, metrics)
    n = len(j.equity)
    pnl = j.equity[-1] - j.initial
    net = Fraction(pnl, j.initial)
    gross = Fraction(pnl + j.fees, j.initial)
    header = {
        "fees": j.fees,
        "sessions": n,
        "orders": j.orders,
        "fills": j.fills,
        "completed_trades": len(j.profits),
        "net_return": str(net),
        "gross_return": str(gross),
        "max_drawdown": str(worst),
    }
    for key, value in header.items():
        if key in score and (type(score[key]) is not type(value) or score[key] != value):
            raise ValueError("unreconciled account summary")
    metrics.add("net_profit", "Final marked equity less opening cash", pnl, "ticks", "HIGHER", n)
    metrics.add(
        "net_return",
        "Final marked equity over opening cash minus one",
        net,
        "ratio",
        "HIGHER",
        n,
        j.initial,
    )
    metrics.add(
        "gross_return",
        "Net profit plus incurred fees over opening cash",
        gross,
        "ratio",
        "HIGHER",
        n,
        j.initial,
    )
    metrics.add(
        "fees",
        "Sum of fees across all fills including open trades",
        j.fees,
        "ticks",
        "LOWER",
        j.fills,
    )
    _risk(j, metrics, worst, periods_per_year, annual_rf_bps)
    _trades(j, metrics)
    return dict(metrics)
