"""One-shot model egress permit and durable accounting (SQLite DEV transport only).

The trusted host supplies a transaction-local policy and a counting transport.
No HTTP client or credential access lives here. DISPATCH_INTENT commit is the
linearization point against STOP; an authorized in-flight send cannot be recalled.
A crash after that point is ambiguous, never an instruction to resend.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Connection

from poc.budget.ledger import TIERS, BudgetLedger, reservations
from poc.security.approval import BoundApprovalLedger
from poc.security.control import SafetyControl, SafetyControlError, operation_mode
from poc.security.paid_call import PaidCallRejected, PaidResearchGate

metadata = MetaData()
calls = Table(
    "aqs_model_call_intent",
    metadata,
    Column("intent_key", String(64), primary_key=True),
    Column("semantic_slot", String(64), nullable=False, unique=True),
    Column("request_hash", String(64), nullable=False),
    Column("mission", String(128), nullable=False),
    Column("request_metadata", Text, nullable=False),
    Column("quote", Text, nullable=False),
    Column("mode_revision", BigInteger, nullable=False),
    Column("approval_id", String(32), nullable=True),
    Column("reservation_id", String(32), nullable=True, unique=True),
    Column("bound_minor", BigInteger, nullable=False),
    Column("input_limit", Integer, nullable=False),
    Column("output_limit", Integer, nullable=False),
    Column("state", String(24), nullable=False),
    Column("receipt", Text, nullable=True),
    Column("reason", String(64), nullable=False),
)
events = Table(
    "aqs_model_call_events",
    metadata,
    Column("sequence", Integer, primary_key=True, autoincrement=True),
    Column("intent_key", String(64), nullable=False),
    Column("state", String(24), nullable=False),
    Column("reason", String(64), nullable=False),
    Column("evidence_hash", String(64), nullable=False),
    Column("timestamp", String(40), nullable=False),
)
_HEX = re.compile(r"[0-9a-f]{64}")
_MAX = 2**31 - 1


class CallRejected(RuntimeError):
    """No permission for a new transport effect."""


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _int(value: object, *, minimum: int = 0, maximum: int = _MAX) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _name(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 128
        and value.strip() == value
        and value.isascii()
        and value.isprintable()
    )


@dataclass(frozen=True, slots=True)
class CallRequest:
    mission: str
    round_id: str
    stage: str
    role: str
    attempt: int
    actor: str
    endpoint: str  # host registry reference, never an arbitrary URL or credential
    model: str
    purpose: str
    message_digest: str
    scopes: tuple[tuple[str, str], ...]
    permission_version: str
    price_version: str
    fence: int
    lease: str
    expires_at: datetime
    approval_id: str | None
    max_input_tokens: int
    max_output_tokens: int

    def __post_init__(self) -> None:
        if not all(
            _name(v)
            for v in (
                self.mission,
                self.round_id,
                self.stage,
                self.role,
                self.actor,
                self.endpoint,
                self.model,
                self.purpose,
                self.permission_version,
                self.price_version,
                self.lease,
            )
        ):
            raise CallRejected("invalid request identity")
        if not isinstance(self.message_digest, str) or not _HEX.fullmatch(self.message_digest):
            raise CallRejected("invalid message digest")
        if (
            not _int(self.attempt, minimum=1)
            or not _int(self.fence, maximum=2**63 - 1)
            or not _int(self.max_input_tokens, minimum=1)
            or not _int(self.max_output_tokens, minimum=1)
        ):
            raise CallRejected("invalid attempt, fence, or token bound")
        if not isinstance(self.expires_at, datetime) or self.expires_at.utcoffset() is None:
            raise CallRejected("expiry requires explicit timezone")
        if self.approval_id is not None and (
            not isinstance(self.approval_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", self.approval_id)
        ):
            raise CallRejected("invalid approval ID")
        if (
            not isinstance(self.scopes, tuple)
            or any(
                not isinstance(pair, tuple) or len(pair) != 2 or not all(_name(v) for v in pair)
                for pair in self.scopes
            )
            or len(self.scopes) != 4
            or set(dict(self.scopes)) != set(TIERS)
        ):
            raise CallRejected("all four budget scopes required")
        if self.scopes != tuple(sorted(self.scopes)):
            raise CallRejected("scope keys must be canonical")

    def metadata(self) -> dict:
        value = asdict(self)
        value["expires_at"] = self.expires_at.astimezone(UTC).isoformat()
        return value

    @property
    def semantic_slot(self) -> str:
        return _digest([self.mission, self.round_id, self.stage, self.role, self.attempt])

    @property
    def intent_key(self) -> str:
        return _digest([self.semantic_slot, self.message_digest])

    @property
    def authorization_digest(self) -> str:
        # A human may approve several semantic attempts of the exact same call content.
        value = self.metadata()
        del value["attempt"]
        del value["approval_id"]
        return _digest(value)


@dataclass(frozen=True, slots=True)
class PriceQuote:
    version: str
    input_micro_minor: int
    output_micro_minor: int
    tool_micro_minor: int
    currency: str = "CNY"

    def __post_init__(self) -> None:
        if (
            not _name(self.version)
            or self.currency != "CNY"
            or not all(
                _int(v)
                for v in (self.input_micro_minor, self.output_micro_minor, self.tool_micro_minor)
            )
        ):
            raise CallRejected("unknown or invalid price")

    def ceiling(self, request: CallRequest) -> int:
        micro = (
            self.input_micro_minor * request.max_input_tokens
            + self.output_micro_minor * request.max_output_tokens
            + self.tool_micro_minor
        )
        return (micro + 999_999) // 1_000_000


@dataclass(frozen=True, slots=True)
class CallPolicy:
    authorization_digest: str
    quote: PriceQuote
    allowed: bool
    lease: str
    max_calls: int
    max_tokens: int
    max_concurrency: int = 1


def _check_receipt(amount: int, incoming: int, outgoing: int, digest: str):
    if (
        not all(_int(v, maximum=2**63 - 1) for v in (amount, incoming, outgoing))
        or not isinstance(digest, str)
        or not _HEX.fullmatch(digest)
    ):
        raise CallRejected("invalid transport receipt")


@dataclass(frozen=True, slots=True)
class TransportReceipt:
    actual_minor: int
    input_tokens: int
    output_tokens: int
    response_digest: str

    def __post_init__(self) -> None:
        _check_receipt(
            self.actual_minor, self.input_tokens, self.output_tokens, self.response_digest
        )

    @property
    def budget_minor(self) -> int:
        return self.actual_minor


@dataclass(frozen=True, slots=True)
class EstimatedReceipt:
    """A budget debit with no claim of verified charges. Only for opted-in gates."""

    budget_minor: int
    input_tokens: int
    output_tokens: int
    response_digest: str

    def __post_init__(self) -> None:
        _check_receipt(
            self.budget_minor, self.input_tokens, self.output_tokens, self.response_digest
        )


Receipt = TransportReceipt | EstimatedReceipt


@dataclass(frozen=True, slots=True)
class CallResult:
    intent_key: str
    state: str
    bound_minor: int
    reservation_id: str | None
    receipt: Receipt | None
    reason: str


@dataclass(frozen=True, slots=True)
class CallReference:
    """Read-only reference. It cannot authorize, reserve, dispatch or settle a call."""

    mission: str
    intent_key: str
    request_hash: str

    @classmethod
    def from_request(cls, request: CallRequest) -> CallReference:
        return cls(request.mission, request.intent_key, _digest(request.metadata()))


class CallGate:
    """Trusted host seam, no cross-file authority or actual provider enabled.

    Policy must resolve actor/registry/permission/price/lease/cancel state from the
    authoritative transaction, not echo request values. Transport must enforce
    token and resource bounds and return a trusted receipt. Only the host can
    reconcile a missing receipt, using independent attestation.
    """

    def __init__(
        self,
        control: SafetyControl,
        approvals: BoundApprovalLedger,
        budget: BudgetLedger,
        *,
        policy: Callable[[Connection, CallRequest], CallPolicy],
        transport: Callable[[CallRequest, bytes], Receipt],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        verify_reconciliation: Callable[[str, TransportReceipt], bool] | None = None,
    ) -> None:
        engine = control.engine
        if (
            engine is not approvals.engine
            or engine is not budget.engine
            or engine.dialect.name != "sqlite"
            or not engine.url.database
            or engine.url.database == ":memory:"
            or engine.url.query.get("mode") == "memory"
        ):
            raise CallRejected("DEV gate requires one file-backed SQLite authority")
        self.engine = engine
        self.control = control
        self.budget = budget
        self.paid_gate = PaidResearchGate(control, approvals, budget)
        self.policy = policy
        self.transport = transport
        self.clock = clock
        self.verify_reconciliation = verify_reconciliation

    def initialize(self) -> None:
        # Additive tables only; no rewriting of historical budget/approval records.
        metadata.create_all(self.engine)

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        # Fixed lock order: SQLite authority writer -> control -> policy/approval -> budget.
        # No external waits inside this transaction.
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def _now(self) -> datetime:
        moment = self.clock()
        if not isinstance(moment, datetime) or moment.utcoffset() is None:
            raise CallRejected("authoritative clock unavailable")
        return moment.astimezone(UTC)

    @staticmethod
    def _payload(request: CallRequest, payload: bytes) -> None:
        # Conservative byte count; adapter must encode all model messages into this payload.
        if (
            type(payload) is not bytes
            or not payload
            or len(payload) > request.max_input_tokens
            or hashlib.sha256(payload).hexdigest() != request.message_digest
        ):
            raise CallRejected("payload differs from bounded request")

    @staticmethod
    def _row(conn: Connection, key: str) -> Mapping:
        row = conn.execute(select(calls).where(calls.c.intent_key == key)).mappings().first()
        if row is None:
            raise CallRejected("unknown call intent")
        return row

    @staticmethod
    def _existing(conn: Connection, request: CallRequest) -> Mapping | None:
        row = (
            conn.execute(select(calls).where(calls.c.semantic_slot == request.semantic_slot))
            .mappings()
            .first()
        )
        if row is not None and row["request_hash"] != _digest(request.metadata()):
            raise CallRejected("semantic attempt already bound to different content")
        return row

    # The default contract remains a measured debit, including during recovery.
    receipt_type: type[Receipt] = TransportReceipt

    def _result(self, row: Mapping) -> CallResult:
        receipt = (
            self.receipt_type(**json.loads(row["receipt"]))
            if row["receipt"] is not None and row["state"] in ("ACKNOWLEDGED", "SETTLED")
            else None
        )
        return CallResult(
            row["intent_key"],
            row["state"],
            row["bound_minor"],
            row["reservation_id"],
            receipt,
            row["reason"],
        )

    def _event(self, conn: Connection, key: str, state: str, reason: str, evidence: object) -> None:
        conn.execute(
            insert(events).values(
                intent_key=key,
                state=state,
                reason=reason,
                evidence_hash=_digest(evidence),
                timestamp=self._now().isoformat(),
            )
        )

    def _transition(
        self,
        conn: Connection,
        row: Mapping,
        state: str,
        reason: str,
        *,
        receipt: Receipt | None = None,
    ) -> Mapping:
        values = {"state": state, "reason": reason}
        if receipt is not None:
            values["receipt"] = _json(asdict(receipt))
        conn.execute(update(calls).where(calls.c.intent_key == row["intent_key"]).values(**values))
        self._event(conn, row["intent_key"], state, reason, values)
        return self._row(conn, row["intent_key"])

    def _authorize(
        self, conn: Connection, request: CallRequest, prior: Mapping | None = None
    ) -> tuple[CallPolicy, int, int]:
        self.control.assert_allowed(conn, request.fence)
        now = self._now()
        if request.expires_at <= now:
            raise CallRejected("request expired")
        scopes = dict(request.scopes)
        if (
            scopes["global_monthly"] != now.strftime("%Y-%m")
            or scopes["global_daily"] != now.date().isoformat()
        ):
            raise CallRejected("budget period is stale (UTC)")
        mode = (
            conn.execute(select(operation_mode).where(operation_mode.c.singleton_id == "global"))
            .mappings()
            .one()
        )
        if mode["mode"] not in ("AUTONOMOUS", "GUIDED", "APPROVAL") or mode["scope"] not in (
            "global",
            request.mission,
        ):
            raise CallRejected("operation mode scope not authorized")
        policy = self.policy(conn, request)
        if (
            not isinstance(policy, CallPolicy)
            or policy.allowed is not True
            or policy.authorization_digest != request.authorization_digest
            or policy.lease != request.lease
            or not isinstance(policy.quote, PriceQuote)
            or policy.quote.version != request.price_version
            or not all(
                _int(v, minimum=1)
                for v in (policy.max_calls, policy.max_tokens, policy.max_concurrency)
            )
        ):
            raise CallRejected("host permission, lease or price rejected")
        amount = policy.quote.ceiling(request)
        if prior is not None and (
            prior["mode_revision"] != mode["revision"]
            or prior["bound_minor"] != amount
            or prior["quote"] != _json(asdict(policy.quote))
        ):
            raise CallRejected("mode or price changed after reservation")
        if mode["mode"] == "APPROVAL" or request.approval_id is not None:
            approval = self.paid_gate._approved(request.approval_id, amount, now, conn=conn)
            binding = json.loads(approval.binding_json)
            if (
                approval.requester != request.actor
                or approval.binding_hash
                != hashlib.sha256(approval.binding_json.encode()).hexdigest()
                or binding["content"] != f"model-call:{request.authorization_digest}"
                or binding["target"] != request.endpoint
                or binding["change_version"] != request.permission_version
                or datetime.fromisoformat(binding["expires_at"]) < request.expires_at
                or approval.execution_state != "NOT_STARTED"
            ):
                raise CallRejected("approval is not bound to this model request")
            used = conn.execute(
                select(func.coalesce(func.sum(calls.c.bound_minor), 0)).where(
                    calls.c.approval_id == request.approval_id, calls.c.state != "CANCELLED"
                )
            ).scalar_one()
            if used + (0 if prior is not None else amount) > binding["budget_ceiling_minor"]:
                raise CallRejected("cumulative approval ceiling exceeded")
        # During the host's last check of its already consumed permit, only that
        # same in-flight intent is expected. UNKNOWN always blocks, including our own.
        inflight = (calls.c.bound_minor > 0) & (calls.c.state == "DISPATCH_INTENT")
        if (
            prior is not None
            and prior["state"] == "DISPATCH_INTENT"
            and prior["intent_key"] == request.intent_key
        ):
            inflight &= calls.c.intent_key != request.intent_key
        if amount and (
            conn.execute(
                select(reservations.c.reservation_id)
                .where(reservations.c.status == "UNKNOWN")
                .limit(1)
            ).first()
            is not None
            or conn.execute(
                select(calls.c.intent_key).where((calls.c.state == "UNKNOWN") | inflight).limit(1)
            ).first()
            is not None
        ):
            raise CallRejected("unreconciled paid exposure")
        active = conn.execute(
            select(
                func.count(), func.coalesce(func.sum(calls.c.input_limit + calls.c.output_limit), 0)
            ).where(calls.c.mission == request.mission, calls.c.state != "CANCELLED")
        ).one()
        count, tokens = active
        new = prior is None
        if (
            count + int(new) > policy.max_calls
            or tokens + (request.max_input_tokens + request.max_output_tokens if new else 0)
            > policy.max_tokens
        ):
            raise CallRejected("mission usage cap exceeded")
        pending = conn.execute(
            select(func.count())
            .select_from(calls)
            .where(
                calls.c.mission == request.mission,
                calls.c.state.in_(("RESERVED", "DISPATCH_INTENT", "ACKNOWLEDGED", "UNKNOWN")),
            )
        ).scalar_one()
        if pending + int(new) > policy.max_concurrency:
            raise CallRejected("mission concurrency cap exceeded")
        return policy, amount, mode["revision"]

    def reserve(self, request: CallRequest, payload: bytes) -> CallResult:
        self._payload(request, payload)
        with self._transaction() as conn:
            prior = self._existing(conn, request)
            if prior is not None:
                return self._result(prior)
            policy, amount, mode_revision = self._authorize(conn, request)
            self._event(conn, request.intent_key, "NEW", "REQUEST_BOUND", request.metadata())
            rid = None
            if amount:
                # Namespace prevents reuse of a legacy reservation as a dispatch permit.
                key = "model-call:" + request.intent_key
                if (
                    conn.execute(
                        select(reservations.c.reservation_id).where(
                            reservations.c.idempotency_key == key
                        )
                    ).first()
                    is not None
                ):
                    raise CallRejected("orphan budget reservation requires reconciliation")
                rid = self.budget.reserve_in_transaction(
                    conn, key, amount, dict(request.scopes)
                ).reservation_id
            conn.execute(
                insert(calls).values(
                    intent_key=request.intent_key,
                    semantic_slot=request.semantic_slot,
                    request_hash=_digest(request.metadata()),
                    mission=request.mission,
                    request_metadata=_json(request.metadata()),
                    quote=_json(asdict(policy.quote)),
                    mode_revision=mode_revision,
                    approval_id=request.approval_id,
                    reservation_id=rid,
                    bound_minor=amount,
                    input_limit=request.max_input_tokens,
                    output_limit=request.max_output_tokens,
                    state="RESERVED",
                    reason="BOUND_RESERVED" if amount else "ZERO_COST_FACT",
                )
            )
            row = self._row(conn, request.intent_key)
            self._event(
                conn,
                request.intent_key,
                "RESERVED",
                row["reason"],
                {"reservation_id": rid, "amount_minor": amount},
            )
            return self._result(row)

    def _unknown(
        self, conn: Connection, row: Mapping, reason: str, receipt: Receipt | None = None
    ) -> Mapping:
        if row["reservation_id"] is not None:
            self.budget.mark_unknown_in_transaction(conn, row["reservation_id"])
        return self._transition(conn, row, "UNKNOWN", reason, receipt=receipt)

    def dispatch(self, request: CallRequest, payload: bytes) -> CallResult:
        self._payload(request, payload)
        with self._transaction() as conn:
            row = self._existing(conn, request)
            if row is None:
                raise CallRejected("reserve before dispatch")
            if row["state"] == "ACKNOWLEDGED":
                return self._result(self._settle(conn, row))
            if row["state"] == "DISPATCH_INTENT":
                return self._result(self._unknown(conn, row, "UNACKNOWLEDGED_INTENT"))
            if row["state"] != "RESERVED":
                return self._result(row)
            if row["bound_minor"]:
                held = (
                    conn.execute(
                        select(reservations).where(
                            reservations.c.reservation_id == row["reservation_id"]
                        )
                    )
                    .mappings()
                    .first()
                )
                if (
                    held is None
                    or held["status"] != "RESERVED"
                    or held["amount_cents"] != row["bound_minor"]
                    or held["idempotency_key"] != "model-call:" + request.intent_key
                    or json.loads(held["scope_keys"]) != dict(request.scopes)
                ):
                    raise CallRejected("durable budget reservation is inconsistent")
            elif row["reservation_id"] is not None:
                raise CallRejected("zero-cost fact must not have a budget reservation")
            try:
                self._authorize(conn, request, row)
            except (CallRejected, SafetyControlError, PaidCallRejected):
                # No intent was committed, so zero cost is deterministically known.
                if row["reservation_id"] is not None:
                    self.budget.settle_in_transaction(conn, row["reservation_id"], 0)
                return self._result(self._transition(conn, row, "CANCELLED", "PRE_DISPATCH_DENIED"))
            self._transition(conn, row, "DISPATCH_INTENT", "ONE_SHOT_PERMIT_CONSUMED")
        # Only the caller that committed the transition gets to call transport.
        try:
            receipt = self.transport(request, payload)
        except Exception:  # noqa: BLE001 - transport errors are unknown effects, never retries
            return self._record_unknown(request.intent_key)
        if not isinstance(receipt, self.receipt_type):
            return self._record_unknown(request.intent_key)
        return self._accept_receipt(request.intent_key, receipt)

    def invoke(self, request: CallRequest, payload: bytes) -> CallResult:
        self.reserve(request, payload)
        return self.dispatch(request, payload)

    def recorded_result(self, request: CallRequest | CallReference) -> CallResult | None:
        """Read only the original authorized request, including after a host restart."""
        ref = CallReference.from_request(request) if isinstance(request, CallRequest) else request
        query = select(calls).where(
            calls.c.mission == ref.mission,
            calls.c.intent_key == ref.intent_key,
            calls.c.request_hash == ref.request_hash,
        )
        with self.engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        if row is None:
            return None
        if _digest(json.loads(row["request_metadata"])) != ref.request_hash:
            raise CallRejected("recorded request metadata mismatch")
        return self._result(row)

    def _record_unknown(self, key: str) -> CallResult:
        with self._transaction() as conn:
            row = self._row(conn, key)
            if row["state"] == "DISPATCH_INTENT":
                row = self._unknown(conn, row, "TRANSPORT_UNCERTAIN")
            return self._result(row)

    def _accept_receipt(self, key: str, receipt: Receipt) -> CallResult:
        if not isinstance(receipt, self.receipt_type):
            raise CallRejected("wrong receipt policy")
        with self._transaction() as conn:
            row = self._row(conn, key)
            if row["state"] in ("ACKNOWLEDGED", "SETTLED"):
                if row["receipt"] != _json(asdict(receipt)):
                    raise CallRejected("receipt conflicts with durable inbox")
            elif row["state"] not in ("DISPATCH_INTENT", "UNKNOWN"):
                raise CallRejected("no consumed dispatch permit")
            elif (
                receipt.budget_minor > row["bound_minor"]
                or receipt.input_tokens > row["input_limit"]
                or receipt.output_tokens > row["output_limit"]
            ):
                return self._result(self._unknown(conn, row, "BOUND_VIOLATION", receipt))
            else:
                row = self._transition(conn, row, "ACKNOWLEDGED", "RECEIPT_INBOX", receipt=receipt)
        # Inbox commit precedes settlement; recovery never calls transport to settle.
        with self._transaction() as conn:
            return self._result(self._settle(conn, self._row(conn, key)))

    def _settle(self, conn: Connection, row: Mapping) -> Mapping:
        if row["state"] == "SETTLED":
            return row
        if row["state"] != "ACKNOWLEDGED":
            raise CallRejected("missing acknowledged receipt")
        receipt = self.receipt_type(**json.loads(row["receipt"]))
        if row["reservation_id"] is not None:
            self.budget.settle_in_transaction(conn, row["reservation_id"], receipt.budget_minor)
        return self._transition(
            conn,
            row,
            "SETTLED",
            "LEDGER_COMMITTED" if row["reservation_id"] else "ZERO_COST_SETTLED",
        )

    def reconcile(self, key: str, receipt: TransportReceipt) -> CallResult:
        """Explicit trusted reconciliation, never an automatic transport retry."""
        if (
            self.verify_reconciliation is None
            or self.verify_reconciliation(key, receipt) is not True
        ):
            raise CallRejected("independent reconciliation attestation required")
        return self._accept_receipt(key, receipt)
