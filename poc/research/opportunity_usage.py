"""Freeze local reservations and transport outcomes separately from role decisions."""

from __future__ import annotations

import re
from dataclasses import asdict
from hashlib import sha256

from poc.model_gateway.call_gate import CallReference, CallRejected, TransportReceipt, _digest
from poc.model_gateway.research_roles_v2 import (
    GATE_REASONS,
    MAX_RESPONSE,
    RoleRequestV2,
    complete_gate_result,
    controlled_payload,
    messages_for,
    reservation_refusal,
    role_reservation,
    role_token_bounds,
    token_exposure,
    transport_digest,
)
from poc.research.mission_spec import MissionLimits
from poc.scheduler.agent_roster import AgentId

SCHEMA = "AutonomousRoundArchive.v7"
_FIELDS = {"reserved", "reserved_units", "state", "sent", "intent_key", "receipt"}
_GATE_FIELDS = {"reason", "message_digest", "input_limit", "output_limit"}


def _sent(usage):
    if usage["state"] == "DISPATCH_INTENT" or usage.get("reason") in (
        "UNACKNOWLEDGED_INTENT",
        "RECEIPT_UNAVAILABLE",
    ):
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
            "output_cap": call["output_cap"],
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


def _check_gate(request, usage, code, current):
    fields = _FIELDS | _GATE_FIELDS
    if current:
        fields |= {"output_cap", "request_hash", "header", "config_output"}
        header = usage["header"]
        if (
            set(header)
            != {"model", "endpoint", "config_revision", "timeout_seconds", "temperature"}
            or not re.fullmatch("role-endpoint:[0-9a-f]{64}", header["endpoint"])
            or type(usage["config_output"]) is not int
            or usage["output_cap"] != min(usage["config_output"], MAX_RESPONSE)
            or usage["output_limit"] > usage["config_output"]
        ):
            raise ValueError("invalid role grant")
        bounds = {
            "input": usage["reserved_units"] - usage["output_cap"],
            "output": usage["output_cap"],
        }
        wire = controlled_payload(request, messages_for(request), header, bounds)
        if usage["message_digest"] != sha256(wire).hexdigest() or len(wire) > usage["input_limit"]:
            raise ValueError("role message or allowance mismatch")
        if not re.fullmatch("[0-9a-f]{64}", usage["request_hash"]):
            raise ValueError("missing original request reference")
    if set(usage) != fields:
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
    reasons = GATE_REASONS.get(usage["state"], ())
    if current and usage["state"] == "UNKNOWN":
        reasons += ("RECEIPT_UNAVAILABLE",)
    state = usage["state"]
    if usage["reason"] not in reasons or ((state != "SETTLED") != (code == "CALL_UNSETTLED")):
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
    if "rejected_usage" in call or (
        raw is None and (mock or code not in ("CALL_REJECTED", "TOKEN_BOUND_EXCEEDED"))
    ):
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


def _check_usage(request, call, usage, denied, units, current):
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
    if current and reserved:
        usage = dict(usage)
        commitment = usage.pop("evidence_digest")
        transport = {
            k: v for k, v in usage.items() if k not in ("reserved", "reserved_units", "sent")
        }
        if commitment != transport_digest(
            request.mission_id, call["call_id"], call["status"], transport
        ):
            raise ValueError("role ledger entry mismatch")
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
        _check_gate(request, usage, code, current)
        return
    fields = _FIELDS
    if current and (denied or call["model_source"] != "MOCK"):
        fields = _FIELDS | {"output_cap"}
    if (
        expected is None
        or usage["state"] != expected
        or set(usage) != fields
        or usage["intent_key"] is not None
    ):
        raise ValueError("transport state does not explain the role outcome")


def request_terms(call, cap):
    """Rebuild the enforceable role allowance, including a refused local reservation."""
    usage = call["usage"]
    local = usage["state"] == "LOCAL_DENIAL"
    if ("output_cap" in call) != local or (local and call["output_cap"] != usage["output_cap"]):
        raise ValueError("local output limit mismatch")
    output = MAX_RESPONSE if call["model_source"] == "MOCK" else usage["output_cap"]
    if local and usage["output_cap"] != output:
        raise ValueError("inconsistent denied role cap")
    return role_token_bounds(cap, output)


