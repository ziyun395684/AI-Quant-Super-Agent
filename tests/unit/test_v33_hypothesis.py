"""T13 opportunity, research-decision and hypothesis contracts (§6.1)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from poc.research.hypothesis_contract import (
    EvidenceClaim,
    Hypothesis,
    HypothesisContractRejected,
    LineageConflict,
    LineageStage,
    LineageTampered,
    ResearchDecision,
    ResourceLimits,
    RiskStatus,
    assess_availability,
    assess_policy_risk,
    bounded_discussion,
    evidence_disagreement,
    hypothesis_from_raw,
    hypothesis_key,
    load_lineage,
    material_change,
    opportunity_from_raw,
    rank_opportunities,
    record_lineage,
    research_decision_from_raw,
    score_opportunity,
    validate_hypothesis,
)
from poc.scheduler.agent_roster import AgentId

DECISION_TIME = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
AS_OF = datetime(2026, 12, 19, 15, 0, tzinfo=UTC)
ALLOWED_REFS = (
    "pool:stock-1",
    "asset:AAA",
    "asset:BBB",
    "feat:ret5",
    "feat:vol",
    "evidence:snapshot-1",
    "cand:A",
    "cand:B",
    "cand:C",
    "memory:prior-1",
)
PARTICIPANTS = frozenset({AgentId.A00, AgentId.A01, AgentId.A02})
RESOURCE_LIMITS = ResourceLimits(
    max_cost_ceiling=5.0,
    max_alternatives=3,
    max_memory_refs=3,
)


@pytest.fixture()
def work_tmp():
    """Local scratch inside the ignored T13 evidence tree (shared-host pytest temp may be locked)."""
    base = Path(__file__).resolve().parents[2] / "artifacts/v33/W02/T13/_pytest_tmp"
    directory = base / uuid.uuid4().hex
    directory.mkdir(parents=True)
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _rejects(code: str, call) -> None:
    with pytest.raises(HypothesisContractRejected) as excinfo:
        call()
    assert excinfo.value.code == code


def _opportunity_raw(**overrides):
    raw = {
        "opportunity_id": "OPP-1",
        "market": "STOCK",
        "pool_ref": "pool:stock-1",
        "candidate_refs": ["asset:AAA", "asset:BBB"],
        "as_of": AS_OF.isoformat(),
        "period": "1d",
        "feature_refs": ["feat:ret5"],
        "observed_facts": [
            {
                "text": "AAA 收盘创近 20 日新高且成交量显著放大",
                "evidence_refs": ["evidence:snapshot-1"],
            }
        ],
        "regime": "TREND_UP",
        "quality_flags": [],
    }
    raw.update(overrides)
    return raw


def _decision_raw(**overrides):
    raw = {
        "decision_id": "DEC-1",
        "action": "NEW_TOPIC",
        "selected_ref": "cand:B",
        "alternatives": ["cand:A", "cand:B"],
        "rejected_reasons": {
            "cand:A": {"code": "HIGHER_COST", "detail": "换手与费用明显更高"}
        },
        "memory_refs": ["memory:prior-1"],
        "expected_information": 0.6,
        "cost_ceiling": 2.0,
        "change_from_parent": None,
    }
    raw.update(overrides)
    return raw


def _hypothesis_raw(**overrides):
    raw = {
        "mechanism": "放量突破前高后趋势延续",
        "alternative": "同阶段市场整体上涨解释了该涨幅",
        "domain": "STOCK",
        "signal_time": "close",
        "direction": "LONG",
        "holding": 5,
        "benchmark": "同池等权买入持有",
        "prediction": "未来 5 个交易日相对基准获得正超额收益",
        "falsifier": "若未来 5 个交易日扣费后相对基准超额收益不大于 0，则假设不成立",
        "permitted_features": ["feat:ret5", "feat:vol"],
        "parameter_space": {"lookback": [5, 20]},
        "negative_control": "随机选取同池同持有期标的并按相同规则交易",
    }
    raw.update(overrides)
    return raw


def _opportunity():
    return opportunity_from_raw(_opportunity_raw(), allowed_refs=ALLOWED_REFS, decision_time=DECISION_TIME)


def _score(opportunity, *, novelty, testability, cost, expected_information, sample_reason=None):
    return score_opportunity(
        opportunity,
        novelty=novelty,
        testability=testability,
        cost=cost,
        expected_information=expected_information,
        sample_reason=sample_reason,
    )


# -- competing hypotheses ------------------------------------------------------


def test_v33_t13_same_opportunity_supports_competing_forward_and_reversal_hypotheses():
    opportunity = _opportunity()
    forward = hypothesis_from_raw(
        _hypothesis_raw(title="放量突破延续"),
        allowed_refs=ALLOWED_REFS,
    )
    reversal = hypothesis_from_raw(
        _hypothesis_raw(
            title="高潮放量反转",
            mechanism="放量创新高后短线过度延伸，买盘衰竭",
            alternative="盈利上修与行业景气驱动趋势继续",
            direction="SHORT",
            prediction="未来 5 个交易日相对基准获得负超额收益",
            falsifier="若未来 5 个交易日扣费后相对基准超额收益大于等于 0，则反转假设不成立",
            negative_control="随机选取同池同持有期标的并按相同做空规则交易",
        ),
        allowed_refs=ALLOWED_REFS,
    )
    assert opportunity.market == "STOCK" and opportunity.period == "1d"
    assert (forward.direction, reversal.direction) == ("LONG", "SHORT")
    assert forward.falsifier != reversal.falsifier
    assert "不大于 0" in forward.falsifier and "大于等于 0" in reversal.falsifier
    assert forward.mechanism != reversal.mechanism
    assert hypothesis_key(forward) != hypothesis_key(reversal)
    assert material_change(forward, reversal)
    # Both claims remain refutable by observed future excess return.
    assert forward.prediction and forward.falsifier and reversal.prediction and reversal.falsifier


# -- A00 research decision -----------------------------------------------------


def test_v33_t13_decision_may_select_non_first_candidate_with_rejection_reason():
    decision = research_decision_from_raw(
        _decision_raw(selected_ref="cand:B"),
        allowed_refs=ALLOWED_REFS,
        resource_limits=RESOURCE_LIMITS,
    )
    assert decision.selected_ref == "cand:B"
    assert decision.alternatives == ("cand:A", "cand:B")
    assert decision.rejected_reasons["cand:A"].code == "HIGHER_COST"
    assert "cand:B" not in decision.rejected_reasons
    assert decision.change_from_parent is None


def test_v33_t13_decision_rejects_auto_first_winner_missing_reason_and_missing_selection():
    _rejects(
        "MISSING_REJECTION_REASON",
        lambda: research_decision_from_raw(
            _decision_raw(selected_ref="cand:A", rejected_reasons={}),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "MISSING_REJECTION_REASON",
        lambda: research_decision_from_raw(
            _decision_raw(
                alternatives=["cand:A", "cand:B", "cand:C"],
                selected_ref="cand:A",
                rejected_reasons={
                    "cand:B": {"code": "LOWER_NOVELTY", "detail": "与已有题目重复"}
                },
            ),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "SELECTED_REF_REQUIRED",
        lambda: research_decision_from_raw(
            _decision_raw(selected_ref=None),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )


def test_v33_t13_decision_requires_explicit_selected_ref_and_allows_none_for_no_op():
    # A NO_OP decision may have no selected candidate but still rejects each alternative.
    decision = research_decision_from_raw(
        _decision_raw(
            action="WAIT_NEW_DATA",
            selected_ref=None,
            alternatives=["cand:C"],
            rejected_reasons={
                "cand:C": {"code": "STALE_EVIDENCE", "detail": "证据已过期，等待新数据"}
            },
        ),
        allowed_refs=ALLOWED_REFS,
        resource_limits=RESOURCE_LIMITS,
    )
    assert decision.selected_ref is None
    _rejects(
        "MISSING_REJECTION_REASON",
        lambda: research_decision_from_raw(
            _decision_raw(action="NO_OP", selected_ref=None, alternatives=["cand:C"], rejected_reasons={}),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )


def test_v33_t13_decision_rejects_high_return_as_only_reason():
    _rejects(
        "INVALID_REJECTION_CODE",
        lambda: research_decision_from_raw(
            _decision_raw(
                rejected_reasons={
                    "cand:A": {"code": "HIGHER_RETURN", "detail": "首位预期收益更高"}
                }
            ),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    for code in (
        "LOWER_TESTABILITY",
        "HIGHER_COST",
        "HIGHER_VOLATILITY",
        "STALE_EVIDENCE",
        "REDUNDANT_EVIDENCE",
        "LOWER_NOVELTY",
        "OUT_OF_SCOPE",
        "NO_EVIDENCE",
    ):
        decision = research_decision_from_raw(
            _decision_raw(
                rejected_reasons={"cand:A": {"code": code, "detail": "结构性理由"}}
            ),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        )
        assert decision.rejected_reasons["cand:A"].code == code


def test_v33_t13_decision_rejects_fake_references_and_illegal_cost():
    _rejects(
        "REJECTION_UNKNOWN_REF",
        lambda: research_decision_from_raw(
            _decision_raw(
                rejected_reasons={
                    "cand:A": {"code": "HIGHER_COST", "detail": "成本更高"},
                    "cand:X": {"code": "NO_EVIDENCE", "detail": "不存在"},
                }
            ),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "UNKNOWN_SELECTION_REF",
        lambda: research_decision_from_raw(
            _decision_raw(selected_ref="cand:X"),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "REFERENCE_NOT_ALLOWED",
        lambda: research_decision_from_raw(
            _decision_raw(memory_refs=["memory:not-authorized"]),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "REFERENCE_NOT_ALLOWED",
        lambda: research_decision_from_raw(
            _decision_raw(),
            allowed_refs={"cand:A", "pool:stock-1"},
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "INVALID_NUMBER",
        lambda: research_decision_from_raw(
            _decision_raw(cost_ceiling=-1),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "INVALID_ACTION",
        lambda: research_decision_from_raw(
            _decision_raw(action="RUN_NOW"),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    assert ResearchDecision(
        decision_id="DEC-1",
        action="STOP",
        selected_ref=None,
        alternatives=(),
        rejected_reasons={},
        memory_refs=(),
        expected_information=0.0,
        cost_ceiling=0.0,
        change_from_parent=None,
        resource_limits=RESOURCE_LIMITS,
    ).selected_ref is None


def test_v33_t13_decision_rejects_host_resource_limit_breaches():
    _rejects(
        "RESOURCE_LIMIT_EXCEEDED",
        lambda: research_decision_from_raw(
            _decision_raw(cost_ceiling=2.0),
            allowed_refs=ALLOWED_REFS,
            resource_limits=ResourceLimits(
                max_cost_ceiling=1.5,
                max_alternatives=3,
                max_memory_refs=3,
            ),
        ),
    )
    _rejects(
        "RESOURCE_LIMIT_EXCEEDED",
        lambda: research_decision_from_raw(
            _decision_raw(),
            allowed_refs=ALLOWED_REFS,
            resource_limits=ResourceLimits(
                max_cost_ceiling=5.0,
                max_alternatives=1,
                max_memory_refs=3,
            ),
        ),
    )
    _rejects(
        "RESOURCE_LIMIT_EXCEEDED",
        lambda: research_decision_from_raw(
            _decision_raw(),
            allowed_refs=ALLOWED_REFS,
            resource_limits=ResourceLimits(
                max_cost_ceiling=5.0,
                max_alternatives=3,
                max_memory_refs=0,
            ),
        ),
    )
    _rejects(
        "RESOURCE_LIMIT_EXCEEDED",
        lambda: ResearchDecision(
            decision_id="DEC-1",
            action="STOP",
            selected_ref=None,
            alternatives=(),
            rejected_reasons={},
            memory_refs=(),
            expected_information=0.0,
            cost_ceiling=6.0,
            change_from_parent=None,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "INVALID_NUMBER",
        lambda: research_decision_from_raw(
            _decision_raw(expected_information=10**400),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "INVALID_NUMBER",
        lambda: research_decision_from_raw(
            _decision_raw(cost_ceiling=10**400),
            allowed_refs=ALLOWED_REFS,
            resource_limits=RESOURCE_LIMITS,
        ),
    )
    _rejects(
        "INVALID_RESOURCE_LIMIT",
        lambda: ResourceLimits(
            max_cost_ceiling=5.0,
            max_alternatives=-1,
            max_memory_refs=3,
        ),
    )


def test_v33_t13_required_allowed_refs_rejects_omission_and_fake_references():
    hypothesis = hypothesis_from_raw(_hypothesis_raw(), allowed_refs=ALLOWED_REFS)
    assert validate_hypothesis(hypothesis, allowed_refs=ALLOWED_REFS) is hypothesis
    with pytest.raises(TypeError):
        hypothesis_from_raw(_hypothesis_raw())  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        validate_hypothesis(hypothesis)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        research_decision_from_raw(_decision_raw())  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        research_decision_from_raw(
            _decision_raw(), allowed_refs=ALLOWED_REFS
        )  # type: ignore[call-arg]
    _rejects(
        "REFERENCE_NOT_ALLOWED",
        lambda: validate_hypothesis(hypothesis, allowed_refs=("feat:ret5",)),
    )
    _rejects(
        "REFERENCE_NOT_ALLOWED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(permitted_features=["feat:not-authorized"]),
            allowed_refs=ALLOWED_REFS,
        ),
    )


# -- opportunities and A03 -----------------------------------------------------


def test_v33_t13_opportunity_rejects_invalid_references_future_and_shape():
    _rejects(
        "REFERENCE_NOT_ALLOWED",
        lambda: opportunity_from_raw(
            _opportunity_raw(),
            allowed_refs=tuple(ref for ref in ALLOWED_REFS if ref != "evidence:snapshot-1"),
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "FUTURE_VISIBLE",
        lambda: opportunity_from_raw(
            _opportunity_raw(as_of=(DECISION_TIME + timedelta(seconds=1)).isoformat()),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "NO_EVIDENCE",
        lambda: opportunity_from_raw(
            _opportunity_raw(
                observed_facts=[{"text": "无证据事实", "evidence_refs": []}]
            ),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "NO_EVIDENCE",
        lambda: opportunity_from_raw(
            _opportunity_raw(observed_facts=[]),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "EMPTY_REFS",
        lambda: opportunity_from_raw(
            _opportunity_raw(candidate_refs=[]),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "INVALID_MARKET",
        lambda: opportunity_from_raw(
            _opportunity_raw(market="CRYPTO"),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "INVALID_PERIOD",
        lambda: opportunity_from_raw(
            _opportunity_raw(period="1h"),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    _rejects(
        "UNKNOWN_OR_MISSING_FIELD",
        lambda: opportunity_from_raw(
            {**_opportunity_raw(), "extra": "denied"},
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )
    raw_text = json.dumps(_opportunity_raw()).replace(
        '"market": "STOCK"', '"market": "STOCK", "market": "STOCK"'
    )
    _rejects(
        "DUPLICATE_KEY",
        lambda: opportunity_from_raw(
            raw_text, allowed_refs=ALLOWED_REFS, decision_time=DECISION_TIME
        ),
    )
    _rejects(
        "INVALID_TIME",
        lambda: opportunity_from_raw(
            _opportunity_raw(as_of="2026-12-19T15:00:00"),
            allowed_refs=ALLOWED_REFS,
            decision_time=DECISION_TIME,
        ),
    )


def test_v33_t13_a03_availability_rejects_unauthorized_and_future_visibility():
    opportunity = _opportunity()
    accepted = assess_availability(
        opportunity, allowed_refs=ALLOWED_REFS, decision_time=DECISION_TIME
    )
    assert accepted.accepted and accepted.reason_codes == ()

    unauthorized = assess_availability(
        opportunity,
        allowed_refs=tuple(ref for ref in ALLOWED_REFS if ref != "pool:stock-1"),
        decision_time=DECISION_TIME,
    )
    assert not unauthorized.accepted and unauthorized.reason_codes == ("REFERENCE_NOT_ALLOWED",)

    future = assess_availability(
        opportunity,
        allowed_refs=ALLOWED_REFS,
        decision_time=AS_OF - timedelta(seconds=1),
    )
    assert not future.accepted and future.reason_codes == ("FUTURE_VISIBLE",)


# -- A07 policy risk -----------------------------------------------------------


def test_v33_t13_a07_policy_risk_rejects_live_real_transport_and_restricted_blind():
    opportunity = _opportunity()
    review = assess_policy_risk(opportunity)
    assert review.status is RiskStatus.PASS and review.reason_codes == ()

    live = assess_policy_risk(opportunity, allow_live_orders=True)
    assert live.status is RiskStatus.REJECT and "LIVE_ORDERS_FORBIDDEN" in live.reason_codes

    real = assess_policy_risk(opportunity, allow_real_transport=True)
    assert real.status is RiskStatus.REJECT and "REAL_TRANSPORT_FORBIDDEN" in real.reason_codes

    restricted = assess_policy_risk(opportunity, restricted=True)
    assert restricted.status is RiskStatus.REJECT
    assert restricted.reason_codes == ("RESTRICTED_BLIND_WINDOW",)

    flagged = opportunity_from_raw(
        _opportunity_raw(quality_flags=["REAL_TRANSPORT", "RESTRICTED_BLIND"]),
        allowed_refs=ALLOWED_REFS,
        decision_time=DECISION_TIME,
    )
    rejected = assess_policy_risk(flagged)
    assert rejected.status is RiskStatus.REJECT
    assert set(rejected.reason_codes) == {"REAL_TRANSPORT_FORBIDDEN", "RESTRICTED_BLIND_WINDOW"}


# -- hypotheses ----------------------------------------------------------------


def test_v33_t13_hypothesis_rejects_missing_falsifier_benchmark_control_and_bad_shape():
    _rejects(
        "INVALID_FIELD",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(falsifier=""), allowed_refs=ALLOWED_REFS
        ),
    )
    missing = _hypothesis_raw()
    del missing["falsifier"]
    _rejects(
        "UNKNOWN_OR_MISSING_FIELD",
        lambda: hypothesis_from_raw(missing, allowed_refs=ALLOWED_REFS),
    )
    _rejects(
        "BENCHMARK_REQUIRED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(benchmark="NONE"), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "NEGATIVE_CONTROL_REQUIRED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(negative_control="none"), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "NEGATIVE_CONTROL_REQUIRED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(negative_control="无对照"), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "COMPETING_EXPLANATION_REQUIRED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(alternative="放量突破前高后趋势延续"),
            allowed_refs=ALLOWED_REFS,
        ),
    )
    _rejects(
        "INVALID_DIRECTION",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(direction="FLAT"), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "INVALID_HOLDING",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(holding=0), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "INVALID_HOLDING",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(holding=True), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "EMPTY_REFS",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(permitted_features=[]), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "UNKNOWN_OR_MISSING_FIELD",
        lambda: hypothesis_from_raw(
            {**_hypothesis_raw(), "unknown": 1}, allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "INVALID_PAYLOAD",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(parameter_space={"lookback": [float("nan")]}),
            allowed_refs=ALLOWED_REFS,
        ),
    )
    _rejects(
        "REFERENCE_NOT_ALLOWED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(), allowed_refs=("feat:ret5",)
        ),
    )


@pytest.mark.parametrize(
    "placeholder",
    [
        "NONE",
        " none ",
        "N/A",
        "N.A.",
        "na",
        "NULL",
        "nil",
        "无",
        "无证伪",
        "无 证伪",
        "无证伪条件",
        "无法证伪",
        "不可证伪",
        "TBD",
        "TBA",
        "todo",
        "待定",
        "未定",
        "待补充",
        "待补",
        "暂无",
        "unknown",
        "UNKNOWN",
        "not applicable",
        "Not Applicable",
        "not falsifiable",
        "unfalsifiable",
        "-",
        "?",
        "？",
        "—",
    ],
)
def test_v33_t13_hypothesis_rejects_placeholder_falsifiers(placeholder):
    _rejects(
        "FALSIFIER_REQUIRED",
        lambda: hypothesis_from_raw(
            _hypothesis_raw(falsifier=placeholder), allowed_refs=ALLOWED_REFS
        ),
    )
    _rejects(
        "FALSIFIER_REQUIRED",
        lambda: Hypothesis(**_hypothesis_raw(falsifier=placeholder)),
    )


@pytest.mark.parametrize(
    "falsifier",
    [
        "若未来 5 个交易日扣费后相对基准超额收益不大于 0，则假设不成立",
        "If the 5-day net return is not above the benchmark, the hypothesis is false.",
    ],
)
def test_v33_t13_hypothesis_accepts_observable_falsifiers(falsifier):
    hypothesis = hypothesis_from_raw(
        _hypothesis_raw(falsifier=falsifier), allowed_refs=ALLOWED_REFS
    )
    assert hypothesis.falsifier == falsifier


def test_v33_t13_title_only_derivation_is_rejected_and_title_is_not_in_key():
    parent_raw = _hypothesis_raw(title="放量突破延续")
    parent = hypothesis_from_raw(parent_raw, allowed_refs=ALLOWED_REFS)
    child_raw = _hypothesis_raw(title="量能确认的放量突破延续")
    child_without_parent = hypothesis_from_raw(child_raw, allowed_refs=ALLOWED_REFS)
    assert hypothesis_key(parent) == hypothesis_key(child_without_parent)
    assert not material_change(parent, child_without_parent)
    _rejects(
        "TITLE_ONLY_DERIVATION",
        lambda: hypothesis_from_raw(
            child_raw, parent=parent, allowed_refs=ALLOWED_REFS
        ),
    )
    changed_raw = _hypothesis_raw(
        title="量能确认的放量突破延续",
        falsifier="若未来 10 个交易日扣费后相对基准超额收益不大于 0，则假设不成立",
    )
    changed = hypothesis_from_raw(
        changed_raw, parent=parent, allowed_refs=ALLOWED_REFS
    )
    assert material_change(parent, changed)
    assert hypothesis_key(changed) != hypothesis_key(parent)
    assert isinstance(parent, Hypothesis)


# -- A00 scoring and ranking ---------------------------------------------------


def test_v33_t13_unknown_cost_and_missing_sample_require_explicit_reasons():
    opportunity = _opportunity()
    _rejects(
        "UNKNOWN_COST_REASON",
        lambda: _score(
            opportunity,
            novelty=0.5,
            testability=0.8,
            cost=None,
            expected_information=0.6,
        ),
    )
    unknown_cost = _score(
        opportunity,
        novelty=0.5,
        testability=0.8,
        cost=None,
        expected_information=0.6,
        sample_reason="成本来源尚未确认",
    )
    assert not unknown_cost.cost_known
    assert "UNKNOWN_COST" in unknown_cost.flags
    assert "成本来源尚未确认" in unknown_cost.rationale
    assert "成本未知" in unknown_cost.rationale

    known_cost = _score(
        opportunity,
        novelty=0.5,
        testability=0.8,
        cost=1.5,
        expected_information=0.6,
    )
    assert known_cost.cost_known and known_cost.sample_reason is None

    missing_sample = opportunity_from_raw(
        _opportunity_raw(quality_flags=["MISSING_SAMPLE"]),
        allowed_refs=ALLOWED_REFS,
        decision_time=DECISION_TIME,
    )
    _rejects(
        "MISSING_SAMPLE_REASON",
        lambda: _score(
            missing_sample,
            novelty=0.5,
            testability=0.8,
            cost=1.5,
            expected_information=0.6,
        ),
    )
    with_reason = _score(
        missing_sample,
        novelty=0.5,
        testability=0.8,
        cost=1.5,
        expected_information=0.6,
        sample_reason="有效样本仅 12 个交易日",
    )
    assert with_reason.sample_reason == "有效样本仅 12 个交易日"
    assert "样本说明" in with_reason.rationale


def test_v33_t13_ranking_uses_novelty_testability_cost_and_expected_information():
    opportunity = _opportunity()

    def build(identifier: str, **kwargs):
        raw = _opportunity_raw(opportunity_id=identifier)
        item = opportunity_from_raw(raw, allowed_refs=ALLOWED_REFS, decision_time=DECISION_TIME)
        return _score(item, **kwargs)

    d = build("OPP-D", novelty=0.9, testability=0.1, cost=99, expected_information=0.1)
    e = build("OPP-E", novelty=0.8, testability=0.95, cost=99, expected_information=0.1)
    c = build("OPP-C", novelty=0.8, testability=0.9, cost=3, expected_information=0.9)
    b = build("OPP-B", novelty=0.8, testability=0.9, cost=3, expected_information=0.5)
    a = build("OPP-A", novelty=0.8, testability=0.9, cost=5, expected_information=0.5)
    f = build(
        "OPP-F",
        novelty=0.8,
        testability=0.9,
        cost=None,
        expected_information=0.5,
        sample_reason="成本未知",
    )
    ranked = rank_opportunities([a, b, c, d, e, f])
    assert [item.score.opportunity_id for item in ranked] == [
        "OPP-D",
        "OPP-E",
        "OPP-C",
        "OPP-B",
        "OPP-A",
        "OPP-F",
    ]
    assert [item.rank for item in ranked] == [1, 2, 3, 4, 5, 6]
    assert all(item.reason.startswith(f"第 {item.rank} 位") for item in ranked)
    assert "成本未知" in ranked[-1].reason
    assert rank_opportunities(()) == ()


# -- bounded evidence-triggered discussion -------------------------------------


def test_v33_t13_discussion_does_not_open_without_evidence_disagreement(work_tmp):
    claims = [
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:snapshot-1",), AgentId.A01),
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:snapshot-1",), AgentId.A02),
    ]
    assert not evidence_disagreement(claims)
    database = work_tmp / "discussion.sqlite3"
    result = bounded_discussion(
        database,
        "AAA 突破是否延续",
        "决定是否进入假设阶段",
        "记录结论或保留分歧",
        claims,
        frozenset({AgentId.A00, AgentId.A01, AgentId.A02}),
    )
    assert not result.opened and result.session_id is None
    assert result.reason == "NO_EVIDENCE_DISAGREEMENT"
    assert not database.exists()


def test_v33_t13_discussion_triggers_on_refs_or_opposite_conclusions_and_caps_at_two_rounds(
    work_tmp,
):
    same_conclusion = [
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:a",), AgentId.A01),
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:b",), AgentId.A02),
    ]
    assert evidence_disagreement(same_conclusion)
    opposite = [
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:a",), AgentId.A01),
        EvidenceClaim("AAA 突破", "后续下跌", ("evidence:a",), AgentId.A02),
    ]
    assert evidence_disagreement(opposite)
    unrelated = [
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:a",), AgentId.A01),
        EvidenceClaim("BBB 突破", "后续下跌", ("evidence:b",), AgentId.A02),
    ]
    assert not evidence_disagreement(unrelated)

    claims = [
        EvidenceClaim("AAA 突破", "后续上涨", ("evidence:a",), AgentId.A01, round=1),
        EvidenceClaim("AAA 突破", "后续下跌", ("evidence:b",), AgentId.A02, round=1),
        EvidenceClaim(
            "AAA 突破", "后续上涨", ("evidence:a", "evidence:c"), AgentId.A01, round=2
        ),
        EvidenceClaim(
            "AAA 突破", "后续下跌", ("evidence:b", "evidence:d"), AgentId.A02, round=2
        ),
    ]
    database = work_tmp / "discussion.sqlite3"
    result = bounded_discussion(
        database,
        "AAA 放量突破是否延续",
        "决定是否进入假设阶段",
        "记录结论或保留分歧",
        claims,
        PARTICIPANTS,
    )
    assert result.opened and result.session_id is not None
    assert result.rounds == 2
    assert result.status == "CONCLUDED"
    assert result.reason == "ROUND_LIMIT"
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT max_rounds,round_no,status FROM m04_discussion_sessions"
        ).fetchone()
    assert row == (2, 2, "CONCLUDED")
    assert not evidence_disagreement(
        [claims[0], EvidenceClaim("AAA 突破", "后续上涨", ("evidence:a",), AgentId.A02)]
    )
    with pytest.raises(HypothesisContractRejected) as excinfo:
        EvidenceClaim("t", "上涨", ("e",), AgentId.A01, round=3)
    assert excinfo.value.code == "DISCUSSION_ROUND_LIMIT"


# -- persistent lineage --------------------------------------------------------


def _digest(payload) -> str:
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")
    return sha256(canonical).hexdigest()


_LINEAGE_PAYLOADS = (
    (
        LineageStage.TOPIC_SELECTION,
        {
            "decision_id": "DEC-1",
            "opportunity_id": "OPP-1",
            "selected_ref": "cand:B",
        },
    ),
    (
        LineageStage.HYPOTHESIS,
        {"hypothesis_id": "HYP-1", "hypothesis_key": "a" * 64},
    ),
    (
        LineageStage.PROTOCOL,
        {
            "protocol_id": "PROTO-1",
            "hypothesis_id": "HYP-1",
            "trial_cap": 3,
            "cost_ref": "cost:v1",
        },
    ),
    (
        LineageStage.STRATEGY_PARAMS,
        {
            "strategy_id": "STRAT-1",
            "protocol_id": "PROTO-1",
            "parameter_space": {"lookback": 20},
        },
    ),
    (
        LineageStage.RESULT,
        {
            "attempt_id": "ATT-1",
            "strategy_id": "STRAT-1",
            "terminal_reason": "COMPLETED",
            "ledger_ref": "L1",
        },
    ),
)


def _record_all_lineage(database, *, hypothesis_id: str = "HYP-1"):
    records = []
    for stage, payload in _LINEAGE_PAYLOADS:
        payload = dict(payload)
        if "hypothesis_id" in payload:
            payload["hypothesis_id"] = hypothesis_id
        digest = _digest(payload)
        if stage is LineageStage.RESULT:
            digest = "sha256:" + digest
        records.append(
            record_lineage(
                database,
                hypothesis_id=hypothesis_id,
                decision_id="DEC-1",
                opportunity_id="OPP-1",
                stage=stage,
                payload_digest=digest,
                payload=payload,
            )
        )
    return records


def _record_stage(
    database,
    stage,
    payload,
    *,
    hypothesis_id="HYP-1",
    decision_id="DEC-1",
    opportunity_id="OPP-1",
):
    return record_lineage(
        database,
        hypothesis_id=hypothesis_id,
        decision_id=decision_id,
        opportunity_id=opportunity_id,
        stage=stage,
        payload_digest=_digest(payload),
        payload=payload,
    )


def test_v33_t13_lineage_five_stage_roundtrip_rejects_tampering_and_duplicate(work_tmp):
    database = work_tmp / "lineage.sqlite3"
    assert load_lineage(database, "HYP-1") == ()

    recorded = _record_all_lineage(database)
    loaded = load_lineage(database, "HYP-1")
    assert len(loaded) == 5
    assert [record.stage for record in loaded] == [
        stage.value for stage, _ in _LINEAGE_PAYLOADS
    ]
    assert [record.payload for record in loaded] == [
        payload for _, payload in _LINEAGE_PAYLOADS
    ]
    assert [record.payload_digest for record in loaded] == [
        record.payload_digest for record in recorded
    ]
    assert all(
        record.hypothesis_id == "HYP-1"
        and record.decision_id == "DEC-1"
        and record.opportunity_id == "OPP-1"
        for record in loaded
    )
    assert all(record.created_at.tzinfo is not None for record in loaded)
    assert [record.created_at for record in loaded] == sorted(
        record.created_at for record in loaded
    )
    assert loaded[0].payload["decision_id"] == "DEC-1"
    assert loaded[0].payload["opportunity_id"] == "OPP-1"
    assert loaded[2].payload["hypothesis_id"] == "HYP-1"
    assert loaded[2].payload["protocol_id"] == loaded[3].payload["protocol_id"] == "PROTO-1"
    assert loaded[3].payload["strategy_id"] == loaded[4].payload["strategy_id"] == "STRAT-1"
    assert loaded[4].payload["ledger_ref"] == "L1"

    duplicate_payload = _LINEAGE_PAYLOADS[0][1]
    with pytest.raises(LineageConflict):
        record_lineage(
            database,
            hypothesis_id="HYP-1",
            decision_id="DEC-2",
            opportunity_id="OPP-1",
            stage=LineageStage.TOPIC_SELECTION,
            payload_digest=_digest(duplicate_payload),
            payload=duplicate_payload,
        )
    protocol_payload = _LINEAGE_PAYLOADS[2][1]
    _rejects(
        "DIGEST_MISMATCH",
        lambda: record_lineage(
            database,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.PROTOCOL,
            payload_digest="0" * 64,
            payload=protocol_payload,
        ),
    )
    _rejects(
        "INVALID_STAGE",
        lambda: record_lineage(
            database,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage="UNKNOWN_STAGE",
            payload_digest=_digest(protocol_payload),
            payload=protocol_payload,
        ),
    )

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE m04_hypothesis_lineage SET payload=? WHERE stage='PROTOCOL'",
            ('{"trial_cap":99}',),
        )
    with pytest.raises(LineageTampered):
        load_lineage(database, "HYP-1")

    digest_db = work_tmp / "lineage-digest.sqlite3"
    _record_all_lineage(digest_db, hypothesis_id="HYP-2")
    with sqlite3.connect(digest_db) as conn:
        conn.execute(
            "UPDATE m04_hypothesis_lineage SET payload_digest=? WHERE stage='STRATEGY_PARAMS'",
            ("0" * 64,),
        )
    with pytest.raises(LineageTampered):
        load_lineage(digest_db, "HYP-2")

    reorder_db = work_tmp / "lineage-reorder.sqlite3"
    _record_all_lineage(reorder_db, hypothesis_id="HYP-3")
    with sqlite3.connect(reorder_db) as conn:
        conn.execute("DELETE FROM m04_hypothesis_lineage WHERE stage='PROTOCOL'")
    with pytest.raises(LineageTampered):
        load_lineage(reorder_db, "HYP-3")


def test_v33_t13_lineage_rejects_missing_ids_bad_stage_order_and_missing_payload(work_tmp):
    order_db = work_tmp / "lineage-order.sqlite3"
    topic_payload = _LINEAGE_PAYLOADS[0][1]
    hypothesis_payload = _LINEAGE_PAYLOADS[1][1]
    protocol_payload = _LINEAGE_PAYLOADS[2][1]
    strategy_payload = _LINEAGE_PAYLOADS[3][1]
    result_payload = _LINEAGE_PAYLOADS[4][1]

    _rejects(
        "STAGE_ORDER_INVALID",
        lambda: record_lineage(
            order_db,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.HYPOTHESIS,
            payload_digest=_digest(hypothesis_payload),
            payload=hypothesis_payload,
        ),
    )
    record_lineage(
        order_db,
        hypothesis_id="HYP-1",
        decision_id="DEC-1",
        opportunity_id="OPP-1",
        stage=LineageStage.TOPIC_SELECTION,
        payload_digest=_digest(topic_payload),
        payload=topic_payload,
    )
    _rejects(
        "STAGE_ORDER_INVALID",
        lambda: record_lineage(
            order_db,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.PROTOCOL,
            payload_digest=_digest(protocol_payload),
            payload=protocol_payload,
        ),
    )
    record_lineage(
        order_db,
        hypothesis_id="HYP-1",
        decision_id="DEC-1",
        opportunity_id="OPP-1",
        stage=LineageStage.HYPOTHESIS,
        payload_digest=_digest(hypothesis_payload),
        payload=hypothesis_payload,
    )
    with pytest.raises(LineageConflict):
        record_lineage(
            order_db,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.HYPOTHESIS,
            payload_digest=_digest(hypothesis_payload),
            payload=hypothesis_payload,
        )
    _rejects(
        "STAGE_ORDER_INVALID",
        lambda: record_lineage(
            order_db,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.STRATEGY_PARAMS,
            payload_digest=_digest(strategy_payload),
            payload=strategy_payload,
        ),
    )
    record_lineage(
        order_db,
        hypothesis_id="HYP-1",
        decision_id="DEC-1",
        opportunity_id="OPP-1",
        stage=LineageStage.PROTOCOL,
        payload_digest=_digest(protocol_payload),
        payload=protocol_payload,
    )
    _rejects(
        "STAGE_ORDER_INVALID",
        lambda: record_lineage(
            order_db,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.RESULT,
            payload_digest=_digest(result_payload),
            payload=result_payload,
        ),
    )
    record_lineage(
        order_db,
        hypothesis_id="HYP-1",
        decision_id="DEC-1",
        opportunity_id="OPP-1",
        stage=LineageStage.STRATEGY_PARAMS,
        payload_digest=_digest(strategy_payload),
        payload=strategy_payload,
    )

    missing_db = work_tmp / "lineage-missing.sqlite3"
    valid = {
        "hypothesis_id": "HYP-1",
        "decision_id": "DEC-1",
        "opportunity_id": "OPP-1",
        "stage": LineageStage.TOPIC_SELECTION,
        "payload_digest": _digest(topic_payload),
        "payload": topic_payload,
    }
    for field in ("hypothesis_id", "decision_id", "opportunity_id"):
        kwargs = {**valid, field: "   "}
        _rejects(
            "INVALID_FIELD",
            lambda kwargs=kwargs: record_lineage(missing_db, **kwargs),
        )
    with pytest.raises(TypeError):
        record_lineage(
            missing_db,
            hypothesis_id="HYP-1",
            opportunity_id="OPP-1",
            stage=LineageStage.TOPIC_SELECTION,
            payload_digest=_digest(topic_payload),
            payload=topic_payload,
        )  # type: ignore[call-arg]

    payload_db = work_tmp / "lineage-payload.sqlite3"
    for missing_payload in (None, {}, "not-an-object"):
        _rejects(
            "INVALID_PAYLOAD",
            lambda missing_payload=missing_payload: record_lineage(
                payload_db,
                hypothesis_id="HYP-1",
                decision_id="DEC-1",
                opportunity_id="OPP-1",
                stage=LineageStage.TOPIC_SELECTION,
                payload_digest=_digest(missing_payload),
                payload=missing_payload,
            ),
        )
    with pytest.raises(TypeError):
        record_lineage(
            payload_db,
            hypothesis_id="HYP-1",
            decision_id="DEC-1",
            opportunity_id="OPP-1",
            stage=LineageStage.TOPIC_SELECTION,
            payload_digest=_digest(topic_payload),
        )  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("stage", "missing_field"),
    [
        (LineageStage.TOPIC_SELECTION, "decision_id"),
        (LineageStage.TOPIC_SELECTION, "opportunity_id"),
        (LineageStage.TOPIC_SELECTION, "selected_ref"),
        (LineageStage.HYPOTHESIS, "hypothesis_id"),
        (LineageStage.HYPOTHESIS, "hypothesis_key"),
        (LineageStage.PROTOCOL, "protocol_id"),
        (LineageStage.PROTOCOL, "hypothesis_id"),
        (LineageStage.PROTOCOL, "trial_cap"),
        (LineageStage.PROTOCOL, "cost_ref"),
        (LineageStage.STRATEGY_PARAMS, "strategy_id"),
        (LineageStage.STRATEGY_PARAMS, "protocol_id"),
        (LineageStage.STRATEGY_PARAMS, "parameter_space"),
        (LineageStage.RESULT, "attempt_id"),
        (LineageStage.RESULT, "strategy_id"),
        (LineageStage.RESULT, "terminal_reason"),
        (LineageStage.RESULT, "ledger_ref"),
    ],
)
def test_v33_t13_lineage_rejects_missing_stage_payload_fields(
    work_tmp, stage, missing_field
):
    database = work_tmp / f"missing-{stage.value}-{missing_field}.sqlite3"
    index = [candidate for candidate, _ in _LINEAGE_PAYLOADS].index(stage)
    for prior_stage, prior_payload in _LINEAGE_PAYLOADS[:index]:
        _record_stage(database, prior_stage, prior_payload)
    malformed = {
        key: value
        for key, value in _LINEAGE_PAYLOADS[index][1].items()
        if key != missing_field
    }
    _rejects(
        "INVALID_PAYLOAD",
        lambda: _record_stage(database, stage, malformed),
    )


def test_v33_t13_lineage_rejects_wrapped_instead_of_flat_payload(work_tmp):
    database = work_tmp / "lineage-wrapped.sqlite3"
    stage, payload = _LINEAGE_PAYLOADS[0]
    _rejects(
        "INVALID_PAYLOAD",
        lambda: _record_stage(
            database,
            stage,
            {"stage": stage.value, "payload": payload},
        ),
    )


def test_v33_t13_lineage_rejects_cross_stage_link_mismatch(work_tmp):
    database = work_tmp / "lineage-link.sqlite3"
    topic_payload = _LINEAGE_PAYLOADS[0][1]
    hypothesis_payload = _LINEAGE_PAYLOADS[1][1]
    protocol_payload = _LINEAGE_PAYLOADS[2][1]
    strategy_payload = _LINEAGE_PAYLOADS[3][1]
    result_payload = _LINEAGE_PAYLOADS[4][1]

    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.TOPIC_SELECTION,
            {**topic_payload, "opportunity_id": "OPP-2"},
        ),
    )
    _record_stage(database, LineageStage.TOPIC_SELECTION, topic_payload)
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.HYPOTHESIS,
            hypothesis_payload,
            decision_id="DEC-2",
        ),
    )
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.HYPOTHESIS,
            hypothesis_payload,
            opportunity_id="OPP-2",
        ),
    )
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.HYPOTHESIS,
            {**hypothesis_payload, "hypothesis_id": "HYP-2"},
        ),
    )
    _record_stage(database, LineageStage.HYPOTHESIS, hypothesis_payload)
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.PROTOCOL,
            {**protocol_payload, "hypothesis_id": "HYP-2"},
        ),
    )
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.PROTOCOL,
            protocol_payload,
            decision_id="DEC-2",
        ),
    )
    _record_stage(database, LineageStage.PROTOCOL, protocol_payload)
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.STRATEGY_PARAMS,
            {**strategy_payload, "protocol_id": "PROTO-2"},
        ),
    )
    _record_stage(database, LineageStage.STRATEGY_PARAMS, strategy_payload)
    _rejects(
        "LINEAGE_LINK_MISMATCH",
        lambda: _record_stage(
            database,
            LineageStage.RESULT,
            {**result_payload, "strategy_id": "STRAT-2"},
        ),
    )
    _record_stage(database, LineageStage.RESULT, result_payload)


@pytest.mark.parametrize(
    ("column", "value"),
    [("decision_id", "DEC-2"), ("opportunity_id", "OPP-2")],
)
def test_v33_t13_lineage_load_rejects_row_link_mismatch(work_tmp, column, value):
    database = work_tmp / f"lineage-load-{column}.sqlite3"
    _record_all_lineage(database)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            f"UPDATE m04_hypothesis_lineage SET {column}=? WHERE stage='HYPOTHESIS'",
            (value,),
        )
        conn.commit()
    with pytest.raises(LineageTampered) as excinfo:
        load_lineage(database, "HYP-1")
    assert excinfo.value.code == "LINEAGE_LINK_MISMATCH"


@pytest.mark.parametrize(
    ("stage", "changes"),
    [
        (LineageStage.TOPIC_SELECTION, {"decision_id": "DEC-2"}),
        (LineageStage.PROTOCOL, {"hypothesis_id": "HYP-2"}),
        (LineageStage.STRATEGY_PARAMS, {"protocol_id": "PROTO-2"}),
        (LineageStage.RESULT, {"strategy_id": "STRAT-2"}),
    ],
)
def test_v33_t13_lineage_load_rejects_payload_link_mismatch(
    work_tmp, stage, changes
):
    database = work_tmp / f"lineage-load-payload-{stage.value}.sqlite3"
    _record_all_lineage(database)
    original = next(
        payload for candidate, payload in _LINEAGE_PAYLOADS if candidate is stage
    )
    tampered = {**original, **changes}
    body = json.dumps(
        tampered, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            "UPDATE m04_hypothesis_lineage SET payload=?, payload_digest=? "
            "WHERE stage=?",
            (body, _digest(tampered), stage.value),
        )
        conn.commit()
    with pytest.raises(LineageTampered) as excinfo:
        load_lineage(database, "HYP-1")
    assert excinfo.value.code == "LINEAGE_LINK_MISMATCH"


def test_v33_t13_lineage_load_rejects_tampered_missing_payload_fields(work_tmp):
    database = work_tmp / "lineage-load-missing.sqlite3"
    _record_all_lineage(database)
    tampered = {"hypothesis_id": "HYP-1"}
    body = json.dumps(
        tampered, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            "UPDATE m04_hypothesis_lineage SET payload=?, payload_digest=? "
            "WHERE stage='HYPOTHESIS'",
            (body, _digest(tampered)),
        )
        conn.commit()
    with pytest.raises(LineageTampered) as excinfo:
        load_lineage(database, "HYP-1")
    assert excinfo.value.code == "INVALID_PAYLOAD"


def test_v33_t13_lineage_load_closes_database_handle_for_directory_cleanup(work_tmp):
    with tempfile.TemporaryDirectory(dir=work_tmp) as temporary:
        database = Path(temporary) / "lineage.sqlite3"
        _record_all_lineage(database)
        assert len(load_lineage(database, "HYP-1")) == 5

    with tempfile.TemporaryDirectory(dir=work_tmp) as temporary:
        database = Path(temporary) / "lineage.sqlite3"
        _record_all_lineage(database)
        protocol_payload = _LINEAGE_PAYLOADS[2][1]
        tampered = {**protocol_payload, "protocol_id": "PROTO-2"}
        body = json.dumps(
            tampered, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        )
        with closing(sqlite3.connect(database)) as conn:
            conn.execute(
                "UPDATE m04_hypothesis_lineage SET payload=?, payload_digest=? "
                "WHERE stage='PROTOCOL'",
                (body, _digest(tampered)),
            )
            conn.commit()
        with pytest.raises(LineageTampered) as excinfo:
            load_lineage(database, "HYP-1")
        assert excinfo.value.code == "LINEAGE_LINK_MISMATCH"
