"""One research lease, three fixed roles, exact anonymous wire, no arbitrary URL or text."""

import json
import re
import socket
import threading
import time
from contextlib import closing, suppress
from datetime import UTC, datetime

from poc.dashboard.model_access import Access
from poc.model_gateway.call_gate import CallGate, CallPolicy, CallRequest, EstimatedReceipt
from poc.model_gateway.research_roles import _load
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_channel import open_channel
from poc.model_gateway.x02_provider import VERIFICATION_BYTES, _BoundedResponse, _read_json
from poc.research import t18_comparison as comparison
from poc.research import t18_protocol as p
from poc.research.t18_mission import CALLS, ID
from poc.security.model_secret_store import validate_api_key


def decode(content):
    data = _load(content.encode("utf8"))
    p.require(type(data) is dict, "shape")
    # Reject non-finite exponents and invalid Unicode before the value can
    # reach a decision, refusal check or immutable archive.
    p.canon(data)
    return data


def parse_reply(raw):
    data = _load(raw)
    p.require(
        type(data) is dict
        and data.get("model") == p.MODEL
        and data.get("object") == "chat.completion"
        and type(data.get("id")) is str
        and 0 < len(data["id"]) <= 256
        and type(data.get("usage")) is dict,
        "provider",
    )
    return data


def content(data):
    choices = data.get("choices")
    p.require(type(choices) is list and len(choices) == 1 and type(choices[0]) is dict, "choices")
    msg = choices[0].get("message")
    p.require(
        choices[0].get("finish_reason") == "stop"
        and type(msg) is dict
        and msg.get("role") == "assistant"
        and type(msg.get("content")) is str
        and not msg.get("tool_calls")
        and not msg.get("function_call")
        and msg.get("refusal") is None,
        "assistant",
    )
    return decode(msg["content"])


def failure_code(reply, answer, error):
    """Distinguish provider or syntax failures from a documented research refusal."""
    choices = reply.get("choices")
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
    if isinstance(choice, dict):
        if choice.get("finish_reason") == "length":
            return "TRUNCATED_REPLY"
        if choice.get("finish_reason") == "content_filter":
            return "FILTERED_REPLY"
        message = choice.get("message")
        if isinstance(message, dict) and message.get("refusal") is not None:
            return "PROVIDER_REFUSAL"
    if answer is None:
        return "INVALID_ROLE_JSON" if isinstance(error, json.JSONDecodeError) else "INVALID_REPLY"
    try:
        marker = b"NO_OP" in p.canon(answer).upper()
    except (ValueError, RecursionError, OverflowError):
        return "INVALID_REPLY"
    if "stop" in answer or "refusal" in answer or marker:
        return "INCOMPLETE_NO_OP"
    return "INVALID_ROLE"


class _EstimatedGate(CallGate):
    receipt_type = EstimatedReceipt


