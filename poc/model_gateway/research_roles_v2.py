"""ResearchRole.v2 contract: eight mission roles, two controlled adapters.

The host owns refs, context, quotas and validation. A04's prompt is generated
from ``strategy_prompt_schema()`` so registered operators stay in lockstep with
the validator. A03/A05/A07 are host deterministic roles validated by the same
schema as model roles. No provider client, arbitrary prompt or raw data enters
this adapter; TEST_TRANSPORT is a trusted injected fixture seam only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from time import monotonic

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from poc.model_gateway.call_gate import (
    CallGate,
    CallReference,
    CallRejected,
    CallRequest,
    CallResult,
    TransportReceipt,
)
from poc.model_gateway.lab_roles import _identifier
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.model_gateway.research_roles import (
    FixtureRoleTransport,
    _encode,
    config_binding,
)
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import (
    RoleCallRejected,
    RoleMessage,
    RoleModelRouter,
    messages_digest,
)
from poc.research.hypothesis_contract import (
    HypothesisContractRejected,
    ResourceLimits,
    hypothesis_from_raw,
    nominated_opportunities,
    opportunity_from_raw,
    research_decision_from_raw,
    validate_topic_choice,
)
from poc.research.mission_spec import MissionLimits
from poc.research.strategy_spec_v2 import (
    InvalidStrategySpec,
    compile_strategy_spec,
    strategy_prompt_schema,
    validate_strategy_spec,
)
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.task_requests import MAX_WORKER_ROUNDS
from poc.security.control import SafetyControl

SCHEMA = "ResearchRole.v2"
MAX_RESPONSE = 512
MAX_REFS = 64
MAX_CONTEXT_BYTES = 2048

MODEL_ROLES = frozenset(
    {AgentId.A00, AgentId.A01, AgentId.A02, AgentId.A04, AgentId.A09}
)
HOST_ROLES = frozenset({AgentId.A03, AgentId.A05, AgentId.A07})
ROLES = MODEL_ROLES | HOST_ROLES

_TOKEN = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_HOST_PROMPTS = {
    AgentId.A03: "Validate the authorized window and report timing/split quality.",
    AgentId.A05: "Report the host backtest result for the frozen candidate.",
    AgentId.A07: "Apply the host deterministic policy risk rule.",
}
_PROMPTS = {
    AgentId.A00: (
        "Return a ResearchDecision JSON object (decision_id, action, selected_ref, "
        "alternatives, rejected_reasons, memory_refs, expected_information, "
        "cost_ceiling, change_from_parent). Follow refs and context only. "
        "Include all offered topics in alternatives and explain every rejection. "
        "Select the topic ref or abstain with NO_OP. For a diagnosed repair "
        "keep the parent topic and cite the parent archive in memory_refs. Change one "
        "explainable assumption via action REVISE or CHANGE_METHOD."
    ),
    AgentId.A01: (
        "Return an Opportunity JSON object (opportunity_id, market, pool_ref, "
        "candidate_refs, as_of, period, feature_refs, observed_facts, regime, "
        "quality_flags). For multiple candidates instead return {opportunities: "
        "[{topic_ref, evidence_ref, feature, fact}]} with one entry per candidate. "
        "Cite only that candidate's snapshots and authorized features."
    ),
    AgentId.A02: (
        "Return a Hypothesis JSON object (mechanism, alternative, domain, "
        "signal_time, direction, holding, benchmark, prediction, falsifier, "
        "permitted_features, parameter_space, negative_control[, title]). "
        "When context supplies a parent_hypothesis, change at least one core "
        "field; title-only changes are rejected."
    ),
    AgentId.A09: (
        "Return an archive disposition JSON object {ref, disposition: KEEP|REJECT, "
        "reason}. Reject requires a non-empty reason."
    ),
}


class ResearchRoleV2Rejected(RoleCallRejected):
    """Rejected without disclosing raw provider content."""

    def __init__(self, message: str, code: str = "ROLE_REJECTED") -> None:
        super().__init__(message)
        self.code = code
        self.raw: str | None = None
        self.raw_hex: str | None = None
        self.rejected_usage: dict[str, int] | None = None


class RoleBudgetExhausted(RoleCallRejected):
    """Host-side MissionLimits quota; stops the mission, not a repair signal."""

    def __init__(self, message: str, *, output_cap: int | None = None) -> None:
        super().__init__(message)
        self.output_cap = output_cap


def _digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ResearchRoleV2Rejected("duplicate response field", "DUPLICATE_FIELD")
        result[key] = value
    return result


def _constant(_: str) -> object:
    raise ResearchRoleV2Rejected("invalid JSON constant", "INVALID_JSON")


def _load(raw: bytes) -> object:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise ResearchRoleV2Rejected("invalid role JSON", "INVALID_JSON") from None


def _exact(body: object, fields: set[str], *, role: AgentId) -> dict[str, object]:
    if not isinstance(body, dict) or set(body) != fields:
        raise ResearchRoleV2Rejected(
            f"{role.value} must contain exactly the declared fields", "INVALID_FIELD"
        )
    return body


def _tokens(value: object, field: str, *, allow_empty: bool) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or len(value) > 16
        or not all(type(item) is str and _TOKEN.fullmatch(item) for item in value)
        or len(set(value)) != len(value)
        or (not value and not allow_empty)
    ):
        raise ResearchRoleV2Rejected(f"invalid {field}", "INVALID_FIELD")
    return tuple(value)


def _context_value(context: Mapping[str, object], key: str) -> object:
    if key not in context:
        raise ResearchRoleV2Rejected(f"missing context {key}", "INVALID_FIELD")
    return context[key]


def _validate_host(
    role: AgentId, body: dict[str, object], refs: tuple[str, ...], context: Mapping[str, object]
) -> dict[str, object]:
    if role is AgentId.A03:
        _exact(body, {"ref", "status", "quality_flags", "reason_codes", "window"}, role=role)
        status = body["status"]
        if status not in ("AVAILABLE", "REJECT"):
            raise ResearchRoleV2Rejected("invalid A03 status", "INVALID_FIELD")
        reasons = _tokens(body["reason_codes"], "reason_codes", allow_empty=status == "AVAILABLE")
        _tokens(body["quality_flags"], "quality_flags", allow_empty=True)
        if status == "REJECT" and not reasons:
            raise ResearchRoleV2Rejected("A03 reject requires a reason", "NO_REASON")
        window = _exact(body["window"], {"as_of", "train_end", "oos_end"}, role=role)
        expected = _context_value(context, "window")
        if not isinstance(expected, Mapping):
            raise ResearchRoleV2Rejected("invalid context window", "INVALID_FIELD")
        if any(window[key] != expected.get(key) for key in ("as_of", "train_end", "oos_end")):
            raise ResearchRoleV2Rejected("A03 window differs from host window", "WINDOW_MISMATCH")
    elif role is AgentId.A05:
        _exact(body, {"ref", "status", "candidate_id", "fill_count", "reason_codes"}, role=role)
        status = body["status"]
        candidate = body["candidate_id"]
        if status not in ("COMPLETED", "REJECT") or type(candidate) is not str or not _identifier(candidate):
            raise ResearchRoleV2Rejected("invalid A05 result", "INVALID_FIELD")
        if type(body["fill_count"]) is not int or body["fill_count"] < 0:
            raise ResearchRoleV2Rejected("invalid A05 fill_count", "INVALID_FIELD")
        reasons = _tokens(body["reason_codes"], "reason_codes", allow_empty=status == "COMPLETED")
        if status == "REJECT" and not reasons:
            raise ResearchRoleV2Rejected("A05 reject requires a reason", "NO_REASON")
    elif role is AgentId.A07:
        _exact(body, {"ref", "status", "reason_codes"}, role=role)
        status = body["status"]
        if status not in ("PASS", "REJECT"):
            raise ResearchRoleV2Rejected("invalid A07 status", "INVALID_FIELD")
        reasons = _tokens(body["reason_codes"], "reason_codes", allow_empty=status == "PASS")
        if status == "REJECT" and not reasons:
            raise ResearchRoleV2Rejected("A07 reject requires a reason", "NO_REASON")
        expected = context.get("risk_status")
        if type(expected) is str and status != expected:
            raise ResearchRoleV2Rejected("A07 status differs from host policy risk", "RISK_MISMATCH")
    else:
        raise ResearchRoleV2Rejected("not a host role", "INVALID_ROLE")
    if type(body["ref"]) is not str or body["ref"] not in refs:
        raise ResearchRoleV2Rejected("role ref is not allowed", "REFERENCE_NOT_ALLOWED")
    return body


def _reviewed_topics(context, refs):
    """Validate the bounded A09 projection again when parsing frozen A00 evidence."""
    items = context["reviewed_memory"]
    fields = {
        "memory_id",
        "source",
        "topic",
        "cause",
        "counterexample",
        "retest",
        "end",
        "visible_at",
        "consumed_oos",
    }
    topics = {}
    try:
        if type(items) is not list or not 1 <= len(items) <= 3:
            raise ValueError
        cutoff = datetime.fromisoformat(context["decision_time"])
        offered = {row["topic_ref"] for row in context["opportunities"]}
        for item in items:
            if type(item) is not dict or set(item) != fields:
                raise ValueError
            source, key = item["source"], item["memory_id"]
            end = datetime.fromisoformat(item["end"])
            visible = datetime.fromisoformat(item["visible_at"])
            if (
                not re.fullmatch("[0-9a-f]{64}", source)
                or key != "KM" + source[:30].upper()
                or key not in refs
                or key in topics
                or item["topic"] not in offered
                or item["cause"]
                not in {"COST", "SAMPLE", "SIGNAL", "EXECUTION", "REGIME", "NO_FILL", "SUCCESS"}
                or any(
                    not isinstance(item[k], str) or not item[k].strip() or len(item[k]) > 160
                    for k in ("counterexample", "retest")
                )
                or type(item["consumed_oos"]) is not bool
                or not end <= visible <= cutoff
                or (item["consumed_oos"] and end >= cutoff)
            ):
                raise ValueError
            topics[key] = item["topic"]
    except (KeyError, TypeError, ValueError):
        raise ResearchRoleV2Rejected("invalid reviewed summary", "INVALID_FIELD") from None
    return topics


def validate_decision(
    role: AgentId,
    body: object,
    refs: tuple[str, ...],
    context: Mapping[str, object],
) -> dict[str, object]:
    """Validate any V2 role output against the same contracts the host uses."""
    if type(role) is not AgentId or role not in ROLES:
        raise ResearchRoleV2Rejected("unknown V2 role", "INVALID_ROLE")
    if not isinstance(context, Mapping):
        raise ResearchRoleV2Rejected("invalid role context", "INVALID_FIELD")
    try:
        encoded = _encode(dict(context))
    except (TypeError, ValueError):
        raise ResearchRoleV2Rejected("invalid role context", "INVALID_FIELD") from None
    if len(encoded) > MAX_CONTEXT_BYTES:
        raise ResearchRoleV2Rejected("invalid role context", "INVALID_FIELD")
    if role in HOST_ROLES:
        return _validate_host(role, dict(body) if isinstance(body, Mapping) else body, refs, context)
    if role is AgentId.A01:
        decision_time = _context_value(context, "decision_time")
        if "candidates" in context:
            nominated_opportunities(
                body, candidates=context["candidates"], allowed_refs=refs,
                pool_ref=context["pool_ref"], decision_time=decision_time,
            )
            return body
        opportunity = opportunity_from_raw(body, allowed_refs=refs, decision_time=decision_time)
        for key in ("market", "period"):
            expected = context.get(key)
            if expected is not None and getattr(opportunity, key) != expected:
                raise ResearchRoleV2Rejected(f"opportunity {key} differs from host", "FIELD_MISMATCH")
        pool = context.get("pool_ref")
        if pool is not None and opportunity.pool_ref != pool:
            raise ResearchRoleV2Rejected("opportunity pool differs from host", "FIELD_MISMATCH")
        return body  # type: ignore[return-value]
    if role is AgentId.A00:
        raw_limits = context.get("resource_limits")
        if not isinstance(raw_limits, Mapping) or set(raw_limits) != {
            "max_cost_ceiling",
            "max_alternatives",
            "max_memory_refs",
        }:
            raise ResearchRoleV2Rejected("missing host resource limits", "INVALID_FIELD")
        limits = ResourceLimits(
            max_cost_ceiling=raw_limits["max_cost_ceiling"],
            max_alternatives=raw_limits["max_alternatives"],
            max_memory_refs=raw_limits["max_memory_refs"],
        )
        decision = research_decision_from_raw(
            body, allowed_refs=refs, resource_limits=limits
        )
        if "opportunities" in context:
            validate_topic_choice(
                decision, tuple(item["topic_ref"] for item in context["opportunities"]),
                parent_topic=context.get("parent_topic"),
            )
        required = context.get("required_actions")
        # A parent authorizes a revision, never an obligation to spend another trial.
        abstain = "opportunities" in context and decision.action in (
            "NO_OP", "WAIT_NEW_DATA", "STOP", "PAUSE"
        )
        if required and not abstain and (
            not isinstance(required, list) or decision.action not in required
        ):
            raise ResearchRoleV2Rejected(
                "decision action violates round policy", "ACTION_NOT_ALLOWED"
            )
        parent = context.get("parent_ref")
        if "reviewed_memory" in context:
            topics = _reviewed_topics(context, refs)
            for key in decision.memory_refs:
                if key != parent and (
                    key not in topics or (not abstain and topics[key] != decision.selected_ref)
                ):
                    raise ResearchRoleV2Rejected("memory topic mismatch", "INVALID_FIELD")
        if type(parent) is str and parent not in decision.memory_refs:
            raise ResearchRoleV2Rejected(
                "round decision must cite parent ref", "MISSING_PARENT_REF"
            )
        if not abstain and context.get("require_change_from_parent") is True and (
            decision.action not in ("REVISE", "CHANGE_METHOD")
            or not decision.change_from_parent
        ):
            raise ResearchRoleV2Rejected(
                "round 2 decision must make one explainable change",
                "CHANGE_REQUIRED",
            )
        return body  # type: ignore[return-value]
    if role is AgentId.A02:
        parent_raw = context.get("parent_hypothesis")
        parent = (
            hypothesis_from_raw(parent_raw, allowed_refs=refs)
            if parent_raw is not None
            else None
        )
        if context.get("require_material_change") is True and parent is None:
            raise ResearchRoleV2Rejected("material change requires a parent", "MISSING_PARENT")
        hypothesis_from_raw(body, allowed_refs=refs, parent=parent)
        return body  # type: ignore[return-value]
    if role is AgentId.A04:
        spec = validate_strategy_spec(body)
        compile_strategy_spec(spec)
        for key in ("market", "period", "execution_ref"):
            expected = context.get(key)
            if type(expected) is str and spec[key] != expected:
                raise ResearchRoleV2Rejected(f"strategy {key} differs from host", "FIELD_MISMATCH")
        return spec
    # A09
    _exact(body, {"ref", "disposition", "reason"}, role=role)
    if body["disposition"] not in ("KEEP", "REJECT"):
        raise ResearchRoleV2Rejected("invalid A09 disposition", "INVALID_FIELD")
    if (
        type(body["reason"]) is not str
        or len(body["reason"]) > 500
        or "\n" in body["reason"]
        or (body["disposition"] == "REJECT" and not body["reason"].strip())
    ):
        raise ResearchRoleV2Rejected("invalid A09 reason", "INVALID_FIELD")
    if type(body["ref"]) is not str or body["ref"] not in refs:
        raise ResearchRoleV2Rejected("A09 ref is not allowed", "REFERENCE_NOT_ALLOWED")
    return body  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class RoleRequestV2:
    mission_id: str
    round_no: int
    task_id: str
    call_id: str
    role: AgentId
    refs: tuple[str, ...] = ()
    context: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        if (
            not all(_identifier(value) for value in (self.mission_id, self.task_id, self.call_id))
            or type(self.round_no) is not int
            or not 1 <= self.round_no <= MAX_WORKER_ROUNDS
            or type(self.role) is not AgentId
            or self.role not in ROLES
            or type(self.refs) is not tuple
            or len(self.refs) > MAX_REFS
            or not all(_identifier(ref) for ref in self.refs)
            or len(set(self.refs)) != len(self.refs)
            or self.context is None
            or not isinstance(self.context, Mapping)
            or not all(type(key) is str for key in self.context)
        ):
            raise ResearchRoleV2Rejected("invalid research request scope", "INVALID_REQUEST")
        encoded = _encode(dict(self.context))
        if len(encoded) > MAX_CONTEXT_BYTES:
            raise ResearchRoleV2Rejected("role context exceeds bounds", "INVALID_REQUEST")

    @property
    def digest(self) -> str:
        return _digest(
            _encode(
                {
                    "mission_id": self.mission_id,
                    "round_no": self.round_no,
                    "task_id": self.task_id,
                    "call_id": self.call_id,
                    "role": self.role.value,
                    "refs": list(self.refs),
                    "context": dict(self.context or {}),
                }
            )
        )


@dataclass(frozen=True, slots=True)
class V2RoleReply:
    request: RoleRequestV2
    decision: dict[str, object]
    schema: str
    model: str
    model_source: str
    prompt_digest: str
    response_digest: str
    usage: Usage
    artifact_ref: str
    attempt_refs: tuple[str, ...]
    raw: str = ""


def role_prompt(role: AgentId) -> str:
    if type(role) is not AgentId:
        raise ResearchRoleV2Rejected("unknown V2 role", "INVALID_ROLE")
    if role is AgentId.A04:
        return str(strategy_prompt_schema()["prompt"])
    if role in _PROMPTS:
        return _PROMPTS[role]
    if role in _HOST_PROMPTS:
        return _HOST_PROMPTS[role]
    raise ResearchRoleV2Rejected("unknown V2 role", "INVALID_ROLE")


def messages_for(request: RoleRequestV2) -> tuple[RoleMessage, ...]:
    if type(request) is not RoleRequestV2:
        raise ResearchRoleV2Rejected("invalid research request", "INVALID_REQUEST")
    return (
        RoleMessage("system", f"{SCHEMA}/{request.role.value}\n{role_prompt(request.role)}"),
        RoleMessage(
            "user",
            _encode({"refs": list(request.refs), "context": dict(request.context or {})}).decode(),
        ),
    )


def _parse(request: RoleRequestV2, raw: bytes) -> dict[str, object]:
    if not raw.strip() or len(raw) > MAX_RESPONSE:
        raise ResearchRoleV2Rejected("empty or oversized response", "INVALID_RESPONSE")
    body = _load(raw)
    try:
        return validate_decision(request.role, body, request.refs, request.context or {})
    except ResearchRoleV2Rejected:
        raise
    except HypothesisContractRejected as exc:
        raise ResearchRoleV2Rejected(str(exc), exc.code) from None
    except InvalidStrategySpec as exc:
        raise ResearchRoleV2Rejected(str(exc), exc.code) from None
    except (TypeError, ValueError):
        raise ResearchRoleV2Rejected("role schema or reference rejected", "INVALID_OUTPUT") from None


GATE_REASONS = {
    "RESERVED": ("BOUND_RESERVED", "ZERO_COST_FACT"),
    "DISPATCH_INTENT": ("ONE_SHOT_PERMIT_CONSUMED",),
    "ACKNOWLEDGED": ("RECEIPT_INBOX",),
    "SETTLED": ("ZERO_COST_SETTLED", "LEDGER_COMMITTED"),
    "CANCELLED": ("PRE_DISPATCH_DENIED",),
    "UNKNOWN": ("TRANSPORT_UNCERTAIN", "BOUND_VIOLATION", "UNACKNOWLEDGED_INTENT"),
}


def complete_gate_result(result: CallResult | None, intent_key: str) -> bool:
    """Neither an empty return nor a receipt-less settlement proves an outcome."""
    if (
        not isinstance(result, CallResult)
        or result.intent_key != intent_key
        or not isinstance(result.state, str)
        or result.reason not in GATE_REASONS.get(result.state, ())
    ):
        return False
    if result.state in ("ACKNOWLEDGED", "SETTLED"):
        return isinstance(result.receipt, TransportReceipt)
    return result.receipt is None


class V2CallLedger:
    """Durable per-round request/response ledger bounded by MissionLimits."""

    def __init__(
        self, control: SafetyControl, *, fence: int, mission_id: str, limits: MissionLimits,
        legacy_claims: bool = False, worker_bound: bool = False,
    ) -> None:
        if control.engine.dialect.name != "sqlite" or not _identifier(mission_id):
            raise ResearchRoleV2Rejected("V2 requires SQLite and a host-issued mission id")
        if not isinstance(limits, MissionLimits):
            raise ResearchRoleV2Rejected("V2 ledger requires MissionLimits")
        self._control, self._fence, self._mission, self._limits = control, fence, mission_id, limits
        self._legacy_claims = legacy_claims
        self._worker_bound = worker_bound

    @contextmanager
    def _authority(self) -> Iterator[Connection]:
        with self._control.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            self._control.assert_allowed(conn, self._fence)
            conn.execute(
                text("""
                CREATE TABLE IF NOT EXISTS aqs_v33_role_calls (
                    mission TEXT NOT NULL, round_no INTEGER NOT NULL, call_id TEXT NOT NULL,
                    task_id TEXT NOT NULL, role TEXT NOT NULL, model TEXT NOT NULL,
                    model_source TEXT NOT NULL, request_digest TEXT NOT NULL,
                    prompt_digest TEXT NOT NULL, reserved_units INTEGER NOT NULL,
                    status TEXT NOT NULL, response_digest TEXT, input_tokens INTEGER,
                    output_tokens INTEGER, cost_minor INTEGER, call_ref TEXT, transport TEXT,
                    PRIMARY KEY(mission, call_id))
            """)
            )
            # Older rows stay NULL. A rejected role alone says nothing about dispatch.
            if not any(
                c.name == "transport"
                for c in conn.exec_driver_sql("PRAGMA table_info(aqs_v33_role_calls)")
            ):
                conn.exec_driver_sql("ALTER TABLE aqs_v33_role_calls ADD COLUMN transport TEXT")
            yield conn

    def reserve(
        self,
        *,
        round_no: int,
        call_id: str,
        task_id: str,
        role: AgentId,
        model: str,
        model_source: str,
        request_digest: str,
        prompt_digest: str,
        reserved_units: int,
        output_cap: int | None = None,
    ) -> None:
        if (
            type(round_no) is not int
            or not 1 <= round_no <= (
                min(self._limits.rounds, MAX_WORKER_ROUNDS)
                if self._worker_bound and model_source == "MOCK" else 2
            )
            or type(role) is not AgentId
            or role not in MODEL_ROLES
            or not all(_identifier(value) for value in (call_id, task_id, model))
            or model_source not in ("MOCK", "TEST_TRANSPORT")
            or type(reserved_units) is not int
            or reserved_units <= 0
            or re.fullmatch(r"[0-9a-f]{64}", request_digest) is None
            or re.fullmatch(r"[0-9a-f]{64}", prompt_digest) is None
        ):
            raise ResearchRoleV2Rejected("invalid ledger reservation", "INVALID_REQUEST")
        with self._authority() as conn:
            rows = conn.execute(
                text("""
                SELECT reserved_units, transport FROM aqs_v33_role_calls
                WHERE mission = :mission AND round_no = :round
            """),
                {"mission": self._mission, "round": round_no},
            ).all()
            # BEGIN IMMEDIATE covers the read, decision and INSERT. A transport
            # settlement replaces its hold even if the role rejected the output.
            units = sum(
                token_exposure(json.loads(row.transport) if row.transport else None, row.reserved_units)
                for row in rows
            )
            if self._legacy_claims:
                # v4 non-exploration hosts also enforce the original cumulative
                # claim ceiling: their frozen role protocol cannot release holds.
                units = max(units, sum(row.reserved_units for row in rows))
            refusal = reservation_refusal(self._limits, len(rows), units + reserved_units)
            if refusal:
                raise RoleBudgetExhausted(refusal, output_cap=output_cap)
            try:
                written = conn.execute(
                    text("""
                    INSERT INTO aqs_v33_role_calls (
                        mission, round_no, call_id, task_id, role, model, model_source,
                        request_digest, prompt_digest, reserved_units, status
                    ) VALUES
                        (:mission, :round, :call_id, :task_id, :role, :model, :source,
                         :request_digest, :prompt_digest, :units, 'RESERVED')
                """),
                    {
                        "mission": self._mission,
                        "round": round_no,
                        "call_id": call_id,
                        "task_id": task_id,
                        "role": role.value,
                        "model": model,
                        "source": model_source,
                        "request_digest": request_digest,
                        "prompt_digest": prompt_digest,
                        "units": reserved_units,
                    },
                )
            except IntegrityError:
                raise ResearchRoleV2Rejected("call id already reserved", "DUPLICATE_CALL") from None
            if written.rowcount != 1:
                raise ResearchRoleV2Rejected("call id already reserved", "DUPLICATE_CALL")

    def finish(
        self,
        *,
        call_id: str,
        status: str,
        transport: dict[str, object],
        response_digest: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_minor: int = 0,
        call_ref: str | None = None,
    ) -> None:
        if status not in ("SETTLED", "REJECTED"):
            raise ResearchRoleV2Rejected("invalid ledger terminal status", "INVALID_STATUS")
        if type(cost_minor) is not int or cost_minor < 0:
            raise ResearchRoleV2Rejected("invalid cost", "INVALID_FIELD")
        if input_tokens is not None and (type(input_tokens) is not int or input_tokens < 0):
            raise ResearchRoleV2Rejected("invalid input tokens", "INVALID_FIELD")
        if output_tokens is not None and (type(output_tokens) is not int or output_tokens < 0):
            raise ResearchRoleV2Rejected("invalid output tokens", "INVALID_FIELD")
        with self._authority() as conn:
            projected = conn.execute(
                text("""
                SELECT COALESCE(SUM(cost_minor), 0) + :cost FROM aqs_v33_role_calls
                WHERE mission = :mission
            """),
                {"mission": self._mission, "cost": cost_minor},
            ).scalar_one()
            if projected > self._limits.cost_minor:
                raise RoleBudgetExhausted("cost budget exhausted")
            # Commit the role/intent/receipt binding before the host projects
            # it into an archive. Do not export leases or authorization metadata.
            transport = {
                **transport,
                "evidence_digest": transport_digest(self._mission, call_id, status, transport),
            }
            updated = conn.execute(
                text("""
                UPDATE aqs_v33_role_calls SET status = :status, response_digest = :digest,
                    input_tokens = :input, output_tokens = :output, cost_minor = :cost,
                    call_ref = :call_ref, transport = :transport
                WHERE mission = :mission AND call_id = :call_id AND status = 'RESERVED'
            """),
                {
                    "mission": self._mission,
                    "call_id": call_id,
                    "status": status,
                    "digest": response_digest,
                    "input": input_tokens,
                    "output": output_tokens,
                    "cost": cost_minor,
                    "call_ref": call_ref,
                    "transport": _encode(transport).decode(),
                },
            )
            if updated.rowcount != 1:
                raise ResearchRoleV2Rejected("unknown or finalized call", "UNKNOWN_CALL")


def read_role_calls(control: SafetyControl, mission_id: str) -> list[dict[str, object]]:
    """Read-only evidence view; returns every recorded V2 role call."""
    with control.engine.connect() as conn:
        exists = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'aqs_v33_role_calls'")
        ).scalar_one_or_none()
        if exists is None:
            return []
        query = text("""
            SELECT * FROM aqs_v33_role_calls WHERE mission = :mission
            ORDER BY round_no, call_id
        """)
        rows = conn.execute(query, {"mission": mission_id}).mappings().all()
    return [
        {**row, "transport": json.loads(row["transport"]) if row.get("transport") else None}
        for row in rows
    ]


V2MockFixture = Callable[[RoleRequestV2, tuple[RoleMessage, ...]], Fixture]
V2Permit = Callable[[RoleRequestV2, int, str], CallRequest]


def role_reservation(messages: tuple[RoleMessage, ...]) -> tuple[int, int]:
    """Input byte cap and units claimed before the response is known."""
    cap = sum(len(m.content.encode("utf-8", errors="surrogatepass")) for m in messages)
    return cap, (cap + MAX_RESPONSE + 3) // 4


# Local synthetic adapters only. This is an enforced request ceiling, not
# an estimate of how a real provider would tokenize a long registry prompt.
LAB_INPUT_CEILING = 8192


def role_token_bounds(input_bytes: int, output_cap: int) -> tuple[int, int]:
    if type(output_cap) is not int or not 1 <= output_cap <= MAX_RESPONSE:
        raise ValueError("invalid role output limit")
    input_cap = min(input_bytes, LAB_INPUT_CEILING)
    return input_cap, input_cap + output_cap


def transport_digest(mission, call_id, status, transport):
    return _digest(_encode([mission, call_id, status, transport]))


def token_exposure(transport, reserved_units):
    """Return one debit per request, never both a settled receipt and its hold."""
    if transport is None:
        return reserved_units
    if transport["state"] in ("NOT_SENT", "CANCELLED", "LOCAL_DENIAL"):
        return 0
    if transport["state"] != "SETTLED":
        return reserved_units
    receipt = TransportReceipt(**transport["receipt"])
    return receipt.input_tokens + receipt.output_tokens


def reservation_refusal(limits: MissionLimits, count: int, projected_units: int) -> str | None:
    if count >= limits.model_calls_per_round:
        return "model call limit exhausted"
    if projected_units > limits.tokens_per_round:
        return "token budget exhausted"
    return None


def mock_usage_valid(usage: Usage, input_cap: int) -> bool:
    return (
        usage.input_tokens <= input_cap
        and usage.output_tokens <= MAX_RESPONSE
        and usage.cached_input_tokens == 0
        and usage.other_units == 0
    )


class MockResearchRolesV2:
    """Explicit MOCK adapter; same request/validation/ledger as TEST_TRANSPORT."""

    def __init__(
        self,
        control: SafetyControl,
        *,
        fence: int,
        mission_id: str,
        limits: MissionLimits,
        mock: V2MockFixture,
        explore: bool = True,
        guard: Callable[[], None] | None = None,
        worker_bound: bool = False,
    ) -> None:
        self._guard = guard
        self._explore = explore
        if not callable(mock):
            raise ResearchRoleV2Rejected("explicit V2 mock fixture required")
        self._ledger = V2CallLedger(
            control, fence=fence, mission_id=mission_id, limits=limits, legacy_claims=not explore,
            worker_bound=worker_bound and guard is not None,
        )
        self._mission, self._mock = mission_id, mock

    def invoke(self, request: RoleRequestV2) -> V2RoleReply:
        if (
            type(request) is not RoleRequestV2
            or request.mission_id != self._mission
            or request.role not in MODEL_ROLES
        ):
            raise ResearchRoleV2Rejected("request scope differs from MOCK adapter", "INVALID_REQUEST")
        messages = messages_for(request)
        prompt_digest = messages_digest(messages)
        input_cap, reserved = role_reservation(messages)
        if self._explore:
            input_cap, reserved = role_token_bounds(input_cap, MAX_RESPONSE)
        if self._guard is not None:
            self._guard()
        self._ledger.reserve(
            round_no=request.round_no,
            call_id=request.call_id,
            task_id=request.task_id,
            role=request.role,
            model="aqs-mock-v2",
            model_source="MOCK",
            request_digest=request.digest,
            prompt_digest=prompt_digest,
            reserved_units=reserved,
            output_cap=MAX_RESPONSE if self._explore else None,
        )
        if self._guard is not None:
            try:
                self._guard()
            except Exception:
                # Reservation succeeded, but the fixture never received the request.
                self._ledger.finish(
                    call_id=request.call_id,
                    status="REJECTED",
                    transport={"state": "NOT_SENT", "intent_key": None, "receipt": None},
                )
                raise
        started = monotonic()
        raw: str | None = None
        transport = {"state": "FIXTURE_ERROR", "intent_key": None, "receipt": None}
        try:
            fixture = self._mock(request, messages)
            if type(fixture) is not Fixture or fixture.outcome is not Outcome.RESPONSE:
                raise ResearchRoleV2Rejected("MOCK fixture did not return a response", "FIXTURE_ERROR")
            if monotonic() - started >= 2:
                raise ResearchRoleV2Rejected("MOCK fixture exceeded its deadline", "FIXTURE_ERROR")
            raw, usage = fixture.summary, fixture.usage
            if (
                not isinstance(raw, str)
                or not 0 < len(raw) <= MAX_RESPONSE
                or len(raw.encode("utf-8", errors="surrogatepass")) > MAX_RESPONSE
            ):
                raise ResearchRoleV2Rejected("MOCK response or usage exceeds bounds", "FIXTURE_ERROR")
            if not isinstance(usage, Usage) or not mock_usage_valid(usage, input_cap):
                # A well-formed response may be refused before parsing. Never count
                # these untrusted units as a settlement.
                rejected = ResearchRoleV2Rejected("MOCK usage exceeds bounds", "FIXTURE_ERROR")
                rejected.rejected_usage = asdict(usage) if isinstance(usage, Usage) else {}
                raise rejected
            raw_bytes = raw.encode("utf-8", errors="surrogatepass")
            digest = _digest(raw_bytes)
            receipt = TransportReceipt(0, usage.input_tokens, usage.output_tokens, digest)
            transport.update(state="SETTLED", receipt=asdict(receipt))
            decision = _parse(request, raw_bytes)
        except Exception as exc:
            if isinstance(exc, RoleBudgetExhausted):
                raise
            self._ledger.finish(call_id=request.call_id, status="REJECTED", transport=transport)
            if isinstance(exc, ResearchRoleV2Rejected):
                if exc.raw is None and isinstance(raw, str):
                    exc.raw = raw
                raise
            if isinstance(exc, (HypothesisContractRejected, InvalidStrategySpec)):
                rejected = ResearchRoleV2Rejected(str(exc), getattr(exc, "code", "INVALID_OUTPUT"))
                rejected.raw = raw
                raise rejected from None
            raise ResearchRoleV2Rejected("MOCK fixture or output rejected", "FIXTURE_ERROR") from None
        artifact = f"v2-mock:{request.mission_id}:{request.call_id}:{digest}"
        self._ledger.finish(
            call_id=request.call_id,
            status="SETTLED",
            transport=transport,
            response_digest=digest,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_minor=0,
            call_ref=artifact,
        )
        return V2RoleReply(
            request,
            decision,
            SCHEMA,
            "aqs-mock-v2",
            "MOCK",
            prompt_digest,
            digest,
            Usage(usage.input_tokens, usage.output_tokens),
            artifact,
            (artifact,),
            raw,
        )


def controlled_payload(request, messages, header, bounds):
    """Encode the same authorized wire content for dispatch and frozen verification."""
    return _encode({
        "schema": SCHEMA,
        "role": request.role.value,
        "call_id_digest": _digest(request.call_id.encode()),
        **header,
        "messages": [[message.role, message.content] for message in messages],
        **({"role_limits": bounds} if bounds else {}),
    })


class ControlledResearchRolesV2:
    """Controlled TEST_TRANSPORT adapter through the existing CallGate seam."""

    def __init__(
        self,
        configs: RoleModelConfigService,
        gate: CallGate,
        *,
        control: SafetyControl,
        fence: int,
        mission_id: str,
        limits: MissionLimits,
        explore: bool = True,
    ) -> None:
        self._explore = explore
        if type(gate) is not CallGate or type(gate.transport) is not FixtureRoleTransport:
            raise ResearchRoleV2Rejected("only controlled TEST_TRANSPORT is available", "INVALID_TRANSPORT")
        if not _identifier(mission_id):
            raise ResearchRoleV2Rejected("invalid mission id", "INVALID_REQUEST")
        self._router = RoleModelRouter(configs)
        self._gate, self._transport, self._mission = gate, gate.transport, mission_id
        self._ledger = V2CallLedger(
            control, fence=fence, mission_id=mission_id, limits=limits, legacy_claims=not explore
        )

    def invoke(self, request: RoleRequestV2, *, permit: V2Permit) -> V2RoleReply:
        if (
            type(request) is not RoleRequestV2
            or request.mission_id != self._mission
            or request.role not in MODEL_ROLES
        ):
            raise ResearchRoleV2Rejected("request scope differs from controlled adapter", "INVALID_REQUEST")
        original = self._router.preflight_metadata(request.role)
        endpoint, revision = config_binding(original)
        messages = messages_for(request)
        prompt_digest = messages_digest(messages)
        input_cap, reserved = role_reservation(messages)
        output_cap = min(original.max_tokens, MAX_RESPONSE)
        if self._explore:
            input_cap, reserved = role_token_bounds(input_cap, output_cap)
        header = {
            "model": original.model,
            "endpoint": endpoint,
            "config_revision": revision,
            "timeout_seconds": original.timeout_seconds,
            "temperature": original.temperature,
        }
        bounds = {"input": input_cap, "output": output_cap} if self._explore else None
        payload = controlled_payload(request, messages, header, bounds)
        digest = _digest(payload)
        self._ledger.reserve(
            round_no=request.round_no,
            call_id=request.call_id,
            task_id=request.task_id,
            role=request.role,
            model=original.model,
            model_source="TEST_TRANSPORT",
            request_digest=request.digest,
            prompt_digest=prompt_digest,
            reserved_units=reserved,
            output_cap=output_cap if self._explore else None,
        )
        raw: bytes | None = None
        transport = {"state": "NOT_SENT", "intent_key": None, "receipt": None}
        if self._explore:
            transport["output_cap"] = output_cap
        try:
            authorization = permit(request, 1, digest)
            if (
                self._gate.transport is not self._transport
                or type(authorization) is not CallRequest
                or authorization.mission != request.mission_id
                or authorization.round_id != str(request.round_no)
                or authorization.stage != request.task_id
                or authorization.role != request.role.value
                or authorization.attempt != 1
                or authorization.message_digest != digest
                or authorization.endpoint != endpoint
                or authorization.permission_version != revision
                or authorization.model != original.model
                or authorization.purpose != "research-role"
                or len(payload) > authorization.max_input_tokens
                or authorization.max_output_tokens > original.max_tokens
                or self._router.preflight_metadata(request.role) != original
            ):
                raise ResearchRoleV2Rejected(
                    "permit or model configuration differs from exact request", "INVALID_PERMIT"
                )
            # Once the gate is entered, neither an exception nor an unavailable
            # journal establishes that the transport did not run.
            ref = CallReference.from_request(authorization)
            pending = {
                **transport,
                "state": "UNKNOWN",
                "reason": "RECEIPT_UNAVAILABLE",
                "intent_key": ref.intent_key,
                "request_hash": ref.request_hash,
                "header": header,
                "config_output": original.max_tokens,
                "message_digest": digest,
                "input_limit": authorization.max_input_tokens,
                "output_limit": authorization.max_output_tokens,
            }
            lost_return = False
            try:
                result = self._gate.invoke(authorization, payload)
                if not complete_gate_result(result, ref.intent_key):
                    raise ResearchRoleV2Rejected("incomplete gate result", "CALL_UNSETTLED")
            except Exception as failure:
                try:
                    result = self._gate.recorded_result(authorization)
                except Exception as unavailable:
                    transport = pending
                    raise ResearchRoleV2Rejected(
                        "original receipt unavailable", "CALL_UNSETTLED"
                    ) from unavailable
                if not complete_gate_result(result, ref.intent_key):
                    if result is None and isinstance(failure, CallRejected):
                        raise
                    transport = pending
                    raise ResearchRoleV2Rejected(
                        "dispatch outcome not established", "CALL_UNSETTLED"
                    ) from failure
                lost_return = True
            transport = pending
            transport.update(
                state=result.state,
                reason=result.reason,
                receipt=asdict(result.receipt)
                if result.state == "SETTLED" and result.receipt is not None
                else None,
            )
            if result.state != "SETTLED" or result.receipt is None:
                raise ResearchRoleV2Rejected("model call did not settle", "CALL_UNSETTLED")
            if self._explore and (
                result.receipt.input_tokens > input_cap
                or result.receipt.output_tokens > output_cap
            ):
                raise ResearchRoleV2Rejected(
                    "settled usage exceeded role authorization", "TOKEN_BOUND_EXCEEDED"
                )
            if lost_return:
                raise ResearchRoleV2Rejected("controlled call did not return", "CALL_REJECTED")
            receipt = result.receipt
            raw = self._transport.read(result.intent_key, receipt.response_digest)
            artifact = f"v2-role:{result.intent_key}:{receipt.response_digest}"
            decision = _parse(request, raw)
        except Exception as exc:
            self._ledger.finish(call_id=request.call_id, status="REJECTED", transport=transport)
            if isinstance(exc, RoleBudgetExhausted):
                raise
            message = str(exc)
            if isinstance(exc, ResearchRoleV2Rejected):
                if exc.raw is None and raw is not None:
                    # Replacement characters lose the bytes that caused INVALID_JSON.
                    try:
                        exc.raw = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        exc.raw = raw.decode("utf-8", errors="replace")
                        exc.raw_hex = raw.hex()
                raise
            if isinstance(exc, (HypothesisContractRejected, InvalidStrategySpec)):
                rejected = ResearchRoleV2Rejected(message, getattr(exc, "code", "INVALID_OUTPUT"))
                rejected.raw = None if raw is None else raw.decode("utf-8", errors="replace")
                raise rejected from None
            if isinstance(exc, CallRejected) and any(
                word in message.lower() for word in ("budget", "cap exceeded", "quota")
            ):
                raise RoleBudgetExhausted(message) from None
            rejected = ResearchRoleV2Rejected("controlled call or output rejected", "CALL_REJECTED")
            rejected.raw = None if raw is None else raw.decode("utf-8", errors="replace")
            raise rejected from None
        self._ledger.finish(
            call_id=request.call_id,
            status="SETTLED",
            transport=transport,
            response_digest=receipt.response_digest,
            input_tokens=receipt.input_tokens,
            output_tokens=receipt.output_tokens,
            cost_minor=receipt.actual_minor,
            call_ref=artifact,
        )
        return V2RoleReply(
            request,
            decision,
            SCHEMA,
            original.model,
            "TEST_TRANSPORT",
            prompt_digest,
            receipt.response_digest,
            Usage(receipt.input_tokens, receipt.output_tokens),
            artifact,
            (artifact,),
            raw.decode("utf-8", errors="replace"),
        )
