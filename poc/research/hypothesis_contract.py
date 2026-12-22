"""Versioned opportunity, research-decision and hypothesis contracts (T13, §6.1).

Deterministic local contract only: it validates and links research structures, ranks
opportunities, bounds evidence-triggered discussion and records append-only lineage.
It never calls a model, executes a strategy, grants a permission or runs a backtest.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any

from poc.research.provisional_evaluation_defaults import DEFAULT_STRATEGY_THRESHOLDS
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.discussion import SyntheticDiscussion


class HypothesisContractRejected(ValueError):
    """A T13 structure is malformed, out of scope or violates a contract rule."""

    def __init__(self, message: str, *, code: str = "INVALID_CONTRACT") -> None:
        super().__init__(message)
        self.code = code


class LineageRejected(HypothesisContractRejected):
    """Lineage input cannot be recorded or loaded."""


class LineageConflict(LineageRejected):
    """The requested lineage conflicts with an existing registration."""

    def __init__(
        self, message: str, *, code: str = "INVALID_CONTRACT", prior_execution_id: str | None = None
    ) -> None:
        super().__init__(message, code=code)
        self.prior_execution_id = prior_execution_id


class LineageTampered(LineageRejected):
    """Stored lineage payload or digest does not match its recorded digest."""


def _fail(code: str, message: str) -> None:
    raise HypothesisContractRejected(message, code=code)


def _reject_constant(value: str) -> None:
    _fail("INVALID_JSON", "non-finite JSON number")


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict:
    body: dict = {}
    for key, value in pairs:
        if key in body:
            _fail("DUPLICATE_KEY", "duplicate JSON field")
        body[key] = value
    return body


def _load_mapping(raw: object, label: str) -> dict:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            body = json.loads(
                raw, object_pairs_hook=_unique_fields, parse_constant=_reject_constant
            )
        except HypothesisContractRejected:
            raise
        except (ValueError, TypeError, RecursionError):
            _fail("INVALID_JSON", f"{label} is not valid JSON")
        if isinstance(body, dict):
            return body
    _fail("INVALID_CONTRACT", f"{label} must be a JSON object")
    raise AssertionError("unreachable")


def _exact_fields(body: Mapping, names: set[str], label: str) -> None:
    if set(body) != names:
        _fail("UNKNOWN_OR_MISSING_FIELD", f"{label} must contain exactly the declared fields")


def _text(value: object, label: str, *, maximum: int = 2000) -> str:
    if not isinstance(value, str):
        _fail("INVALID_FIELD", f"{label} must be a string")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > maximum:
        _fail("INVALID_FIELD", f"{label} must be non-empty text")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        _fail("INVALID_FIELD", f"{label} must not contain control characters")
    return cleaned


def _ref(value: object, label: str) -> str:
    cleaned = _text(value, label, maximum=256)
    if any(ch.isspace() for ch in cleaned):
        _fail("INVALID_REF", f"{label} must not contain whitespace")
    return cleaned


def _refs(value: object, label: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, (tuple, list)):
        _fail("INVALID_REF", f"{label} must be a list of references")
    items = tuple(_ref(item, label) for item in value)
    if not items and not allow_empty:
        _fail("EMPTY_REFS", f"{label} must not be empty")
    if len(set(items)) != len(items):
        _fail("DUPLICATE_REF", f"{label} must not repeat a reference")
    return items


def _aware(value: object, label: str) -> datetime:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.strip())
        except ValueError:
            _fail("INVALID_TIME", f"{label} must be an ISO-8601 timestamp")
            raise AssertionError("unreachable")
    else:
        _fail("INVALID_TIME", f"{label} must be a timezone-aware datetime")
        raise AssertionError("unreachable")  # noqa: TRY004 - contract error code
    if moment.tzinfo is None or moment.utcoffset() is None:
        _fail("INVALID_TIME", f"{label} must be timezone-aware")
    return moment


def _number(value: object, label: str, *, allow_none: bool = False) -> float | None:
    if value is None:
        if allow_none:
            return None
        _fail("INVALID_NUMBER", f"{label} is required")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail("INVALID_NUMBER", f"{label} must be a finite non-negative number")
    try:
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        _fail("INVALID_NUMBER", f"{label} must be a finite non-negative number")
        raise AssertionError("unreachable")
    if not math.isfinite(number) or number < 0:
        _fail("INVALID_NUMBER", f"{label} must be a finite non-negative number")
    return number


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("ascii")
    except (TypeError, ValueError, RecursionError):
        _fail("INVALID_PAYLOAD", "value must be finite JSON")
        raise AssertionError("unreachable")


# -- opportunities (A01/A03) ---------------------------------------------------


@dataclass(frozen=True)
class ObservedFact:
    text: str
    evidence_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", _text(self.text, "observed_facts.text"))
        refs = _refs(self.evidence_refs, "observed_facts.evidence_refs", allow_empty=True)
        if not refs:
            _fail("NO_EVIDENCE", "an observed fact requires at least one evidence reference")
        object.__setattr__(self, "evidence_refs", refs)


@dataclass(frozen=True)
class Opportunity:
    opportunity_id: str
    market: str
    pool_ref: str
    candidate_refs: tuple[str, ...]
    as_of: datetime
    period: str
    feature_refs: tuple[str, ...]
    observed_facts: tuple[ObservedFact, ...]
    regime: str
    quality_flags: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "opportunity_id", _text(self.opportunity_id, "opportunity_id", maximum=256)
        )
        object.__setattr__(self, "market", _text(self.market, "market", maximum=32))
        if self.market not in ("STOCK", "FUTURES"):
            _fail("INVALID_MARKET", "market must be STOCK or FUTURES")
        object.__setattr__(self, "pool_ref", _ref(self.pool_ref, "pool_ref"))
        object.__setattr__(self, "candidate_refs", _refs(self.candidate_refs, "candidate_refs"))
        object.__setattr__(self, "as_of", _aware(self.as_of, "as_of"))
        object.__setattr__(self, "period", _text(self.period, "period", maximum=16))
        if self.period != "1d":
            _fail("INVALID_PERIOD", "only the 1d research period is currently supported")
        object.__setattr__(
            self, "feature_refs", _refs(self.feature_refs, "feature_refs", allow_empty=True)
        )
        if not isinstance(self.observed_facts, (tuple, list)) or not self.observed_facts:
            _fail("NO_EVIDENCE", "observed_facts must contain at least one evidence-backed fact")
        facts = tuple(self.observed_facts)
        if any(not isinstance(fact, ObservedFact) for fact in facts):
            _fail("NO_EVIDENCE", "observed_facts items must be ObservedFact")
        texts = [fact.text for fact in facts]
        if len(set(texts)) != len(texts):
            _fail("DUPLICATE_FACT", "observed_facts must not repeat a fact")
        object.__setattr__(self, "observed_facts", facts)
        object.__setattr__(self, "regime", _text(self.regime, "regime", maximum=256))
        object.__setattr__(
            self, "quality_flags", _refs(self.quality_flags, "quality_flags", allow_empty=True)
        )


def _allowed_refs(value: object) -> set[str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (set, frozenset, tuple, list)):
        _fail("INVALID_ALLOWED_REFS", "allowed_refs must be a collection of reference strings")
    return {_ref(item, "allowed_refs") for item in value}


def validate_opportunity(
    opportunity: object, *, allowed_refs: object, decision_time: object
) -> Opportunity:
    if not isinstance(opportunity, Opportunity):
        _fail("INVALID_OPPORTUNITY", "opportunity must be an Opportunity")
    allowed = _allowed_refs(allowed_refs)
    decision = _aware(decision_time, "decision_time")
    if opportunity.as_of > decision:
        _fail("FUTURE_VISIBLE", "opportunity as_of is later than the decision time")
    refs = {opportunity.pool_ref, *opportunity.candidate_refs, *opportunity.feature_refs}
    for fact in opportunity.observed_facts:
        refs.update(fact.evidence_refs)
    if not refs <= allowed:
        _fail("REFERENCE_NOT_ALLOWED", "opportunity references are not in allowed_refs")
    return opportunity


def opportunity_from_raw(
    raw: object, *, allowed_refs: object, decision_time: object
) -> Opportunity:
    body = _load_mapping(raw, "opportunity")
    _exact_fields(
        body,
        {
            "opportunity_id",
            "market",
            "pool_ref",
            "candidate_refs",
            "as_of",
            "period",
            "feature_refs",
            "observed_facts",
            "regime",
            "quality_flags",
        },
        "opportunity",
    )
    raw_facts = body["observed_facts"]
    if not isinstance(raw_facts, list) or not raw_facts:
        _fail("NO_EVIDENCE", "observed_facts must be a non-empty list")
    facts: list[ObservedFact] = []
    for item in raw_facts:
        if not isinstance(item, Mapping):
            _fail("NO_EVIDENCE", "observed fact must be an object")
        _exact_fields(item, {"text", "evidence_refs"}, "observed_fact")
        refs = _refs(item["evidence_refs"], "observed_facts.evidence_refs", allow_empty=True)
        if not refs:
            _fail("NO_EVIDENCE", "an observed fact requires at least one evidence reference")
        facts.append(ObservedFact(_text(item["text"], "observed_facts.text"), refs))
    opportunity = Opportunity(
        opportunity_id=body["opportunity_id"],
        market=body["market"],
        pool_ref=body["pool_ref"],
        candidate_refs=_refs(body["candidate_refs"], "candidate_refs"),
        as_of=_aware(body["as_of"], "as_of"),
        period=body["period"],
        feature_refs=_refs(body["feature_refs"], "feature_refs", allow_empty=True),
        observed_facts=tuple(facts),
        regime=body["regime"],
        quality_flags=_refs(body["quality_flags"], "quality_flags", allow_empty=True),
    )
    return validate_opportunity(opportunity, allowed_refs=allowed_refs, decision_time=decision_time)


@dataclass(frozen=True)
class AvailabilityResult:
    accepted: bool
    reason_codes: tuple[str, ...]


def assess_availability(
    opportunity: object, *, allowed_refs: object, decision_time: object
) -> AvailabilityResult:
    """A03 availability gate: rejects unauthorized references and future visibility."""
    try:
        validate_opportunity(opportunity, allowed_refs=allowed_refs, decision_time=decision_time)
    except HypothesisContractRejected as exc:
        return AvailabilityResult(False, (exc.code,))
    return AvailabilityResult(True, ())


# -- research decisions (A00) --------------------------------------------------

REJECTION_CODES = (
    "LOWER_TESTABILITY",
    "HIGHER_COST",
    "HIGHER_VOLATILITY",
    "STALE_EVIDENCE",
    "REDUNDANT_EVIDENCE",
    "LOWER_NOVELTY",
    "OUT_OF_SCOPE",
    "NO_EVIDENCE",
)
DECISION_ACTIONS = (
    "NEW_TOPIC",
    "REVISE",
    "REPLICATE",
    "CHANGE_METHOD",
    "WAIT_NEW_DATA",
    "NO_OP",
    "PAUSE",
    "STOP",
)
_SELECTING_ACTIONS = frozenset({"NEW_TOPIC", "REVISE", "REPLICATE", "CHANGE_METHOD"})


@dataclass(frozen=True)
class ResourceLimits:
    """Host-supplied resource ceiling for a research decision; never read from model raw."""

    max_cost_ceiling: float
    max_alternatives: int
    max_memory_refs: int

    def __post_init__(self) -> None:
        cost = _number(self.max_cost_ceiling, "max_cost_ceiling")
        assert cost is not None
        object.__setattr__(self, "max_cost_ceiling", cost)
        for name in ("max_alternatives", "max_memory_refs"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                _fail("INVALID_RESOURCE_LIMIT", f"{name} must be a non-negative integer")


@dataclass(frozen=True)
class RejectionReason:
    code: str
    detail: str

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or self.code not in REJECTION_CODES:
            _fail("INVALID_REJECTION_CODE", "rejection code is not an allowed structural reason")
        object.__setattr__(
            self, "detail", _text(self.detail, "rejected_reasons.detail", maximum=500)
        )


def _rejection(value: object) -> RejectionReason:
    if isinstance(value, RejectionReason):
        return value
    if isinstance(value, Mapping):
        _exact_fields(value, {"code", "detail"}, "rejection reason")
        return RejectionReason(value["code"], value["detail"])
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return RejectionReason(value[0], value[1])
    _fail("INVALID_REJECTION", "rejected reason must carry code and detail")
    raise AssertionError("unreachable")


@dataclass(frozen=True)
class ResearchDecision:
    decision_id: str
    action: str
    selected_ref: str | None
    alternatives: tuple[str, ...]
    rejected_reasons: Mapping[str, RejectionReason]
    memory_refs: tuple[str, ...]
    expected_information: float
    cost_ceiling: float
    change_from_parent: str | None
    resource_limits: ResourceLimits

    def __post_init__(self) -> None:
        object.__setattr__(self, "decision_id", _text(self.decision_id, "decision_id", maximum=256))
        if not isinstance(self.action, str) or self.action not in DECISION_ACTIONS:
            _fail("INVALID_ACTION", "research action is not allowed")
        alternatives = _refs(self.alternatives, "alternatives", allow_empty=True)
        object.__setattr__(self, "alternatives", alternatives)
        selected = self.selected_ref
        if selected is not None:
            selected = _ref(selected, "selected_ref")
            if selected not in alternatives:
                _fail("UNKNOWN_SELECTION_REF", "selected_ref must be one of the alternatives")
        if self.action in _SELECTING_ACTIONS and selected is None:
            _fail("SELECTED_REF_REQUIRED", "a selecting action requires an explicit selected_ref")
        if selected is None and not alternatives and self.action in _SELECTING_ACTIONS:
            _fail("EMPTY_CANDIDATES", "a selecting action requires at least one candidate")
        object.__setattr__(self, "selected_ref", selected)
        if not isinstance(self.rejected_reasons, Mapping):
            _fail("INVALID_REJECTION", "rejected_reasons must be a mapping")
        rejected: dict[str, RejectionReason] = {}
        for key, value in self.rejected_reasons.items():
            ref = _ref(key, "rejected_reasons key")
            rejected[ref] = _rejection(value)
        if not set(rejected) <= set(alternatives):
            _fail("REJECTION_UNKNOWN_REF", "rejected_reasons references an unknown candidate")
        if selected is not None and selected in rejected:
            _fail("SELECTED_CANNOT_BE_REJECTED", "the selected candidate cannot be rejected")
        missing = set(alternatives) - {selected} - set(rejected)
        if missing:
            _fail(
                "MISSING_REJECTION_REASON",
                "every non-selected alternative needs an explicit rejection reason",
            )
        object.__setattr__(self, "rejected_reasons", MappingProxyType(rejected))
        memory_refs = _refs(self.memory_refs, "memory_refs", allow_empty=True)
        object.__setattr__(self, "memory_refs", memory_refs)
        information = _number(self.expected_information, "expected_information")
        ceiling = _number(self.cost_ceiling, "cost_ceiling")
        assert information is not None and ceiling is not None
        object.__setattr__(self, "expected_information", information)
        object.__setattr__(self, "cost_ceiling", ceiling)
        if self.change_from_parent is not None:
            object.__setattr__(
                self,
                "change_from_parent",
                _text(self.change_from_parent, "change_from_parent", maximum=500),
            )
        if not isinstance(self.resource_limits, ResourceLimits):
            _fail("INVALID_RESOURCE_LIMITS", "resource_limits must be host ResourceLimits")
        limits = self.resource_limits
        if (
            ceiling > limits.max_cost_ceiling
            or len(alternatives) > limits.max_alternatives
            or len(memory_refs) > limits.max_memory_refs
        ):
            _fail("RESOURCE_LIMIT_EXCEEDED", "research decision exceeds host resource limits")


def research_decision_from_raw(
    raw: object, *, allowed_refs: object, resource_limits: ResourceLimits
) -> ResearchDecision:
    body = _load_mapping(raw, "research decision")
    _exact_fields(
        body,
        {
            "decision_id",
            "action",
            "selected_ref",
            "alternatives",
            "rejected_reasons",
            "memory_refs",
            "expected_information",
            "cost_ceiling",
            "change_from_parent",
        },
        "research decision",
    )
    if not isinstance(body["rejected_reasons"], Mapping):
        _fail("INVALID_REJECTION", "rejected_reasons must be a mapping")
    rejected = {key: _rejection(value) for key, value in body["rejected_reasons"].items()}
    decision = ResearchDecision(
        decision_id=body["decision_id"],
        action=body["action"],
        selected_ref=body["selected_ref"],
        alternatives=_refs(body["alternatives"], "alternatives", allow_empty=True),
        rejected_reasons=rejected,
        memory_refs=_refs(body["memory_refs"], "memory_refs", allow_empty=True),
        expected_information=_number(body["expected_information"], "expected_information"),
        cost_ceiling=_number(body["cost_ceiling"], "cost_ceiling"),
        change_from_parent=body["change_from_parent"],
        resource_limits=resource_limits,
    )
    allowed = _allowed_refs(allowed_refs)
    referenced = set(decision.alternatives) | set(decision.rejected_reasons)
    referenced.update(decision.memory_refs)
    if decision.selected_ref is not None:
        referenced.add(decision.selected_ref)
    if not referenced <= allowed:
        _fail("REFERENCE_NOT_ALLOWED", "decision references are not in allowed_refs")
    return decision


def nominated_opportunities(
    raw: object,
    *,
    candidates: list[dict],
    allowed_refs: tuple[str, ...],
    pool_ref: str,
    decision_time: str,
) -> dict[str, Opportunity]:
    """Expand bounded nominations using only the host's authorized observations."""
    by_topic = {item["topic_ref"]: item for item in candidates}
    if not by_topic or len(by_topic) != len(candidates):
        _fail("INVALID_OPPORTUNITIES", "distinct host candidates are required")
    if len(by_topic) == 1:
        topic = next(iter(by_topic))
        parsed = {
            topic: opportunity_from_raw(raw, allowed_refs=allowed_refs, decision_time=decision_time)
        }
    else:
        body = _load_mapping(raw, "nominations")
        _exact_fields(body, {"opportunities"}, "nominations")
        entries = body["opportunities"]
        if not isinstance(entries, list) or len(entries) != len(candidates):
            _fail("INVALID_OPPORTUNITIES", "nominate every host topic exactly once")
        parsed = {}
        for entry in entries:
            if not isinstance(entry, dict):
                _fail("INVALID_OPPORTUNITY", "nomination must be a mapping")
            _exact_fields(entry, {"topic_ref", "evidence_ref", "feature", "fact"}, "nomination")
            topic = _ref(entry["topic_ref"], "topic_ref")
            if topic not in by_topic or topic in parsed:
                _fail("INVALID_OPPORTUNITY", "unknown or duplicate nomination")
            evidence = _ref(entry["evidence_ref"], "evidence_ref")
            detail = {
                "opportunity_id": "OPP-" + by_topic[topic]["symbol"],
                "market": "STOCK",
                "period": "1d",
                "pool_ref": pool_ref,
                "candidate_refs": [evidence],
                "as_of": decision_time,
                "feature_refs": [entry["feature"]],
                "regime": "SYNTH",
                "quality_flags": [],
                "observed_facts": [{"text": entry["fact"], "evidence_refs": [evidence]}],
            }
            parsed[topic] = opportunity_from_raw(
                detail, allowed_refs=allowed_refs, decision_time=decision_time
            )
    features = (
        set(allowed_refs)
        - {pool_ref}
        - {ref for item in candidates for ref in item["snapshot_refs"]}
    )
    for topic, opportunity in parsed.items():
        snapshots = set(by_topic[topic]["snapshot_refs"])
        if (
            opportunity.market != "STOCK"
            or opportunity.pool_ref != pool_ref
            or not set(opportunity.candidate_refs) <= snapshots
            or any(not set(fact.evidence_refs) <= snapshots for fact in opportunity.observed_facts)
            or not set(opportunity.feature_refs) <= features
            or opportunity.quality_flags
        ):
            _fail("INVALID_OPPORTUNITY", "nomination differs from its authorized evidence")
    return parsed


