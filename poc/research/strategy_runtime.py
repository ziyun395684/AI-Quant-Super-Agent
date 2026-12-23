"""T15 host-side strategy runtime: sealed artifacts, candidate OOS and position limits.

Compilation and OOS evaluation are refused unless the hypothesis and search scope were
frozen in the experiment register first. A candidate must be sealed with every binding
digest before an outer OOS attempt may start. Position sizing and fills are computed on
the host from integer tick prices; model text is never used as an order or fill.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256

from poc.research import strategy_spec_v2 as ss
from poc.research.feature_ops import MARKET_FIELDS
from poc.research.hypothesis_contract import (
    Hypothesis,
    HypothesisContractRejected,
    hypothesis_key,
    validate_hypothesis,
)
from poc.research.local_strategy_registry import (
    LocalStrategyRegistry,
    StrategyArtifactV2,
    StrategyRegistryRejected,
    register_artifact_v2,
)
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    CandidateManifest,
    OutcomeKind,
    RegistrationConflict,
    StopReason,
    SyntheticExperimentRegister,
)

ENGINE_REF = "aqs-strategy-runtime-v1/next-close-v2"
APPROVED_ENGINES = frozenset({ENGINE_REF})
DEFAULT_ALLOWED_FEATURES = tuple(
    sorted({name for fields in MARKET_FIELDS.values() for name in fields})
)
_KNOWN_FEATURES = frozenset(DEFAULT_ALLOWED_FEATURES)
APPROVED_EXECUTION_REFS = frozenset({"next-close-v2"})
APPROVED_RISK_REFS = frozenset({"host-policy-fixture-v2"})
_WINDOW_OPERATORS = frozenset({"lag", "mean", "max", "min", "std", "return_n"})
_PRICE_FIELDS = ("open", "high", "low", "close", "settle")
_NUMERIC_FIELDS = ("open", "high", "low", "close", "volume_lots", "settle")


class StrategyRuntimeRejected(ValueError):
    """A runtime binding, limit or market-data rule was violated; ``code`` is stable."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}" if message else code)


def _reject(code: str, message: str = "") -> StrategyRuntimeRejected:
    return StrategyRuntimeRejected(code, message)


def _is_int(value: object) -> bool:
    return type(value) is int


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _text_digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _object_digest(value: object) -> str:
    return _text_digest(_canonical(value))


