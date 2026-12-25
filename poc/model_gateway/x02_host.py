"""T12 one-shot A02 adapter for an independently authorized host.

No default registry, connector, credentials, prices or grants. The console never
installs a host. Only a trusted host can supply an exclusive, verified channel,
transaction-local policy, stop control and an explicit receipt policy.
"""

from __future__ import annotations

import ipaddress
import os
import re
import sqlite3
import ssl
import threading
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.engine import Connection

from poc.budget.ledger import BudgetLedger, ledger, reservations
from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import (
    CallGate,
    CallPolicy,
    CallRejected,
    CallRequest,
    EstimatedReceipt,
    PriceQuote,
    TransportReceipt,
    events,
)
from poc.model_gateway.connection_check import saved_role
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import (
    FLASH_BASES,
    FLASH_BASIS,
    FLASH_ENDPOINT,
    FLASH_MODELS,
)
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.role_model_config import PROVIDER_PRESETS, RoleModelConfigService
from poc.model_gateway.x02_protocol import (
    CONTEXT,
    INPUT_BYTES,
    VERIFICATION_TOKENS,
    build_request,
    digest,
)
from poc.model_gateway.x02_provider import ExchangeRejected, send_once, verify_reply
from poc.security.approval import BoundApprovalLedger
from poc.security.control import SafetyControl, operation_mode

USAGE_BASIS = "PROVIDER_USAGE"


def _require(ok):
    if not ok:
        raise CallRejected("A02 target, authorization or evidence does not match")