def validate_topic_choice(
    decision: ResearchDecision, topics: tuple[str, ...], *, parent_topic: str | None = None
) -> str | None:
    """Bind selection to a nomination. A method change retains its parent instrument."""
    selected = decision.selected_ref
    offered = set(topics)
    if not offered or len(offered) != len(topics):
        _fail("INVALID_OPPORTUNITIES", "require distinct nominations")
    if decision.action in ("NO_OP", "WAIT_NEW_DATA", "PAUSE", "STOP") and selected is None:
        topic = None
    elif (
        decision.action == "CHANGE_METHOD" and parent_topic in offered and selected != parent_topic
    ):
        if selected != "METHOD-VOLUME-FILTER":
            _fail("INVALID_METHOD", "unapproved research method")
        offered.add(selected)
        topic = parent_topic
    elif selected in offered and (
        decision.action in ("NEW_TOPIC", "REPLICATE")
        or (decision.action in ("REVISE", "CHANGE_METHOD") and selected == parent_topic)
    ):
        topic = selected
    else:
        _fail("INVALID_SELECTION", "action requires a nominated topic")
    if set(decision.alternatives) != offered:
        _fail("MISSING_ALTERNATIVE", "all offered topics must be accounted for")
    return topic


# -- hypotheses (A02) ----------------------------------------------------------

