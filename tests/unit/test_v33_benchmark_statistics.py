"""Paired, post-seal T27 statistics on T21 journals, with manual net P&L checks."""

import json
from copy import deepcopy

import pytest

from poc.backtest.lab_stock_evaluation import score_window

CHECKS = {"identical": True, "no_information": True, "permutation": True, "time_shift": True}


def _block(index, active, close=120, *, extra=()):
    # A 10% signal buys at 100 on day 3, sells on day 4. Each fill costs one tick.
    arms = {}
    for arm in "ABCD":
        threshold = 500 if arm in active else 1500
        score = score_window(
            (100, 110, 100, close, *extra), threshold=threshold, holding=1, cost_bps=10
        )
        arms[arm] = {
            "status": "SCORED",
            "reason": None,
            "score": score,
            "train_return": "1/500",
            "proposals": [{"threshold": threshold, "status": "ACCEPTED"}],
            "usage": {
                "model_calls": int(arm in "CD"),
                "tokens": 20 if arm in "CD" else 0,
                "cost_minor": 0,
                "cpu_ns": 17,
                "wall_ns": 41,
                "memory_reads": int(arm == "D" and index > 0),
                "memory_ns": 3 if arm == "D" and index > 0 else 0,
                "compute_runs": 2,
                "statistical_trials": 1,
                "failures": 0,
                "retries": 0,
            },
        }
    return {
        "block": index,
        "phase": "COLD" if not index else "LATER",
        "regime": "UP" if close > 100 else "DOWN",
        "arms": arms,
    }


def _summary(blocks, controls=CHECKS):
    from poc.research.benchmark_statistics import summarize

    original = deepcopy(blocks)
    report = summarize(blocks, controls=controls)
    assert blocks == original
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert report["scope"] == "SYNTHETIC_PIPELINE_ONLY"
    assert report["significance"] is report["independent_observations"] is None
    assert report["inference_reasons"]
    return report


def test_v33_t27_signed_deltas_and_costs_use_all_blocks():
    from poc.research.benchmark_statistics import policy

    frozen = policy()
    assert frozen["primary"] == ["C-B", "D-C"]
    assert frozen["multiplicity"]["method"] == "HOLM"
    frozen["primary"].reverse()
    assert policy()["primary"] == ["C-B", "D-C"]
    blocks = [_block(0, "BD"), _block(1, "C", 90), _block(2, "C")]
    report = _summary(blocks)
    assert report["conclusion"] == "DESCRIPTIVE_ONLY"
    assert report["policy"] == policy()
    assert {name: p["mean"] for name, p in report["pairs"].items()} == {
        "C-B": "-1/2500",
        "D-C": "1/2500",
        "D-B": "0",
        "B-A": "3/5000",
        "C-A": "1/5000",
        "D-A": "3/5000",
    }
    cb = report["pairs"]["C-B"]
    assert cb["total"] == cb["n"] == 3
    assert [b["delta"] for b in cb["blocks"]] == ["-9/5000", "-3/2500", "9/5000"]
    assert cb["by_phase"]["COLD"]["mean"] == "-9/5000"
    assert cb["by_phase"]["LATER"]["mean"] == "3/10000"
    assert cb["by_regime"]["UP"]["mean"] == "0"
    assert cb["by_regime"]["DOWN"]["mean"] == "-3/2500"
    c = report["arms"]["C"]
    assert c["mean_excess"] == "1/5000"
    assert c["mean_decay"] == "9/5000"
    assert c["fees_ticks"] == 4
    assert c["max_drawdown"] == "3/2500"
    assert c["blocks"][2]["buy_hold_return"] == "1/1250"
    assert c["blocks"][2]["turnover"] == pytest.approx(220 / ((10000 + 10000 + 9999 + 10018) / 4))
    assert c["blocks"][2]["cvar_95"] is None
    assert c["blocks"][2]["tail_reason"] == "FEWER_THAN_20_INTERVALS"
    assert report["arms"]["D"]["usage"]["memory_reads"] == 2
    assert report["arms"]["D"]["usage"]["memory_ns"] == 6
    assert report["usage"]["tokens"] == 120


def test_v33_t27_cash_is_explicit_and_missing_keeps_costs_and_denominators():
    blocks = [_block(0, "CD"), _block(1, "B"), _block(2, "BCD")]
    c = blocks[0]["arms"]["C"]
    cash = c["score"]["baselines"]["cash"]
    c.update(status="CASH", score={**c["score"], **cash}, reason="ABSTAIN", train_return=None)
    for index, arm, status in ((1, "B", "FAILED"), (1, "C", "NO_CANDIDATE"), (2, "B", "REJECTED")):
        row = blocks[index]["arms"][arm]
        row.update(status=status, reason=status + "_DETAIL", score=None)
    b = blocks[1]["arms"]["B"]
    b["usage"].update(failures=1, retries=2, compute_runs=4)
    b["proposals"].extend(
        [
            {"threshold": 500, "status": "DUPLICATE"},
            {"threshold": -1, "status": "REJECTED"},
        ]
    )
    report = _summary(blocks)
    assert report["conclusion"] == "INDETERMINATE"
    cb = report["pairs"]["C-B"]
    assert (cb["total"], cb["n"], cb["mean"]) == (3, 1, "0")
    assert [x["delta"] for x in cb["blocks"]] == ["0", None, None]
    assert cb["blocks"][1]["missing"] == {"C": "NO_CANDIDATE_DETAIL", "B": "FAILED_DETAIL"}
    assert cb["by_phase"]["LATER"]["n"] == 0
    assert cb["by_phase"]["LATER"]["mean"] is None
    assert report["pairs"]["D-A"]["n"] == 3
    assert report["pairs"]["D-C"]["n"] == 2
    b = report["arms"]["B"]
    assert b["usage"]["compute_runs"] == 8
    assert b["usage"]["statistical_trials"] == 3
    assert b["usage"]["failures"] == 1 and b["usage"]["retries"] == 2
    assert b["usage"]["cpu_ns"] == 51 and b["usage"]["wall_ns"] == 123
    assert b["proposals"] == {"ACCEPTED": 3, "DUPLICATE": 1, "REJECTED": 1}
    assert b["duplicate_rate"] == b["invalid_rate"] == "1/5"
    assert b["completion_rate"] == b["coverage"] == "1/3"
    c = report["arms"]["C"]
    assert c["completion_rate"] == "2/3" and c["coverage"] == "1/3"
    assert c["blocks"][0]["excess"] == "0"
    assert c["blocks"][1]["excess"] is None
    assert c["blocks"][1]["reason"] == "NO_CANDIDATE_DETAIL"


