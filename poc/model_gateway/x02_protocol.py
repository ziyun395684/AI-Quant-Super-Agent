"""Fixed ResearchRole.v1 A02 messages and pure chat-completion receipt checks.

No transport, configurator or metering authority. The caller authenticates the
meter and its charge basis independently before using this protocol.
"""

from __future__ import annotations

import re
from hashlib import sha256

from poc.model_gateway.call_gate import CallReference, CallRejected, CallRequest
from poc.model_gateway.flash_preflight import FLASH_MODELS
from poc.model_gateway.lab_roles import _PROMPTS
from poc.model_gateway.research_roles import (
    SCHEMA,
    ResearchRoleRejected,
    ResearchRoleRequest,
    _decision,
    _encode,
    _load,
)
from poc.scheduler.agent_roster import AgentId

REF = "SYNTHETIC-REFERENCE"
CONTEXT = ResearchRoleRequest("x02", 1, "single", "x02-synthetic", AgentId.A02, (REF,))
INPUT_BYTES = 2048
OUTPUT_BYTES = 256
# Independent personal verification plans. Legacy installations keep their
# original limits and signatures. Tokens are not serialized response bytes.
VERIFICATION_TOKENS = 8192
VERIFICATION_BYTES = 65536
RESPONSE_BYTES = 4096


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def _require(ok):
    if not ok:
        raise CallRejected("invalid A02 completion or meter binding")


def build_request(model: str, output_limit: int) -> bytes:
    """The host supplies its frozen model version and token limit, never a prompt."""
    _require(type(model) is str and re.fullmatch(r"[a-zA-Z0-9._:-]{1,96}", model))
    _require(type(output_limit) is int and output_limit > 0)
    raw = _encode(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": f"{SCHEMA}/A02\n{_PROMPTS[AgentId.A02]}"},
                {"role": "user", "content": _encode({"refs": [REF]}).decode()},
            ],
            "stream": False,
            "temperature": 0,
            "max_tokens": output_limit,
            "response_format": {"type": "json_object"},
            **({"thinking": {"type": "disabled"}} if model in FLASH_MODELS else {}),
        }
    )
    _require(len(raw) <= INPUT_BYTES)
    return raw


def check_completion(raw: bytes, request: CallRequest, meter: dict) -> dict:
    """Require exact envelope, wire digests, trusted integer counts and zero charge."""
    try:
        return _check(raw, request, meter)
    except (KeyError, IndexError, TypeError, ValueError, RecursionError, ResearchRoleRejected):
        raise CallRejected("invalid bounded A02 envelope") from None


def _check(raw, request, meter):
    _require(type(raw) is bytes and 0 < len(raw) <= RESPONSE_BYTES and type(meter) is dict)
    sent = build_request(request.model, request.max_output_tokens)
    _require(request.role == "A02" and request.message_digest == digest(sent))
    obj = _load(raw)
    text = obj["choices"][0]["message"]["content"]
    _require(type(text) is str and len(text.encode()) <= OUTPUT_BYTES)
    _require(type(obj["id"]) is str and re.fullmatch(r"[a-zA-Z0-9._:-]{1,96}", obj["id"]))
    incoming = meter["input_tokens"]
    outgoing = meter["output_tokens"]
    _require(type(incoming) is int and 0 < incoming <= request.max_input_tokens)
    _require(type(outgoing) is int and int(bool(text)) <= outgoing <= request.max_output_tokens)
    _require(
        type(meter["charge_basis"]) is str
        and re.fullmatch(r"[A-Z0-9_]{1,64}", meter["charge_basis"])
    )
    expected = {
        "id": obj["id"],
        "model": request.model,
        "object": "chat.completion",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}
        ],
        "usage": {
            "prompt_tokens": incoming,
            "completion_tokens": outgoing,
            "total_tokens": incoming + outgoing,
        },
    }
    # Canonical JSON preserves the distinction between true, 1 and 1.0.
    _require(_encode(obj) == _encode(expected))
    facts = {
        "intent": request.intent_key,
        "service_id": obj["id"],
        "request_digest": request.message_digest,
        "response_digest": digest(raw),
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "actual_minor": 0,
        "charge_basis": meter["charge_basis"],
    }
    _require(_encode(meter) == _encode(facts))
    try:
        decision = _decision(CONTEXT, text.encode())
    except ResearchRoleRejected:
        decision = None
    return {
        **facts,
        "request_binding": CallReference.from_request(request).request_hash,
        "content_digest": digest(text.encode()),
        "decision": decision,
        "model": request.model,
        "role": "A02",
        "schema": SCHEMA,
        "input_bytes": len(sent),
        "output_bytes": len(text.encode()),
        "response_bytes": len(raw),
    }