HYPOTHESIS_DIRECTIONS = ("LONG", "SHORT", "LONG_OR_FLAT")
_HYPOTHESIS_CORE = (
    "mechanism",
    "alternative",
    "domain",
    "signal_time",
    "direction",
    "holding",
    "benchmark",
    "prediction",
    "falsifier",
    "permitted_features",
    "parameter_space",
    "negative_control",
)
_NO_CONTROL = frozenset(
    {"none", "n/a", "na", "null", "无", "无对照", "without control", "no control"}
)
_NO_BENCHMARK = frozenset({"none", "n/a", "na", "null", "无"})
_NO_FALSIFIER = frozenset(
    {
        "none",
        "n/a",
        "na",
        "n.a",
        "n.a.",
        "null",
        "nil",
        "无",
        "无证伪",
        "无证伪条件",
        "无法证伪",
        "不可证伪",
        "tbd",
        "tba",
        "todo",
        "待定",
        "未定",
        "待补充",
        "待补",
        "暂无",
        "unknown",
        "未知",
        "notapplicable",
        "notfalsifiable",
        "unfalsifiable",
    }
)
_FALSIFIER_PUNCTUATION = " \t\r\n.。;；,，:：-—–_/?？!！'\"`"


def _normalised_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _squashed_text(value: str) -> str:
    return "".join(value.split()).casefold()


def _is_placeholder_falsifier(value: str) -> bool:
    squashed = _squashed_text(value)
    stripped = squashed.strip(_FALSIFIER_PUNCTUATION)
    return not stripped or squashed in _NO_FALSIFIER or stripped in _NO_FALSIFIER


