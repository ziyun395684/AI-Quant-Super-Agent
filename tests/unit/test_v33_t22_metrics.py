"""T22 stock metric conventions on real close-account outputs and a manual journal."""

import itertools
import json
from math import sqrt

import pytest

from poc.backtest.outer_window import score_paired_accounts


def metrics(account, **kwargs):
    from poc.backtest.stock_metric_dictionary import account_metrics

    result = account_metrics(account, **kwargs)
    json.dumps(result, allow_nan=False)
    for row in result.values():
        for field in ("definition", "version", "direction", "unit", "frequency"):
            assert row[field]
        assert type(row["observations"]) is int and row["observations"] >= 0
        assert "denominator" in row
        if row["value"] is None:
            assert row["status"] == "NOT_EVALUATED" and row["reason"]
        else:
            assert row["status"] == "EVALUATED" and row["reason"] is None
    return result


def account(prices=(1000, 1100, 1000, 1300, 1200, 1300, 1000, 900, 1100, 1000, 1200), cost=10):
    return score_paired_accounts(prices, threshold=500, holding=1, cost_bps=cost)


def test_v33_t22_manual_close_account_golden():
    # Independently settled buys at 1000/1200/1000/1000, sells 1300/1300/900/1200.
    equity = [10000, 10000, 9999, 10297, 10295, 10393, 10392, 10291, 10291, 10290, 10488]
    excess = [end / start - 1 - 0.02 / 250 for start, end in itertools.pairwise(equity)]
    avg = sum(excess) / 10
    sd = sqrt(sum((e - avg) ** 2 for e in excess) / 9)
    downside = sum(min(e, 0) ** 2 for e in excess) / 10
    cagr = 1.0488**25 - 1
    result = metrics(account(), periods_per_year=250, annual_rf_bps=200)
    expected = {
        "net_return": 0.0488,
        "gross_return": 0.05,
        "net_profit": 488,
        "fees": 12,
        "trade_expectancy": 122,
        "annualized_return": cagr,
        "sharpe": avg * sqrt(250) / sd,
        "calmar": cagr / (103 / 10393),
        "sortino": avg * sqrt(250) / sqrt(downside),
        "omega": sum(max(e, 0) for e in excess) / -sum(min(e, 0) for e in excess),
        "max_drawdown": 103 / 10393,
        "drawdown_duration": 4,
        "recovery_time": 1,
        "average_drawdown": (1 / 10000 + 2 / 10297 + 308 / 10393) / 11,
        "volatility": sd,
        "max_daily_loss": 101 / 10392,
        "completed_trades": 4,
        "open_units": 0,
        "win_rate": 0.75,
        "payoff_ratio": (590 / 3) / 102,
        "profit_factor": 590 / 102,
        "max_consecutive_losses": 1,
        "turnover": 8900 / (sum(equity) / 11),
        "holding_time": 1,
        "capital_utilization": (1000 / 9999 + 1200 / 10295 + 1000 / 10392 + 1000 / 10290) / 11,
        "fill_rate": 1,
    }
    for key, value in expected.items():
        assert result[key]["value"] == pytest.approx(value), key
    assert result["win_rate"]["denominator"] == 4
    assert result["sharpe"]["observations"] == 10
    for key in ("var_95", "cvar_95", "capacity", "slippage", "liquidity"):
        assert result[key]["value"] is None


def test_v33_t22_tail_order_statistics():
    prices = (1000, 1100, 1000, 900, 1000, 1000, 800) + (800,) * 35
    # Two non-zero close-to-close losses in 41 intervals. Worst ceil(41/20)=3.
    stats = metrics(account(prices, 0))
    assert stats["var_95"]["value"] == 0
    assert stats["cvar_95"]["value"] == pytest.approx((0.01 + 200 / 9900) / 3)
    assert stats["max_consecutive_losses"]["value"] == 2
    assert stats["recovery_time"]["value"] is None