@dataclass(frozen=True, slots=True)
class ProbeTarget:
    """Local snapshot to compare with an independently registered host grant."""

    provider: str
    base_url: str
    model: str
    revision: int
    key_generation: str | None
    timeout: float
    output_limit: int
    peer: str
    endpoint: str
    basis: str
    quote: PriceQuote
    source: str
    flash_rates: FlashRates | None = None
    functional: bool = False

    @classmethod
    def register_flash(
        cls,
        service,
        *,
        revision,
        peer,
        source,
        rates: FlashRates,
        basis=FLASH_BASIS,
        verification_tokens=None,
    ):
        """Create an inert registry snapshot. Neither connect nor issue a grant."""
        _require(type(rates) is FlashRates)
        return cls.freeze(
            service,
            revision=revision,
            peer=peer,
            endpoint=FLASH_ENDPOINT,
            basis=basis,
            quote=rates.quote(),
            source=source,
            flash_rates=rates,
            verification_tokens=verification_tokens,
        )

    @classmethod
    def freeze(
        cls,
        service,
        *,
        revision,
        peer,
        endpoint,
        basis,
        quote,
        source,
        flash_rates=None,
        verification_tokens=None,
    ):
        config = saved_role(service, "A02", revision)
        peer_ip = ipaddress.ip_address(peer)
        url = urlsplit(config.base_url)
        _require(
            url.hostname
            and not url.username
            and not url.password
            and not url.query
            and not url.fragment
        )
        _require(re.fullmatch(r"(?:/[a-zA-Z0-9_-][a-zA-Z0-9._-]*)*", url.path))
        _require(
            source in {"TEST_TRANSPORT", "CONTROLLED_HOST"}
            and re.fullmatch("[A-Z0-9_]{1,64}", basis)
        )
        _require(re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", endpoint) and type(quote) is PriceQuote)
        if (
            config.model in FLASH_MODELS
            or flash_rates is not None
            or endpoint == FLASH_ENDPOINT
            or basis in (FLASH_BASIS, USAGE_BASIS)
        ):
            _require(
                config.provider == "deepseek"
                and config.model in FLASH_MODELS
                and type(flash_rates) is FlashRates
                and quote == flash_rates.quote()
                and endpoint == FLASH_ENDPOINT
                and basis in (FLASH_BASIS, USAGE_BASIS)
                and (
                    config.base_url in FLASH_BASES
                    if source == "CONTROLLED_HOST"
                    else url.path in ("", "/v1")
                )
            )
        if source == "TEST_TRANSPORT" or url.scheme == "http":
            _require(peer_ip.is_loopback and url.hostname == peer and url.scheme == "http")
        else:
            _require(url.scheme == "https" and peer_ip.is_global)
        if not any((quote.input_micro_minor, quote.output_micro_minor, quote.tool_micro_minor)):
            _require(peer_ip.is_loopback)
        needs_key = PROVIDER_PRESETS[config.provider]["requiresApiKey"]
        if needs_key and source != "TEST_TRANSPORT":
            _require(url.scheme == "https")
        generation = None
        if needs_key:
            generation = service.credential_generation(config)
        output = min(256, config.max_tokens)
        if verification_tokens is not None:
            _require(
                source == "CONTROLLED_HOST"
                and basis == USAGE_BASIS
                and type(verification_tokens) is int
                and 0 < verification_tokens <= (VERIFICATION_TOKENS if output == 256 else output)
            )
            output = verification_tokens
        return cls(
            config.provider,
            config.base_url,
            config.model,
            revision,
            generation,
            config.timeout_seconds,
            output,
            peer,
            endpoint,
            basis,
            quote,
            source,
            flash_rates,
            verification_tokens is not None,
        )

    def prepare(self, *, actor, scopes, fence, lease, expires_at):
        """Draft for external approval. No approval is requested or created here."""
        snapshot = asdict(self)
        if not self.functional:
            del snapshot["functional"]
        # Preserve historical non-Flash approvals and recovery references byte-for-byte.
        if self.flash_rates is None:
            del snapshot["flash_rates"]
        return CallRequest(
            CONTEXT.mission_id,
            "1",
            CONTEXT.task_id,
            "A02",
            1,
            actor,
            self.endpoint,
            self.model,
            "A02_SYNTHETIC_CONNECTION",
            digest(build_request(self.model, self.output_limit)),
            scopes,
            digest(_encode(snapshot)),
            self.quote.version,
            fence,
            lease,
            expires_at,
            None,
            INPUT_BYTES,
            self.output_limit,
        )

    def verify_config(self, service):
        try:
            actual = self.freeze(
                service,
                revision=self.revision,
                peer=self.peer,
                endpoint=self.endpoint,
                basis=self.basis,
                quote=self.quote,
                source=self.source,
                flash_rates=self.flash_rates,
                verification_tokens=self.output_limit if self.functional else None,
            )
            _require(actual == self)
        except (ValueError, OSError, KeyError, sqlite3.Error, CallRejected):
            raise CallRejected("A02 saved configuration unavailable or changed") from None

    def verify_channel(self, channel):
        url = urlsplit(self.base_url)
        secure = url.scheme == "https"
        port = url.port or (443 if secure else 80)
        _require(type(channel) is (HTTPSConnection if secure else HTTPConnection))
        _require(not channel._tunnel_host and channel.host == url.hostname and channel.port == port)
        sock = channel.sock
        if "AQS_T12_RELAY" in os.environ:
            from poc.model_gateway.x02_relay import LIVE, MODE, PinnedTLS

            _require(
                os.environ["AQS_T12_RELAY"] == MODE
                and os.getenv("AQS_PROFILE") == self.source == LIVE
                and self.basis == USAGE_BASIS
                and self.base_url in FLASH_BASES
                and secure
                and port == 443
                and type(sock) is PinnedTLS
                and not channel.auto_open
            )
            sock.verify(self.peer)
            return url.path + "/chat/completions"
        _require(sock is not None and sock.getpeername()[:2] == (self.peer, port))
        if secure:
            _require(
                isinstance(sock, ssl.SSLSocket)
                and sock.context.verify_mode == ssl.CERT_REQUIRED
                and sock.context.check_hostname
                and sock.server_hostname == url.hostname
            )
        return url.path + "/chat/completions"


def _receipt(item):
    if item.get("charge_basis") == USAGE_BASIS:
        _require(item["actual_minor"] is None)
        return EstimatedReceipt(
            item["budget_minor"],
            item["input_tokens"],
            item["output_tokens"],
            item["response_digest"],
        )
    return TransportReceipt(
        item["actual_minor"], item["input_tokens"], item["output_tokens"], item["response_digest"]
    )


def _verify_charges(conn, row, item, scopes):
    rid = row["reservation_id"]
    limit = row["bound_minor"]
    unknown = row["state"] == "UNKNOWN"
    amount = None if unknown else _receipt(item).budget_minor
    if not limit:
        _require(rid is None and amount == 0)
        return
    settled = row["state"] == "SETTLED"
    held = (
        conn.execute(select(reservations).where(reservations.c.reservation_id == rid))
        .mappings()
        .first()
    )
    _require(
        held is not None
        and held["idempotency_key"] == "model-call:" + row["intent_key"]
        and held["amount_cents"] == limit
        and (unknown or amount <= limit)
        and held["settled_cents"] == (amount if settled else 0)
        and held["status"] == ("RESERVED" if row["state"] == "ACKNOWLEDGED" else row["state"])
        and _load(held["scope_keys"].encode()) == dict(scopes)
    )
    facts = conn.execute(
        select(ledger.c.tier, ledger.c.scope_key, ledger.c.action, ledger.c.amount_cents).where(
            ledger.c.reservation_id == rid
        )
    ).all()
    expected = [(tier, scope, "RESERVE", limit) for tier, scope in scopes]
    if settled:
        expected.extend((tier, scope, "SETTLE", amount) for tier, scope in scopes)
    if unknown:
        expected.extend((tier, scope, "UNKNOWN", limit) for tier, scope in scopes)
    _require(sorted(facts) == sorted(expected))


def _verify_history(conn, row, item, *, source=None):
    """Rebuild the exact authorized path before returning or settling a proof."""
    request = _load(row["request_metadata"].encode())
    limit = row["bound_minor"]
    _require(
        digest(_encode(request)) == row["request_hash"]
        and request["approval_id"] == row["approval_id"]
    )
    if item is None:
        _require(row["state"] == "UNKNOWN" and source is not None)
    else:
        source = item["source"]
        _require(
            row["state"] in ("ACKNOWLEDGED", "SETTLED")
            and request["message_digest"] == item["request_digest"]
            and request["model"] == item["model"]
        )
    expected = []

    def event(state, reason, value):
        expected.append((state, reason, digest(_encode(value))))

    def transition(state, reason, **extra):
        event(state, reason, {"state": state, "reason": reason, **extra})

    event("NEW", "REQUEST_BOUND", request)
    event(
        "RESERVED",
        "BOUND_RESERVED" if limit else "ZERO_COST_FACT",
        {"reservation_id": row["reservation_id"], "amount_minor": limit},
    )
    transition("DISPATCH_INTENT", "ONE_SHOT_PERMIT_CONSUMED")
    event("X02_SEND", source, request)
    if item is None:
        if row["reason"] == "BOUND_VIOLATION":
            _require(row["receipt"] is not None)
            transition("UNKNOWN", "BOUND_VIOLATION", receipt=row["receipt"])
        else:
            _require(
                row["reason"] in {"TRANSPORT_UNCERTAIN", "UNACKNOWLEDGED_INTENT"}
                and row["receipt"] is None
            )
            transition("UNKNOWN", row["reason"])
    else:
        event("X02_PROOF", source, item)
        transition("ACKNOWLEDGED", "RECEIPT_INBOX", receipt=row["receipt"])
    if row["state"] == "SETTLED":
        transition("SETTLED", "LEDGER_COMMITTED" if limit else "ZERO_COST_SETTLED")
    history = conn.execute(
        select(events.c.state, events.c.reason, events.c.evidence_hash)
        .where(events.c.intent_key == row["intent_key"])
        .order_by(events.c.sequence)
    ).all()
    _require(history == expected and row["reason"] == expected[-1][1])
    _verify_charges(conn, row, item, request["scopes"])


class _ProbeGate(CallGate):
    """Atomic inbox extension. Only bounded, validated facts survive the exchange."""

    pending = None
    created = None

    def initialize(self):
        super().initialize()
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS x02_provider_receipts ("
                "intent TEXT PRIMARY KEY, service_id TEXT NOT NULL UNIQUE, proof TEXT NOT NULL)"
            )

    def _event(self, conn, key, state, reason, evidence):
        super()._event(conn, key, state, reason, evidence)
        recorded = conn.execute(
            select(events.c.state, events.c.reason, events.c.evidence_hash)
            .where(events.c.intent_key == key)
            .order_by(events.c.sequence.desc())
            .limit(1)
        ).first()
        _require(recorded == (state, reason, digest(_encode(evidence))))
        if state == "RESERVED":
            self.created = key

    def _transition(self, conn, row, state, reason, *, receipt=None):
        if state == "ACKNOWLEDGED":
            item = self.pending
            _require(
                item
                and item["intent"] == row["intent_key"]
                and item["request_binding"] == row["request_hash"]
                and _receipt(item) == receipt
            )
            inserted = conn.exec_driver_sql(
                "INSERT INTO x02_provider_receipts VALUES(?,?,?)",
                (item["intent"], item["service_id"], _encode(item).decode()),
            )
            _require(inserted.rowcount == 1)
            self._event(conn, item["intent"], "X02_PROOF", item["source"], item)
        result = super()._transition(conn, row, state, reason, receipt=receipt)
        _require(result["state"] == state and result["reason"] == reason)
        if state in ("ACKNOWLEDGED", "SETTLED"):
            self.proof(conn, result)
        return result

    @staticmethod
    def proof(conn, row):
        key = row["intent_key"]
        record = conn.exec_driver_sql(
            "SELECT service_id,proof FROM x02_provider_receipts WHERE intent=?", (key,)
        ).first()
        _require(record is not None)
        item = _load(record.proof.encode())
        _require(
            item["service_id"] == record.service_id
            and item["intent"] == key
            and item["request_binding"] == row["request_hash"]
            and row["receipt"] == _encode(asdict(_receipt(item))).decode()
        )
        _verify_history(conn, row, item)
        return item

    def _settle(self, conn, row):
        self.proof(conn, row)
        return super()._settle(conn, row)


def read_final_usage(conn, req, target):
    """Read final dispatch facts without creating a probe or loading a credential."""
    row = _ProbeGate._existing(conn, req)
    _require(
        row
        and row["state"] in {"SETTLED", "UNKNOWN"}
        and row["bound_minor"] == target.quote.ceiling(req)
        and row["intent_key"] == req.intent_key
    )
    sent = conn.execute(
        select(events.c.timestamp, events.c.reason, events.c.evidence_hash).where(
            events.c.intent_key == req.intent_key, events.c.state == "X02_SEND"
        )
    ).one()
    _require(sent.reason == target.source and sent.evidence_hash == row["request_hash"])
    if row["state"] == "UNKNOWN":
        _verify_history(conn, row, None, source=target.source)
        return sent.timestamp, (None, None, None, None)

    proof = _ProbeGate.proof(conn, row)
    rates = target.flash_rates
    incoming, outgoing = proof["input_tokens"], proof["output_tokens"]
    hit, miss = proof["cache_hit_tokens"], proof["cache_miss_tokens"]
    _require(
        proof["source"] == target.source
        and proof["revision"] == target.revision
        and proof["charge_basis"] == target.basis
        and proof["price_version"] == rates.version
        and incoming == hit + miss <= req.max_input_tokens
        and outgoing <= req.max_output_tokens
        and rates.amount(hit, miss, outgoing) == _receipt(proof).budget_minor
    )
    if target.basis == USAGE_BASIS:
        _require(proof["estimated_micro_fen"] == rates.micro_fen(hit, miss, outgoing))
    return sent.timestamp, (incoming, outgoing, hit, miss)


class ConfiguredProbe:
    """No URL or body from the browser. All callbacks belong to the trusted host."""

    def __init__(
        self,
        service: RoleModelConfigService,
        target: ProbeTarget,
        control: SafetyControl,
        approvals: BoundApprovalLedger,
        budget: BudgetLedger,
        *,
        policy: Callable[[Connection, CallRequest], CallPolicy],
        channel: Callable[[float], HTTPConnection],
        meter: Callable[[CallRequest], dict] | None,
        stop: Callable[[], None],
    ):
        estimate_only = target.basis == USAGE_BASIS
        _require(
            (not estimate_only and callable(meter))
            or (estimate_only and target.flash_rates is not None and meter is None)
        )
        self.estimate_only = estimate_only
        self.service, self.target, self.policy = service, target, policy
        self.channel, self.meter, self.stop = channel, meter, stop
        self._lock = threading.Lock()
        self.gate = _ProbeGate(
            control, approvals, budget, policy=self._policy, transport=self._send
        )
        if estimate_only:
            self.gate.receipt_type = EstimatedReceipt
        self.gate.initialize()

    def _check_request(self, req):
        _require(type(req) is CallRequest and req.approval_id is not None)
        expected = self.target.prepare(
            actor=req.actor,
            scopes=req.scopes,
            fence=req.fence,
            lease=req.lease,
            expires_at=req.expires_at,
        )
        _require(replace(req, approval_id=None) == expected)

    def _policy(self, conn, req):
        self._check_request(req)
        if self.target.source == "TEST_TRANSPORT":
            _require(offline() and self.gate.control._local_fixture)
        else:
            _require(
                os.getenv("AQS_PROFILE") == "CONTROLLED_HOST"
                and not os.getenv("LAB_OFFLINE")
                and not os.getenv("AQS_V33_LAB_HOST")
                and not self.gate.control._local_fixture
            )
        self.target.verify_config(self.service)
        _require(conn.execute(select(operation_mode.c.mode)).scalar_one() == "APPROVAL")
        grant = self.policy(conn, req)
        _require(
            isinstance(grant, CallPolicy)
            and grant.max_calls == grant.max_concurrency == 1
            and grant.quote == self.target.quote
            and grant.max_tokens
            <= INPUT_BYTES + (self.target.output_limit if self.target.functional else 256)
        )
        return grant

    def _authorize_send(self, req, *, claim=False):
        # Only a committed dispatch may claim a socket. No network I/O under the lock.
        with self.gate._transaction() as conn:
            row = self.gate._existing(conn, req)
            _require(row and row["state"] == "DISPATCH_INTENT")
            self.gate._authorize(conn, req, row)
            sent = conn.execute(
                select(events.c.reason, events.c.evidence_hash).where(
                    events.c.intent_key == req.intent_key, events.c.state == "X02_SEND"
                )
            ).all()
            if claim:
                _require(not sent)
                self.gate._event(
                    conn, req.intent_key, "X02_SEND", self.target.source, req.metadata()
                )
            else:
                _require(sent == [(self.target.source, row["request_hash"])])

    def _send(self, req, raw):
        self.diagnostic = "AUTHORIZATION"
        try:
            return self._exchange(req, raw)
        except ExchangeRejected as exc:
            self.diagnostic = exc.stage
            raise

    def _exchange(self, req, raw):
        self.gate._payload(req, raw)
        self._authorize_send(req, claim=True)
        start = time.monotonic()

        def remaining():
            seconds = min(
                self.target.timeout - (time.monotonic() - start),
                (req.expires_at - self.gate._now()).total_seconds(),
            )
            _require(seconds > 0)
            return seconds

        self.diagnostic = "CHANNEL"
        with closing(self.channel(remaining())) as conn:
            path = self.target.verify_channel(conn)
            self.diagnostic = "AUTHORIZATION"
            self._authorize_send(req)
            remaining()
            key = None
            if self.target.key_generation is not None:
                self.diagnostic = "CREDENTIAL"
                key = self.service.secrets.get(self.service._server_ref("A02"))
                self.diagnostic = "AUTHORIZATION"
                self._authorize_send(req)
            self.diagnostic = "SEND"
            reply = send_once(conn, path, raw, key, remaining())
        self.diagnostic = "USAGE"
        facts = verify_reply(
            reply,
            req,
            None if self.estimate_only else self.meter(req),
            flash_rates=self.target.flash_rates,
            estimate_only=self.estimate_only,
        )
        self.diagnostic = "RECEIPT"
        _require(
            facts["charge_basis"] == self.target.basis
            and (not key or key not in facts["service_id"])
        )
        self.gate.pending = {
            **facts,
            "source": self.target.source,
            "revision": self.target.revision,
            "data": "SYNTHETIC",
        }
        return _receipt(facts)

    def run(self, req: CallRequest, *, recover=False):
        """Repeat reads do not resend. Recovery is an explicit host-only operation."""
        self._check_request(req)
        payload = build_request(req.model, req.max_output_tokens)
        with self._lock:
            gate = self.gate
            self.diagnostic = None
            gate.created = gate.pending = None
            if recover:
                result = gate.recorded_result(req)
                _require(result is not None)
                if result.state == "RESERVED":
                    with gate._transaction() as conn:
                        row = gate._existing(conn, req)
                        _require(row["state"] == "RESERVED")
                        if row["reservation_id"]:
                            gate.budget.settle_in_transaction(conn, row["reservation_id"], 0)
                        result = gate._result(
                            gate._transition(conn, row, "CANCELLED", "HOST_RECOVERY")
                        )
            else:
                result = gate.reserve(req, payload)
            if (
                (result.state == "RESERVED" and gate.created == req.intent_key)
                or result.state == "ACKNOWLEDGED"
                or (recover and result.state == "DISPATCH_INTENT")
            ):
                result = gate.dispatch(req, payload)
            if result.state == "UNKNOWN" and gate.control.snapshot().status == "RUNNING":
                self.stop()
            if result.state == "SETTLED":
                with gate.engine.connect() as conn:
                    item = gate.proof(conn, gate._existing(conn, req))
                    _require(
                        item["source"] == self.target.source
                        and item["revision"] == self.target.revision
                    )
                    return {
                        **item,
                        "state": "SETTLED",
                        "outcome": "VALID_ROLE" if item["decision"] else "INVALID_ROLE",
                    }
            return {
                "intent": req.intent_key,
                "state": result.state,
                "outcome": result.state,
                "actual_minor": 0 if result.state == "CANCELLED" else None,
                "source": self.target.source,
            }