def test_v33_t27_all_missed_is_not_a_flat_portfolio():
    block = _block(0, "")
    for row in block["arms"].values():
        row.update(status="FAILED", reason="NO_DATA", score=None, proposals=[])
    report = _summary([block])
    assert report["conclusion"] == "INDETERMINATE"
    assert all(p["n"] == 0 and p["mean"] is None for p in report["pairs"].values())
    assert all(a["duplicate_rate"] is a["mean_excess"] is None for a in report["arms"].values())
    assert report["arms"]["A"]["max_drawdown"] is None


def test_v33_t27_identical_executions_and_tail_metrics():
    report = _summary([_block(0, "ABCD", 90, extra=(90,) * 17)])
    assert report["conclusion"] == "DESCRIPTIVE_ONLY"
    assert all(pair["mean"] == "0" for pair in report["pairs"].values())
    assert report["pairs"]["D-C"]["by_phase"]["LATER"]["mean"] is None
    assert report["arms"]["A"]["blocks"][0]["cvar_95"] == pytest.approx(11 / 9999)


@pytest.mark.parametrize("control", CHECKS)
@pytest.mark.parametrize("bad", [False, 1, None])
def test_v33_t27_each_control_must_be_present_and_true(control, bad):
    controls = CHECKS.copy()
    if bad is None:
        del controls[control]
    else:
        controls[control] = bad
    report = _summary([_block(0, "D")], controls)
    assert report["conclusion"] == "FROZEN"
    assert control in report["control_failures"]


@pytest.mark.parametrize("fault", ["repeat", "gap", "phase", "missing", "cost", "journal", "usage"])
def test_v33_t27_invalid_pairing_or_evidence_rejected(fault):
    blocks = [_block(0, "D"), _block(1, "C")]
    second = blocks[1]
    if fault == "repeat":
        second.update(block=0, seed=902)
    elif fault == "gap":
        second["block"] = 2
    elif fault == "phase":
        second["phase"] = "COLD"
    elif fault == "missing":
        del second["arms"]["A"]
    elif fault == "cost":
        second["arms"]["D"]["score"]["cost_bps"] = 20
    elif fault == "journal":
        second["arms"]["C"]["score"]["net_return"] = "1"
    else:
        second["arms"]["B"]["usage"]["retries"] = -1
    with pytest.raises(ValueError):
        _summary(blocks)


def test_v33_t27_no_signal_can_use_cash_but_not_a_traded_strategy():
    block = _block(0, "C")
    block["arms"]["A"].update(status="CASH", reason="NO_SIGNAL")
    report = _summary([block])
    assert report["arms"]["A"]["coverage"] == "0"
    assert report["pairs"]["C-A"]["mean"] == "9/5000"
    assert report["arms"]["A"]["mean_decay"] == "1/500"
    block["arms"]["C"].update(status="CASH", reason="NO_SIGNAL")
    with pytest.raises(ValueError):
        _summary([block])


@pytest.mark.parametrize("fault", ["missing_cost", "different_market", "wrong_commission"])
def test_v33_t27_shared_reference_must_reconcile_with_the_strategy_market(fault):
    block = _block(0, "CD")
    if fault == "missing_cost":
        del block["arms"]["B"]["score"]["cost_bps"]
    else:
        # All four can agree with each other and still refer to an incompatible control.
        prices = (100, 110, 100, 120 if fault == "wrong_commission" else 125)
        cost = 0 if fault == "wrong_commission" else 10
        reference = score_window(prices, threshold=500, holding=1, cost_bps=cost)
        for row in block["arms"].values():
            row["score"]["baselines"]["buy_hold"] = reference["baselines"]["buy_hold"]
    with pytest.raises(ValueError):
        _summary([block])


def test_v33_t27_prior_block_reuse_is_not_an_in_block_duplicate():
    blocks = [_block(i, "C") for i in range(3)]
    c = _summary(blocks)["arms"]["C"]
    assert c["duplicate_rate"] == "0"
    assert c["reused_across_blocks"] == 2
    assert c["cross_block_reuse_rate"] == "2/3"
    assert c["proposals"]["ACCEPTED"] == 3