class Gateway:
    task = "T18"
    mission_id = ID
    validate_decision = staticmethod(comparison.validate)
    input_limit = p.INPUT
    output_limit = p.OUTPUT

    def __init__(self, station, control, approvals, budget, fence):
        self.station = station
        self.manifest = station.manifest
        self.owner = station.owner
        self.approval = station.approval
        self.data_root = station.data_root
        self.rates = station.window.rates
        self.target = station.target
        self.gate = _EstimatedGate(
            control, approvals, budget, policy=self._policy, transport=self._exchange
        )
        self.gate.initialize()
        self.fence = fence
        self.events = []
        self.next = 0
        self.slot = None
        self.busy = False
        self.diagnostic = "PREPARE"

    def check(self):
        self.station.check()
        snap = self.gate.control.snapshot()
        p.require(snap.fencing_token == self.fence and snap.status == "RUNNING", "stop")

    def save(self, name, value):
        self.station.save(name, value)

    def events_for(self, n):
        if n == 1 and "reuse" in self.manifest:
            return self.manifest["reuse"]["events"]
        return [r for r in self.events if r["round"] == n]

    def _expected(self):
        n, role, attempt, pool, feedback = self.slot
        p.require("reuse" not in self.manifest or n == 2, "sealed")
        raw = comparison.envelope(role, pool, feedback, attempt == 2)
        req = CallRequest(
            self.mission_id,
            f"r{n}",
            "stock",
            role,
            attempt,
            self.owner,
            self.target.endpoint,
            p.MODEL,
            "anonymous-stock-study",
            p.digest(raw),
            self.station.scopes,
            self.approval,
            self.rates.version,
            self.fence,
            self.approval[:32],
            self.station.window.deadline,
            None,
            p.INPUT,
            p.OUTPUT,
        )
        return req, raw

    def _policy(self, conn, request):
        expected, _ = self._expected()
        p.require(
            request == expected
            and self.approval == p.digest(self.manifest)
            and self.station.active()
            and self.target.model == p.MODEL,
            "lease",
        )
        calls = self.call_limit()
        return CallPolicy(
            expected.authorization_digest,
            self.rates.quote(),
            True,
            expected.lease,
            calls,
            calls * (self.input_limit + self.output_limit),
            1,
        )

    def call_limit(self):
        return CALLS // 2 if "reuse" in self.manifest else CALLS

    def _permission(self, req, raw):
        p.require((req, raw) == self._expected(), "wire")
        self.check()
        self.station.verify_hold(req.intent_key[:32], self.rates.quote().ceiling(req))
        self.target.verify_config(self.station.service)
        with self.gate._transaction() as conn:
            prior = self.gate._existing(conn, req)
            p.require(prior is not None and prior["state"] == "DISPATCH_INTENT", "intent")
            self.gate._authorize(conn, req, prior)

    def _exchange(self, req, raw):
        self.diagnostic = "GATE"
        self._permission(req, raw)
        begin = time.monotonic()

        def remaining():
            seconds = min(self.target.timeout, 30) - (time.monotonic() - begin)
            seconds = min(seconds, (req.expires_at - datetime.now(UTC)).total_seconds())
            p.require(seconds > 0, "timeout")
            return seconds

        self.diagnostic = "CHANNEL"
        with closing(open_channel(self.target, remaining())) as conn:
            path = self.target.verify_channel(conn)
            p.require(
                path in ("/chat/completions", "/v1/chat/completions")
                and conn.host == "api.deepseek.com",
                "route",
            )
            self.diagnostic = "CONFIG"
            self._permission(req, raw)
            service = self.station.service
            key = service.secrets.get(service._server_ref("A02"))
            p.require(validate_api_key(key) == key and re.fullmatch("[!-~]+", key), "credential")
            self._permission(req, raw)
            sock = conn.sock
            conn.auto_open = False
            conn.set_debuglevel(0)
            conn.response_class = _BoundedResponse

            def expire():
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

            sock.settimeout(remaining())
            timer = threading.Timer(remaining(), expire)
            timer.start()
            try:
                p.require(self.station.active(), "cancelled")
                self.diagnostic = "SEND"
                conn.request(
                    "POST",
                    path,
                    raw,
                    {
                        "Content-Type": "application/json",
                        "Connection": "close",
                        "Authorization": "Bearer " + key,
                    },
                )
                self.diagnostic = "RECEIVE"
                with conn.getresponse() as response:
                    reply = _read_json(response, VERIFICATION_BYTES)
                remaining()
            finally:
                timer.cancel()
        self.diagnostic = "USAGE"
        self.save(req.intent_key + "-reply", {"raw": reply.hex()})
        self.reply = parse_reply(reply)
        self.facts = facts = self.rates.estimate(self.reply["usage"])
        p.require(
            0 < facts["input_tokens"] <= self.input_limit
            and 0 < facts["output_tokens"] <= self.output_limit,
            "tokens",
        )
        return EstimatedReceipt(
            facts["budget_minor"], facts["input_tokens"], facts["output_tokens"], p.digest(reply)
        )

    def _one(self):
        n, role, attempt, _, _ = self.slot
        req, raw = self._expected()
        event_id = req.intent_key[:32]
        self.check()
        self.save(
            req.intent_key + "-request",
            {"wire": raw.decode(), "authorization": req.authorization_digest},
        )
        self.diagnostic = "RESERVE"
        held = self.gate.reserve(req, raw)
        p.require(held.state == "RESERVED", "reserve")
        station = self.station
        Access(station.root, station.library).reserve(
            self.owner, station.origin, event_id, held.bound_minor, window=station.window
        )
        self.busy = True
        try:
            result = self.gate.dispatch(req, raw)
        finally:
            self.busy = False
        record = {
            "round": n,
            "role": role,
            "attempt": attempt,
            "intent": req.intent_key,
            "sent_digest": p.digest(raw),
            "bound_fen": held.bound_minor,
            "state": result.state,
            "diagnostic": self.diagnostic,
        }
        self.events.append(record)
        if result.state != "SETTLED":
            self.save(req.intent_key + "-event", record)
            raise ValueError("unsettled")
        self.diagnostic = "ACCOUNT"
        facts = self.facts
        receipt = result.receipt
        event = UsageEvent(
            event_id,
            self.owner,
            datetime.now(UTC).date().isoformat(),
            "CONTROLLED_HOST",
            p.MODEL,
            role,
            self.task,
            self.rates,
            receipt.input_tokens,
            receipt.output_tokens,
            facts["cache_hit_tokens"],
            facts["cache_miss_tokens"],
        )
        p.require(
            event.estimated_micro_fen == facts["estimated_micro_fen"]
            and station.library.record_usage(event),
            "usage",
        )
        record.update(
            **facts,
            reply_digest=receipt.response_digest,
            provider_digest=p.digest(self.reply["id"]),
            diagnostic="RECORDED",
        )
        self.save(req.intent_key + "-event", record)
        p.require(
            sum(x.get("provider_digest") == record["provider_digest"] for x in self.events) == 1,
            "duplicate",
        )
        self.diagnostic = "VALIDATE"
        return self.reply

    def decide(self, n, role, pool, feedback, idea):
        p.require(
            self.next < 6 and (n, role) == (1 + self.next // 3, p.ROLES[self.next % 3]), "order"
        )
        self.station.verify_input(n, role, pool, feedback)
        prefix = f"r{n}-{role}"
        if n == 1 and "reuse" in self.manifest:
            self.check()
            items = self.manifest["restored"]
            p.require(
                p.digest(items) == self.manifest["reuse"]["decision_digest"]
                and not any("stop" in v for v in items.values()),
                "restored",
            )
            decision = comparison.validate(role, items[role], pool, idea=idea)
            self.save(prefix, decision)
            self.next += 1
            return decision
        for attempt in (1, 2):
            self.slot = n, role, attempt, pool, feedback
            reply = self._one()
            self.slot = None
            answer = None
            try:
                answer = content(reply)
                decision = self.validate_decision(role, answer, pool, idea=idea)
            except (ValueError, RecursionError, OverflowError) as exc:
                code = failure_code(reply, answer, exc)
                self.save(
                    prefix + f"-invalid-{attempt}",
                    {"status": "INVALID_ROLE", "attempt": attempt, "failure": code},
                )
                if code != "INVALID_ROLE":
                    # Repair only a fully received, parsed proposal with no sign of refusal.
                    return {"stop": "INCOMPLETE_NO_OP", "failure": code}
                if attempt == 1:
                    continue
                return {"stop": "INVALID_ROLE"}
            self.save(prefix, decision)
            self.next += 1
            return decision
        raise ValueError("attempt")
