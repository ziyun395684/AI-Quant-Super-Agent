"""Tests for provisional defaults of TBD-006/007/009/016 (local, non-final)."""

from decimal import Decimal

import pytest

from poc.data.synthetic_quality import (
    ADMISSION_CANDIDATE_THRESHOLD,
    EXPLORATORY_THRESHOLD,
    WEIGHTS,
)
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_DRAWDOWN_NORMALIZATION,
    DEFAULT_RETURN_NORMALIZATION,
    DEFAULT_STRATEGY_THRESHOLDS,
    DEFAULTS_VERSION,
    IS_FINAL,
    PROVISIONAL,
    CompositeNormalization,
    StrategyEvaluationThresholds,
    evaluate_strategy_metrics,
    provisional_defaults_digest,
    provisional_defaults_manifest,
    render_provisional_defaults_markdown,
    weighted_composite,
)


def test_defaults_are_explicitly_provisional():
    assert PROVISIONAL is True
    assert IS_FINAL is False
    manifest = provisional_defaults_manifest()
    assert manifest["provisional"] is True
    assert manifest["is_final"] is False
    assert manifest["version"] == DEFAULTS_VERSION


def test_tbd007_weights_are_single_source_and_sum_to_100():
    assert sum(WEIGHTS.values(), Decimal(0)) == Decimal(100)
    manifest = provisional_defaults_manifest()
    assert manifest["TBD-007"]["sum"] == "100"
    assert set(manifest["TBD-007"]["weights"]) == set(WEIGHTS)


def test_tbd009_thresholds_reuse_data_layer():
    manifest = provisional_defaults_manifest()
    assert manifest["TBD-009"]["admission_candidate"] == str(ADMISSION_CANDIDATE_THRESHOLD)
    assert manifest["TBD-009"]["exploratory"] == str(EXPLORATORY_THRESHOLD)
    assert ADMISSION_CANDIDATE_THRESHOLD > EXPLORATORY_THRESHOLD


def test_tbd006_default_gates_pass_on_positive_lower_drawdown_trades():
    passed, failures = evaluate_strategy_metrics(
        total_return_pct=Decimal(5),
        max_drawdown_pct=Decimal(8),
        completed_trades=3,
    )
    assert passed is True
    assert failures == ()


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"total_return_pct": Decimal(-1)}, "total_return_pct"),
        ({"max_drawdown_pct": Decimal(25)}, "max_drawdown_pct"),
        ({"completed_trades": 0}, "completed_trades"),
    ],
)
def test_tbd006_each_gate_can_fail(kwargs, expected):
    base = {
        "total_return_pct": Decimal(5),
        "max_drawdown_pct": Decimal(8),
        "completed_trades": 3,
    }
    base.update(kwargs)
    passed, failures = evaluate_strategy_metrics(**base)
    assert passed is False
    assert any(expected in failure for failure in failures)


def test_tbd006_thresholds_are_overridable():
    stricter = StrategyEvaluationThresholds(
        min_total_return_pct=Decimal(10),
        max_drawdown_pct=Decimal(5),
        min_completed_trades=5,
    )
    passed, failures = evaluate_strategy_metrics(
        total_return_pct=Decimal(5),
        max_drawdown_pct=Decimal(8),
        completed_trades=3,
        thresholds=stricter,
    )
    assert passed is False
    assert len(failures) == 3


def test_tbd006_rejects_invalid_threshold_values():
    with pytest.raises(ValueError):
        StrategyEvaluationThresholds(min_total_return_pct=Decimal("NaN"))
    with pytest.raises(ValueError):
        StrategyEvaluationThresholds(max_drawdown_pct=Decimal(-1))
    with pytest.raises(ValueError):
        StrategyEvaluationThresholds(min_completed_trades=-1)
    with pytest.raises(TypeError):
        evaluate_strategy_metrics(
            total_return_pct=Decimal(5),
            max_drawdown_pct=Decimal(8),
            completed_trades=3,
            thresholds=object(),
        )


def test_tbd016_return_and_drawdown_normalization_are_inverse():
    assert DEFAULT_RETURN_NORMALIZATION.normalize(Decimal(0)) == Decimal("0.00")
    assert DEFAULT_RETURN_NORMALIZATION.normalize(Decimal(20)) == Decimal("100.00")
    assert DEFAULT_DRAWDOWN_NORMALIZATION.normalize(Decimal(0)) == Decimal("100.00")
    assert DEFAULT_DRAWDOWN_NORMALIZATION.normalize(Decimal(20)) == Decimal("0.00")


def test_tbd016_normalization_clamps_out_of_range_and_rounds():
    norm = CompositeNormalization(worst=Decimal(0), best=Decimal(3))
    assert norm.normalize(Decimal(-5)) == Decimal("0.00")
    assert norm.normalize(Decimal(9)) == Decimal("100.00")
    assert norm.normalize(Decimal(1)) == Decimal("33.33")


def test_tbd016_rejects_invalid_normalization_config_and_value():
    with pytest.raises(ValueError):
        CompositeNormalization(worst=Decimal(1), best=Decimal(1))
    with pytest.raises(ValueError):
        CompositeNormalization(worst=Decimal("Infinity"), best=Decimal(1))
    with pytest.raises(ValueError):
        DEFAULT_RETURN_NORMALIZATION.normalize(Decimal("NaN"))


def test_tbd016_weighted_composite_matches_data_layer_formula():
    scores = {name: Decimal(100) for name in WEIGHTS}
    assert weighted_composite(scores) == Decimal("100.00")
    half = {name: Decimal(50) for name in WEIGHTS}
    assert weighted_composite(half) == Decimal("50.00")


def test_tbd016_weighted_composite_rejects_bad_inputs():
    with pytest.raises(ValueError):
        weighted_composite({"completeness": Decimal(90)})
    with pytest.raises(ValueError):
        weighted_composite({name: Decimal(101) for name in WEIGHTS})
    with pytest.raises(ValueError):
        weighted_composite(
            {name: Decimal(90) for name in WEIGHTS},
            weights={name: Decimal(1) for name in WEIGHTS},
        )


def test_defaults_digest_is_deterministic_and_covers_all_four_tbd():
    assert provisional_defaults_digest() == provisional_defaults_digest()
    assert len(provisional_defaults_digest()) == 64
    manifest = provisional_defaults_manifest()
    assert {"TBD-006", "TBD-007", "TBD-009", "TBD-016"} <= set(manifest)


def test_report_states_non_final_and_lists_all_four_tbd():
    report = render_provisional_defaults_markdown()
    assert "非最终" in report
    assert "不是正式评价口径" in report
    for rid in ("TBD-006", "TBD-007", "TBD-009", "TBD-016"):
        assert rid in report
    assert provisional_defaults_digest() in report


def test_default_thresholds_snapshot_is_stable():
    assert DEFAULT_STRATEGY_THRESHOLDS.min_total_return_pct == Decimal(0)
    assert DEFAULT_STRATEGY_THRESHOLDS.max_drawdown_pct == Decimal(20)
    assert DEFAULT_STRATEGY_THRESHOLDS.min_completed_trades == 1
