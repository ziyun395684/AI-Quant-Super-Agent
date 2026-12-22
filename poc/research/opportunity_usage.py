"""Freeze local reservations and transport outcomes separately from role decisions."""

from __future__ import annotations

import re
from hashlib import sha256

from poc.model_gateway.call_gate import CallRejected, TransportReceipt, _digest
from poc.model_gateway.research_roles_v2 import (
    MAX_RESPONSE,
    RoleRequestV2,
    messages_for,
    reservation_refusal,
    role_reservation,
)
from poc.research.mission_spec import MissionLimits
from poc.scheduler.agent_roster import AgentId

_FIELDS = {"reserved", "reserved_units", "state", "sent", "intent_key", "receipt"}
_GATE_FIELDS = {"reason", "message_digest", "input_limit", "output_limit"}


def _sent(usage):
    if usage["state"] == "DISPATCH_INTENT" or usage.get("reason") == "UNACKNOWLEDGED_INTENT":
        # An intent surviving a crash does not prove transport was entered.
        return None
    return usage["state"] in ("SETTLED", "FIXTURE_ERROR", "UNKNOWN", "ACKNOWLEDGED")


def freeze_usage(call, row):
    """Only the host's durable ledger may supply usage, including on parse failure."""
    if row is None:
        return {
            "reserved": False,
            "reserved_units": 0,
            "state": "LOCAL_DENIAL",
            "sent": False,
            "intent_key": None,
            "receipt": None,
        }
    if any(
        row[k] != call[k]
        for k in (
            "call_id",
            "task_id",
            "role",
            "request_digest",
            "status",
            "model_source",
            "round_no",
        )
    ) or not isinstance(row["transport"], dict):
        raise ValueError("missing or mismatched role transport evidence")
    transport = row["transport"]
    return {
        **transport,
        "reserved": True,
        "reserved_units": row["reserved_units"],
        "sent": _sent(transport),
    }


def _check_gate(request, usage, code):
    if set(usage) != _FIELDS | _GATE_FIELDS:
        raise ValueError("missing gate evidence")
    slot = _digest(
        [
            request.mission_id,
            str(request.round_no),
            request.task_id,
            request.role.value,
            1,
        ]
    )
    digest = usage["message_digest"]
    if (
        not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or usage["intent_key"] != _digest([slot, digest])
        or any(type(usage[k]) is not int or usage[k] <= 0 for k in ("input_limit", "output_limit"))
    ):
        raise ValueError("gate intent mismatch")
    reasons = {
        "RESERVED": ("BOUND_RESERVED", "ZERO_COST_FACT"),
        "DISPATCH_INTENT": ("ONE_SHOT_PERMIT_CONSUMED",),
        "ACKNOWLEDGED": ("RECEIPT_INBOX",),
        "SETTLED": ("ZERO_COST_SETTLED", "LEDGER_COMMITTED"),
        "CANCELLED": ("PRE_DISPATCH_DENIED",),
        "UNKNOWN": ("TRANSPORT_UNCERTAIN", "BOUND_VIOLATION", "UNACKNOWLEDGED_INTENT"),
    }
    state = usage["state"]
    if usage["reason"] not in reasons.get(state, ()) or (
        (state != "SETTLED") != (code == "CALL_UNSETTLED")
    ):
        raise ValueError("gate outcome mismatch")