def _timestamp(value: object, code: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise _reject(code, "timezone-aware datetime required")
    return value.astimezone(UTC)


def _ref(value: object, label: str, code: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise _reject(code, f"{label} required")
    return value


@dataclass(frozen=True, slots=True)
class SearchScope:
    allowed_operators: tuple[str, ...]
    max_depth: int
    max_nodes: int
    max_window: int
    max_warmup: int
    max_holding_sessions: int
    markets: tuple[str, ...]
    periods: tuple[str, ...]
    sizing_min_bps: int
    sizing_max_bps: int
    allowed_features: tuple[str, ...] = DEFAULT_ALLOWED_FEATURES

    def __post_init__(self) -> None:
        for name in ("allowed_operators", "markets", "periods", "allowed_features"):
            value = getattr(self, name)
            if not isinstance(value, (tuple, list, set, frozenset)):
                raise _reject("INVALID_SCOPE", f"{name} must be a sequence")
            items = tuple(sorted(value))
            if not items or any(not isinstance(item, str) or not item for item in items):
                raise _reject("INVALID_SCOPE", f"{name} must contain nonempty strings")
            if name == "allowed_features" and not set(items) <= _KNOWN_FEATURES:
                raise _reject("INVALID_SCOPE", "allowed_features contains an unknown feature")
            object.__setattr__(self, name, items)
        for name in ("max_window", "max_warmup"):
            if not _is_int(getattr(self, name)) or getattr(self, name) < 0:
                raise _reject("INVALID_SCOPE", f"{name} must be a nonnegative integer")
        for name in (
            "max_depth",
            "max_nodes",
            "max_holding_sessions",
            "sizing_min_bps",
            "sizing_max_bps",
        ):
            if not _is_int(getattr(self, name)) or getattr(self, name) <= 0:
                raise _reject("INVALID_SCOPE", f"{name} must be a positive integer")
        if self.sizing_min_bps > self.sizing_max_bps:
            raise _reject("INVALID_SCOPE", "sizing range is inverted")

    @property
    def digest(self) -> str:
        return _object_digest(
            {
                "allowed_operators": list(self.allowed_operators),
                "max_depth": self.max_depth,
                "max_nodes": self.max_nodes,
                "max_window": self.max_window,
                "max_warmup": self.max_warmup,
                "max_holding_sessions": self.max_holding_sessions,
                "markets": list(self.markets),
                "periods": list(self.periods),
                "sizing_min_bps": self.sizing_min_bps,
                "sizing_max_bps": self.sizing_max_bps,
                "allowed_features": list(self.allowed_features),
            }
        )


@dataclass(frozen=True, slots=True)
class CostModel:
    buy_fee_ticks_per_unit: int = 0
    sell_fee_ticks_per_unit: int = 0

    def __post_init__(self) -> None:
        for name in ("buy_fee_ticks_per_unit", "sell_fee_ticks_per_unit"):
            if not _is_int(getattr(self, name)) or getattr(self, name) < 0:
                raise _reject("INVALID_COSTS", f"{name} must be a nonnegative integer")

    @property
    def digest(self) -> str:
        return _object_digest(
            {
                "buy_fee_ticks_per_unit": self.buy_fee_ticks_per_unit,
                "sell_fee_ticks_per_unit": self.sell_fee_ticks_per_unit,
            }
        )


@dataclass(frozen=True, slots=True)
class PositionLimits:
    cash: int
    sellable_units: int
    lot_size: int
    max_portfolio_units: int
    max_single_units: int
    price_ticks: int
    buy_fee_ticks_per_unit: int = 0
    sell_fee_ticks_per_unit: int = 0

    def __post_init__(self) -> None:
        for name in ("cash", "sellable_units", "buy_fee_ticks_per_unit", "sell_fee_ticks_per_unit"):
            value = getattr(self, name)
            if not _is_int(value) or value < 0:
                raise _reject("INVALID_LIMIT", f"{name} must be a nonnegative integer")
        for name in ("lot_size", "max_portfolio_units", "max_single_units", "price_ticks"):
            value = getattr(self, name)
            if not _is_int(value) or value <= 0:
                raise _reject("INVALID_LIMIT", f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class PositionStep:
    target_units: int
    bounded_target_units: int
    order_intent: str
    order_units: int
    fill_units: int
    difference_reason: tuple[str, ...]
    units_before: int
    units_after: int
    cash_before: int
    cash_after: int
    fees: int


def apply_position_limits(
    limits: PositionLimits,
    *,
    target_units: int,
    current_units: int,
    risk_exit: bool,
    exit_signal: bool,
) -> PositionStep:
    """Apply host limits; stricter cap wins. Shorts and invalid limits are rejected."""
    if not isinstance(limits, PositionLimits):
        raise _reject("INVALID_LIMIT", "PositionLimits required")
    if type(risk_exit) is not bool or type(exit_signal) is not bool:
        raise _reject("INVALID_CONTROL", "risk_exit and exit_signal must be booleans")
    if not _is_int(target_units):
        raise _reject("INVALID_TARGET", "target_units must be an integer")
    if target_units < 0:
        raise _reject("SHORT_NOT_ALLOWED", "target exposure below zero")
    if not _is_int(current_units) or current_units < 0:
        raise _reject("INVALID_POSITION", "current_units must be a nonnegative integer")

    reasons: list[str] = []
    if risk_exit:
        desired = 0
        reasons.append("RISK_EXIT")
    elif exit_signal:
        desired = 0
        reasons.append("EXIT_SIGNAL")
    else:
        desired = target_units

    cash = limits.cash
    units = current_units
    fees = 0
    intent = "NONE"
    fill = 0
    cap = min(limits.max_single_units, limits.max_portfolio_units)
    if desired > limits.max_single_units:
        reasons.append("SINGLE_NAME_CAP")
    if desired > limits.max_portfolio_units:
        reasons.append("PORTFOLIO_CAP")
    bound = min(desired, cap)

    if bound > current_units:
        delta = bound - current_units
        unit_cost = limits.price_ticks + limits.buy_fee_ticks_per_unit
        affordable = cash // unit_cost if unit_cost > 0 else 0
        if affordable < delta:
            delta = affordable
            reasons.append("CASH_LIMIT")
        fill = (delta // limits.lot_size) * limits.lot_size
        if fill < delta:
            reasons.append("LOT_SIZE")
        if fill > 0:
            intent = "BUY"
            units = current_units + fill
            fees = fill * limits.buy_fee_ticks_per_unit
            cash = cash - fill * unit_cost
    elif bound < current_units:
        delta = current_units - bound
        sellable = min(limits.sellable_units, current_units)
        if delta > sellable:
            delta = sellable
            reasons.append("SELLABLE_LIMIT")
        if delta > 0:
            if limits.sell_fee_ticks_per_unit > limits.price_ticks:
                raise _reject(
                    "NEGATIVE_SELL_PROCEEDS",
                    "sell fee exceeds price; net proceeds would be negative",
                )
            fill = delta
            intent = "SELL"
            units = current_units - fill
            fees = fill * limits.sell_fee_ticks_per_unit
            cash = cash + fill * (limits.price_ticks - limits.sell_fee_ticks_per_unit)

    bounded = current_units + fill if intent == "BUY" else current_units - fill if intent == "SELL" else current_units
    return PositionStep(
        target_units=target_units,
        bounded_target_units=bounded,
        order_intent=intent,
        order_units=abs(fill),
        fill_units=fill if intent == "BUY" else -fill if intent == "SELL" else 0,
        difference_reason=tuple(dict.fromkeys(reasons)),
        units_before=current_units,
        units_after=units,
        cash_before=limits.cash,
        cash_after=cash,
        fees=fees,
    )


@dataclass(frozen=True, slots=True)
class ReplayConfig:
    initial_cash: int = 100_000
    initial_units: int = 0
    lot_size: int = 100
    max_portfolio_units: int = 1_000_000
    max_single_units: int = 1_000_000
    sellable_overrides: tuple[tuple[int, int], ...] = ()
    price_field: str = "close"
    max_holding_sessions: int | None = None

    def __post_init__(self) -> None:
        for name in ("initial_cash", "initial_units"):
            value = getattr(self, name)
            if not _is_int(value) or value < 0:
                raise _reject("INVALID_CONFIG", f"{name} must be a nonnegative integer")
        for name in ("lot_size", "max_portfolio_units", "max_single_units"):
            value = getattr(self, name)
            if not _is_int(value) or value <= 0:
                raise _reject("INVALID_LIMIT", f"{name} must be a positive integer")
        if self.max_holding_sessions is not None and (
            not _is_int(self.max_holding_sessions) or self.max_holding_sessions <= 0
        ):
            raise _reject("INVALID_CONFIG", "max_holding_sessions must be a positive integer")
        if not isinstance(self.price_field, str) or not self.price_field.strip():
            raise _reject("INVALID_CONFIG", "price_field required")
        pairs = tuple(self.sellable_overrides)
        normalized: list[tuple[int, int]] = []
        for pair in pairs:
            if (
                not isinstance(pair, (tuple, list))
                or len(pair) != 2
                or not _is_int(pair[0])
                or pair[0] < 0
                or not _is_int(pair[1])
                or pair[1] < 0
            ):
                raise _reject("INVALID_CONFIG", "sellable_overrides must be (session, units) pairs")
            normalized.append((pair[0], pair[1]))
        object.__setattr__(self, "sellable_overrides", tuple(normalized))

    @property
    def document(self) -> dict:
        return {
            "initial_cash": self.initial_cash,
            "initial_units": self.initial_units,
            "lot_size": self.lot_size,
            "max_portfolio_units": self.max_portfolio_units,
            "max_single_units": self.max_single_units,
            "sellable_overrides": [list(pair) for pair in self.sellable_overrides],
            "price_field": self.price_field,
            "max_holding_sessions": self.max_holding_sessions,
        }

    @property
    def digest(self) -> str:
        return _object_digest(self.document)


@dataclass(frozen=True, slots=True)
class ReplayResult:
    rows: tuple[dict, ...]
    summary: dict
    ledger_digest: str


def _self_test_digest(compiled: ss.CompiledStrategy) -> str:
    return _object_digest(list(ss.self_test_vectors(compiled)))


def _verify_stored_artifact(
    registry: LocalStrategyRegistry, artifact: StrategyArtifactV2
) -> ss.CompiledStrategy:
    if not isinstance(artifact, StrategyArtifactV2):
        raise _reject("ARTIFACT_CHANGED", "V2 artifact required")
    try:
        stored = registry.get_artifact_v2(artifact.strategy_id, artifact.version)
    except (KeyError, StrategyRegistryRejected) as exc:
        raise _reject("ARTIFACT_CHANGED", "artifact is not registered") from exc
    if stored != artifact:
        raise _reject("ARTIFACT_CHANGED", "supplied artifact differs from the registered one")
    try:
        compiled = ss.compile_strategy_spec(json.loads(artifact.spec_json))
    except (ss.InvalidStrategySpec, ValueError, TypeError) as exc:
        raise _reject("ARTIFACT_CHANGED", f"artifact spec does not compile: {exc}") from exc
    if compiled.compiler != artifact.compiler_version:
        raise _reject("COMPILER_CHANGED", "compiler version differs from the artifact")
    if compiled.digest != artifact.spec_digest:
        raise _reject("ARTIFACT_CHANGED", "spec digest changed")
    if _self_test_digest(compiled) != artifact.tests_digest:
        raise _reject("SELF_TEST_MISMATCH", "self-test summary differs from the artifact")
    return compiled


def _walk_nodes(node: object, depth: int = 1) -> tuple[list[tuple[int, list]], int]:
    if isinstance(node, (list, tuple)) and node and isinstance(node[0], str):
        nodes = [(depth, list(node))]
        max_depth = depth
        for child in node[1:]:
            if isinstance(child, (list, tuple)) and child and isinstance(child[0], str):
                nested, nested_depth = _walk_nodes(child, depth + 1)
                nodes.extend(nested)
                max_depth = max(max_depth, nested_depth)
        return nodes, max_depth
    return [], 0


def _validate_hypothesis_scope(hypothesis: object, scope: object) -> Hypothesis:
    if not isinstance(hypothesis, Hypothesis):
        raise _reject("HYPOTHESIS_NOT_FROZEN", "Hypothesis required")
    if not isinstance(scope, SearchScope):
        raise _reject("SEARCH_SCOPE_NOT_FROZEN", "SearchScope required")
    try:
        validate_hypothesis(hypothesis, allowed_refs=scope.allowed_features)
    except HypothesisContractRejected as exc:
        raise _reject("HYPOTHESIS_NOT_ALLOWED", f"{exc.code}: {exc}") from exc
    return hypothesis


def _compile_checked_spec(
    hypothesis: Hypothesis,
    scope: SearchScope,
    spec: object,
) -> ss.CompiledStrategy:
    if not isinstance(scope, SearchScope):
        raise _reject("INVALID_SCOPE", "SearchScope required")
    _validate_hypothesis_scope(hypothesis, scope)
    if hypothesis.direction == "SHORT":
        raise _reject("SHORT_NOT_ALLOWED", "hypothesis proposes a short")
    if hypothesis.holding > scope.max_holding_sessions:
        raise _reject("HOLDING_EXCEEDS_SCOPE", "hypothesis holding exceeds scope")
    try:
        compiled = ss.compile_strategy_spec(spec)
    except ss.InvalidStrategySpec as exc:
        raise _reject("INVALID_SPEC", f"{exc.code}: {exc.message}") from exc
    validated = compiled.spec
    if validated["execution_ref"] not in APPROVED_EXECUTION_REFS:
        raise _reject("EXECUTION_REF_NOT_APPROVED", validated["execution_ref"])
    if validated["risk_ref"] not in APPROVED_RISK_REFS:
        raise _reject("RISK_REF_NOT_APPROVED", validated["risk_ref"])
    if validated["market"] not in scope.markets:
        raise _reject("MARKET_NOT_IN_SCOPE", validated["market"])
    if validated["period"] not in scope.periods:
        raise _reject("PERIOD_NOT_IN_SCOPE", validated["period"])
    sizing = validated["sizing"]["value"]
    if not scope.sizing_min_bps <= sizing <= scope.sizing_max_bps:
        raise _reject("SIZING_OUT_OF_SCOPE", str(sizing))
    declared_holding = validated.get("max_holding_sessions")
    if declared_holding is not None and declared_holding > scope.max_holding_sessions:
        raise _reject("HOLDING_EXCEEDS_SCOPE", str(declared_holding))
    if compiled.warmup > scope.max_warmup:
        raise _reject("WARMUP_EXCEEDS_SCOPE", str(compiled.warmup))

    permitted = set(hypothesis.permitted_features)
    allowed = set(scope.allowed_operators)
    allowed_features = set(scope.allowed_features)
    node_count = 0
    max_depth = 0
    for key in ("entry", "exit"):
        nodes, depth = _walk_nodes(validated[key])
        max_depth = max(max_depth, depth)
        for _level, node in nodes:
            node_count += 1
            head = node[0]
            if head not in allowed:
                raise _reject("OPERATOR_NOT_IN_SCOPE", head)
            if head == "field" and (node[1] not in permitted or node[1] not in allowed_features):
                raise _reject("FEATURE_NOT_PERMITTED", node[1])
            if (
                head in _WINDOW_OPERATORS
                and len(node) >= 3
                and _is_int(node[2])
                and node[2] > scope.max_window
            ):
                raise _reject("WINDOW_EXCEEDS_SCOPE", str(node[2]))
    if max_depth > scope.max_depth:
        raise _reject("DEPTH_EXCEEDS_SCOPE", str(max_depth))
    if node_count > scope.max_nodes:
        raise _reject("NODES_EXCEED_SCOPE", str(node_count))
    return compiled


def _revalidate_artifact(
    registry: LocalStrategyRegistry,
    hypothesis: Hypothesis,
    scope: SearchScope,
    artifact: StrategyArtifactV2,
) -> ss.CompiledStrategy:
    """Check registry integrity and re-apply the frozen scope to the stored spec."""
    compiled = _verify_stored_artifact(registry, artifact)
    checked = _compile_checked_spec(hypothesis, scope, compiled.spec)
    if checked.digest != compiled.digest or checked.compiler != compiled.compiler:
        raise _reject("ARTIFACT_CHANGED", "checked artifact differs from the registered artifact")
    return compiled


def compile_strategy_artifact(
    *,
    register: SyntheticExperimentRegister,
    registry: LocalStrategyRegistry,
    protocol_id: str,
    hypothesis: Hypothesis,
    scope: SearchScope,
    spec: object,
    strategy_id: str,
    model_call_ref: str,
    parent_version: int | None = None,
    message: str = "",
    created_at: datetime | None = None,
    guard=None,
) -> StrategyArtifactV2:
    """Compile only after the protocol (hypothesis + search scope) is frozen."""
    try:
        protocol = register.protocol(protocol_id)
    except (KeyError, ValueError) as exc:
        raise _reject("PROTOCOL_NOT_FROZEN", protocol_id) from exc
    _validate_hypothesis_scope(hypothesis, scope)
    moment = datetime.now(UTC) if created_at is None else _timestamp(created_at, "ARTIFACT_PRECEDES_PROTOCOL")
    if moment < protocol.frozen_at:
        raise _reject("ARTIFACT_PRECEDES_PROTOCOL", "artifact time precedes frozen protocol")
    if hypothesis_key(hypothesis) != protocol.hypothesis_ref:
        raise _reject("HYPOTHESIS_NOT_FROZEN", "hypothesis digest does not match the frozen protocol")
    if scope.digest != protocol.parameters_ref:
        raise _reject("SEARCH_SCOPE_NOT_FROZEN", "search scope digest does not match the frozen protocol")

    if guard is not None:
        guard()
    compiled = _compile_checked_spec(hypothesis, scope, spec)
    if guard is not None:
        guard()
    tests_digest = _self_test_digest(compiled)
    if guard is not None:
        guard()
    try:
        artifact, _inserted = register_artifact_v2(
            registry,
            strategy_id,
            compiled.spec,
            compiler_version=compiled.compiler,
            tests_digest=tests_digest,
            model_call_ref=model_call_ref,
            parent_version=parent_version,
            message=message,
            created_at=moment,
        )
    except StrategyRegistryRejected as exc:
        raise _reject("ARTIFACT_CONFLICT", str(exc)) from exc
    return artifact


def seal_candidate(
    *,
    register: SyntheticExperimentRegister,
    registry: LocalStrategyRegistry,
    candidate_id: str,
    protocol_id: str,
    artifact: StrategyArtifactV2,
    hypothesis: Hypothesis,
    scope: SearchScope,
    parameters: object,
    costs_ref: str,
    costs: CostModel,
    train_data: object,
    benchmark_ref: str,
    engine_ref: str,
    sealed_at: datetime,
    guard=None,
) -> CandidateManifest:
    """Bind the final artifact, parameters, costs, train data, benchmark and engine."""
    try:
        protocol = register.protocol(protocol_id)
    except (KeyError, ValueError) as exc:
        raise _reject("PROTOCOL_NOT_FROZEN", protocol_id) from exc
    _validate_hypothesis_scope(hypothesis, scope)
    if hypothesis_key(hypothesis) != protocol.hypothesis_ref:
        raise _reject("HYPOTHESIS_NOT_FROZEN", "hypothesis digest does not match the frozen protocol")
    if scope.digest != protocol.parameters_ref:
        raise _reject("SEARCH_SCOPE_NOT_FROZEN", "search scope digest does not match the frozen protocol")
    if not isinstance(artifact, StrategyArtifactV2):
        raise _reject("ARTIFACT_CHANGED", "V2 artifact required")
    artifact_created = _timestamp(artifact.created_at, "ARTIFACT_CHANGED")
    sealed = _timestamp(sealed_at, "INVALID_TIME")
    if artifact_created < protocol.frozen_at:
        raise _reject("ARTIFACT_PRECEDES_PROTOCOL", "artifact time precedes frozen protocol")
    if artifact_created > sealed:
        raise _reject("ARTIFACT_AFTER_SEAL", "artifact time is after candidate sealing")
    _revalidate_artifact(registry, hypothesis, scope, artifact)
    try:
        parameters_digest = _object_digest(parameters)
    except (TypeError, ValueError) as exc:
        raise _reject("INVALID_PARAMETERS", "parameters must be canonical JSON") from exc
    try:
        train_data_digest = _object_digest(train_data)
    except (TypeError, ValueError) as exc:
        raise _reject("INVALID_DATA", "train data must be canonical JSON") from exc
    if not isinstance(costs, CostModel):
        raise _reject("INVALID_COSTS", "CostModel required")
    ref = _ref(engine_ref, "engine ref", "ENGINE_NOT_APPROVED")
    if ref not in APPROVED_ENGINES:
        raise _reject("ENGINE_NOT_APPROVED", ref)
    try:
        manifest = CandidateManifest(
            candidate_id=candidate_id,
            protocol_id=protocol_id,
            strategy_id=artifact.strategy_id,
            artifact_version=artifact.version,
            hypothesis_ref=protocol.hypothesis_ref,
            search_scope_digest=scope.digest,
            artifact_digest=artifact.artifact_digest,
            parameters_digest=parameters_digest,
            costs_ref=_ref(costs_ref, "costs ref", "INVALID_CANDIDATE"),
            costs_digest=costs.digest,
            train_data_digest=train_data_digest,
            benchmark_ref=_ref(benchmark_ref, "benchmark ref", "INVALID_CANDIDATE"),
            engine_ref=ref,
            compiler_version=artifact.compiler_version,
            tests_digest=artifact.tests_digest,
            sealed_at=sealed,
        )
    except StrategyRuntimeRejected:
        raise
    except (ValueError, RegistrationConflict) as exc:
        raise _reject("CANDIDATE_CONFLICT", str(exc)) from exc
    if guard is not None:
        guard()
    try:
        register.seal_candidate(manifest)
    except (ValueError, RegistrationConflict) as exc:
        raise _reject("CANDIDATE_CONFLICT", str(exc)) from exc
    return manifest


def evaluate_candidate_oos(
    *,
    register: SyntheticExperimentRegister,
    registry: LocalStrategyRegistry,
    candidate_id: str,
    hypothesis: Hypothesis,
    scope: SearchScope,
    artifact: StrategyArtifactV2,
    parameters: object,
    costs_ref: str,
    costs: CostModel,
    train_data: object,
    benchmark_ref: str,
    engine_ref: str,
    bars: object,
    replay_config: ReplayConfig,
    attempt_id: str,
    started_at: datetime,
    finished_at: datetime | None = None,
    guard=None,
) -> dict:
    """Run OOS after freezing all execution inputs.

    By default sample the terminal timestamp after replay, including failures.
    Deterministic simulations may supply a fixed completion timestamp.
    """
    try:
        candidate = register.load_candidate(candidate_id)
    except (KeyError, ValueError) as exc:
        raise _reject("CANDIDATE_NOT_SEALED", candidate_id) from exc
    try:
        protocol = register.protocol(candidate.protocol_id)
    except (KeyError, ValueError) as exc:
        raise _reject("PROTOCOL_NOT_FROZEN", candidate.protocol_id) from exc
    _validate_hypothesis_scope(hypothesis, scope)
    if hypothesis_key(hypothesis) != candidate.hypothesis_ref:
        raise _reject("HYPOTHESIS_NOT_FROZEN", "hypothesis does not match the sealed candidate")
    if protocol.hypothesis_ref != candidate.hypothesis_ref:
        raise _reject("HYPOTHESIS_NOT_FROZEN", "protocol hypothesis differs from the candidate")
    if not isinstance(scope, SearchScope) or scope.digest != candidate.search_scope_digest:
        raise _reject("SEARCH_SCOPE_NOT_FROZEN", "search scope does not match the sealed candidate")
    if protocol.parameters_ref != candidate.search_scope_digest:
        raise _reject("SEARCH_SCOPE_NOT_FROZEN", "protocol scope differs from the candidate")

    started = _timestamp(started_at, "INVALID_TIME")
    fixed_finish = _timestamp(finished_at, "INVALID_TIME") if finished_at is not None else None
    if fixed_finish is None and started > datetime.now(UTC):
        raise _reject("INVALID_TIME", "live clock cannot finish a future attempt")
    if fixed_finish is not None and fixed_finish < started:
        raise _reject("INVALID_TIME", "finished_at precedes started_at")
    if started < candidate.sealed_at:
        raise _reject("OOS_BEFORE_SEAL", "OOS attempt starts before candidate sealing")

    try:
        parameters_digest = _object_digest(parameters)
    except (TypeError, ValueError) as exc:
        raise _reject("PARAMETERS_CHANGED", "parameters are not canonical JSON") from exc
    if parameters_digest != candidate.parameters_digest:
        raise _reject("PARAMETERS_CHANGED", "parameters differ from the sealed candidate")
    try:
        train_data_digest = _object_digest(train_data)
    except (TypeError, ValueError) as exc:
        raise _reject("DATA_CHANGED", "train data is not canonical JSON") from exc
    if train_data_digest != candidate.train_data_digest:
        raise _reject("DATA_CHANGED", "train data differs from the sealed candidate")
    if not isinstance(costs, CostModel) or costs.digest != candidate.costs_digest or costs_ref != candidate.costs_ref:
        raise _reject("COSTS_CHANGED", "costs differ from the sealed candidate")
    if benchmark_ref != candidate.benchmark_ref:
        raise _reject("BENCHMARK_CHANGED", "benchmark differs from the sealed candidate")
    if engine_ref != candidate.engine_ref:
        raise _reject("ENGINE_CHANGED", "engine differs from the sealed candidate")
    if engine_ref not in APPROVED_ENGINES:
        raise _reject("ENGINE_NOT_APPROVED", engine_ref)
    if not isinstance(artifact, StrategyArtifactV2):
        raise _reject("ARTIFACT_CHANGED", "V2 artifact required")
    if started < _timestamp(artifact.created_at, "ARTIFACT_CHANGED"):
        raise _reject("OOS_BEFORE_ARTIFACT", "OOS attempt starts before artifact creation")
    if (
        artifact.strategy_id != candidate.strategy_id
        or artifact.version != candidate.artifact_version
        or artifact.artifact_digest != candidate.artifact_digest
        or artifact.compiler_version != candidate.compiler_version
        or artifact.tests_digest != candidate.tests_digest
    ):
        raise _reject("ARTIFACT_CHANGED", "artifact differs from the sealed candidate")
    compiled = _revalidate_artifact(registry, hypothesis, scope, artifact)
    if not isinstance(replay_config, ReplayConfig):
        raise _reject("INVALID_CONFIG", "ReplayConfig required")
    replay_config = ReplayConfig(**replay_config.document)
    validated_bars = _validate_bars(bars, replay_config.price_field)
    try:
        frozen_bars = json.loads(_canonical(validated_bars))
    except (TypeError, ValueError) as exc:
        raise _reject("INVALID_BAR", "bars must be canonical JSON") from exc
    bars_digest = _object_digest(frozen_bars)
    input_document = {
        "candidate_id": candidate.candidate_id,
        "protocol_id": candidate.protocol_id,
        "strategy_id": candidate.strategy_id,
        "artifact_version": candidate.artifact_version,
        "hypothesis_ref": candidate.hypothesis_ref,
        "search_scope_digest": candidate.search_scope_digest,
        "artifact_digest": candidate.artifact_digest,
        "parameters_digest": candidate.parameters_digest,
        "costs_ref": candidate.costs_ref,
        "costs_digest": candidate.costs_digest,
        "train_data_digest": candidate.train_data_digest,
        "benchmark_ref": candidate.benchmark_ref,
        "engine_ref": candidate.engine_ref,
        "compiler_version": candidate.compiler_version,
        "tests_digest": candidate.tests_digest,
        "sealed_at": candidate.sealed_at.isoformat(timespec="microseconds"),
        "attempt_id": attempt_id,
        "started_at": started.isoformat(timespec="microseconds"),
        "finished_at": fixed_finish.isoformat(timespec="microseconds") if fixed_finish else None,
        "replay_config": replay_config.document,
        "replay_config_digest": replay_config.digest,
        "bars_digest": bars_digest,
    }
    # Bind the complete data, not only its digest. Decode the same immutable bytes
    # for execution so no caller-owned mutable references survive the claim.
    input_payload = _canonical({**input_document, "bars": frozen_bars}).encode("utf-8")
    if guard is not None:
        guard()
    try:
        claimed = register.claim_start(
            attempt_id,
            candidate.protocol_id,
            started_at=started,
            inputs=input_payload,
        )
    except RegistrationConflict as exc:
        # Old attempts stored the digest but omitted the bars. Compare the exact
        # old bytes for read-only retries. Never execute an existing claim.
        try:
            old_payload = register.attempt_input(attempt_id)
        except (KeyError, ValueError) as missing:
            raise _reject("ATTEMPT_CONFLICT", str(exc)) from missing
        if old_payload != _canonical(input_document).encode("utf-8"):
            raise _reject("ATTEMPT_CONFLICT", str(exc)) from exc
        claimed = False
    except ValueError as exc:
        raise _reject("ATTEMPT_CONFLICT", str(exc)) from exc
    attempt = next(
        (
            record
            for record in register.attempts(candidate.protocol_id)
            if record.attempt_id == attempt_id
        ),
        None,
    )
    if attempt is None:
        raise _reject("ATTEMPT_CONFLICT", "attempt was not registered")
    if not claimed and attempt.outcome is None:
        raise _reject("ATTEMPT_IN_PROGRESS", "existing attempt has no recorded outcome")
    if attempt.outcome is not None:
        if attempt.outcome.kind is not OutcomeKind.COMPLETED:
            raise _reject(
                "ATTEMPT_FAILED",
                f"attempt already ended {attempt.outcome.kind.value}: {attempt.outcome.detail}",
            )
        try:
            stored_result = json.loads(
                register.attempt_result(attempt_id).decode("utf-8")
            )
            stored_evidence = json.loads(
                register.evidence(attempt.outcome.detail).decode("utf-8")
            )
        except (KeyError, ValueError, UnicodeDecodeError) as exc:
            raise _reject("ATTEMPT_CONFLICT", "completed attempt result is unavailable") from exc
        if (
            stored_result.get("evidence_digest") != attempt.outcome.detail
            or stored_result.get("ledger_digest") != stored_evidence.get("ledger_digest")
            or stored_result.get("summary") != stored_evidence.get("summary")
            or not isinstance(stored_result.get("rows"), list)
            or _object_digest(stored_result["rows"]) != stored_result.get("ledger_digest")
            or stored_evidence != {
                **input_document,
                "finished_at": attempt.outcome.finished_at.isoformat(timespec="microseconds"),
                "ledger_digest": stored_result["ledger_digest"],
                "summary": stored_result["summary"],
            }
        ):
            raise _reject("ATTEMPT_CONFLICT", "stored attempt result differs from evidence")
        return {
            "evidence_digest": attempt.outcome.detail,
            "ledger_digest": stored_result["ledger_digest"],
            "summary": stored_result["summary"],
            "rows": tuple(stored_result["rows"]),
        }

    def check_claim():
        if guard is None:
            return
        try:
            guard()
        except Exception:
            # Close the existing claim once. A revoked dispatch cannot publish
            # successful OOS evidence or leave a claim eligible for execution.
            register.finish(
                attempt_id,
                AttemptOutcome(
                    fixed_finish or datetime.now(UTC),
                    OutcomeKind.CANCELLED,
                    StopReason.CANCEL_REQUESTED,
                ),
            )
            raise

    check_claim()
    try:
        result = replay_strategy(
            compiled,
            json.loads(input_payload)["bars"],
            replay_config,
            costs=costs,
            hypothesis=hypothesis,
            scope=scope,
        )
        finished = fixed_finish or datetime.now(UTC)
        evidence_document = {
            **input_document,
            "finished_at": finished.isoformat(timespec="microseconds"),
            "ledger_digest": result.ledger_digest,
            "summary": result.summary,
        }
        evidence = _canonical(evidence_document).encode("utf-8")
        evidence_digest = sha256(evidence).hexdigest()
        result_payload = _canonical(
            {
                "evidence_digest": evidence_digest,
                "ledger_digest": result.ledger_digest,
                "summary": result.summary,
                "rows": list(result.rows),
            }
        ).encode("utf-8")
    except Exception as exc:
        reason = (
            StopReason.INVALID_INPUT
            if isinstance(exc, StrategyRuntimeRejected)
            else StopReason.FIXTURE_ERROR
        )
        diagnostic = _canonical(
            {
                "schema": 1,
                "kind": reason.value,
                "error_type": type(exc).__name__,
                "code": getattr(exc, "code", None),
                "message": str(exc),
            }
        ).encode("utf-8")
        try:
            register.finish(
                attempt_id,
                AttemptOutcome(fixed_finish or datetime.now(UTC), OutcomeKind.FAILED, reason),
                diagnostic=diagnostic,
            )
        except (KeyError, ValueError, RegistrationConflict) as record_exc:
            raise _reject(
                "ATTEMPT_CONFLICT", f"could not record failed attempt: {record_exc}"
            ) from record_exc
        raise
    check_claim()
    try:
        register.finish(
            attempt_id,
            AttemptOutcome(finished, OutcomeKind.COMPLETED, evidence_digest),
            evidence=evidence,
            result=result_payload,
        )
    except (ValueError, RegistrationConflict) as exc:
        raise _reject("ATTEMPT_CONFLICT", str(exc)) from exc
    return {
        "evidence_digest": evidence_digest,
        "ledger_digest": result.ledger_digest,
        "summary": result.summary,
        "rows": result.rows,
    }


def _validate_bars(bars: object, price_field: str) -> list[dict]:
    if isinstance(bars, (str, bytes, bytearray)) or not isinstance(bars, Sequence):
        raise _reject("NO_DATA", "bars must be a sequence")
    previous: int | None = None
    validated: list[dict] = []
    for index, source in enumerate(bars):
        if not isinstance(source, Mapping):
            raise _reject("INVALID_BAR", f"bar {index} is not a mapping")
        bar = dict(source)
        if bar.get("market", "STOCK") != "STOCK":
            raise _reject("MARKET_NOT_IN_SCOPE", "expected STOCK observations")
        session = bar.get("session")
        if not _is_int(session) or session < 0:
            raise _reject("INVALID_BAR", f"bar {index} session must be a nonnegative integer")
        if previous is not None and session != previous + 1:
            raise _reject("SESSION_GAP", f"session {session} follows {previous}")
        previous = session
        for field in _NUMERIC_FIELDS:
            if field not in bar:
                continue
            value = bar[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise _reject("NON_FINITE_DATA", f"bar {index} {field} is not numeric")
            if isinstance(value, float) and not math.isfinite(value):
                raise _reject("NON_FINITE_DATA", f"bar {index} {field} is not finite")
        price = bar.get(price_field)
        if not _is_int(price) or price <= 0:
            raise _reject("INVALID_BAR", f"bar {index} {price_field} must be a positive integer tick price")
        validated.append(bar)
    if not validated:
        raise _reject("NO_DATA", "no bars")
    return validated


def effective_holding_sessions(
    spec: dict,
    config: ReplayConfig,
    hypothesis: Hypothesis | None,
    scope: SearchScope | None,
) -> int:
    """Resolve the host exit limit for a validated strategy and its execution context."""
    limits = [spec.get("max_holding_sessions", ss.MAX_HELD_SESSIONS)]
    if config.max_holding_sessions is not None:
        limits.append(config.max_holding_sessions)
    if hypothesis is not None:
        limits.append(hypothesis.holding)
    if scope is not None:
        limits.append(scope.max_holding_sessions)
    return min(limits)


def replay_strategy(
    compiled: object,
    bars: object,
    config: ReplayConfig,
    *,
    costs: CostModel | None = None,
    hypothesis: Hypothesis | None = None,
    scope: SearchScope | None = None,
) -> ReplayResult:
    """Next-close replay with host-side sizing; returns daily ledger and digest."""
    if not isinstance(config, ReplayConfig):
        raise _reject("INVALID_CONFIG", "ReplayConfig required")
    charge = CostModel() if costs is None else costs
    if not isinstance(charge, CostModel):
        raise _reject("INVALID_COSTS", "CostModel required")
    if hypothesis is not None and not isinstance(hypothesis, Hypothesis):
        raise _reject("HYPOTHESIS_NOT_FROZEN", "Hypothesis required")
    if scope is not None and not isinstance(scope, SearchScope):
        raise _reject("SEARCH_SCOPE_NOT_FROZEN", "SearchScope required")
    if isinstance(compiled, ss.CompiledStrategy):
        strategy = compiled
    else:
        try:
            strategy = ss.compile_strategy_spec(compiled)
        except ss.InvalidStrategySpec as exc:
            raise _reject("INVALID_SPEC", f"{exc.code}: {exc.message}") from exc
    if strategy.spec["market"] != "STOCK":
        raise _reject("MARKET_NOT_IN_SCOPE", "FUTURES requires delivery accounting")
    validated = _validate_bars(bars, config.price_field)
    spec = strategy.spec
    host_holding = effective_holding_sessions(spec, config, hypothesis, scope)
    unit_cap = min(config.max_portfolio_units, config.max_single_units)
    overrides = dict(config.sellable_overrides)
    price_field = config.price_field

    cash = config.initial_cash
    units = config.initial_units
    entry_session: int | None = validated[0]["session"] if units > 0 else None
    pending: tuple[int, str | None] | None = None
    strategy_target: int | None = None
    rows: list[dict] = []
    total_fees = 0
    fills = 0

    for index, bar in enumerate(validated):
        session = bar["session"]
        price = bar[price_field]
        fill: dict | None = None
        order: dict | None = None
        if index > 0 and pending is not None:
            target, control = pending
            sellable = min(units, overrides.get(session, units))
            step = apply_position_limits(
                PositionLimits(
                    cash=cash,
                    sellable_units=sellable,
                    lot_size=config.lot_size,
                    max_portfolio_units=config.max_portfolio_units,
                    max_single_units=config.max_single_units,
                    price_ticks=price,
                    buy_fee_ticks_per_unit=charge.buy_fee_ticks_per_unit,
                    sell_fee_ticks_per_unit=charge.sell_fee_ticks_per_unit,
                ),
                target_units=target,
                current_units=units,
                risk_exit=control == "RISK_EXIT",
                exit_signal=control == "EXIT_SIGNAL",
            )
            cash = step.cash_after
            units = step.units_after
            total_fees += step.fees
            # Preserve the intended side and quantity even if no whole lot is
            # affordable, or the position cannot yet be sold. "fill" remains a
            # compatibility view of actual executions only.
            delta = min(target, unit_cap) - step.units_before
            order = {
                "signal_session": validated[index - 1]["session"],
                "control": control,
                "strategy_target_units": strategy_target,
                "target_units": step.target_units,
                "bounded_target_units": step.bounded_target_units,
                "order_intent": "BUY" if delta > 0 else "SELL" if delta < 0 else "NONE",
                "order_units": abs(delta),
                "fill_units": step.fill_units,
                "fees": step.fees,
                "difference_reason": list(step.difference_reason),
            }
            if step.fill_units != 0:
                fills += 1
                fill = {
                    "target_units": step.target_units,
                    "bounded_target_units": step.bounded_target_units,
                    "order_intent": step.order_intent,
                    "order_units": step.order_units,
                    "fill_units": step.fill_units,
                    "difference_reason": list(step.difference_reason),
                }
        if units == 0:
            entry_session = None
        elif entry_session is None:
            entry_session = session
        held = 0 if units == 0 or entry_session is None else session - entry_session
        evaluation = ss.evaluate_strategy(strategy, validated[: index + 1], held_sessions=held)
        strategy_target = None
        if evaluation.available:
            if evaluation.exit_hit:
                strategy_target = 0
            elif evaluation.entry_hit:
                equity_now = cash + units * price
                strategy_target = (equity_now * evaluation.target_weight_bps) // (10_000 * price)
            else:
                strategy_target = units
        elif not set(evaluation.reason_codes) <= {"INSUFFICIENT_HISTORY", "DIV_ZERO"}:
            raise _reject("EVALUATION_UNAVAILABLE", ",".join(evaluation.reason_codes))

        # A carried position starts on day zero. Neither a blocked sale nor a
        # partial fill resets its age. Retry at each next close until relieved.
        risk_exit = units > 0 and held >= host_holding
        if risk_exit:
            pending = (0, "RISK_EXIT")
        elif strategy_target is None:
            pending = (units, "POSITION_CAP") if units > unit_cap else None
        elif evaluation.exit_hit:
            pending = (0, "EXIT_SIGNAL")
        elif evaluation.entry_hit:
            pending = (strategy_target, "ENTRY_SIGNAL")
        else:
            pending = (units, None)
        market_value = units * price
        rows.append(
            {
                "session": session,
                "price": price,
                "held_sessions": held,
                "evaluation": {
                    "available": evaluation.available,
                    "entry_hit": evaluation.entry_hit,
                    "exit_hit": evaluation.exit_hit,
                    "held_sessions": evaluation.held_sessions,
                    "target_weight_bps": evaluation.target_weight_bps,
                    "reason_codes": list(evaluation.reason_codes),
                    "digest": evaluation.digest,
                },
                "fill": fill,
                "order": order,
                "pending_control": pending[1] if pending is not None else None,
                "risk_unresolved": risk_exit or units > unit_cap,
                "pending_target_units": pending[0] if pending is not None else None,
                "cash": cash,
                "units": units,
                "market_value": market_value,
                "equity": cash + market_value,
            }
        )

    ledger_digest = _object_digest(rows)
    last_price = validated[-1][price_field]
    final_equity = cash + units * last_price
    initial_equity = config.initial_cash + config.initial_units * validated[0][price_field]
    if initial_equity == 0:
        net_return = "0"
    else:
        net_return = str(Fraction(final_equity - initial_equity, initial_equity))
    summary = {
        "final_cash": cash,
        "final_units": units,
        "final_market_value": units * last_price,
        "final_equity": final_equity,
        "fees": total_fees,
        "fills": fills,
        "net_return": net_return,
        "ledger_digest": ledger_digest,
    }
    return ReplayResult(rows=tuple(rows), summary=summary, ledger_digest=ledger_digest)


def legacy_replay_result(current: ReplayResult) -> ReplayResult:
    """Project recomputed rows onto the original read-only ledger schema.

    The old engine labelled simultaneous exits as ordinary exits. A difference
    in actual holdings or cash is not adaptable and must fail archive matching.
    """
    rows: list[dict] = []
    for row in current.rows:
        old = {k: v for k, v in row.items() if k not in {"order", "pending_control", "risk_unresolved"}}
        fill = old["fill"]
        if rows and fill and rows[-1]["evaluation"]["exit_hit"]:
            old["fill"] = {
                **fill,
                "difference_reason": [
                    "EXIT_SIGNAL" if reason == "RISK_EXIT" else reason
                    for reason in fill["difference_reason"]
                ],
            }
        rows.append(old)
    digest = _object_digest(rows)
    return ReplayResult(tuple(rows), {**current.summary, "ledger_digest": digest}, digest)