def reconcile_usage(archive, stats, gate):
    """Read the original intent only. Never rewrite an archive or resume a failed role."""
    updates = []
    if archive["schema"] != SCHEMA or gate is None:
        return updates
    for call in archive["role_calls"]:
        usage = call["usage"]
        if usage["state"] not in ("UNKNOWN", "DISPATCH_INTENT", "ACKNOWLEDGED", "RESERVED"):
            continue
        ref = CallReference(archive["mission_id"], usage["intent_key"], usage["request_hash"])
        try:
            outcome = gate.recorded_result(ref)
        except Exception:  # noqa: BLE001 - keep the frozen state and the full hold
            updates.append({"intent_key": ref.intent_key, "lookup": "UNAVAILABLE"})
            continue
        if outcome is None:
            continue
        if getattr(outcome, "intent_key", ref.intent_key) != ref.intent_key:
            raise ValueError("receipt belongs to a different intent")
        if not complete_gate_result(outcome, ref.intent_key):
            updates.append({"intent_key": ref.intent_key, "lookup": "INCOMPLETE"})
            continue
        if outcome.state == usage["state"] and outcome.reason == usage["reason"]:
            continue
        # Only a definitive state can release the original hold. An acknowledged
        # inbox is evidence of sending but is not yet a settlement.
        sent = _sent({"state": outcome.state, "reason": outcome.reason})
        if sent is None:
            continue
        if usage["sent"] is True and not sent:
            raise ValueError("recorded dispatch contradicts the archive")
        if usage["sent"] is None:
            stats["unknown_dispatches"] -= 1
        stats["calls"] += int(sent) - int(usage["sent"] is True)
        change = {
            "round_no": call["round_no"],
            "call_id": call["call_id"],
            "intent_key": ref.intent_key,
            "request_hash": ref.request_hash,
            "state": outcome.state,
            "reason": outcome.reason,
        }
        if outcome.state == "CANCELLED":
            stats["pending_units"] -= usage["reserved_units"]
        elif outcome.state == "SETTLED":
            receipt = outcome.receipt
            if (
                receipt is None
                or receipt.actual_minor
                or receipt.input_tokens > usage["input_limit"]
                or receipt.output_tokens > usage["output_limit"]
            ):
                raise ValueError("recovered receipt exceeds original permit")
            stats["pending_units"] -= usage["reserved_units"]
            stats["settled"] += 1
            stats["input_tokens"] += receipt.input_tokens
            stats["output_tokens"] += receipt.output_tokens
            stats["tokens"] += receipt.input_tokens + receipt.output_tokens
            stats["overrun_tokens"] = max(
                0, stats["tokens"] - archive["limits"]["tokens_per_round"]
            )
            change["receipt"] = asdict(receipt)
        updates.append(change)
    return updates


def usage_stats(archive):
    """Rebuild totals without consulting live services. v6 used estimated holds."""
    current = archive["schema"] == SCHEMA
    exposure = 0
    exceeded = False
    limits = MissionLimits(**archive["limits"])
    calls = archive["role_calls"]
    reserved = sends = units = settled = inputs = outputs = cost = accepted = unknown = 0
    for index, call in enumerate(calls):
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
        if current:
            input_cap, claim = request_terms(call, input_cap)
        denied = reservation_refusal(limits, reserved, exposure + claim) is not None
        usage = call.get("usage")
        _check_usage(request, call, usage, denied, claim, current)
        exposure += token_exposure(usage, claim) if current else claim
        reserved += usage["reserved"]
        units += usage["reserved_units"]
        sends += usage["sent"] is True
        unknown += usage["sent"] is None
        accepted += call["status"] == "SETTLED"
        receipt = _settlement(call, usage, input_cap)
        if receipt is not None:
            exceeded = current and (
                receipt.input_tokens > input_cap or receipt.output_tokens > claim - input_cap
            )
            if exceeded != (call["error_code"] == "TOKEN_BOUND_EXCEEDED"):
                raise ValueError("unexplained role limit breach")
            if exceeded and (
                index != len(calls) - 1
                or call["status"] != "REJECTED"
                or call["raw"] is not None
                or archive["terminal_status"] != "FAILED"
                or archive["reason"] != "ROLE_REJECTED"
                or archive["failure_codes"] != ["TOKEN_BOUND_EXCEEDED"]
            ):
                raise ValueError("role limit breach must stop the round")
            settled += 1
            inputs += receipt.input_tokens
            outputs += receipt.output_tokens
            cost += receipt.actual_minor
    if (inputs + outputs > limits.tokens_per_round and not exceeded) or cost > limits.cost_minor:
        raise ValueError("settled usage exceeds mission limits")
    return {
        **(
            {
                "pending_units": exposure - inputs - outputs,
                "overrun_tokens": max(0, inputs + outputs - limits.tokens_per_round),
            }
            if current
            else {}
        ),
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
