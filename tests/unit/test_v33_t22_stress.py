"""T22 offline, preregistered stock diagnostics on the training slice only."""

from fractions import Fraction

import pytest

from poc.backtest import local_cost_stress as stress
from poc.backtest.outer_window import score_paired_accounts

PRICES = (1000, 1010, 1000, 1020, 900)
PARAMS = {"threshold": 100, "holding": 1, "cost_bps": 100}


def test_v33_t22_stress_grid_and_fixed_accounting_oracle():
    bundle = stress.stock_stress(PRICES, **PARAMS)
    assert bundle["version"] == "LAB_STOCK_STRESS_V1"
    cases = bundle["cases"]
    assert (
        tuple(cases)
        == stress.STOCK_STRESS_CASES
        == (
            "double_fee",
            "slippage",
            "delay",
            "liquidity",
            "parameter_low",
            "parameter_high",
            "market_shock",
        )
    )
    # Initial cash 10,000 ticks. At 100 bps buy 1,000 and sell 1,020.
    # The 1% signal is inclusive. A later 2% rise is too late to enter.
    expected = {
        # gross profit before costs, fees, adverse ticks, net profit
        "double_fee": (20, 41, 0, -21),
        "slippage": (20, 22, 2, -4),
        "delay": (-120, 20, 0, -140),
        "liquidity": (0, 0, 0, 0),
        "parameter_low": (20, 21, 0, -1),
        "parameter_high": (0, 0, 0, 0),
        "market_shock": (-184, 19, 0, -203),
    }
    for key, (gross, fees, slippage, net) in expected.items():
        report = cases[key]
        assert report == stress.stock_stress_case(key, PRICES, **PARAMS)
        assert report["version"] == bundle["version"]
        assert report["case"] == key
        assert report["fees"] == fees and report["slippage_ticks"] == slippage
        assert Fraction(report["gross_return"]) == Fraction(gross, 10_000)
        assert Fraction(report["net_return"]) == Fraction(net, 10_000)
        assert report["rows"][-1]["equity"] == 10_000 + net
        assert report["rows"][-1]["units"] == 0
        assert sum(r["pnl_ticks"] or 0 for r in report["regimes"].values()) == net
    assert bundle["summary"] == {
        "evaluated": 5,
        "worst_net_return": "-203/10000",
        "loss_cases": ["double_fee", "slippage", "delay", "parameter_low", "market_shock"],
        "unavailable": ["liquidity", "parameter_high"],
    }


def test_v33_t22_stress_delay_slippage_and_regime_evidence():
    reports = stress.stock_stress(PRICES, **PARAMS)["cases"]
    delay = reports["delay"]
    assert [r["index"] for r in delay["rows"] if r["fill_units"]] == [3, 4]
    assert delay["rows"][3]["signal_index"] == 1
    adverse = reports["slippage"]
    assert [r["fill_price"] for r in adverse["rows"] if r["fill_units"]] == [1001, 1019]
    assert adverse["rows"][2]["cash"] == 8988
    crash = reports["market_shock"]
    assert [r["price"] for r in crash["rows"]] == [1000, 1010, 1000, 816, 720]
    assert crash["max_drawdown"] == "203/10000"
    assert crash["regimes"]["down"]["pnl_ticks"] == -203
    assert crash["regimes"]["flat"]["pnl_ticks"] is None
    assert crash["market_executability"] == "NOT_EVALUATED"


def test_v33_t22_stress_liquidity_miss_does_not_hold_or_accrue_fees():
    report = stress.stock_stress_case("liquidity", (100, 102, 100, 103, 99, 108, 110), **PARAMS)
    miss = report["rows"][2]
    assert miss["reason"] == "LIQUIDITY_REJECTED"
    assert miss["order_units"] == 1 and not miss["fill_units"] and not miss["fee"]
    assert report["orders"] == 3 and report["fills"] == 2
    assert report["completed_trades"] == 1
    assert report["fees"] == 3 and report["rows"][-1]["equity"] == 10006
    assert report["triggered"] and report["status"] == "EVALUATED"