@dataclass(frozen=True)
class Hypothesis:
    mechanism: str
    alternative: str
    domain: str
    signal_time: str
    direction: str
    holding: int
    benchmark: str
    prediction: str
    falsifier: str
    permitted_features: tuple[str, ...]
    parameter_space: object
    negative_control: str
    title: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "mechanism",
            "alternative",
            "domain",
            "signal_time",
            "prediction",
            "falsifier",
            "negative_control",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if _is_placeholder_falsifier(self.falsifier):
            _fail("FALSIFIER_REQUIRED", "a data-observable falsifier is required")
        benchmark = _text(self.benchmark, "benchmark", maximum=256)
        if _normalised_text(benchmark) in _NO_BENCHMARK:
            _fail("BENCHMARK_REQUIRED", "a real benchmark is required")
        object.__setattr__(self, "benchmark", benchmark)
        if _normalised_text(self.negative_control) in _NO_CONTROL:
            _fail("NEGATIVE_CONTROL_REQUIRED", "a negative control is required")
        if _normalised_text(self.mechanism) == _normalised_text(self.alternative):
            _fail("COMPETING_EXPLANATION_REQUIRED", "alternative must differ from mechanism")
        if not isinstance(self.direction, str) or self.direction not in HYPOTHESIS_DIRECTIONS:
            _fail("INVALID_DIRECTION", "direction must be LONG, SHORT or LONG_OR_FLAT")
        if type(self.holding) is not int or self.holding < 1:
            _fail("INVALID_HOLDING", "holding must be a positive number of trading days")
        object.__setattr__(
            self,
            "permitted_features",
            _refs(self.permitted_features, "permitted_features"),
        )
        _canonical_json(self.parameter_space)
        if self.title is not None:
            object.__setattr__(self, "title", _text(self.title, "title", maximum=200))


def _core_values(hypothesis: Hypothesis) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for name in _HYPOTHESIS_CORE:
        value = getattr(hypothesis, name)
        if name == "permitted_features":
            value = sorted(value)
        values[name] = value
    return values


def material_change(parent: Hypothesis, child: Hypothesis) -> bool:
    """True when at least one core field changed; a title-only re-name is not a change."""
    if not isinstance(parent, Hypothesis) or not isinstance(child, Hypothesis):
        _fail("INVALID_HYPOTHESIS", "material_change requires two Hypothesis objects")
    return _canonical_json(_core_values(parent)) != _canonical_json(_core_values(child))


def hypothesis_key(hypothesis: Hypothesis) -> str:
    """Canonical SHA-256 of the hypothesis claim; title and random ids are excluded."""
    if not isinstance(hypothesis, Hypothesis):
        _fail("INVALID_HYPOTHESIS", "hypothesis_key requires a Hypothesis")
    return sha256(_canonical_json(_core_values(hypothesis))).hexdigest()


def validate_hypothesis(
    hypothesis: object,
    *,
    allowed_refs: object,
    parent: object | None = None,
) -> Hypothesis:
    if not isinstance(hypothesis, Hypothesis):
        _fail("INVALID_HYPOTHESIS", "hypothesis must be a Hypothesis")
    if parent is not None:
        if not isinstance(parent, Hypothesis):
            _fail("INVALID_HYPOTHESIS", "parent must be a Hypothesis")
        if not material_change(parent, hypothesis):
            _fail("TITLE_ONLY_DERIVATION", "derived hypothesis changes only its title")
    allowed = _allowed_refs(allowed_refs)
    if not set(hypothesis.permitted_features) <= allowed:
        _fail("REFERENCE_NOT_ALLOWED", "permitted_features are not in allowed_refs")
    return hypothesis


def hypothesis_from_raw(
    raw: object, *, allowed_refs: object, parent: object | None = None
) -> Hypothesis:
    body = _load_mapping(raw, "hypothesis")
    required = set(_HYPOTHESIS_CORE)
    allowed = required | {"title"}
    if not required <= set(body) <= allowed:
        _fail("UNKNOWN_OR_MISSING_FIELD", "hypothesis must contain the declared fields")
    hypothesis = Hypothesis(
        mechanism=body["mechanism"],
        alternative=body["alternative"],
        domain=body["domain"],
        signal_time=body["signal_time"],
        direction=body["direction"],
        holding=body["holding"],
        benchmark=body["benchmark"],
        prediction=body["prediction"],
        falsifier=body["falsifier"],
        permitted_features=_refs(body["permitted_features"], "permitted_features"),
        parameter_space=body["parameter_space"],
        negative_control=body["negative_control"],
        title=body.get("title"),
    )
    return validate_hypothesis(hypothesis, allowed_refs=allowed_refs, parent=parent)


# -- A07 policy risk -----------------------------------------------------------


class RiskStatus(StrEnum):
    PASS = "PASS"
    REJECT = "REJECT"


@dataclass(frozen=True)
class RiskReview:
    status: RiskStatus
    reason_codes: tuple[str, ...]


_LIVE_FLAGS = frozenset({"LIVE", "LIVE_ORDERS", "REAL_ORDERS"})
_REAL_FLAGS = frozenset({"REAL", "REAL_TRANSPORT", "REAL_EXECUTION"})
_RESTRICTED_FLAGS = frozenset({"RESTRICTED", "RESTRICTED_BLIND", "BLIND"})


def assess_policy_risk(
    opportunity: object,
    *,
    allow_live_orders: object = False,
    allow_real_transport: object = False,
    restricted: object = False,
) -> RiskReview:
    """Deterministic local policy gate: live orders, real transport and blind windows fail."""
    for name, value in (
        ("allow_live_orders", allow_live_orders),
        ("allow_real_transport", allow_real_transport),
        ("restricted", restricted),
    ):
        if type(value) is not bool:
            _fail("INVALID_FIELD", f"{name} must be a boolean")
    if not isinstance(opportunity, Opportunity):
        return RiskReview(RiskStatus.REJECT, ("INVALID_OPPORTUNITY",))
    codes: list[str] = []
    if allow_live_orders:
        codes.append("LIVE_ORDERS_FORBIDDEN")
    if allow_real_transport:
        codes.append("REAL_TRANSPORT_FORBIDDEN")
    if restricted:
        codes.append("RESTRICTED_BLIND_WINDOW")
    flags = {flag.upper() for flag in opportunity.quality_flags}
    if flags & _LIVE_FLAGS:
        codes.append("LIVE_ORDERS_FORBIDDEN")
    if flags & _REAL_FLAGS:
        codes.append("REAL_TRANSPORT_FORBIDDEN")
    if flags & _RESTRICTED_FLAGS:
        codes.append("RESTRICTED_BLIND_WINDOW")
    unique = tuple(dict.fromkeys(codes))
    return RiskReview(RiskStatus.REJECT if unique else RiskStatus.PASS, unique)


def assess_stock_risk(
    *, net_return: Fraction, max_drawdown: Fraction, completed_trades: int
) -> RiskReview:
    """A07 after a sealed synthetic score. Apply per-window rules before ranking."""
    if (
        type(net_return) is not Fraction
        or type(max_drawdown) is not Fraction
        or not 0 <= max_drawdown <= 1
        or type(completed_trades) is not int
        or completed_trades < 0
    ):
        return RiskReview(RiskStatus.REJECT, ("INVALID_EVIDENCE",))
    limits = DEFAULT_STRATEGY_THRESHOLDS
    codes = []
    if max_drawdown * 100 > Fraction(limits.max_drawdown_pct):
        codes.append("DRAWDOWN_HARD_LINE")
    if completed_trades and net_return <= 0:
        codes.append("CASH_BASELINE_NOT_EXCEEDED")
    if completed_trades and net_return * 100 < Fraction(limits.min_total_return_pct):
        codes.append("RETURN_HARD_LINE")
    return RiskReview(RiskStatus.REJECT if codes else RiskStatus.PASS, tuple(codes))


# -- A00 ranking ---------------------------------------------------------------

_MISSING_SAMPLE_FLAGS = frozenset(
    {"NO_SAMPLE", "MISSING_SAMPLE", "INSUFFICIENT_SAMPLE", "LOW_SAMPLE"}
)


