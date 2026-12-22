"""T19: independent daily training traces and scientific identity invariants."""

import json
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256

import pytest

from poc.research import strategy_runtime as runtime
from poc.research import strategy_spec_v2 as ss

from .test_v33_strategy_runtime import _bars, _hypothesis, _scope, _spec

_PRICE = ["field", "close"]
_VOLUME = ["field", "volume_lots"]
_RISE = ["gt", _PRICE, ["lag", _PRICE, 1]]
_CONFIRM = ["gt", _VOLUME, ["lag", _VOLUME, 1]]
_PAIR = ["and", _RISE, _CONFIRM]


def _sample():
    return _bars(
        [1000, 1200, 1300, 1100, 900, 1000, 1200, 1000, 900, 1000, 1100, 1000],
        [100, 90, 80, 120, 100, 110, 120, 95, 90, 80, 70, 75],
    )


def _arm(entry):
    return _spec(entry=entry, exit=["ge", ["held_sessions"], ["int", 2]], sizing_bps=1000)


def _compare(entry, *, bars=None, **proposal):
    from poc.research.opportunity_probe import compare_training

    return compare_training(
        _arm(entry),
        _arm(_RISE),
        asdict(_hypothesis(holding=3, **proposal)),
        _sample() if bars is None else bars,
        _scope(),
    )