def test_v33_t22_no_orders_and_zero_variance():
    stats = metrics(account((100,) * 9), periods_per_year=252, annual_rf_bps=0)
    assert stats["net_return"]["value"] == stats["completed_trades"]["value"] == 0
    assert stats["volatility"]["value"] == 0
    for key in (
        "fill_rate",
        "annualized_return",
        "sharpe",
        "sortino",
        "calmar",
        "win_rate",
        "profit_factor",
    ):
        assert stats[key]["value"] is None


def test_v33_t22_orders_blocked_by_cash_and_only_wins():
    stats = metrics(account((100, 110, 20000, 20001)))
    assert stats["fill_rate"]["value"] == 0
    assert stats["fill_rate"]["denominator"] == 1
    assert stats["trade_expectancy"]["value"] is None
    stats = metrics(account((100, 110, 100, 120), 0), periods_per_year=252, annual_rf_bps=0)
    assert stats["win_rate"]["value"] == 1
    assert stats["max_drawdown"]["value"] == 0
    for key in ("profit_factor", "payoff_ratio", "sortino", "omega", "calmar", "recovery_time"):
        assert stats[key]["value"] is None


def test_v33_t22_open_trade_marked_never_counted():
    score = score_paired_accounts((100, 110, 100, 80, 150), threshold=10, holding=2, cost_bps=1)
    stats = metrics({"initial_cash": 10000, "rows": score["rows"][:-1]})
    assert stats["net_profit"]["value"] == -21
    assert stats["gross_return"]["value"] == -0.002
    assert stats["max_drawdown"]["value"] == 0.0021
    assert stats["completed_trades"]["value"] == 0
    assert stats["open_units"]["value"] == 1
    assert stats["holding_time"]["value"] is None


@pytest.mark.parametrize("params", [{}, {"periods_per_year": 252}, {"annual_rf_bps": 100}])
def test_v33_t22_missing_frequency_or_rf_and_tiny_sample(params):
    stats = metrics(account(), **params)
    for key in ("annualized_return", "sharpe", "calmar", "sortino", "omega"):
        assert stats[key]["value"] is None
    tiny = metrics(
        {"initial_cash": 10000, "rows": account()["rows"][:1]},
        periods_per_year=250,
        annual_rf_bps=0,
    )
    assert tiny["sharpe"]["value"] is None
    assert tiny["volatility"]["value"] is None
    assert tiny["max_daily_loss"]["value"] is None


def test_v33_t22_nonpositive_equity_is_not_a_valid_ratio_sample():
    stats = metrics(account((100, 110, 9999, 1), 1), periods_per_year=250, annual_rf_bps=0)
    assert stats["net_profit"]["value"] == -10000
    assert stats["max_drawdown"]["value"] == 1
    for key in ("annualized_return", "sharpe", "calmar", "capital_utilization"):
        assert stats[key]["value"] is None


@pytest.mark.parametrize(
    "field,bad",
    [
        ("price", float("nan")),
        ("cash", float("inf")),
        ("fee", -1),
        ("units", True),
        ("order_units", 0),
        ("index", 10),
        ("equity", 999),
        ("cash", 12),
        ("fill_units", 2),
    ],
)
def test_v33_t22_invalid_ledger_rejected(field, bad):
    score = account()
    score["rows"][2][field] = bad
    with pytest.raises(ValueError):
        metrics(score)


@pytest.mark.parametrize(
    "params",
    [
        {"annual_rf_bps": float("inf")},
        {"periods_per_year": True},
        {"periods_per_year": 0},
        {"periods_per_year": -100},
    ],
)
def test_v33_t22_invalid_period_and_rf_rejected(params):
    with pytest.raises(ValueError):
        metrics(account(), **params)


@pytest.mark.parametrize(
    "key", ["fills", "orders", "net_return", "fees", "completed_trades", "max_drawdown"]
)
def test_v33_t22_tampered_header(key):
    score = account()
    score[key] = 0
    with pytest.raises(ValueError):
        metrics(score)