@dataclass(frozen=True)
class OpportunityScore:
    opportunity: Opportunity
    novelty: float
    testability: float
    cost: float | None
    expected_information: float
    sample_reason: str | None
    cost_known: bool
    flags: tuple[str, ...]
    rationale: str

    @property
    def opportunity_id(self) -> str:
        return self.opportunity.opportunity_id


@dataclass(frozen=True)
class RankedOpportunity:
    score: OpportunityScore
    rank: int
    reason: str


def score_opportunity(
    opportunity: object,
    *,
    novelty: object,
    testability: object,
    cost: object,
    expected_information: object,
    sample_reason: object = None,
) -> OpportunityScore:
    if not isinstance(opportunity, Opportunity):
        _fail("INVALID_OPPORTUNITY", "opportunity must be an Opportunity")
    novelty_value = _number(novelty, "novelty")
    testability_value = _number(testability, "testability")
    information_value = _number(expected_information, "expected_information")
    cost_value = _number(cost, "cost", allow_none=True)
    reason: str | None = None
    if sample_reason is not None:
        reason = _text(sample_reason, "sample_reason", maximum=500)
    flags = list(opportunity.quality_flags)
    rationale_parts: list[str] = []
    if cost_value is None:
        if reason is None:
            _fail("UNKNOWN_COST_REASON", "unknown cost requires an explicit sample_reason")
        flags.append("UNKNOWN_COST")
        rationale_parts.append(f"成本未知（理由：{reason}）")
    else:
        rationale_parts.append(f"成本已知：{cost_value:g}")
    if {flag.upper() for flag in flags} & _MISSING_SAMPLE_FLAGS:
        if reason is None:
            _fail("MISSING_SAMPLE_REASON", "a missing sample requires sample_reason")
        rationale_parts.append(f"样本说明：{reason}")
    assert novelty_value is not None
    assert testability_value is not None
    assert information_value is not None
    rationale = (
        f"资料新颖性={novelty_value:g}；可检验性={testability_value:g}；"
        + "；".join(rationale_parts)
        + f"；预期信息价值={information_value:g}"
    )
    return OpportunityScore(
        opportunity=opportunity,
        novelty=novelty_value,
        testability=testability_value,
        cost=cost_value,
        expected_information=information_value,
        sample_reason=reason,
        cost_known=cost_value is not None,
        flags=tuple(dict.fromkeys(flags)),
        rationale=rationale,
    )


def rank_opportunities(scores: Sequence[OpportunityScore]) -> tuple[RankedOpportunity, ...]:
    items = tuple(scores)
    if any(not isinstance(item, OpportunityScore) for item in items):
        _fail("INVALID_SCORE", "rank_opportunities requires OpportunityScore items")
    identifiers = [item.opportunity_id for item in items]
    if len(set(identifiers)) != len(identifiers):
        _fail("DUPLICATE_OPPORTUNITY", "rank_opportunities requires unique opportunity ids")
    ordered = sorted(
        items,
        key=lambda item: (
            -item.novelty,
            -item.testability,
            (1, 0.0) if item.cost is None else (0, item.cost),
            -item.expected_information,
            item.opportunity_id,
        ),
    )
    ranked: list[RankedOpportunity] = []
    for index, item in enumerate(ordered, start=1):
        ranked.append(
            RankedOpportunity(
                score=item,
                rank=index,
                reason=f"第 {index} 位：{item.rationale}",
            )
        )
    return tuple(ranked)


# -- evidence-triggered bounded discussion (A05/A06) ---------------------------


@dataclass(frozen=True)
class EvidenceClaim:
    topic: str
    conclusion: str
    evidence_refs: tuple[str, ...]
    agent_id: AgentId | None = None
    round: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "topic", _text(self.topic, "claim topic", maximum=200))
        object.__setattr__(
            self, "conclusion", _text(self.conclusion, "claim conclusion", maximum=2000)
        )
        object.__setattr__(
            self,
            "evidence_refs",
            _refs(self.evidence_refs, "claim evidence_refs", allow_empty=True),
        )
        if self.agent_id is not None and not isinstance(self.agent_id, AgentId):
            try:
                object.__setattr__(self, "agent_id", AgentId(self.agent_id))
            except ValueError:
                _fail("INVALID_AGENT", "claim agent_id must be a roster identity")
        if type(self.round) is not int or not 1 <= self.round <= 2:
            _fail("DISCUSSION_ROUND_LIMIT", "claims are limited to discussion rounds 1 and 2")


def _claim(value: object) -> EvidenceClaim:
    if isinstance(value, EvidenceClaim):
        return value
    if not isinstance(value, Mapping):
        _fail("INVALID_CLAIM", "claim must be an EvidenceClaim or mapping")
    allowed = {"topic", "conclusion", "claim", "evidence_refs", "agent_id", "round"}
    if not set(value) <= allowed:
        _fail("UNKNOWN_FIELD", "claim contains an unknown field")
    if "topic" not in value:
        _fail("INVALID_CLAIM", "claim requires topic")
    if ("conclusion" in value) == ("claim" in value):
        _fail("INVALID_CLAIM", "claim requires exactly one of conclusion or claim")
    conclusion = value.get("conclusion", value.get("claim"))
    return EvidenceClaim(
        topic=value["topic"],
        conclusion=conclusion,
        evidence_refs=_refs(
            value.get("evidence_refs", ()), "claim evidence_refs", allow_empty=True
        ),
        agent_id=value.get("agent_id"),
        round=value.get("round", 1),
    )


_POSITIVE = (
    "上涨",
    "看多",
    "看涨",
    "走强",
    "成立",
    "支持",
    "有效",
    "bullish",
    "higher",
    "increase",
    "support",
    "long",
    "positive",
    "up",
    "yes",
    "true",
)
_NEGATIVE = (
    "下跌",
    "看空",
    "看跌",
    "走弱",
    "不成立",
    "不支持",
    "反对",
    "无效",
    "bearish",
    "lower",
    "decrease",
    "oppose",
    "reject",
    "short",
    "negative",
    "down",
    "no",
    "false",
)


def _polarity(text: str) -> int:
    lowered = _normalised_text(text)
    if any(token in lowered for token in _NEGATIVE):
        return -1
    if any(token in lowered for token in _POSITIVE):
        return 1
    return 0


def _opposite(left: str, right: str) -> bool:
    if _normalised_text(left) == _normalised_text(right):
        return False
    left_polarity = _polarity(left)
    right_polarity = _polarity(right)
    return left_polarity * right_polarity == -1


def evidence_disagreement(claims: Sequence[EvidenceClaim]) -> bool:
    """True only when same-topic claims cite different evidence or opposite conclusions."""
    normalised = tuple(_claim(item) for item in claims)
    for index, left in enumerate(normalised):
        topic = _normalised_text(left.topic)
        for right in normalised[index + 1 :]:
            if _normalised_text(right.topic) != topic:
                continue
            if set(left.evidence_refs) != set(right.evidence_refs):
                return True
            if _opposite(left.conclusion, right.conclusion):
                return True
    return False


@dataclass(frozen=True)
class BoundedDiscussionResult:
    opened: bool
    session_id: str | None
    rounds: int
    status: str | None
    reason: str | None