def test_v33_t19_pair_executes_same_sample_and_reconciles_every_decision():
    original = _sample()
    # Both arms re-enter together on the tenth day after diverging earlier.
    original[9]["volume_lots"] = 110
    frozen = deepcopy(original)
    result = _compare(_PAIR, bars=original)
    assert original == frozen
    assert (
        result["train_bars_digest"]
        == sha256(json.dumps(original, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    )
    assert result["scope_digest"] == _scope().digest
    assert result["execution"]["price_field"] == "close"
    assert result["execution"]["lot_size"] == 100
    assert result["execution"]["initial_cash"] == 10_000_000
    assert result["costs"] == asdict(runtime.CostModel(0, 0))
    assert result["compute_runs"] == 2
    assert result["spec"] == ss.validate_strategy_spec(_arm(_PAIR))
    assert result["control"] == ss.validate_strategy_spec(_arm(_RISE))
    assert result["candidate"][1]["entry"] is False
    assert result["baseline"][1]["entry"] is True
    # The rising close on day 2 is visible at 1200 ticks, filled at day 3 close.
    assert result["baseline"][1]["units"] == 0
    assert result["baseline"][1]["target"] == 833
    assert result["baseline"][1]["effective_target"] == 800
    assert result["baseline"][2]["units"] == 800
    assert result["candidate"][2]["units"] == 0
    assert result["candidate"][6]["units"] == 1000
    assert result["novel_logic"] and result["changed"] and result["reason"] == "NEW_LOGIC"
    assert result["comparable_sessions"] == 11
    assert result["signal_similarity"] == 7 / 11
    assert result["behavior_similarity"] == 1 / 11
    for key, columns in [
        ("signal_similarity", ("entry", "exit")),
        ("behavior_similarity", ("units", "effective_target")),
    ]:
        equal = sum(
            all(a[k] == b[k] for k in columns)
            for a, b in zip(result["candidate"][1:], result["baseline"][1:], strict=True)
        )
        assert 0 < result[key] == equal / 11 < 1
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_v33_t19_partial_signal_agreement_can_still_have_disjoint_positions():
    # Without the volume spike on the tenth day only the baseline re-enters.
    original = _sample()
    result = _compare(_PAIR, bars=original)
    assert original == _sample()
    assert result["signal_similarity"] == 6 / 11
    assert result["behavior_similarity"] == 0
    assert result["comparable_sessions"] == 11
    for a, b in zip(result["candidate"][1:], result["baseline"][1:], strict=True):
        assert (a["units"], a["effective_target"]) != (b["units"], b["effective_target"])
    assert result["reason"] == "NEW_LOGIC"


@pytest.mark.parametrize(
    "same",
    [
        ["and", _CONFIRM, _RISE],
        ["and", _CONFIRM, ["lt", ["lag", _PRICE, 1], _PRICE]],
        ["and", ["not", ["le", _PRICE, ["lag", _PRICE, 1]]], _CONFIRM],
        ["and", _RISE, ["and", _CONFIRM, _RISE]],
        ["not", ["or", ["not", _CONFIRM], ["not", _RISE]]],
    ],
)
def test_v33_t19_equivalent_expressions_share_keys(same):
    from poc.research.opportunity_probe import logic_key, structure_key

    for key in [logic_key, structure_key]:
        assert len(key(_arm(same))) == 64
        assert key(_arm(same)) == key(_arm(_PAIR))


@pytest.mark.parametrize("op", ["sub", "div_safe"])
def test_v33_t19_preserve_noncommutative_arguments(op):
    from poc.research.opportunity_probe import logic_key, structure_key

    lag = ["lag", _PRICE, 1]
    forward = _arm(["gt", [op, _PRICE, lag], ["int", 0]])
    reverse = _arm(["gt", [op, lag, _PRICE], ["int", 0]])
    assert logic_key(forward) != logic_key(reverse)
    assert structure_key(forward) != structure_key(reverse)


def test_v33_t19_renaming_or_inverting_the_comparison_cannot_create_innovation():
    a = _compare(_RISE, title="Story 1")
    b = _compare(["lt", ["lag", _PRICE, 1], _PRICE], title="Story 2")
    assert a["logic_key"] == b["logic_key"] == b["control_logic_key"]
    assert b["reason"] == "EXACT_DUPLICATE"
    assert not b["novel_logic"] and not b["changed"]


def test_v33_t19_constant_edits_do_not_create_structure():
    from poc.research.opportunity_probe import logic_key, structure_key

    before = _arm(_RISE)
    changed = _arm(["gt", _PRICE, ["lag", _PRICE, 2]])
    for other in [
        changed,
        {**before, "exit": ["ge", ["held_sessions"], ["int", 1]]},
        {**before, "sizing": {"kind": "target_weight_bps", "value": 3999}},
        {**before, "max_holding_sessions": 2},
    ]:
        assert logic_key(other) != logic_key(before)
        assert structure_key(other) == structure_key(before)
    result = _compare(changed["entry"])
    assert result["changed"] and not result["novel_logic"]
    assert result["reason"] == "PARAMETER_ONLY"


def test_v33_t19_similar_is_downranked_without_discarding_a_distinct_condition():
    result = _compare(["and", _RISE, ["gt", _VOLUME, ["int", 0]]])
    assert result["logic_key"] != result["control_logic_key"]
    assert result["structure_key"] != result["control_structure_key"]
    assert result["signal_similarity"] == result["behavior_similarity"] == 1
    assert 0 < result["priority_after"] < result["priority_before"]
    assert result["reason"] == "BEHAVIOR_SIMILAR"
    assert result["compute_runs"] == 2 and not result["novel_logic"]


def test_v33_t19_unaffordable_lot_does_not_count_as_changed_behavior():
    bars = _sample()
    for row in bars:
        for key in ("open", "close", "high", "low"):
            row[key] *= 100
    result = _compare(_PAIR, bars=bars)
    assert result["signal_similarity"] < 1 and result["behavior_similarity"] == 1
    assert result["reason"] == "BEHAVIOR_SIMILAR"
    assert not result["novel_logic"] and not result["changed"]
    assert all(row["units"] == row["effective_target"] == 0 for row in result["candidate"])


@pytest.mark.parametrize(
    ("entry", "error", "reason"),
    [
        (["gt", _PRICE, ["lag", _PRICE, 12]], "INSUFFICIENT_HISTORY", "INSUFFICIENT_HISTORY"),
        (["gt", ["div_safe", _VOLUME, ["int", 0]], ["int", 1]], "DIV_ZERO", "FACTOR_FAILED"),
    ],
)
def test_v33_t19_unavailable_signal_is_not_observed_absence(entry, error, reason):
    result = _compare(entry)
    assert result["reason"] == reason and not result["novel_logic"]
    assert result["compute_runs"] == 2
    assert result["comparable_sessions"] == 0
    assert result["signal_similarity"] is None and result["behavior_similarity"] is None
    assert all(not row["available"] and error in row["reason_codes"] for row in result["candidate"])


def test_v33_t19_scope_is_checked_before_either_probe_can_run(monkeypatch):
    from poc.research.opportunity_probe import compare_training

    def no_probe(*args, **kwargs):
        pytest.fail("both arms must be checked before a run")

    monkeypatch.setattr(runtime, "replay_strategy", no_probe)
    with pytest.raises(runtime.StrategyRuntimeRejected) as exc:
        compare_training(
            _arm(_RISE),
            _arm(_PAIR),
            asdict(_hypothesis(permitted_features=("close",))),
            _sample(),
            _scope(),
        )
    assert exc.value.code == "FEATURE_NOT_PERMITTED"


def test_v33_t19_reject_unapproved_nodes_and_gaps():
    from poc.research.opportunity_probe import logic_key

    with pytest.raises(ss.InvalidStrategySpec):
        logic_key(_arm(["not_registered", _VOLUME]))
    with pytest.raises(ss.InvalidStrategySpec):
        logic_key({**_arm(_PAIR), "name": "unapproved"})
    gap = deepcopy(_sample())
    gap.pop(3)
    with pytest.raises(runtime.StrategyRuntimeRejected) as exc:
        _compare(_PAIR, bars=gap)
    assert exc.value.code == "SESSION_GAP"
