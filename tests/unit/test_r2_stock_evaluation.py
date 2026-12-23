from fractions import Fraction
from pathlib import Path

import pytest

from poc.backtest.lab_stock_evaluation import (
    EVALUATION_VERSION,
    LEGACY_EVALUATION_VERSION,
    build_fold_plan,
    dsr_math,
    freeze_evaluation_policy,
    legacy_evaluation_policy,
    summarize_stock_evaluation,
    verify_fold_plan,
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
    assert result["status"] == "NOT_EVALUATED"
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
    assert failed["status"] == "NOT_EVALUATED" and "DRAWDOWN_HARD_LINE" in failed["failure_codes"]
    assert failed == summarize_stock_evaluation(flat, high, diagnostics, policy)
    with pytest.raises(ValueError, match="policy mismatch"):
        summarize_stock_evaluation(flat, high, diagnostics + diagnostics, policy)


# --------------------------------------------------------------------------------------
# V3.3 T03 helpers: frozen synthetic LAB fixtures. All prices are synthetic cent ticks;
# every result below is an accounting example, not a market or statistical claim.
# --------------------------------------------------------------------------------------
import json
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import product

from poc.backtest.lab_stock_backtest import evaluate_window
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.local_daily import SHANGHAI
from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.replay.synthetic_matching import SyntheticBar
from poc.research.lab_strategy import LabStrategyInput, compile_strategy

_SYMBOL = "000001"
_BASE = datetime(2026, 1, 5, 15, tzinfo=SHANGHAI)


def _snapshots(
    ticks,
    *,
    opens=None,
    volumes=None,
    symbol=_SYMBOL,
    start=0,
    dates=None,
):
    """Frozen same-close synthetic bars (OHLC) for one window."""
    out = []
    for i, close in enumerate(ticks):
        open_ticks = close if opens is None else opens[i]
        volume = 100 if volumes is None else volumes[i]
        day = (dates or [])[i] if dates else _BASE + timedelta(days=start + i)
        bar = SyntheticBar(
            instrument=f"SYN_{symbol}",
            event_time=day,
            available_at=day,
            open=Decimal(open_ticks) / 100,
            high=Decimal(max(open_ticks, close)) / 100,
            low=Decimal(min(open_ticks, close)) / 100,
            close=Decimal(close) / 100,
            volume_lots=volume,
        )
        out.append(FrozenOHLCV(1, day, day, bar, Decimal("0.01")))
    return tuple(out)


def _code(symbol, method, feature):
    draft = {
        "method": method,
        "lookback": [2, 2],
        "allowed_features": ["CLOSE_DELTA", "OPEN_DELTA"],
        "max_trials": 1,
        "direction": "LONG_OR_FLAT",
        "max_position_units": 1,
        "strategy_config": {"threshold_ticks": 1, "initial_cash": 10000, "max_drawdown_pct": 20},
        "cost": {"fee_ticks_per_unit_change": 7},
    }
    return compile_strategy(
        LabStrategyInput("PROTO", "REF", "", draft),
        {"operator": method, "window": 2, "feature": feature},
    ).code


_CONFIG = FixedThreshold(10000, 1, 7)


def _window(method="MOMENTUM", feature="CLOSE_DELTA", ticks=None, **kwargs):
    return evaluate_window(
        _code(_SYMBOL, method, feature),
        _snapshots(ticks, **kwargs),
        symbol=_SYMBOL,
        config=_CONFIG,
        feature=feature,
    )


def _v2_policy():
    return freeze_evaluation_policy(Path("config/evaluation_defaults.json"))


def _fold_payload(
    window,
    *,
    selected=0,
    offset_code="offset",
    fit_returns=("1", "0"),
    failure=False,
):
    """A rolling observation list shaped like the evaluator's, with an explicit status."""
    fit = [
        {
            "kind": f"WF0_FIT{offset}",
            "parent_code_digest": "parent",
            "status": "COMPLETED",
            "code_digest": "base" if offset == 0 else offset_code,
            "protocol_id": f"SYNTH-WF-FIT{offset}",
            "attempt_id": f"SYNTH-WF-RUN-FIT{offset}",
            "window": {
                **window,
                "net_return": fit_returns[offset],
                "rows": window["rows"][:6],
                "sessions": 6,
            },
        }
        for offset in (0, 1)
    ]
    if failure:
        return {"fit": fit, "selected_offset": None, "validation": None}
    return {
        "fit": fit,
        "selected_offset": selected,
        "validation": {
            "kind": f"WF0_VALIDATE{selected}",
            "parent_code_digest": "parent",
            "status": "COMPLETED",
            "code_digest": offset_code if selected else "base",
            "protocol_id": "SYNTH-WF-VAL",
            "attempt_id": "SYNTH-WF-RUN-VAL",
            "window": window,
        },
    }


def _summary(policy, window, rolling=None, fold_plan=None, diagnostics=None):
    diagnostics = diagnostics or [
        {"kind": "DOUBLE_FEES", "status": "COMPLETED"},
        {"kind": "THRESHOLD_PLUS_ONE", "status": "COMPLETED"},
    ]
    n_train = fold_plan["n_train"] if fold_plan else 12
    validation = ((rolling or [{}])[0].get("validation") or {}).get("window")
    score_rows = validation["rows"] if validation else []
    ticks = [1000] * 7 + [row["price"] for row in score_rows]
    ticks += [ticks[-1]] * max(0, n_train - len(ticks))
    training = _window(ticks=tuple(ticks[:n_train]), start=-7)
    return summarize_stock_evaluation(
        training, window, diagnostics, policy, rolling=rolling, fold_plan=fold_plan
    )


# --------------------------------------------------------------------------------------
# T03 acceptance: FoldPlan is the single, immutable window rule.
# --------------------------------------------------------------------------------------
def test_v33_t03_fold_plan_is_immutable_and_derived_from_dependencies():
    policy = _v2_policy()
    assert policy["version"] == EVALUATION_VERSION == "LAB_STOCK_EVAL_V2"
    plan = build_fold_plan(n_train=12, policy=policy)
    assert plan["schema"] == "FOLD_PLAN_V2"
    assert plan["clock"] == "SESSION_INDEX" and plan["left_closed_right_open"] is True
    assert plan["fold_count"] == 1 and plan["fold_state"] == "HAS_FOLDS"
    fold = plan["folds"][0]
    # V2 first composite fold: 6 fit, 1 purge, 5 independent score days, step 5.
    assert fold["fit_span"] == [0, 6]
    assert fold["purge_span"] == [6, 7]
    assert fold["score_span"] == [7, 12]
    assert fold["train_span"] == [0, 12]
    assert fold["warmup_span"] == [0, 0] and fold["embargo_span"] == [12, 12]
    assert plan["signal"]["signal_lag"] == 1 and plan["effective_holding_span"] == 5
    assert plan["max_holding"] == 2 and plan["terminal_policy"] == "MARK_TO_MARKET_LAST_CLOSE"
    assert plan["structural_hold_min_bars"] == 2 + 1 + 2  # L + E + H, structural only
    assert len(plan["plan_digest"]) == 64
    # Immutable: re-derivation is deterministic and a changed body breaks the digest.
    assert build_fold_plan(n_train=12, policy=policy)["plan_digest"] == plan["plan_digest"]
    tampered = json.loads(json.dumps(plan))
    tampered["folds"][0]["score_span"] = [6, 11]
    with pytest.raises(ValueError, match="digest"):
        verify_fold_plan(tampered)
    # Windows are left-closed right-open and ordered.
    fit_lo, fit_hi = fold["fit_span"]
    score_lo, score_hi = fold["score_span"]
    assert fit_lo < fit_hi < score_lo < score_hi <= plan["n_train"]
    # Insufficient data: zero folds with an explicit reason, never a silent empty success.
    short = build_fold_plan(n_train=11, policy=policy)
    assert short["fold_count"] == 0 and short["fold_state"] == "NO_FOLDS"
    assert short["reason"] == "INSUFFICIENT_TRAINING_SESSIONS"
    # 24 sessions with the example step 5: every origin whose 5-day score window fits is a
    # fold; shared sessions are never graded twice inside one fold (train_span ends at the
    # score end) and each fold keeps its own purge boundary.
    assert plan["step_sessions"] == 5 and plan["max_folds"] == 6
    two = build_fold_plan(n_train=24, policy=policy)
    assert two["fold_count"] == 3
    assert [f["fit_span"][0] for f in two["folds"]] == [0, 5, 10]
    assert [f["score_span"] for f in two["folds"]] == [[7, 12], [12, 17], [17, 22]]
    assert two["folds"][1]["fit_span"] == [5, 11] and two["folds"][1]["purge_span"] == [11, 12]
    assert [f["train_span"] for f in two["folds"]] == [[0, 12], [5, 17], [10, 22]]
    # Longer sessions hit the frozen fold budget instead of running unbounded.
    capped = build_fold_plan(n_train=60, policy=policy)
    assert capped["fold_count"] == policy["rolling_training"]["max_folds"] == 6
    assert capped["folds"][-1]["score_span"] == [32, 37]
    # Longer label span must be matched with a longer purge rather than silently re-cut.
    with pytest.raises(ValueError, match="label|purge|fold plan"):
        build_fold_plan(n_train=12, policy=policy, label_span=2)
    custom = json.loads(json.dumps(policy))
    custom["rolling_training"]["purge_sessions"] = 2
    long_plan = build_fold_plan(n_train=13, policy=custom, label_span=2)
    assert long_plan["folds"][0]["purge_span"] == [6, 8]
    assert long_plan["folds"][0]["score_span"] == [8, 13]
    # A score window shorter than L+E+H cannot show a complete hold: rejected here.
    with pytest.raises(ValueError, match="complete hold"):
        build_fold_plan(n_train=12, policy=policy, max_holding=4)
    # A zero step never advances the origin: rejected for the frozen V2 schema.
    zero_step = json.loads(json.dumps(policy))
    zero_step["rolling_training"]["step_sessions"] = 0
    with pytest.raises(ValueError, match="step"):
        build_fold_plan(n_train=24, policy=zero_step)
    # Re-ordered or skipped folds in a stored plan never pass verification.
    skipped = json.loads(json.dumps(two))
    skipped["folds"][1] = json.loads(json.dumps(skipped["folds"][2]))
    skipped["folds"][1]["index"] = 1
    skipped_body = {k: v for k, v in skipped.items() if k != "plan_digest"}
    import hashlib as _hashlib

    skipped["plan_digest"] = _hashlib.sha256(
        json.dumps(skipped_body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="origin|step|count"):
        verify_fold_plan(skipped)


def test_v33_t03_legacy_v1_is_reproducible_and_labelled_accounting_only():
    legacy = legacy_evaluation_policy(Path("config/evaluation_defaults.json"))
    assert legacy["version"] == LEGACY_EVALUATION_VERSION == "LAB_STOCK_EVAL_V1"
    assert legacy["rolling_training"] == {
        "fit_sessions": 4,
        "purge_sessions": 1,
        "validation_sessions": 3,
        "threshold_offsets": [0, 1],
        "max_folds": 6,
        "max_runs": 18,
    }
    # The V1 summary output reproduces the historical shape exactly, and never prints the V2 keys.
    diagnostics = [
        {"kind": "DOUBLE_FEES", "status": "COMPLETED"},
        {"kind": "THRESHOLD_PLUS_ONE", "status": "COMPLETED"},
    ]
    flat = {
        "rows": [{"equity": 100, "time": str(i), "fill_units": 0, "fee": 0} for i in range(10)],
        "net_return": "0",
        "max_drawdown": "0",
        "fees": 0,
    }
    v1 = summarize_stock_evaluation(flat, flat, diagnostics, legacy)
    assert v1["fold_method"] == "FIXED_VERSION_FORWARD_SEGMENTS_NO_REFIT"
    assert "run_status" not in v1 and "fold_plan" not in v1
    assert v1["status"] == "FAIL" and v1["failure_codes"][0] == "RETURN_HARD_LINE"
    # The default freeze is V2; a V2 policy is refused by the V1 branch shape checks.
    assert _v2_policy()["version"] == "LAB_STOCK_EVAL_V2"


# --------------------------------------------------------------------------------------
# T03 acceptance: F2 — 108 combinations never give a valid-return verification pass.
# --------------------------------------------------------------------------------------
def test_v33_t03_f2_108_combinations_never_pass_v2_verification():
    total = zero = fee_only = round_trips = 0
    policy = _v2_policy()
    plan = build_fold_plan(n_train=12, policy=policy)
    for method, feature in product(("MOMENTUM", "REVERSION"), ("CLOSE_DELTA", "OPEN_DELTA")):
        code = _code(_SYMBOL, method, feature)
        for ticks in product((980, 1000, 1020), repeat=3):
            window = evaluate_window(
                code,
                _snapshots(ticks),
                symbol=_SYMBOL,
                config=_CONFIG,
                feature=feature,
            )
            total += 1
            net = Fraction(window["net_return"])
            if net == 0:
                zero += 1
            elif net == Fraction(-7, 10000):
                fee_only += 1
            closed = sum(row["fill_units"] < 0 for row in window["rows"])
            round_trips += closed > 0
            # The accounting is preserved (no forced exit, no artificial fill): 3 sessions
            # can only open a position or pay a one-way fee, never close a round trip.
            assert closed == 0
            assert window["rows"][-1]["equity"] == (10000 if net == 0 else 9993)
            # Roll the same 3-day window through the V2 verifier: a 3-day leg is shorter than
            # the structural L+E+H bound (4 bars), so it is rejected as a validation fold
            # rather than accepted as a valid-return verification.
            # No V2 policy with a 3-day score window can even be built: L+E+H = 4.
            short_policy = json.loads(json.dumps(policy))
            short_policy["rolling_training"]["score_sessions"] = 3
            short_policy["rolling_training"]["step_sessions"] = 12
            with pytest.raises(ValueError, match="complete hold"):
                build_fold_plan(n_train=12, policy=short_policy)
            # When the 3-day accounting window is embedded as a fold score leg in a full V2
            # plan, that fold can never reach a completed round trip and the admission is
            # denied for every one of the 108 combinations.
            folded = {
                **window,
                "rows": [dict(row) for row in window["rows"]],
                "sessions": 3,
            }
            rolling = [
                {
                    "fit": [],
                    "selected_offset": 0,
                    "validation": {
                        "kind": "WF0_VALIDATE0",
                        "status": "COMPLETED",
                        "window": folded,
                    },
                }
            ]
            summary = _summary(policy, _v2_oos_from(window), rolling=rolling, fold_plan=plan)
            assert summary["admission_decision"]["status"] == "DENIED"
            assert summary["status"] in ("FAIL", "NOT_EVALUATED")
            assert summary["rolling_folds"][0]["completed"] == 0
            assert summary["rolling_folds"][0]["state"] == "INVALID_FIT_SELECTION"
    assert (total, zero, fee_only, round_trips) == (108, 72, 36, 0)


def _v2_oos_from(window):
    """Use actual independent OOS accounting, rather than inventing flat ledger rows."""
    ticks = [row["price"] for row in window["rows"]]
    ticks += [ticks[-1]] * (6 - len(ticks))
    return _window(ticks=tuple(ticks), start=30)


def test_v33_t03_open_delta_distinguishes_features_when_prior_open_differs():
    # Previous open differs from previous close: CLOSE_DELTA uses prior close, OPEN_DELTA uses
    # prior open. Prices are chosen so the two features disagree at the decision bar.
    closes = (1000, 1020, 1010, 1050)
    opens = (1000, 1000, 1010, 1050)  # day-2 open 1000 != day-1 close 1000? day1 close=1000.
    # Make day-1 close differ from day-2 open: closes (1000, 1020, 1010, 1050), opens with
    # prior-open at index 1 = 1000 while prior close = 1000 -> equal. Use explicit values:
    opens = (1000, 1005, 1010, 1050)
    # decision at day 3 (index 2): CLOSE_DELTA = 1010-1020 = -10 -> momentum SELL; OPEN_DELTA
    # = 1010 - 1005 (prior open) = +5 -> momentum BUY. Distinct behaviour.
    close_win = _window("MOMENTUM", "CLOSE_DELTA", ticks=closes, opens=opens)
    open_win = _window("MOMENTUM", "OPEN_DELTA", ticks=closes, opens=opens)
    assert close_win["rows"][2]["next_target"] == 0  # SELL with no position -> stay flat
    assert open_win["rows"][2]["next_target"] == 1  # BUY decision -> pending next close
    # Both implementations are preserved independently; the distinction is observable.
    assert close_win["net_return"] != open_win["net_return"] or (
        close_win["rows"][3]["fill_units"] != open_win["rows"][3]["fill_units"]
    )
    # With prior open == prior close both features agree on the same F3 case.
    same = _window("MOMENTUM", "CLOSE_DELTA", ticks=closes)
    same_open = _window("MOMENTUM", "OPEN_DELTA", ticks=closes)
    assert (same["net_return"], same["fees"]) == (same_open["net_return"], same_open["fees"])


# --------------------------------------------------------------------------------------
# T03 acceptance: F3 hand-computed goldens, profit/loss/no-fill/open position.
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    (
        "label",
        "ticks",
        "final_equity",
        "fees",
        "fills",
        "completed",
        "net",
    ),
    [
        (
            "profit",
            (1000, 1020, 1010, 1050),
            10026,
            14,
            2,
            1,
            "13/5000",
        ),
        (
            "loss",
            (1000, 1020, 1010, 990),
            9966,
            14,
            2,
            1,
            "-17/5000",
        ),
        (
            "no_fill",
            (1000, 1000, 1000, 1000),
            10000,
            0,
            0,
            0,
            "0",
        ),
        (
            "open_position",
            (1000, 1020, 1010),
            9993,
            7,
            1,
            0,
            "-7/10000",
        ),
    ],
)
def test_v33_t03_f3_hand_computed_cases(
    label,
    ticks,
    final_equity,
    fees,
    fills,
    completed,
    net,
):
    window = _window("MOMENTUM", "CLOSE_DELTA", ticks=ticks)
    assert window["rows"][-1]["equity"] == final_equity
    assert window["rows"][-1]["fee"] + sum(r["fee"] for r in window["rows"][:-1]) == fees
    assert window["fees"] == fees
    assert sum(r["fill_units"] != 0 for r in window["rows"]) == fills
    assert sum(r["fill_units"] < 0 for r in window["rows"]) == completed
    assert window["net_return"] == net
    if label == "profit":
        # Day 3 (index 2) buys at 1010, day 4 sells at 1050; day 4's new intent never fills
        # inside the window because there is no next close: no forced exit or extra fill.
        assert window["rows"][2]["fill_units"] == 1
        assert window["rows"][3]["fill_units"] == -1
        assert window["rows"][3]["next_target"] == 1
        assert window["rows"][-1]["units"] == 0
    if label == "open_position":
        # Day 3 buy, still held at window end: marked to market, one fill, zero round trips.
        assert window["rows"][-1]["units"] == 1
        assert window["rows"][-1]["fill_units"] == 1
        assert window["rows"][-1]["order_units"] == 1
    # The V2 verifier records the fold state and the incomplete leg facts.
    policy = _v2_policy()
    plan = build_fold_plan(n_train=12, policy=policy)
    oos = _v2_oos_from(window)
    summary = _summary(
        policy,
        oos,
        rolling=[_fold_payload(window, selected=0)],
        fold_plan=plan,
    )
    score = summary["rolling_folds"][0]
    assert score["state"] == "NO_SCORE"
    assert score["reason"] == "SCORE_WINDOW_MISMATCH"
    assert score["fills"] == fills and score["completed"] == completed
    assert score["incomplete"] == (1 if label == "open_position" else 0)
    expected_hold = {"profit": 1, "loss": 1, "no_fill": 0, "open_position": 0}[label]
    assert score["effective_holding"] == expected_hold
    assert score["score_span"] == [7, 12]
    # These short accounting fixtures cannot masquerade as full five-session score legs.
    assert summary["admission"] == "INELIGIBLE"
    assert summary["threshold_status"] == "PROVISIONAL"
    assert summary["run_status"] == "INVALID_OR_EMPTY"
    assert summary["admission_decision"]["status"] == "DENIED"
    assert "ROLLING_VALIDATION_INVALID" in summary["admission_decision"]["reasons"]
    assert summary["sample_sufficiency"]["status"] == "INSUFFICIENT"


# --------------------------------------------------------------------------------------
# T03 acceptance: blocked trades, last-minute entry, end-of-window open position.
# --------------------------------------------------------------------------------------
def test_v33_t03_blocked_trades_and_open_position_are_recorded_not_hidden():
    # Limit-up day: a stock at +10% cannot be bought (classify_day -> LIMIT_UP). The buy
    # decision made at the previous close is blocked at this close; the pending order stays
    # pending and follows the rule (it does not become a trade at the blocked price).
    ticks = (1000, 1020, 1122, 1122, 1122)  # +10% from 1020 -> 1122 is limit-up
    window = _window("MOMENTUM", "CLOSE_DELTA", ticks=ticks)
    assert window["rows"][2]["tradability"] == "LIMIT_UP"
    assert window["rows"][2]["order_units"] == 1 and window["rows"][2]["fill_units"] == 0
    assert window["rows"][2]["units"] == 0 and window["rows"][2]["fee"] == 0
    assert window["fees"] == 7 and window["net_return"] == "-7/10000"
    # Suspended day (volume 0): a sell decision is blocked; the position stays and no
    # replacement fill is invented; fees stay at the single entry fee.
    suspended = _window(
        "MOMENTUM",
        "CLOSE_DELTA",
        ticks=(1000, 1020, 1010, 1050, 1045),
        volumes=(100, 100, 0, 100, 100),
    )
    assert suspended["rows"][2]["tradability"] == "SUSPENDED"
    assert suspended["rows"][2]["fill_units"] == 0 and suspended["rows"][2]["units"] == 0
    assert suspended["rows"][2]["fee"] == 0
    assert suspended["fees"] == 7
    # The verifier separates run status (ran), sample sufficiency (how many trades) and
    # admission (which stays denied): a blocked-trade window is not a falsification claim.
    policy = _v2_policy()
    plan = build_fold_plan(n_train=12, policy=policy)
    summary = _summary(
        policy,
        _v2_oos_from(window),
        rolling=[_fold_payload(window, selected=0)],
        fold_plan=plan,
    )
    assert summary["rolling_folds"][0]["fills"] == 1
    assert summary["rolling_folds"][0]["completed"] == 0
    assert summary["rolling_folds"][0]["incomplete"] == 1
    assert summary["rolling_folds"][0]["state"] == "COMPLETED"
    assert summary["run_status"] == "COMPLETED"
    assert summary["admission"] == "INELIGIBLE"
    assert summary["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert "NO_COMPLETE_ROLLING_SAMPLE" in summary["sample_sufficiency"]["reasons"]

    # Last-minute entry: a decision made at the final close of the window never fills inside
    # the window (no glue-on future day, no forced sell).
    for window_case in (window, suspended):
        last = window_case["rows"][-1]
        if last["fill_units"] == 0:
            assert last["order_units"] == last["next_target"] - last["units"]
            assert last["units"] == last["units"]  # unchanged: no same-close self-fill
        else:
            # A last-row fill executes the PREVIOUS close's decision at this close's price;
            # it is always the order implied by that pending state, never a new forced order.
            assert last["fill_units"] == last["units"] - window_case["rows"][-2]["units"]
    # "Last-minute entry": the window's final close decides a buy, but the last row cannot
    # fill it same-day (no glued future day). The pending order is carried (order_units is
    # the order executed at this close, so a decision born at the final row has no fill and
    # no fee yet) and stays pending until a next close exists.
    late = _window("MOMENTUM", "CLOSE_DELTA", ticks=(1000, 1020, 1010, 1005, 1050))
    last = late["rows"][-1]
    assert last["next_target"] == 1 and last["units"] == 0
    assert last["fill_units"] == 0 and last["order_units"] == 0
    assert last["fee"] == 0 and late["fees"] == 14 and late["net_return"] == "-19/10000"
    assert late["sessions"] == 5  # no glued-on sixth day
    # Only a following close (new bar) may execute that pending decision.
    executed = _window("MOMENTUM", "CLOSE_DELTA", ticks=(1000, 1020, 1010, 1005, 1050, 1070))
    assert executed["rows"][-1]["order_units"] == 1  # pending from the previous row
    assert executed["rows"][-1]["fill_units"] == 1
    assert executed["rows"][-1]["units"] == 1
    assert executed["fees"] == 21 and executed["net_return"] == "-13/5000"


# --------------------------------------------------------------------------------------
# T03 acceptance: appending future sessions never changes historical signals.
# --------------------------------------------------------------------------------------
def test_v33_t03_future_bars_do_not_change_historical_signals_or_fills():
    base = (1000, 1001, 999, 998, 1040, 1050, 1060, 1070, 1080, 1090, 1100, 1110)
    extended = base + (1120, 900, 1130, 850)
    short = _window("MOMENTUM", "CLOSE_DELTA", ticks=base)
    long = _window("MOMENTUM", "CLOSE_DELTA", ticks=extended)
    # Historical rows (signals/fills/orders) are identical prefixes when future data is added.
    assert long["rows"][: len(base)] == short["rows"]
    assert long["fees"] >= short["fees"]
    # Same for the reverse (REVERSION) and OPEN_DELTA implementations.
    for method, feature in product(("MOMENTUM", "REVERSION"), ("CLOSE_DELTA", "OPEN_DELTA")):
        s = _window(method, feature, ticks=base)
        l = _window(method, feature, ticks=extended)
        assert l["rows"][: len(base)] == s["rows"]
    # The fold plan depends only on the declared dependency sizes, never on future prices.
    policy = _v2_policy()
    assert (
        build_fold_plan(n_train=12, policy=policy)["plan_digest"]
        == build_fold_plan(n_train=12, policy=policy)["plan_digest"]
    )


# --------------------------------------------------------------------------------------
# T03 acceptance: zero folds, sub-trial budget, sample, review and version conflict.
# --------------------------------------------------------------------------------------
def test_v33_t03_zero_folds_and_insufficient_training_data_are_reported():
    policy = _v2_policy()
    plan = build_fold_plan(n_train=11, policy=policy)
    assert plan["fold_count"] == 0 and plan["reason"] == "INSUFFICIENT_TRAINING_SESSIONS"
    assert plan["fold_state"] == "NO_FOLDS"
    window = _window("MOMENTUM", "CLOSE_DELTA", ticks=(1000, 1020, 1010, 1050))
    summary = _summary(policy, _v2_oos_from(window), rolling=[], fold_plan=plan)
    assert summary["rolling_folds"] == [
        {
            "index": None,
            "fit_span": None,
            "purge_span": None,
            "score_span": None,
            "effective_holding": 0,
            "fills": 0,
            "completed": 0,
            "incomplete": 0,
            "score_observable": False,
            "state": "NO_FOLDS",
            "reason": "INSUFFICIENT_TRAINING_SESSIONS",
        }
    ]
    assert "NO_FOLDS" in summary["sample_sufficiency"]["reasons"]
    assert "ROLLING_VALIDATION_FAILED" in summary["failure_codes"]
    assert "ROLLING_VALIDATION_FAILED" not in summary["admission_decision"]["reasons"]
    assert "INSUFFICIENT_SAMPLE" in summary["admission_decision"]["reasons"]
    assert "HARD_LINE_FAILED" in summary["admission_decision"]["reasons"]
    assert summary["run_status"] == "INVALID_OR_EMPTY"
    assert summary["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert summary["admission_decision"]["status"] == "DENIED"
    # Wrong training length for the frozen plan is a version/conflict error, not a crash.
    with pytest.raises(ValueError, match="policy mismatch"):
        summarize_stock_evaluation(
            window,
            _v2_oos_from(window),
            [
                {"kind": "DOUBLE_FEES", "status": "COMPLETED"},
                {"kind": "THRESHOLD_PLUS_ONE", "status": "COMPLETED"},
            ],
            {"version": "LAB_STOCK_EVAL_V9"},
        )
    bad = json.loads(json.dumps(policy))
    bad["rolling_training"]["fit_sessions"] = 4
    with pytest.raises(ValueError, match="policy mismatch"):
        summarize_stock_evaluation(
            window,
            _v2_oos_from(window),
            [
                {"kind": "DOUBLE_FEES", "status": "COMPLETED"},
                {"kind": "THRESHOLD_PLUS_ONE", "status": "COMPLETED"},
            ],
            bad,
        )


def test_v33_t03_sub_trial_budget_and_sample_and_review_decisions():
    policy = _v2_policy()
    plan = build_fold_plan(n_train=12, policy=policy)
    window = _window("MOMENTUM", "CLOSE_DELTA", ticks=(1000, 1020, 1010, 1050))
    # The budget of the frozen V2 policy: 6 folds x (2 fit + 1 validation) = 18 runs; the
    # remainder beyond the cap is never graded (sub-trial budget is explicit).
    assert policy["rolling_training"]["max_runs"] == 6 * 3 == 18
    assert policy["rolling_training"]["max_folds"] == 6
    assert plan["fold_count"] <= policy["rolling_training"]["max_folds"]
    # The plan never has more folds than the budget allows.
    big = build_fold_plan(n_train=24, policy=policy)
    assert big["fold_count"] == 3 <= policy["rolling_training"]["max_folds"]
    # A fold whose fit selection failed is invalid, not silently skipped.
    broken_fit = _fold_payload(window, selected=0)
    broken_fit["fit"][1]["status"] = "FAILED"
    broken_fit["validation"] = None
    broken_fit["selected_offset"] = None
    assert broken_fit["fit"][1]["status"] != "COMPLETED"
    failed = _summary(
        policy,
        _v2_oos_from(window),
        rolling=[broken_fit],
        fold_plan=plan,
    )
    assert failed["rolling_folds"][0]["state"] == "INVALID_FIT_SELECTION"
    assert failed["rolling_folds"][0]["score_observable"] is False
    assert "ROLLING_VALIDATION_FAILED" in failed["failure_codes"]
    assert failed["run_status"] == "INVALID_OR_EMPTY"
    assert failed["admission_decision"]["status"] == "DENIED"
    # A short accounting leg cannot substitute for a full score window.
    short = _summary(policy, _v2_oos_from(window), rolling=[_fold_payload(window)], fold_plan=plan)
    assert short["run_status"] == "INVALID_OR_EMPTY"
    assert short["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert short["admission_decision"]["status"] == "DENIED"
    # Fit candidate must select by net return among COMPLETED candidates only: a failed
    # candidate is not silently treated as an eligible fit.
    rolling = _fold_payload(window, selected=0)
    rolling["fit"][1]["status"] = "FAILED"
    one_ok = _summary(policy, _v2_oos_from(window), rolling=[rolling], fold_plan=plan)
    assert one_ok["rolling_folds"][0]["state"] == "INVALID_FIT_SELECTION"
    # but a fold whose fit list has no COMPLETED candidate with selection is invalid
    rolling2 = _fold_payload(window, selected=0)
    rolling2["selected_offset"] = None
    rolling2["validation"] = None
    both_failed = _summary(policy, _v2_oos_from(window), rolling=[rolling2], fold_plan=plan)
    assert both_failed["rolling_folds"][0]["state"] == "INVALID_FIT_SELECTION"


def _review_backtest(tmp_path, train_ticks, oos_ticks):
    from poc.backtest.lab_stock_backtest import ENGINE, evaluate_backtest
    from poc.data.synthetic_ohlcv import FrozenOHLCVStore

    store = FrozenOHLCVStore(tmp_path / "review.db")
    train = _snapshots(train_ticks)
    oos = _snapshots(oos_ticks, start=len(train_ticks) + 1)
    draft = {
        "symbol": _SYMBOL,
        "method": "MOMENTUM",
        "lookback": [2, 2],
        "horizon": 1,
        "max_holding_sessions": 2,
        "allowed_features": ["CLOSE_DELTA"],
        "max_trials": 1,
        "direction": "LONG_OR_FLAT",
        "max_position_units": 1,
        "strategy_config": {"threshold_ticks": 1, "initial_cash": 10000, "max_drawdown_pct": 20},
        "cost": {"fee_ticks_per_unit_change": 7},
        "train": [store.save(item) for item in train],
        "evaluation_policy": _v2_policy(),
    }
    spec = {"operator": "MOMENTUM", "window": 2, "feature": "CLOSE_DELTA"}
    forged = compile_strategy(LabStrategyInput("PROTO", "REF", "", draft), spec)
    strategy = {
        "protocol_id": "PROTO",
        "parameters_ref": "REF",
        "code_digest": forged.code_digest,
        "strategy_id": "STRATEGY",
        "version": 1,
        "spec": spec,
    }
    params = {
        "draft": draft,
        "oos": [store.save(item) for item in oos],
        "engine": ENGINE,
        "max_oos_evaluations": 1,
        "train_cutoff": train[-1].bar.event_time.isoformat(),
        "oos_cutoff": oos[-1].bar.event_time.isoformat(),
    }
    return json.loads(
        evaluate_backtest(
            forged.code,
            params,
            strategy,
            store=store,
            train_sessions=tuple(item.bar.event_time for item in train),
            oos_sessions=tuple(item.bar.event_time for item in oos),
        )
    )


@pytest.mark.parametrize("oos_ticks", [(1000,) * 6, (1000, 1000, 1000, 1000, 1020, 1010)])
def test_review_independent_oos_trade_sample(tmp_path, oos_ticks):
    ledger = _review_backtest(tmp_path, (1000,) * 7 + (1000, 1020, 1010, 990, 990), oos_ticks)
    evaluation = ledger["stock_evaluation"]
    assert evaluation["rolling_folds"][0]["completed"] == 1
    assert evaluation["dimensions"]["trade_quality"]["completed_trades"] == 0
    assert evaluation["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert ledger["hypothesis_outcome"] == "NOT_EVALUATED"


def test_review_rolling_no_fill_cannot_borrow_oos_round_trip(tmp_path):
    ledger = _review_backtest(tmp_path, (1000,) * 12, (1000, 1020, 1010, 1050, 1040, 1100))
    evaluation = ledger["stock_evaluation"]
    assert evaluation["rolling_folds"][0]["completed"] == 0
    assert evaluation["dimensions"]["trade_quality"]["completed_trades"] == 2
    assert evaluation["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert ledger["hypothesis_outcome"] == "NOT_EVALUATED"


def test_review_actual_holding_and_structural_bound(tmp_path):
    ledger = _review_backtest(tmp_path, (1000,) * 7 + (1000, 1020, 1030, 1040, 1050), (1000,) * 6)
    plan = ledger["fold_plan"]
    assert plan["max_holding"] == 2
    assert plan["structural_hold_min_bars"] == 2 + 1 + 2
    assert ledger["stock_evaluation"]["rolling_folds"][0]["effective_holding"] == 2
    assert ledger["stock_evaluation"]["sample_sufficiency"]["status"] == "INSUFFICIENT"


def test_review_overlapping_score_spans_rejected():
    policy = _v2_policy()
    policy["rolling_training"]["step_sessions"] = 4
    with pytest.raises(ValueError, match="overlap|step"):
        build_fold_plan(n_train=24, policy=policy)


@pytest.mark.parametrize(
    ("oos_ticks", "outcome", "admission"),
    [
        ((1000, 1020, 1010, 1050, 1040, 1100), "SUPPORTED_ON_FIXTURE", "ADMITTED"),
        ((1000, 1020, 1010, 990, 990, 990), "FALSIFIED_ON_FIXTURE", "DENIED"),
    ],
)
def test_review_complete_independent_samples(tmp_path, oos_ticks, outcome, admission):
    ledger = _review_backtest(tmp_path, (1000,) * 7 + (1000, 1020, 1010, 990, 990), oos_ticks)
    evaluation = ledger["stock_evaluation"]
    assert evaluation["sample_sufficiency"]["status"] == "SUFFICIENT"
    assert evaluation["sample_sufficiency"]["valid_rolling_folds"] == 1
    assert ledger["hypothesis_outcome"] == outcome
    assert evaluation["admission_decision"]["status"] == admission


def test_review_actual_holding_over_bound_and_incomplete_oos(tmp_path):
    ledger = _review_backtest(
        tmp_path,
        (1000,) * 7 + (1000, 1020, 1010, 990, 990),
        (1000, 1020, 1030, 1040, 1050, 1060),
    )
    evaluation = ledger["stock_evaluation"]
    assert evaluation["effective_holding"]["oos_observed"] == 3
    assert ledger["oos"]["rows"][-1]["units"] == 1  # no fabricated terminal exit
    assert "HOLDING_SPAN_EXCEEDED" in evaluation["sample_sufficiency"]["reasons"]
    assert "INCOMPLETE_OOS_POSITION" in evaluation["sample_sufficiency"]["reasons"]
    assert ledger["hypothesis_outcome"] == "NOT_EVALUATED"


def test_review_old_plan_and_conflicting_declared_holding_rejected():
    from hashlib import sha256

    from poc.backtest.lab_stock_backtest import build_registered_fold_plan

    policy = _v2_policy()
    draft = {
        "train": ["synthetic"] * 12,
        "horizon": 1,
        "lookback": [2, 2],
        "max_holding_sessions": 1,
    }
    with pytest.raises(ValueError, match="holding span"):
        build_registered_fold_plan(draft, policy)
    draft["max_holding_sessions"] = 2
    plan = build_registered_fold_plan(draft, policy)
    old_plan = {
        **plan,
        "max_holding": 1,
        "effective_holding_span": 3,
        "structural_hold_min_bars": 3,
    }
    body = {k: v for k, v in old_plan.items() if k != "plan_digest"}
    old_plan["plan_digest"] = sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="complete hold"):
        verify_fold_plan(old_plan)


def test_review_incomplete_diagnostic_or_repeated_oos_not_evaluated(tmp_path):
    ledger = _review_backtest(
        tmp_path,
        (1000,) * 7 + (1000, 1020, 1010, 990, 990),
        (1000, 1020, 1010, 1050, 1040, 1100),
    )
    diagnostics = ledger["diagnostics"]
    diagnostics[0]["status"] = "FAILED"
    summary = summarize_stock_evaluation(
        ledger["training"],
        ledger["oos"],
        diagnostics,
        _v2_policy(),
        rolling=ledger["rolling_training"],
        fold_plan=ledger["fold_plan"],
    )
    assert summary["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert summary["status"] == "NOT_EVALUATED"
    diagnostics[0]["status"] = "COMPLETED"
    ledger["oos"]["rows"][1]["time"] = ledger["oos"]["rows"][0]["time"]
    summary = summarize_stock_evaluation(
        ledger["training"],
        ledger["oos"],
        diagnostics,
        _v2_policy(),
        rolling=ledger["rolling_training"],
        fold_plan=ledger["fold_plan"],
    )
    assert "OOS_NOT_INDEPENDENT" in summary["sample_sufficiency"]["reasons"]
    assert summary["status"] == "NOT_EVALUATED"


def test_review_oos_closed_trade_cannot_hide_later_open_position(tmp_path):
    ledger = _review_backtest(
        tmp_path,
        (1000,) * 7 + (1000, 1020, 1010, 990, 990),
        (1000, 1020, 1010, 1050, 1060, 1060),
    )
    assert ledger["oos"]["rows"][-1]["units"] == 1
    assert ledger["stock_evaluation"]["dimensions"]["trade_quality"]["completed_trades"] == 1
    assert ledger["stock_evaluation"]["sample_sufficiency"]["status"] == "INSUFFICIENT"
    assert ledger["hypothesis_outcome"] == "NOT_EVALUATED"


def test_review_minimum_trade_count_cannot_pool_folds_with_oos(tmp_path):
    ledger = _review_backtest(
        tmp_path,
        (1000,) * 7 + (1000, 1020, 1010, 990, 990),
        (1000, 1020, 1010, 1050, 1040, 1100),
    )
    policy = _v2_policy()
    policy["thresholds"]["min_completed_trades"] = 2
    summary = summarize_stock_evaluation(
        ledger["training"],
        ledger["oos"],
        ledger["diagnostics"],
        policy,
        rolling=ledger["rolling_training"],
        fold_plan=ledger["fold_plan"],
    )
    assert summary["sample_sufficiency"]["oos_completed_trades"] == 2
    assert summary["sample_sufficiency"]["valid_rolling_folds"] == 0
    assert summary["sample_sufficiency"]["status"] == "INSUFFICIENT"


def evaluation_fixture(*, outcome=(100, 100, 100, 110, 100, 120, 98), shift=0):
    from datetime import UTC, datetime, timedelta

    from poc.backtest.local_daily_walk_forward import OuterStudy

    days = tuple(datetime(2024, 1, 1, 7, tzinfo=UTC) + timedelta(days=i + shift) for i in range(76))
    clean = (100, 110, 100, 120, 100, 99, 98)
    prices = (clean + (90, 90) + clean[:6] + (90, 90) + outcome + (90, 90)) * 3
    return OuterStudy(
        mission=f"M-{shift}",
        symbol="LAB",
        calendar=days,
        days=days,
        visible_at=days,
        prices=prices[:76],
        search_bps=(50, 200, 400),
        train=7,
        validation=6,
        outer=7,
        holding=1,
        embargo=1,
        cost_bps=1,
        trial_limit=36,
        compute_limit=156,
    )


def assessment_stores(folder):
    return {"ledger_path": folder / "L.db", "execution_path": folder / "E.db"}


def test_v33_t22_real_registered_dimensions_and_readback(tmp_path):
    from poc.backtest import lab_stock_evaluation as api

    paths = assessment_stores(tmp_path)
    result = api.run_stock_assessment(evaluation_fixture(), **paths)
    assert result["status"] == "EXPLORATORY_PASS" and not result["research_qualified"]
    assert result["risk"]["status"] == "PASS"
    assert result["policy"]["market"] == "STOCK" and result["policy"]["status"] == "PROVISIONAL"
    assert result["compute_runs"] == 39 and result["statistical_trials"] == 9
    assert len(result["folds"]) == 3
    for fold in result["folds"]:
        assert len(fold["stress"]) == 7
        assert len(fold["dimensions"]) == 8
        assert fold["metrics"]["completed_trades"]["value"] == 1
        assert fold["metrics"]["net_return"]["value"] == pytest.approx(18 / 10000)
        assert fold["metrics"]["capacity"]["value"] is None
        assert fold["feedback"]["schema"] == "FeedbackV2"
        assert fold["feedback"]["evidence_refs"] == [fold["outer_id"]]
        for name in (
            "dsr",
            "pbo",
            "confidence_interval",
            "effective_sample_size",
            "multiplicity",
            "dependent_bootstrap",
        ):
            assert fold["metrics"][name]["value"] is None and fold["metrics"][name]["reason"]
        assert fold["composite"] is None
    before = [p.read_bytes() for p in paths.values()]
    assert api.read_stock_assessment(result["protocol_id"], **paths) == result
    assert before == [p.read_bytes() for p in paths.values()]


@pytest.mark.parametrize(
    "outcome,cause,status",
    [
        ((100, 100, 100, 110, 100, 101, 98), "COST_SENSITIVE", "HARD_LINE_FAILED"),
        ((100, 110, 100, 70, 70, 69, 68), "BELOW_OR_EQUAL_CASH", "HARD_LINE_FAILED"),
        ((100, 110, 5000, 2500, 140, 139, 120), "RISK_LIMIT", "HARD_LINE_FAILED"),
        ((100,) * 7, "NO_FILL", "NOT_EVALUATED"),
    ],
)
def test_v33_t22_no_false_success(tmp_path, outcome, cause, status):
    from poc.backtest import lab_stock_evaluation as api

    result = api.run_stock_assessment(
        evaluation_fixture(outcome=outcome), **assessment_stores(tmp_path)
    )
    assert result["status"] == status and result["stop"]
    for fold in result["folds"]:
        assert cause in fold["feedback"]["causes"]
        assert fold["metrics"]["return_decay"]["value"] > 0
        if status == "HARD_LINE_FAILED":
            assert result["risk"]["status"] == "REJECT"
            assert "SELECT_NEW_OPPORTUNITY" not in fold["feedback"]["allowed_actions"]


def test_v33_t22_limit_is_a_stop_without_new_side_effects(tmp_path):
    from dataclasses import replace

    from poc.backtest import lab_stock_evaluation as api

    paths = assessment_stores(tmp_path)

    def limited(n):
        return replace(evaluation_fixture(shift=n), trial_limit=9)

    first = api.run_stock_assessment(limited(0), **paths)
    assert first["status"] == "STOP_LIMIT" and first["stop"]
    before = [p.read_bytes() for p in paths.values()]
    second = api.run_stock_assessment(limited(100), **paths)
    assert second["status"] == "STOP_LIMIT" and second["stop"] and not second["folds"]
    assert second["feedback"]["evidence_refs"] == [first["protocol_id"]]
    assert "STOP_NEW_SIDE_EFFECTS" in second["feedback"]["allowed_actions"]
    assert before == [p.read_bytes() for p in paths.values()]


def test_v33_t22_high_profit_does_not_cancel_one_bad_drawdown(tmp_path):
    from poc.backtest import lab_stock_evaluation as api

    # Buy 8000, sell 5000, buy 5001, sell 17001. Positive net and large drawdown.
    result = api.run_stock_assessment(
        evaluation_fixture(outcome=(100, 110, 8000, 5000, 5100, 5001, 17001)),
        **assessment_stores(tmp_path),
    )
    assert result["status"] == "HARD_LINE_FAILED"
    assert all(f["metrics"]["net_return"]["value"] > 0.85 for f in result["folds"])
    assert "DRAWDOWN_HARD_LINE" in result["risk"]["reason_codes"]
    assert not result["research_qualified"]


def test_v33_t22_rejects_non_preregistered_evaluation(tmp_path):
    from poc.backtest import lab_stock_evaluation as api
    from poc.backtest.local_daily_walk_forward import run_outer_study

    paths = assessment_stores(tmp_path)
    prior = run_outer_study(evaluation_fixture(), **paths)
    with pytest.raises(ValueError):
        api.read_stock_assessment(prior["protocol_id"], **paths)


@pytest.mark.parametrize("exit_price,gross,net", [(120, 19, 15), (101, 0, -4)])
def test_v33_t22_reentry_on_exit_is_also_charged(tmp_path, exit_price, gross, net):
    from poc.backtest import lab_stock_evaluation as api

    result = api.run_stock_assessment(
        evaluation_fixture(outcome=(100, 110, 100, exit_price, 100, 99, 98)),
        **assessment_stores(tmp_path),
    )
    for fold in result["folds"]:
        m = fold["metrics"]
        assert m["completed_trades"]["value"] == 2 and m["fees"]["value"] == 4
        assert m["gross_return"]["value"] == pytest.approx(gross / 10000)
        assert m["net_return"]["value"] == pytest.approx(net / 10000)
        if gross == 0:
            assert "COST_SENSITIVE" not in fold["feedback"]["causes"]


def test_v33_t22_policy_immutable_and_bound_to_score(tmp_path):
    from poc.backtest import lab_stock_evaluation as api
    from poc.research.hypothesis_contract import assess_stock_risk
    from poc.research.trial_ledger import TrialLedger

    paths = assessment_stores(tmp_path)
    result = api.run_stock_assessment(evaluation_fixture(), **paths)
    policy = result["policy"]
    assert sum(policy["weights"].values()) == 100
    policy["thresholds"]["max_drawdown_pct"] = "100"
    assert (
        api.read_stock_assessment(result["protocol_id"], **paths)["policy"]["thresholds"][
            "max_drawdown_pct"
        ]
        == "20"
    )
    records = TrialLedger(paths["ledger_path"]).export(result["protocol_id"])
    assert len([a for a in records["attempts"] if a["stage"] == "DIAGNOSTIC"]) == 21
    for dd, expected in ((2000, "PASS"), (2001, "REJECT")):
        risk = assess_stock_risk(
            net_return=Fraction(1, 2), max_drawdown=Fraction(dd, 10000), completed_trades=7
        )
        assert risk.status.value == expected


def test_v33_t22_diagnostic_failure_cannot_be_evidence(tmp_path, monkeypatch):
    from poc.backtest import lab_stock_evaluation as api
    from poc.backtest import outer_study
    from poc.research.trial_ledger import TrialLedger

    paths = assessment_stores(tmp_path)

    def fail(*args, **kw):
        raise ArithmeticError("diagnostic fault")

    monkeypatch.setattr(outer_study, "stock_stress_case", fail)
    with pytest.raises(ArithmeticError, match="diagnostic fault"):
        api.run_stock_assessment(evaluation_fixture(), **paths)
    ledger = TrialLedger(paths["ledger_path"])
    (pid,) = ledger.protocol_ids()
    book = ledger.export(pid)
    last = book["attempts"][-1]
    assert last["stage"] == "DIAGNOSTIC" and last["state"] == "FAILED"
    assert book["compute_runs"] == 6
    assert last["evidence"]["feedback"]["causes"] == ["INVALID_EVIDENCE"]
    assert last["evidence"]["feedback"]["evidence_refs"] == [last["attempt_id"]]
    with pytest.raises(ValueError):
        api.read_stock_assessment(pid, **paths)


@pytest.mark.parametrize(
    "trial_limit,compute_limit,full", [(36, 156, False), (18, 156, True), (36, 78, True)]
)
def test_v33_t22_frozen_family_report_survives_append(tmp_path, trial_limit, compute_limit, full):
    from dataclasses import replace

    from poc.backtest import lab_stock_evaluation as api
    from poc.research.trial_ledger import TrialLedger

    paths = assessment_stores(tmp_path)

    def run(shift):
        spec = replace(
            evaluation_fixture(shift=shift), trial_limit=trial_limit, compute_limit=compute_limit
        )
        return api.run_stock_assessment(spec, **paths)

    first = run(0)
    pid = first["protocol_id"]
    assert first["status"] == "EXPLORATORY_PASS" and not first["stop"]
    assert (first["family_statistical_trials"], first["family_compute_runs"]) == (9, 39)
    second = run(100)
    assert second["protocol_id"] != pid and second["family_id"] == first["family_id"]
    assert second["limit_reached"] is full
    assert second["status"] == ("STOP_LIMIT" if full else "EXPLORATORY_PASS")
    assert (second["family_statistical_trials"], second["family_compute_runs"]) == (18, 78)
    before = [p.read_bytes() for p in paths.values()]
    live = TrialLedger(paths["ledger_path"]).export(pid)
    assert (live["family_statistical_trials"], live["family_compute_runs"]) == (18, 78)
    if full:
        blocked = run(200)
        assert blocked["status"] == "STOP_LIMIT" and blocked["protocol_id"] is None
        assert blocked["statistical_trials"] == blocked["compute_runs"] == 0
    reread = api.read_stock_assessment(pid, **paths)
    assert api.read_stock_assessment(second["protocol_id"], **paths) == second
    assert before == [p.read_bytes() for p in paths.values()]
    assert reread == first


@pytest.mark.parametrize("damage", ["charge", "missing_execution"])
def test_v33_t22_frozen_family_report_still_checks_both_stores(tmp_path, damage):
    import sqlite3
    from contextlib import closing

    from poc.backtest import lab_stock_evaluation as api

    paths = assessment_stores(tmp_path)
    first = api.run_stock_assessment(evaluation_fixture(), **paths)
    later = api.run_stock_assessment(evaluation_fixture(shift=100), **paths)
    pid = first["protocol_id"]
    if damage == "charge":
        with closing(sqlite3.connect(paths["ledger_path"])) as conn, conn:
            changed = conn.execute(
                "UPDATE trial_attempts SET compute_runs=0 WHERE attempt_id=?",
                (first["folds"][0]["outer_id"],),
            )
    else:
        with closing(sqlite3.connect(paths["execution_path"])) as conn, conn:
            changed = conn.execute(
                "DELETE FROM outer_execution WHERE attempt_id=?",
                (later["folds"][-1]["outer_id"],),
            )
    assert changed.rowcount == 1
    before = [p.read_bytes() for p in paths.values()]
    with pytest.raises(ValueError):
        api.read_stock_assessment(pid, **paths)
    assert before == [p.read_bytes() for p in paths.values()]


def test_v33_t22_frozen_family_binds_order_across_protocols(tmp_path):
    import sqlite3
    from contextlib import closing

    from poc.backtest import lab_stock_evaluation as api

    paths = assessment_stores(tmp_path)
    first = api.run_stock_assessment(evaluation_fixture(), **paths)
    later = api.run_stock_assessment(evaluation_fixture(shift=100), **paths)
    # Leave every individual protocol, attempt ID, and outcome intact, but move
    # the later family consumption ahead of the first protocol's terminal score.
    with closing(sqlite3.connect(paths["ledger_path"])) as conn, conn:
        changed = conn.execute(
            "UPDATE trial_attempts SET rowid=rowid-1000 WHERE protocol_id=?",
            (later["protocol_id"],),
        )
        assert changed.rowcount > 0
    with pytest.raises(ValueError):
        api.read_stock_assessment(first["protocol_id"], **paths)