def bounded_discussion(
    database: Path,
    topic: str,
    goal: str,
    end_condition: str,
    claims: Sequence[EvidenceClaim],
    participants: object,
    *,
    now: datetime | None = None,
) -> BoundedDiscussionResult:
    """Open a SyntheticDiscussion only on evidence disagreement, capped at two rounds."""
    normalised = tuple(_claim(item) for item in claims)
    if not evidence_disagreement(normalised):
        return BoundedDiscussionResult(False, None, 0, None, "NO_EVIDENCE_DISAGREEMENT")
    if not isinstance(participants, (frozenset, set, tuple, list)) or not participants:
        _fail("INVALID_PARTICIPANTS", "a non-empty participant collection is required")
    roster: set[AgentId] = set()
    for item in participants:
        if isinstance(item, AgentId):
            roster.add(item)
        else:
            try:
                roster.add(AgentId(item))
            except (ValueError, TypeError):
                _fail("INVALID_PARTICIPANTS", "participants must be roster identities")
    frozen = frozenset(roster)
    rounds = {claim.round for claim in normalised}
    if 2 in rounds and 1 not in rounds:
        _fail("MISSING_FIRST_ROUND", "round 2 claims require round 1 claims")
    ordered_roster = sorted(frozen)
    used_agents: dict[int, int] = {}
    for claim in normalised:
        if claim.agent_id is not None and claim.agent_id not in frozen:
            _fail("INVALID_PARTICIPANTS", "a claim agent must be a declared participant")
        per_round = used_agents.get(claim.round, 0)
        if per_round >= 8:
            _fail("DISCUSSION_ROUND_LIMIT", "at most 8 statements per discussion round")
        used_agents[claim.round] = per_round + 1
    moment = now or datetime.now(UTC)
    store = SyntheticDiscussion(Path(database))
    try:
        session = store.open_session(
            topic,
            goal,
            end_condition,
            frozen,
            max_rounds=2,
            now=moment,
        )
        session_id = session["session_id"]
        rounds_used = 0
        for round_no in (1, 2):
            bucket = [claim for claim in normalised if claim.round == round_no]
            if not bucket:
                break
            for index, claim in enumerate(bucket):
                agent = (
                    claim.agent_id
                    if claim.agent_id is not None
                    else ordered_roster[index % len(ordered_roster)]
                )
                store.statement(
                    session_id,
                    agent,
                    claim.conclusion,
                    claim.evidence_refs,
                    now=moment,
                )
            closed = store.close_round(session_id, now=moment)
            rounds_used += 1
            if str(closed["status"]) != "OPEN":
                break
        store.conclude(
            session_id,
            coordinator=AgentId.A00,
            conclusion="证据分歧已在最多两轮内记录，保留分歧并交由研究决定评审；不构成科学验收。",
            now=moment,
        )
        final = store.load(session_id)
        return BoundedDiscussionResult(
            True,
            session_id,
            rounds_used,
            str(final["status"]),
            final["block_reason"] or "BOUNDED_ROUNDS",
        )
    finally:
        store.engine.dispose()


# -- persistent research lineage ----------------------------------------------


class LineageStage(StrEnum):
    TOPIC_SELECTION = "TOPIC_SELECTION"
    HYPOTHESIS = "HYPOTHESIS"
    PROTOCOL = "PROTOCOL"
    STRATEGY_PARAMS = "STRATEGY_PARAMS"
    RESULT = "RESULT"
    STRATEGY_PARAMETERS = "STRATEGY_PARAMS"
    ACTUAL_RESULT = "RESULT"


_LINEAGE_ORDER = (
    LineageStage.TOPIC_SELECTION,
    LineageStage.HYPOTHESIS,
    LineageStage.PROTOCOL,
    LineageStage.STRATEGY_PARAMS,
    LineageStage.RESULT,
)
_LINEAGE_STAGE_VALUES = tuple(stage.value for stage in _LINEAGE_ORDER)

LINEAGE_REQUIRED_FIELDS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        LineageStage.TOPIC_SELECTION.value: (
            "decision_id",
            "opportunity_id",
            "selected_ref",
        ),
        LineageStage.HYPOTHESIS.value: ("hypothesis_id", "hypothesis_key"),
        LineageStage.PROTOCOL.value: (
            "protocol_id",
            "hypothesis_id",
            "trial_cap",
            "cost_ref",
        ),
        LineageStage.STRATEGY_PARAMS.value: (
            "strategy_id",
            "protocol_id",
            "parameter_space",
        ),
        LineageStage.RESULT.value: (
            "attempt_id",
            "strategy_id",
            "terminal_reason",
            "ledger_ref",
        ),
    }
)


@dataclass(frozen=True)
class LineageRecord:
    hypothesis_id: str
    decision_id: str
    opportunity_id: str
    stage: str
    payload_digest: str
    payload: object
    created_at: datetime
    execution_id: str | None = None


def _lineage_stage(value: object) -> LineageStage:
    if isinstance(value, LineageStage):
        return value
    if isinstance(value, str):
        try:
            return LineageStage(value)
        except ValueError:
            try:
                return LineageStage(value.upper())
            except ValueError:
                pass
    raise LineageRejected("unknown lineage stage", code="INVALID_STAGE")


def _lineage_payload(stage: LineageStage, payload: object) -> dict:
    if not isinstance(payload, Mapping) or not payload:
        raise LineageRejected(
            "lineage payload must be a non-empty JSON object", code="INVALID_PAYLOAD"
        )
    body = dict(payload)
    required = LINEAGE_REQUIRED_FIELDS[stage.value]
    missing = [name for name in required if name not in body]
    if missing:
        raise LineageRejected(
            f"{stage.value} payload missing required fields: {', '.join(missing)}",
            code="INVALID_PAYLOAD",
        )
    for name in required:
        value = body[name]
        if name == "trial_cap":
            if type(value) is not int or value < 0:
                raise LineageRejected(
                    "PROTOCOL trial_cap must be a non-negative integer",
                    code="INVALID_PAYLOAD",
                )
        elif name == "parameter_space":
            if value is None:
                raise LineageRejected(
                    "STRATEGY_PARAMS parameter_space is required",
                    code="INVALID_PAYLOAD",
                )
        elif not isinstance(value, str) or not value.strip():
            raise LineageRejected(
                f"{stage.value} {name} must be non-empty text",
                code="INVALID_PAYLOAD",
            )
    try:
        _canonical_json(body)
    except HypothesisContractRejected as exc:
        raise LineageRejected(str(exc), code=exc.code) from None
    return body


def _validate_lineage_links(records: Sequence[LineageRecord]) -> None:
    if not records:
        return
    decision_id = records[0].decision_id
    opportunity_id = records[0].opportunity_id
    payloads = {record.stage: record.payload for record in records}
    for record in records:
        if record.decision_id != decision_id or record.opportunity_id != opportunity_id:
            raise LineageRejected(
                "lineage stages must share one decision_id and opportunity_id",
                code="LINEAGE_LINK_MISMATCH",
            )
        if record.stage == LineageStage.TOPIC_SELECTION.value:
            if (
                record.payload["decision_id"] != record.decision_id
                or record.payload["opportunity_id"] != record.opportunity_id
            ):
                raise LineageRejected(
                    "TOPIC_SELECTION payload must match its decision_id and opportunity_id",
                    code="LINEAGE_LINK_MISMATCH",
                )
        elif (
            record.stage in (LineageStage.HYPOTHESIS.value, LineageStage.PROTOCOL.value)
            and record.payload["hypothesis_id"] != record.hypothesis_id
        ):
            raise LineageRejected(
                f"{record.stage} payload hypothesis_id must match the lineage",
                code="LINEAGE_LINK_MISMATCH",
            )
    hypothesis = payloads.get(LineageStage.HYPOTHESIS.value)
    protocol = payloads.get(LineageStage.PROTOCOL.value)
    if (
        hypothesis is not None
        and protocol is not None
        and hypothesis["hypothesis_id"] != protocol["hypothesis_id"]
    ):
        raise LineageRejected(
            "PROTOCOL hypothesis_id must match HYPOTHESIS",
            code="LINEAGE_LINK_MISMATCH",
        )
    strategy = payloads.get(LineageStage.STRATEGY_PARAMS.value)
    if (
        protocol is not None
        and strategy is not None
        and strategy["protocol_id"] != protocol["protocol_id"]
    ):
        raise LineageRejected(
            "STRATEGY_PARAMS protocol_id must match PROTOCOL",
            code="LINEAGE_LINK_MISMATCH",
        )
    result = payloads.get(LineageStage.RESULT.value)
    if (
        strategy is not None
        and result is not None
        and result["strategy_id"] != strategy["strategy_id"]
    ):
        raise LineageRejected(
            "RESULT strategy_id must match STRATEGY_PARAMS",
            code="LINEAGE_LINK_MISMATCH",
        )


