"""Versioned five-role contract; only LAB mock and injected DEV transport.

The host owns the exact authorized request and gate policy. No credentials,
provider client, arbitrary prompt or raw research data enter this adapter.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
from threading import Lock
from time import monotonic

from poc.model_gateway.call_gate import CallGate, CallRequest, TransportReceipt
from poc.model_gateway.lab_roles import (
    _PROMPTS,
    LabModelRequest,
    LabRoleGateway,
    _identifier,
    validate_role_decision,
)
from poc.model_gateway.offline import Usage
from poc.model_gateway.role_model_config import RoleModelConfig, RoleModelConfigService
from poc.model_gateway.role_router import (
    RoleCallRejected,
    RoleMessage,
    RoleModelRouter,
    messages_digest,
)
from poc.scheduler.agent_roster import AgentId

SCHEMA = "ResearchRole.v1"
_MAX_RESPONSE = 512


class ResearchRoleRejected(RoleCallRejected):
    """Rejected without disclosing raw provider content."""


class _Repairable(ResearchRoleRejected):
    pass


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


@dataclass(frozen=True, slots=True)
class ResearchRoleRequest:
    mission_id: str
    round_no: int
    task_id: str
    call_id: str
    role: AgentId
    refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            not all(_identifier(value) for value in (self.mission_id, self.task_id, self.call_id))
            or type(self.round_no) is not int
            or not 1 <= self.round_no <= 3
            or type(self.role) is not AgentId
            or self.role not in _PROMPTS
            or type(self.refs) is not tuple
            or len(self.refs) > 3
            or not all(_identifier(ref) for ref in self.refs)
            or len(set(self.refs)) != len(self.refs)
        ):
            raise ResearchRoleRejected("invalid research request scope")


@dataclass(frozen=True, slots=True)
class ResearchRoleReply:
    request: ResearchRoleRequest
    decision: dict[str, object]
    schema: str
    model: str
    model_source: str
    prompt_digest: str
    response_digest: str
    usage: Usage
    artifact_ref: str
    attempt_refs: tuple[str, ...]


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ResearchRoleRejected("duplicate response field")
        result[key] = value
    return result


def _constant(_: str) -> object:
    raise ResearchRoleRejected("invalid JSON constant")


def _load(raw: bytes) -> object:
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)


def _decision(request: ResearchRoleRequest, raw: bytes) -> dict[str, object]:
    if not raw.strip() or len(raw) > _MAX_RESPONSE:
        raise ResearchRoleRejected("empty or oversized response")
    try:
        body = _load(raw)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        # Only diagnose a single trailing comma if ALL remaining data already
        # satisfies the role schema. Never accept or echo the malformed body.
        candidate = re.sub(rb",\s*}\s*$", b"}", raw, count=1)
        if candidate != raw:
            try:
                validate_role_decision(request.role, _load(candidate), request.refs)
            except (ValueError, RecursionError):
                pass
            else:
                raise _Repairable("TRAILING_COMMA") from None
        raise ResearchRoleRejected("invalid role JSON") from None
    try:
        return validate_role_decision(request.role, body, request.refs)
    except ValueError:
        raise ResearchRoleRejected("role schema or reference rejected") from None


def config_binding(config: RoleModelConfig) -> tuple[str, str]:
    """Opaque registry endpoint and exact metadata revision, never key or URL."""
    return "role-endpoint:" + _digest(config.base_url.encode()), f"role-config:{config.revision}"


FixtureResponse = Callable[[CallRequest, bytes], tuple[bytes, int, int]]
Permit = Callable[[int, str], CallRequest]


class FixtureRoleTransport:
    """Trusted injected TEST_TRANSPORT seam; raw artifacts remain in process.

    ponytail: bounded ephemeral storage only; restart with no artifact is not
    replayable. T12 owns durable protected artifacts and actual provider deadlines.
    """

    def __init__(self, fixture: FixtureResponse) -> None:
        self._fixture = fixture
        self._artifacts: dict[tuple[str, str], bytes] = {}
        self._lock = Lock()

    def __call__(self, request: CallRequest, payload: bytes) -> TransportReceipt:
        envelope = json.loads(payload)
        if "role_limits" in envelope:
            # The outer gate checks the full wire envelope and the original grant.
            # Only the fixture sees the narrower, digest-bound model allowance.
            bounds = envelope["role_limits"]
            request = replace(
                request,
                max_input_tokens=min(request.max_input_tokens, bounds["input"]),
                max_output_tokens=min(request.max_output_tokens, bounds["output"]),
            )
        started = monotonic()
        raw, input_tokens, output_tokens = self._fixture(request, payload)
        if monotonic() - started >= envelope["timeout_seconds"]:
            raise TimeoutError("fixture deadline elapsed")
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE:
            raise ResearchRoleRejected("fixture response exceeds storage bounds")
        digest = _digest(raw)
        receipt = TransportReceipt(0, input_tokens, output_tokens, digest)
        with self._lock:
            if len(self._artifacts) >= 128:
                raise ResearchRoleRejected("fixture artifact capacity exhausted")
            self._artifacts[(request.intent_key, digest)] = raw
        return receipt

    def read(self, intent_key: str, digest: str) -> bytes:
        with self._lock:
            raw = self._artifacts.get((intent_key, digest))
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE or _digest(raw) != digest:
            raise ResearchRoleRejected("response artifact missing or mismatched")
        return raw


def _scope(request: ResearchRoleRequest, approved: ResearchRoleRequest) -> None:
    if type(request) is not ResearchRoleRequest or request != approved:
        raise ResearchRoleRejected("request differs from authorized context")


class ControlledResearchRoles:
    """Only one scoped context, with a separately authorized attempt for repair."""

    def __init__(
        self, configs: RoleModelConfigService, gate: CallGate, approved: ResearchRoleRequest
    ) -> None:
        if type(gate) is not CallGate or type(gate.transport) is not FixtureRoleTransport:
            raise ResearchRoleRejected("only controlled TEST_TRANSPORT is available")
        _scope(approved, approved)
        if any(re.fullmatch(r"[0-9a-f]{64}", ref) is None for ref in approved.refs):
            raise ResearchRoleRejected("controlled context requires opaque digest references")
        self._router = RoleModelRouter(configs)
        self._gate, self._transport, self._approved = gate, gate.transport, approved

    def invoke(self, request: ResearchRoleRequest, *, permit: Permit) -> ResearchRoleReply:
        _scope(request, self._approved)
        original = self._router.preflight_metadata(request.role)
        endpoint, revision = config_binding(original)
        attempts: list[str] = []
        reason = None
        for attempt in (1, 2):
            if self._gate.transport is not self._transport:
                raise ResearchRoleRejected("controlled transport changed")
            messages = (
                RoleMessage("system", f"{SCHEMA}/{request.role.value}\n{_PROMPTS[request.role]}"),
                RoleMessage("user", _encode({"refs": request.refs}).decode()),
            )
            if reason is not None:
                messages += (
                    RoleMessage("user", f"Repair reason: {reason}. Return strict JSON only."),
                )
            prompt_digest = messages_digest(messages)
            payload = _encode(
                {
                    "schema": SCHEMA,
                    "role": request.role.value,
                    "call_id_digest": _digest(request.call_id.encode()),
                    "model": original.model,
                    "endpoint": endpoint,
                    "config_revision": revision,
                    "timeout_seconds": original.timeout_seconds,
                    "temperature": original.temperature,
                    "messages": [[message.role, message.content] for message in messages],
                }
            )
            digest = _digest(payload)
            authorization = permit(attempt, digest)
            if (
                type(authorization) is not CallRequest
                or authorization.mission != request.mission_id
                or authorization.round_id != str(request.round_no)
                or authorization.stage != request.task_id
                or authorization.role != request.role.value
                or authorization.attempt != attempt
                or authorization.message_digest != digest
                or authorization.endpoint != endpoint
                or authorization.permission_version != revision
                or authorization.model != original.model
                or authorization.purpose != "research-role"
                or authorization.max_output_tokens > original.max_tokens
                or self._router.preflight_metadata(request.role) != original
            ):
                raise ResearchRoleRejected(
                    "permit or model configuration differs from exact request"
                )
            result = self._gate.invoke(authorization, payload)
            if result.state != "SETTLED" or result.receipt is None:
                raise ResearchRoleRejected("model call did not settle")
            receipt = result.receipt
            raw = self._transport.read(result.intent_key, receipt.response_digest)
            artifact = f"test-role-response:{result.intent_key}:{receipt.response_digest}"
            attempts.append(artifact)
            try:
                decision = _decision(request, raw)
            except _Repairable as exc:
                if attempt == 2:
                    raise ResearchRoleRejected("bounded repair exhausted") from None
                reason = str(exc)
                continue
            return ResearchRoleReply(
                request,
                decision,
                SCHEMA,
                original.model,
                "TEST_TRANSPORT",
                prompt_digest,
                receipt.response_digest,
                Usage(receipt.input_tokens, receipt.output_tokens),
                artifact,
                tuple(attempts),
            )
        raise AssertionError("unreachable")


class MockResearchRoles:
    """Explicit old LAB mock; no network fallback, same validated decision schema."""

    def __init__(self, gateway: LabRoleGateway, approved: ResearchRoleRequest) -> None:
        _scope(approved, approved)
        if type(gateway) is not LabRoleGateway:
            raise ResearchRoleRejected("explicit LAB mock gateway required")
        self._gateway, self._approved = gateway, approved

    def invoke(self, request: ResearchRoleRequest) -> ResearchRoleReply:
        _scope(request, self._approved)
        reply = self._gateway.invoke(
            LabModelRequest(
                request.call_id,
                request.mission_id,
                request.round_no,
                request.task_id,
                request.role,
                request.refs,
            )
        )
        decision = validate_role_decision(request.role, reply.decision, request.refs)
        # Existing LAB ledger carries the raw response digest, not the raw bytes.
        artifact = f"lab-call:{request.mission_id}:{request.call_id}:{reply.response_digest}"
        return ResearchRoleReply(
            request,
            decision,
            SCHEMA,
            reply.model_id,
            "MOCK",
            reply.prompt_digest,
            reply.response_digest,
            reply.usage,
            artifact,
            (artifact,),
        )
