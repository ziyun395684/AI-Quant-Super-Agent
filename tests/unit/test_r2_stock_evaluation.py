from pathlib import Path

import pytest

from poc.backtest.lab_stock_evaluation import (
    dsr_math,
    freeze_evaluation_policy,
    summarize_stock_evaluation,
)


def test_dsr_native_math_matches_reference_probe_and_center():
    args = {"trial_variance": 0.01, "effective_observations": 30, "skew": 0, "kurtosis": 3}
    low, _ = dsr_math(sr=0, n_trials=2, **args)
    high, _ = dsr_math(sr=0, n_trials=20, **args)
    assert low == pytest.approx(0.0519755, abs=1e-7)
    assert high == pytest.approx(0.1900708, abs=1e-7)
    assert dsr_math(sr=high, n_trials=20, **args)[1] == pytest.approx(0.5)


@pytest.mark.parametrize(
    "bad",
    [
        {"sr": float("nan")},
        {"trial_variance": float("inf")},
        {"trial_variance": 0},
        {"n_trials": 1},
        {"effective_observations": None},
        {"effective_observations": 1},
        {"skew": 2, "kurtosis": 3},
    ],
)
def test_dsr_invalid_math_inputs(bad):
    args = {
        "sr": 0.1,
        "trial_variance": 0.01,
        "n_trials": 2,
        "effective_observations": 30,
        "skew": 0,
        "kurtosis": 3,
    }
    with pytest.raises(ValueError):
        dsr_math(**(args | bad))


def test_statistical_and_risk_hard_lines_cannot_pass_flat_or_high_return():
    policy = freeze_evaluation_policy(Path("config/evaluation_defaults.json"))
    diagnostics = [{"kind": kind, "status": "COMPLETED"} for kind in policy["training_diagnostics"]]
    # A deliberately constructed ledger unit fixture, not a market or execution claim.
    flat = {
        "rows": [{"equity": 100, "time": str(i), "fill_units": 0, "fee": 0} for i in range(10)],
        "net_return": "0",
        "max_drawdown": "0",
        "fees": 0,
    }
    result = summarize_stock_evaluation(flat, flat, diagnostics, policy)
    assert result["status"] == "FAIL"
    assert result["dimensions"]["risk_adjusted_return"]["sharpe_per_period_zero_rf"] is None
    assert result["dimensions"]["robustness"]["bootstrap"]["status"] == "NOT_EVALUATED"
    assert result["dimensions"]["statistical_credibility"]["n_effective"] is None
    high = {
        **flat,
        "rows": [
            {**row, "equity": equity, "fill_units": -1 if i == 2 else 0}
            for i, (row, equity) in enumerate(
                zip(flat["rows"], (100, 200, 50, 100, 110, 120, 130, 140, 150, 200), strict=True)
            )
        ],
        "net_return": "1",
        "max_drawdown": "3/4",
    }
    failed = summarize_stock_evaluation(flat, high, diagnostics, policy)
    assert failed["status"] == "FAIL" and "DRAWDOWN_HARD_LINE" in failed["failure_codes"]
    assert failed == summarize_stock_evaluation(flat, high, diagnostics, policy)
    with pytest.raises(ValueError, match="policy mismatch"):
        summarize_stock_evaluation(flat, high, diagnostics + diagnostics, policy)