@pytest.mark.parametrize("holding", [1, 2, 3])
@pytest.mark.parametrize(
    "prices",
    [
        (100, 101, 102, 103, 104, 105, 106, 107, 108),
        (100, 200, 15000, 200, 210, 188, 213, 171, 198),
        (300, 320, 315, 317, 330, 308, 329, 307, 347, 305),
    ],
)
def test_v33_t22_stress_reconciles_multiple_fills_to_t21(prices, holding):
    for case, threshold, fee in (
        ("double_fee", 100, 200),
        ("parameter_low", 99, 100),
        ("parameter_high", 101, 100),
    ):
        ref = score_paired_accounts(prices, threshold=threshold, holding=holding, cost_bps=fee)
        got = stress.stock_stress_case(case, prices, threshold=100, holding=holding, cost_bps=100)
        for key in (
            "orders",
            "fills",
            "fees",
            "completed_trades",
            "gross_return",
            "net_return",
            "max_drawdown",
        ):
            assert got[key] == ref[key]
        for r, expected in zip(got["rows"], ref["rows"], strict=True):
            for key in ("equity", "units", "order_units", "fill_units", "cash", "fee"):
                assert r[key] == expected[key]


def test_v33_t22_stress_no_valid_assumption_does_not_imply_success():
    bundle = stress.stock_stress((100, 90, 80, 70), threshold=0, holding=1, cost_bps=0)
    assert not bundle["summary"]["evaluated"]
    assert bundle["summary"]["worst_net_return"] is None
    assert all(r["status"] == "NOT_EVALUATED" and r["reason"] for r in bundle["cases"].values())
    assert not bundle["cases"]["parameter_low"]["triggered"]
    assert not bundle["cases"]["double_fee"]["triggered"]
    delayed = stress.stock_stress_case("delay", PRICES[:4], **PARAMS)
    assert not delayed["orders"] and delayed["status"] == "NOT_EVALUATED"
    assert delayed["rows"][1]["reason"] == "HOLDING_CROSSES_BOUNDARY"
    extreme = stress.stock_stress_case(
        "double_fee", PRICES, threshold=100, holding=1, cost_bps=5000
    )
    assert extreme["status"] == "NOT_EVALUATED" and extreme["net_return"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"prices": (100, 101, 102)},
        {"prices": [1, 2, 3, 4]},
        {"prices": (100, 101, 102, False)},
        {"prices": (100, 101, 0, 102)},
        {"threshold": -1},
        {"holding": 0},
        {"holding": True},
        {"threshold": float("nan")},
        {"cost_bps": 10_000},
        {"cost_bps": False},
        {"case": "unregistered"},
    ],
)
def test_v33_t22_stress_invalid_scenarios_are_rejected(params):
    with pytest.raises(ValueError):
        stress.stock_stress_case(**({"case": "delay", "prices": PRICES, **PARAMS} | params))


def test_v33_t22_stress_no_lookahead_on_fixed_length_training_slice():
    original = PRICES + (950, 850, 960, 920)
    perturbed = original[:4] + (1, 2, 4, 9, 30)
    for case in stress.STOCK_STRESS_CASES:
        early = stress.stock_stress_case(case, original, **PARAMS)["rows"][:4]
        assert len(early) == 4
        assert early == stress.stock_stress_case(case, perturbed, **PARAMS)["rows"][:4]


def test_v33_t22_stress_slippage_retests_affordability_and_min_tick():
    no_cash = stress.stock_stress_case(
        "slippage", (100, 101, 10_000, 15_000), threshold=10, holding=1, cost_bps=0
    )
    assert no_cash["rows"][2]["reason"] == "INSUFFICIENT_CASH"
    assert no_cash["orders"] == 1 and no_cash["fills"] == 0 and no_cash["fees"] == 0
    assert no_cash["status"] == "NOT_EVALUATED"
    cheap = stress.stock_stress_case("slippage", (100, 101, 100, 1), **PARAMS)
    assert cheap["slippage_ticks"] == 1 and cheap["rows"][-1]["fill_price"] == 1
    assert cheap["rows"][-1]["equity"] == 9_897