def _parse_lineage_rows(
    rows: Sequence[Sequence[object]], *, execution_id: str | None = None
) -> tuple[LineageRecord, ...]:
    records: list[LineageRecord] = []
    for row in rows:
        stored_hypothesis, decision, opportunity, stage, digest, body, created_at = row
        for value, label in (
            (stored_hypothesis, "hypothesis_id"),
            (decision, "decision_id"),
            (opportunity, "opportunity_id"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise LineageRejected(f"stored {label} is missing", code="TAMPERED")
        try:
            parsed = json.loads(
                body, object_pairs_hook=_unique_fields, parse_constant=_reject_constant
            )
        except (ValueError, TypeError, HypothesisContractRejected):
            raise LineageRejected("stored payload is not valid JSON", code="TAMPERED") from None
        if not isinstance(parsed, dict) or not parsed:
            raise LineageRejected("stored payload is missing", code="TAMPERED")
        expected = _canonical_json(parsed)
        if expected.decode("ascii") != body:
            raise LineageRejected("stored payload is not canonical", code="TAMPERED")
        computed = sha256(expected).hexdigest()
        if computed != digest:
            raise LineageRejected("stored payload digest mismatch", code="TAMPERED")
        if not isinstance(stage, str) or stage not in _LINEAGE_STAGE_VALUES:
            raise LineageRejected("stored stage is invalid", code="TAMPERED")
        try:
            moment = datetime.fromisoformat(created_at)
        except (TypeError, ValueError):
            raise LineageRejected("stored timestamp is invalid", code="TAMPERED") from None
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise LineageRejected("stored timestamp is not timezone-aware", code="TAMPERED")
        payload = _lineage_payload(LineageStage(stage), parsed)
        records.append(
            LineageRecord(
                hypothesis_id=stored_hypothesis,
                decision_id=decision,
                opportunity_id=opportunity,
                stage=stage,
                payload_digest=digest,
                payload=payload,
                created_at=moment,
                execution_id=execution_id,
            )
        )
    if tuple(record.stage for record in records) != _LINEAGE_STAGE_VALUES[: len(records)]:
        raise LineageRejected(
            "stored lineage stages are duplicated or out of order", code="TAMPERED"
        )
    _validate_lineage_links(records)
    return tuple(records)


def _hex_digest(digest: object, label: str) -> str:
    if not isinstance(digest, str):
        raise LineageRejected(f"{label} must be a string", code="INVALID_DIGEST")
    value = digest.strip().lower().removeprefix("sha256:")
    if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
        raise LineageRejected(f"{label} must be a SHA-256 hex digest", code="INVALID_DIGEST")
    return value


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _has_legacy(conn: sqlite3.Connection, hypothesis: str) -> bool:
    return (
        _has_table(conn, "m04_hypothesis_lineage")
        and conn.execute(
            "SELECT 1 FROM m04_hypothesis_lineage WHERE hypothesis_id=? LIMIT 1", (hypothesis,)
        ).fetchone()
        is not None
    )


def _execution_owner(conn: sqlite3.Connection, execution: str) -> str | None:
    if not _has_table(conn, "m04_lineage_executions"):
        return None
    row = conn.execute(
        "SELECT hypothesis_id FROM m04_lineage_executions WHERE execution_id=?", (execution,)
    ).fetchone()
    return row[0] if row else None


def _executions(conn: sqlite3.Connection, hypothesis: str) -> list[str]:
    """Two owners suffice to detect ambiguity. The newest is the retest parent."""
    if not _has_table(conn, "m04_lineage_executions"):
        return []
    return [
        row[0]
        for row in conn.execute(
            "SELECT execution_id FROM m04_lineage_executions WHERE hypothesis_id=? "
            "ORDER BY row_id DESC LIMIT 2",
            (hypothesis,),
        )
    ]


def _read_chain(
    conn: sqlite3.Connection, hypothesis: str, execution: str | None
) -> tuple[LineageRecord, ...]:
    if execution is None:
        rows = conn.execute(
            "SELECT hypothesis_id,decision_id,opportunity_id,stage,payload_digest,payload,"
            "created_at FROM m04_hypothesis_lineage WHERE hypothesis_id=? ORDER BY row_id",
            (hypothesis,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT e.hypothesis_id,l.decision_id,l.opportunity_id,l.stage,l.payload_digest,"
            "l.payload,l.created_at FROM m04_execution_lineage l "
            "JOIN m04_lineage_executions e USING(execution_id) "
            "WHERE l.execution_id=? ORDER BY l.row_id",
            (execution,),
        ).fetchall()
        if len(rows) < 2 or rows[1][0] != hypothesis:
            raise LineageTampered("missing or misattributed lineage", code="TAMPERED")
    try:
        records = _parse_lineage_rows(rows, execution_id=execution)
    except LineageRejected as exc:
        raise LineageTampered(str(exc), code=exc.code) from None
    if execution is not None and records[1].payload["hypothesis_key"] != hypothesis:
        raise LineageTampered("execution hypothesis key mismatch", code="TAMPERED")
    return records


def _execution_conflict() -> LineageConflict:
    return LineageConflict("execution already has different content", code="EXECUTION_CONFLICT")


def _append_stage(
    conn: sqlite3.Connection,
    existing: tuple[LineageRecord, ...],
    candidate: LineageRecord,
) -> LineageRecord:
    index = _LINEAGE_STAGE_VALUES.index(candidate.stage)
    if index < len(existing):
        if candidate.execution_id is None:
            raise LineageConflict(
                "stage is already recorded for this hypothesis", code="DUPLICATE_STAGE"
            )
        stored = existing[index]
        if (
            stored.decision_id != candidate.decision_id
            or stored.opportunity_id != candidate.opportunity_id
            or stored.payload_digest != candidate.payload_digest
        ):
            raise _execution_conflict()
        return stored
    if index != len(existing):
        raise LineageRejected(
            "lineage stages must follow the canonical order: " + " -> ".join(_LINEAGE_STAGE_VALUES),
            code="STAGE_ORDER_INVALID",
        )
    _validate_lineage_links((*existing, candidate))
    if candidate.execution_id is None:
        statement = (
            "INSERT INTO m04_hypothesis_lineage(hypothesis_id,decision_id,opportunity_id,"
            "stage,payload_digest,payload,created_at) VALUES(?,?,?,?,?,?,?)"
        )
    else:
        statement = (
            "INSERT INTO m04_execution_lineage(execution_id,decision_id,opportunity_id,"
            "stage,payload_digest,payload,created_at) VALUES(?,?,?,?,?,?,?)"
        )
    conn.execute(
        statement,
        (
            candidate.execution_id or candidate.hypothesis_id,
            candidate.decision_id,
            candidate.opportunity_id,
            candidate.stage,
            candidate.payload_digest,
            _canonical_json(candidate.payload).decode("ascii"),
            candidate.created_at.isoformat(timespec="microseconds"),
        ),
    )
    return candidate


def begin_lineage(
    database: Path | str,
    *,
    execution_id: str,
    hypothesis_id: str,
    evidence_digest: str,
    topic_payload: object,
    hypothesis_payload: object,
    require_new: bool = False,
) -> dict[str, str | None]:
    """Atomically claim normalized training evidence and append the first two stages.

    The host supplies a digest of the selected training observations, independent
    of any task, round, or model-generated labels. Older chains lack this digest.
    """
    execution = _ref(execution_id, "execution_id")
    hypothesis = _ref(hypothesis_id, "hypothesis_id")
    evidence = _hex_digest(evidence_digest, "evidence_digest")
    topic = _lineage_payload(LineageStage.TOPIC_SELECTION, topic_payload)
    claim = _lineage_payload(LineageStage.HYPOTHESIS, hypothesis_payload)
    if claim["hypothesis_key"] != hypothesis or claim["hypothesis_id"] != hypothesis:
        raise LineageRejected("execution hypothesis key mismatch", code="LINEAGE_LINK_MISMATCH")
    decision = _text(topic["decision_id"], "decision_id", maximum=256)
    opportunity = _text(topic["opportunity_id"], "opportunity_id", maximum=256)
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS m04_lineage_executions ("
            "row_id INTEGER PRIMARY KEY, execution_id TEXT NOT NULL UNIQUE, "
            "hypothesis_id TEXT NOT NULL, evidence_digest TEXT NOT NULL, "
            "parent_execution_id TEXT REFERENCES m04_lineage_executions(execution_id), "
            "change_reason TEXT, UNIQUE(hypothesis_id,evidence_digest))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS m04_execution_lineage ("
            "row_id INTEGER PRIMARY KEY, execution_id TEXT NOT NULL "
            "REFERENCES m04_lineage_executions(execution_id), "
            "decision_id TEXT NOT NULL, opportunity_id TEXT NOT NULL, stage TEXT NOT NULL, "
            "payload_digest TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, "
            "UNIQUE(execution_id,stage))"
        )
        prior = conn.execute(
            "SELECT hypothesis_id,evidence_digest,parent_execution_id,change_reason "
            "FROM m04_lineage_executions WHERE execution_id=?",
            (execution,),
        ).fetchone()
        if prior:
            # A fresh journal cannot resume an attempt owned by another host.
            # Direct retry by the registering writer still checks byte identity.
            if require_new or prior[:2] != (hypothesis, evidence):
                raise _execution_conflict()
            parent, reason = prior[2:]
            records = _read_chain(conn, hypothesis, execution)
        else:
            if _has_legacy(conn, hypothesis):
                raise LineageConflict(
                    "legacy lineage lacks comparable evidence", code="LEGACY_EVIDENCE_UNKNOWN"
                )
            duplicate = conn.execute(
                "SELECT execution_id FROM m04_lineage_executions "
                "WHERE hypothesis_id=? AND evidence_digest=?",
                (hypothesis, evidence),
            ).fetchone()
            if duplicate:
                raise LineageConflict(
                    "training evidence already claimed",
                    code="NO_NEW_EVIDENCE",
                    prior_execution_id=duplicate[0],
                )
            owners = _executions(conn, hypothesis)
            parent = owners[0] if owners else None
            reason = "NEW_TRAINING_EVIDENCE" if parent else None
            conn.execute(
                "INSERT INTO m04_lineage_executions(execution_id,hypothesis_id,evidence_digest,"
                "parent_execution_id,change_reason) VALUES(?,?,?,?,?)",
                (execution, hypothesis, evidence, parent, reason),
            )
            records = ()
        for stage, payload in zip(_LINEAGE_ORDER[:2], (topic, claim), strict=True):
            candidate = LineageRecord(
                hypothesis_id=hypothesis,
                decision_id=decision,
                opportunity_id=opportunity,
                stage=stage.value,
                payload_digest=sha256(_canonical_json(payload)).hexdigest(),
                payload=payload,
                created_at=datetime.now(UTC),
                execution_id=execution,
            )
            _append_stage(conn, records, candidate)
            if not prior:
                records = (*records, candidate)
    return {
        "execution_id": execution,
        "evidence_digest": evidence,
        "parent_execution_id": parent,
        "change_reason": reason,
    }


def record_lineage(
    database: Path | str,
    *,
    hypothesis_id: object,
    decision_id: object,
    opportunity_id: object,
    stage: object,
    payload_digest: object,
    payload: object,
    execution_id: str | None = None,
) -> LineageRecord:
    """Append to an existing execution. Legacy calls retain strict duplicate rejection."""
    hypothesis = _text(hypothesis_id, "hypothesis_id", maximum=256)
    decision = _text(decision_id, "decision_id", maximum=256)
    opportunity = _text(opportunity_id, "opportunity_id", maximum=256)
    stage_value = _lineage_stage(stage)
    payload_object = _lineage_payload(stage_value, payload)
    digest = _hex_digest(payload_digest, "payload_digest")
    if sha256(_canonical_json(payload_object)).hexdigest() != digest:
        raise LineageRejected("payload_digest does not match payload", code="DIGEST_MISMATCH")
    execution = None if execution_id is None else _ref(execution_id, "execution_id")
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        if execution is None:
            if _executions(conn, hypothesis):
                raise LineageConflict(
                    "an execution ID is required for this hypothesis", code="EXECUTION_REQUIRED"
                )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS m04_hypothesis_lineage ("
                "row_id INTEGER PRIMARY KEY AUTOINCREMENT, hypothesis_id TEXT NOT NULL,"
                " decision_id TEXT NOT NULL, opportunity_id TEXT NOT NULL, stage TEXT NOT NULL,"
                " payload_digest TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,"
                " UNIQUE(hypothesis_id, stage))"
            )
        else:
            owner = _execution_owner(conn, execution)
            if owner is None:
                raise LineageRejected("execution has not begun", code="UNKNOWN_EXECUTION")
            if owner != hypothesis:
                raise _execution_conflict()
        records = _read_chain(conn, hypothesis, execution)
        candidate = LineageRecord(
            hypothesis_id=hypothesis,
            decision_id=decision,
            opportunity_id=opportunity,
            stage=stage_value.value,
            payload_digest=digest,
            payload=payload_object,
            created_at=datetime.now(UTC),
            execution_id=execution,
        )
        return _append_stage(conn, records, candidate)


def load_lineage(
    database: Path | str, hypothesis_id: object, *, execution_id: str | None = None
) -> tuple[LineageRecord, ...]:
    """Read one chain. Explicit reads never fall back to legacy or another execution."""
    hypothesis = _text(hypothesis_id, "hypothesis_id", maximum=256)
    execution = None if execution_id is None else _ref(execution_id, "execution_id")
    path = Path(database)
    if not path.exists():
        return ()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("BEGIN")
        if execution is None:
            owners = _executions(conn, hypothesis)
            legacy = _has_legacy(conn, hypothesis)
            if len(owners) > 1 or (owners and legacy):
                raise LineageConflict(
                    "multiple executions require an execution ID", code="AMBIGUOUS_EXECUTION"
                )
            if not owners and not legacy:
                return ()
            execution = owners[0] if owners else None
        elif _execution_owner(conn, execution) != hypothesis:
            return ()
        return _read_chain(conn, hypothesis, execution)


__all__ = [
    "DECISION_ACTIONS",
    "HYPOTHESIS_DIRECTIONS",
    "LINEAGE_REQUIRED_FIELDS",
    "REJECTION_CODES",
    "AvailabilityResult",
    "BoundedDiscussionResult",
    "EvidenceClaim",
    "Hypothesis",
    "HypothesisContractRejected",
    "LineageConflict",
    "LineageRecord",
    "LineageRejected",
    "LineageStage",
    "LineageTampered",
    "ObservedFact",
    "Opportunity",
    "OpportunityScore",
    "RankedOpportunity",
    "RejectionReason",
    "ResearchDecision",
    "ResourceLimits",
    "RiskReview",
    "RiskStatus",
    "assess_availability",
    "assess_policy_risk",
    "begin_lineage",
    "bounded_discussion",
    "evidence_disagreement",
    "hypothesis_from_raw",
    "hypothesis_key",
    "load_lineage",
    "material_change",
    "nominated_opportunities",
    "opportunity_from_raw",
    "rank_opportunities",
    "record_lineage",
    "research_decision_from_raw",
    "score_opportunity",
    "validate_hypothesis",
    "validate_opportunity",
    "validate_topic_choice",
]