def _settlement(call, usage, input_cap):
    mock = call["model_source"] == "MOCK"
    raw = call["raw"]
    code = call["error_code"]
    accepted = call["status"] == "SETTLED"
    if usage["state"] != "SETTLED":
        if accepted or usage["receipt"] is not None or (raw is not None and not mock):
            raise ValueError("unsettled transport cannot have a receipt or decision")
        return None
    if "rejected_usage" in call or (raw is None and (mock or code != "CALL_REJECTED")):
        raise ValueError("invalid transport settlement")
    try:
        receipt = TransportReceipt(**usage["receipt"])
    except (CallRejected, TypeError) as exc:
        raise ValueError("invalid transport receipt") from exc
    if raw is not None:
        body = (
            bytes.fromhex(call["raw_hex"])
            if "raw_hex" in call
            else raw.encode("utf-8", errors="surrogatepass")
        )
        if sha256(body).hexdigest() != receipt.response_digest:
            raise ValueError("transport response mismatch")
    if (
        receipt.actual_minor != 0
        or receipt.input_tokens > (input_cap if mock else usage["input_limit"])
        or receipt.output_tokens > (MAX_RESPONSE if mock else usage["output_limit"])
    ):
        raise ValueError("transport usage exceeds authorization")
    if accepted and (
        call["input_tokens"] != receipt.input_tokens
        or call["output_tokens"] != receipt.output_tokens
        or call["response_digest"] != receipt.response_digest
        or (
            not mock
            and call["call_ref"] != f"v2-role:{usage['intent_key']}:{receipt.response_digest}"
        )
    ):
        raise ValueError("role and transport receipts differ")
    return receipt


def _check_usage(request, call, usage, denied, units):
    reserved = not denied
    if (
        not isinstance(usage, dict)
        or not _FIELDS <= set(usage)
        or usage["reserved"] is not reserved
        or type(usage["reserved_units"]) is not int
        or usage["reserved_units"] != (0 if denied else units)
        or usage["sent"] is not _sent(usage)
    ):
        raise ValueError("invalid reservation or dispatch")
    code = call["error_code"]
    if denied:
        expected = "LOCAL_DENIAL" if code == "BUDGET_EXHAUSTED" else None
    elif call["model_source"] == "MOCK":
        expected = "FIXTURE_ERROR" if code == "FIXTURE_ERROR" else "SETTLED"
    elif code in ("INVALID_PERMIT", "BUDGET_EXHAUSTED") or usage["state"] == "NOT_SENT":
        expected = (
            "NOT_SENT" if code in ("INVALID_PERMIT", "BUDGET_EXHAUSTED", "CALL_REJECTED") else None
        )
    else:
        _check_gate(request, usage, code)
        return
    if (
        expected is None
        or usage["state"] != expected
        or set(usage) != _FIELDS
        or usage["intent_key"] is not None
    ):
        raise ValueError("transport state does not explain the role outcome")


def usage_stats(archive):
    """Rebuild v6 totals from the frozen evidence without accessing any live services."""
    limits = MissionLimits(**archive["limits"])
    calls = archive["role_calls"]
    reserved = sends = units = settled = inputs = outputs = cost = accepted = unknown = 0
    for call in calls:
        request = RoleRequestV2(
            archive["mission_id"],
            archive["round_no"],
            call["task_id"],
            call["call_id"],
            AgentId(call["role"]),
            tuple(call["refs"]),
            call["context"],
        )
        input_cap, claim = role_reservation(messages_for(request))
        denied = reservation_refusal(limits, reserved, units + claim) is not None
        usage = call.get("usage")
        _check_usage(request, call, usage, denied, claim)
        reserved += usage["reserved"]
        units += usage["reserved_units"]
        sends += usage["sent"] is True
        unknown += usage["sent"] is None
        accepted += call["status"] == "SETTLED"
        receipt = _settlement(call, usage, input_cap)
        if receipt is not None:
            settled += 1
            inputs += receipt.input_tokens
            outputs += receipt.output_tokens
            cost += receipt.actual_minor
    if inputs + outputs > limits.tokens_per_round or cost > limits.cost_minor:
        raise ValueError("settled usage exceeds mission limits")
    return {
        "requests": len(calls),
        "reservations": reserved,
        "local_denials": len(calls) - reserved,
        "calls": sends,
        "unknown_dispatches": unknown,
        "settled": settled,
        "accepted_calls": accepted,
        "rejected_calls": len(calls) - accepted,
        "reserved_units": units,
        "input_tokens": inputs,
        "output_tokens": outputs,
        "tokens": inputs + outputs,
        "cost_minor": cost,
        "source": archive["model_source"],
    }
