"""Read-only reconciliation of one charged T27 trial against its frozen inputs."""

from poc.backtest.outer_study import _digest, _encode
from poc.backtest.outer_window import BPS, ENGINE, INITIAL_CASH
from poc.backtest.stock_metric_dictionary import account_metrics

_ACCOUNT = {
    "rule",
    "sessions",
    "initial_cash",
    "rows",
    "orders",
    "fills",
    "completed_trades",
    "fees",
    "net_return",
    "gross_return",
    "max_drawdown",
}
_DAILY = {
    "index",
    "price",
    "units",
    "fill_units",
    "order_units",
    "next_target",
    "reason",
    "fee",
    "cash",
    "equity",
}


def check_version(protocol, version, threshold, study):
    """Bind every stage, including SEAL, to the registered training slice."""
    if (
        type(threshold) is not int
        or threshold not in protocol["search_bps"]
        or protocol["engine"] != ENGINE
        or study.holding != protocol["holding"]
        or study.cost_bps != protocol["cost_bps"]
        or version
        != _digest([ENGINE, protocol["parts"]["train"], threshold, study.holding, study.cost_bps])
    ):
        raise ValueError("benchmark version differs from the frozen rule")


def _account(account, name, prices, threshold, study):
    if (
        not isinstance(account, dict)
        or set(account) != _ACCOUNT
        or account["rule"] != name
        or account["initial_cash"] != INITIAL_CASH
    ):
        raise ValueError("incomplete benchmark account")
    # T22 reconciles the posted cash flows, prior target -> order, rounded fees,
    # positions, equity, drawdown and all return/count summaries.
    account_metrics({**account, "cost_bps": study.cost_bps})
    cash = INITIAL_CASH
    last = len(prices) - 1
    entered = None
    for i, (price, row) in enumerate(zip(prices, account["rows"], strict=True)):
        if set(row) != _DAILY or row["price"] != price:
            raise ValueError("unexpected benchmark close")
        # A balanced book can still omit an affordable fill or submit a signal
        # from another version. Check the observed order against pre-fill cash,
        # then the actual next target against the sealed decision rule.
        order = row["order_units"]
        denied = order == 1 and cash < price + (price * study.cost_bps + BPS - 1) // BPS
        reason = "INSUFFICIENT_CASH" if denied else None
        if row["fill_units"] != (0 if denied else order):
            raise ValueError("benchmark fill contradicts available cash")
        cash = row["cash"]
        if row["fill_units"] == 1:
            entered = i
        if row["units"]:
            exit_day = last if name == "buy_hold" else entered + study.holding
            target = i + 1 < exit_day
        elif name == "buy_hold":
            target = i == 0
        else:
            signal = (
                name == "strategy"
                and i > 0
                and price > prices[i - 1]
                and price * BPS >= prices[i - 1] * (BPS + threshold)
            )
            target = signal and last - i > study.holding
            if signal and not target and not denied:
                reason = "HOLDING_CROSSES_BOUNDARY"
        if row["next_target"] != int(target) or row["reason"] != reason:
            raise ValueError("benchmark decision contradicts the sealed signal")
    if account["rows"][-1]["units"] or account["rows"][-1]["next_target"]:
        raise ValueError("unclosed benchmark position or order")


def reconcile_score(result, prices, threshold, study):
    """Verify only this stage's posted rows. Never call a scorer or select a rule."""
    header = {
        "engine": ENGINE,
        "threshold_bps": threshold,
        "holding": study.holding,
        "cost_bps": study.cost_bps,
        "market_executability": "NOT_EVALUATED",
        "limitations": ["SYNTHETIC_CLOSE_ONLY", "NO_VOLUME_OR_MARKET_RULE_HISTORY"],
        "sample": {
            "daily_intervals": len(prices) - 1,
            "nonoverlapping_holding_intervals": (len(prices) - 3) // study.holding,
            "window_count": 1,
            "independent_observations": None,
            "dependence": "NOT_EVALUATED",
        },
    }
    if (
        not isinstance(result, dict)
        or set(result) != _ACCOUNT | set(header) | {"baselines"}
        or _encode({key: result[key] for key in header}) != _encode(header)
        or not isinstance(result["baselines"], dict)
        or set(result["baselines"]) != {"buy_hold", "cash"}
    ):
        raise ValueError("unexpected benchmark rule or controls")
    _account({key: result[key] for key in _ACCOUNT}, "strategy", prices, threshold, study)
    for name, account in result["baselines"].items():
        _account(account, name, prices, threshold, study)
