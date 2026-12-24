"""T12 X-02: one A02 request in a disposable LAB_OFFLINE authority.

No configuration service, model client or secret store. The only live target is
the in-process HTTP fixture. Recovery has no listener and no sending capability.
"""

from __future__ import annotations

import re
import threading
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy import URL, create_engine, select
from sqlalchemy.exc import SQLAlchemyError

from poc.budget.ledger import BudgetLedger, accounts
from poc.model_gateway._x02_loopback import (
    BASIS,
    CASES,
    INPUT_LIMIT,
    MODEL,
    OUTPUT_LIMIT,
    TestEndpoint,
    digest,
    offline,
    payload,
)
from poc.model_gateway.call_gate import (
    CallGate,
    CallPolicy,
    CallRejected,
    CallRequest,
    PriceQuote,
    TransportReceipt,
    events,
)
from poc.model_gateway.research_roles import (
    ResearchRoleRejected,
    _encode,
    _load,
)
from poc.model_gateway.x02_protocol import CONTEXT as _CONTEXT
from poc.model_gateway.x02_protocol import check_completion
from poc.security.application import SafetyControlApplication
from poc.security.approval import ApprovalBinding, BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl, operation_mode

_QUOTE = PriceQuote("x02-zero-v1", 0, 0, 0)
_SERVICES = ("x02-adapter",)


def _require(ok):
    if not ok:
        raise CallRejected("X02 fixture binding or evidence rejected")


def _hash(value):
    return digest(_encode(value))


def _decode(raw, request, meter):
    _require(
        type(meter) is dict
        and meter.get("charge_basis") == BASIS
        and re.fullmatch(r"test-[0-9a-f]{32}", meter.get("service_id", ""))
    )
    return {
        **check_completion(raw, request, meter),
        "source": "TEST_TRANSPORT",
        "data": "SYNTHETIC",
    }


def _receipt(artifact):
    return TransportReceipt(
        artifact["actual_minor"],
        artifact["input_tokens"],
        artifact["output_tokens"],
        artifact["response_digest"],
    )


class _InboxGate(CallGate):
    """Bind the bounded test artifact atomically to the existing durable inbox."""

    pending = None

    def _event(self, conn, key, state, reason, evidence):
        super()._event(conn, key, state, reason, evidence)
        actual = conn.execute(
            select(events.c.state, events.c.reason, events.c.evidence_hash)
            .where(events.c.intent_key == key)
            .order_by(events.c.sequence.desc())
            .limit(1)
        ).first()
        _require(actual == (state, reason, _hash(evidence)))
        if state == "RESERVED":
            self.verify_history(conn, self._row(conn, key))

    def verify_history(self, conn, row):
        """Rebuild the sole allowed event sequence, including its evidence hashes."""
        key = row["intent_key"]
        state = row["state"]
        _require(
            state
            in ("RESERVED", "CANCELLED", "DISPATCH_INTENT", "UNKNOWN", "ACKNOWLEDGED", "SETTLED")
        )
        expected = [
            ("NEW", "REQUEST_BOUND", row["request_hash"]),
            ("RESERVED", "ZERO_COST_FACT", _hash({"reservation_id": None, "amount_minor": 0})),
        ]

        def transition(name, reason, **extra):
            expected.append((name, reason, _hash({"state": name, "reason": reason, **extra})))

        sent = conn.exec_driver_sql("SELECT sent FROM x02_grant WHERE intent=?", (key,)).scalar()
        _require(sent in (0, 1))
        if state == "CANCELLED":
            transition(state, "PRE_DISPATCH_DENIED")
        elif state != "RESERVED":
            transition("DISPATCH_INTENT", "ONE_SHOT_PERMIT_CONSUMED")
            if sent:
                expected.append(("X02_SEND", "TEST_SOCKET", row["request_hash"]))
        if state in ("RESERVED", "CANCELLED"):
            _require(not sent)
        if state in ("ACKNOWLEDGED", "SETTLED"):
            _require(sent == 1)
            proof = self.proof(conn, row)
            expected.append(("X02_ARTIFACT", "TEST_TRANSPORT", _hash(proof)))
            transition("ACKNOWLEDGED", "RECEIPT_INBOX", receipt=row["receipt"])
            if state == "SETTLED":
                transition("SETTLED", "ZERO_COST_SETTLED")
        else:
            _require(
                row["receipt"] is None
                and conn.exec_driver_sql("SELECT 1 FROM x02_proof").first() is None
            )
            if state == "UNKNOWN":
                _require(row["reason"] in ("TRANSPORT_UNCERTAIN", "UNACKNOWLEDGED_INTENT"))
                transition(state, row["reason"])
        actual = conn.execute(
            select(events.c.state, events.c.reason, events.c.evidence_hash)
            .where(events.c.intent_key == key)
            .order_by(events.c.sequence)
        ).all()
        _require(actual == expected)
        if state != "DISPATCH_INTENT" or not sent:
            _require(row["reason"] == expected[-1][1])
        else:
            _require(row["reason"] == "ONE_SHOT_PERMIT_CONSUMED")

    def _transition(self, conn, row, state, reason, *, receipt=None):
        self.verify_history(conn, row)
        key = row["intent_key"]
        if state == "ACKNOWLEDGED":
            item = self.pending
            _require(item is not None and item["intent"] == key and _receipt(item) == receipt)
            _require(item["request_binding"] == row["request_hash"])
            changed = conn.exec_driver_sql(
                "INSERT INTO x02_proof VALUES(?,?,?)",
                (key, item["service_id"], _encode(item).decode()),
            )
            _require(changed.rowcount == 1)
            self._event(conn, key, "X02_ARTIFACT", "TEST_TRANSPORT", item)
        current = super()._transition(conn, row, state, reason, receipt=receipt)
        _require(current["state"] == state and current["reason"] == reason)
        self.verify_history(conn, current)
        return current

    @staticmethod
    def proof(conn, row):
        key = row["intent_key"]
        found = conn.exec_driver_sql(
            "SELECT service_id,artifact FROM x02_proof WHERE intent=?", (key,)
        ).first()
        _require(found is not None)
        item = _load(found.artifact.encode())
        anchor = (
            conn.execute(
                select(events.c.evidence_hash).where(
                    events.c.intent_key == key,
                    events.c.state == "X02_ARTIFACT",
                    events.c.reason == "TEST_TRANSPORT",
                )
            )
            .scalars()
            .all()
        )
        _require(anchor == [_hash(item)] and found.artifact == _encode(item).decode())
        _require(
            item["intent"] == key
            and item["service_id"] == found.service_id
            and item["request_binding"] == row["request_hash"]
            and item["request_digest"] == digest(payload())
            and row["receipt"] == _encode(asdict(_receipt(item))).decode()
        )
        return item

    def _settle(self, conn, row):
        self.proof(conn, row)
        return super()._settle(conn, row)


class _Authority:
    endpoint = None

    def __init__(self, root):
        self.engine = create_engine(URL.create("sqlite", database=str(root / "x02.db")))
        self.control = SafetyControl(self.engine, services=_SERVICES, local_fixture=True)
        auth = ServerAuthorizer(
            {
                "admin": Principal("x02-admin", Role.HUMAN_ADMIN, "admin"),
                "agent": Principal("x02-actor", Role.COMMANDER, "agent"),
            }.get
        )
        self.app = SafetyControlApplication(self.control, auth)
        self.approvals = BoundApprovalLedger(
            self.engine,
            auth,
            verify_execution_start=lambda *_: False,
            verify_execution_result=lambda *_: False,
        )
        self.budget = BudgetLedger(self.engine)
        self.gate = _InboxGate(
            self.control,
            self.approvals,
            self.budget,
            policy=self._policy,
            transport=self._transport,
        )

    def stop(self):
        self.app.request_emergency_stop("admin", reason="X02 test transport stopped")

    @staticmethod
    def _grant(conn, req):
        _require(type(req) is CallRequest)
        grant = conn.exec_driver_sql("SELECT * FROM x02_grant WHERE slot=1").mappings().first()
        _require(
            grant is not None
            and grant["binding"] == _hash(req.metadata())
            and grant["intent"] == req.intent_key
            and grant["approval"] == req.approval_id
        )
        return grant

    def _policy(self, conn, req):
        grant = self._grant(conn, req)
        mode = conn.execute(select(operation_mode)).mappings().one()
        _require(
            self.endpoint is not None
            and self.endpoint.live()
            and req.endpoint == self.endpoint.reference
            and grant["enabled"] == 1
            and grant["mode_revision"] == mode["revision"]
            and mode["mode"] == "APPROVAL"
            and req.model == MODEL
            and req.message_digest == digest(payload())
            and req.role == "A02"
            and req.attempt == 1
            and req.approval_id is not None
        )
        approval = self.approvals.get_in_transaction(conn, req.approval_id)
        expected = ApprovalBinding(
            "model-call:" + req.authorization_digest,
            req.endpoint,
            req.permission_version,
            0,
            req.expires_at,
        )
        _require(
            approval.binding_json == expected.canonical_json()
            and approval.decision_actor == "x02-admin"
        )
        balances = conn.execute(select(accounts)).mappings().all()
        _require(
            len(balances) == 4
            and {r["tier"]: r["scope_key"] for r in balances} == dict(req.scopes)
            and all(
                r["limit_cents"] == r["spent_cents"] == r["reserved_cents"] == 0 for r in balances
            )
        )
        return CallPolicy(
            grant["authorization"],
            _QUOTE,
            True,
            grant["lease"],
            1,
            INPUT_LIMIT + OUTPUT_LIMIT,
            max_concurrency=1,
        )

    def _claim(self, req):
        # Only the committed dispatch intent may consume this additional local socket guard.
        with self.gate._transaction() as conn:
            row = self._checked_row(conn, req)
            _require(row["state"] == "DISPATCH_INTENT")
            self.gate._authorize(conn, req, row)
            changed = conn.exec_driver_sql(
                "UPDATE x02_grant SET sent=1 WHERE intent=? AND sent=0 AND enabled=1",
                (req.intent_key,),
            )
            _require(changed.rowcount == 1 and self._grant(conn, req)["sent"] == 1)
            self.gate._event(conn, req.intent_key, "X02_SEND", "TEST_SOCKET", req.metadata())
            self.gate.verify_history(conn, row)

    def _transport(self, req, raw):
        _require(self.endpoint is not None)
        wire = self.endpoint.exchange(req, raw)
        item = _decode(wire, req, self.endpoint.meter)
        self.gate.pending = item
        return _receipt(item)

    def _checked_row(self, conn, req):
        self._grant(conn, req)
        row = self.gate._row(conn, req.intent_key)
        _require(
            row["request_metadata"] == _encode(req.metadata()).decode()
            and row["request_hash"] == _hash(req.metadata())
            and row["semantic_slot"] == req.semantic_slot
            and row["approval_id"] == req.approval_id
            and row["mission"] == req.mission
            and row["bound_minor"] == 0
            and row["reservation_id"] is None
            and row["input_limit"] == INPUT_LIMIT
            and row["output_limit"] == OUTPUT_LIMIT
            and row["quote"] == _encode(asdict(_QUOTE)).decode()
        )
        self.gate.verify_history(conn, row)
        return row

    def _resume(self, req):
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            row = self._checked_row(conn, req)
            state = row["state"]
            if state in ("ACKNOWLEDGED", "SETTLED"):
                self.gate.proof(conn, row)
        # No transport is available on recovery. A previous reservation is cancelled.
        if state in ("RESERVED", "DISPATCH_INTENT", "ACKNOWLEDGED"):
            self.gate.dispatch(req, payload())
        return self.report(req)

    def report(self, req):
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            row = self._checked_row(conn, req)
            state = row["state"]
            _require(state in ("SETTLED", "UNKNOWN", "CANCELLED"))
            if state == "SETTLED":
                _require(self._grant(conn, req)["sent"] == 1)
                item = self.gate.proof(conn, row)
                return {
                    **item,
                    "state": state,
                    "artifact_digest": _hash(item),
                    "outcome": "VALID_ROLE" if item["decision"] else "INVALID_ROLE",
                }
        if state == "UNKNOWN" and self.control.snapshot().status == "RUNNING":
            self.stop()
        return {
            "state": state,
            "outcome": state,
            "intent": req.intent_key,
            "decision": None,
            "actual_minor": None if state == "UNKNOWN" else 0,
            "source": "TEST_TRANSPORT",
            "data": "SYNTHETIC",
            "request_digest": req.message_digest,
        }


class OfflineA02(_Authority):
    """Disposable test host. Explicit fixture approval only, no real-mode switch."""

    def __init__(self, root: Path, case="success"):
        _require(offline() and type(case) is str and case in CASES)
        root.mkdir()
        super().__init__(root)
        self._lock = threading.Lock()
        self._closed = False
        try:
            self.control.initialize()
            self.approvals.initialize()
            self.budget.initialize()
            self.gate.initialize()
            with self.engine.begin() as conn:
                conn.exec_driver_sql(
                    "CREATE TABLE x02_grant(slot INTEGER PRIMARY KEY CHECK(slot=1),intent TEXT UNIQUE,"
                    "binding TEXT,approval TEXT,authorization TEXT,lease TEXT,mode_revision INTEGER,"
                    "enabled INTEGER,sent INTEGER)"
                )
                conn.exec_driver_sql(
                    "CREATE TABLE x02_proof(intent TEXT PRIMARY KEY,service_id TEXT UNIQUE,artifact TEXT NOT NULL)"
                )
            for service in _SERVICES:
                self.control.acknowledge_stopped(
                    service_id=service, fencing_token=self.control.snapshot().fencing_token
                )
            self.control.recover(actor="x02-admin", reason="synthetic", human_confirmed=True)
            self.app.switch_global_mode(
                "admin", mode="APPROVAL", reason="X02 synthetic", confirmed=True
            )
            self.endpoint = TestEndpoint(case, self._claim)
        except BaseException:
            self.engine.dispose()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with self._lock:
            self._closed = True
            try:
                self.endpoint.close()
            finally:
                self.engine.dispose()

    def approve(self):
        with self._lock:
            _require(not self._closed and self.endpoint.live())
            with self.engine.connect() as conn:
                _require(conn.exec_driver_sql("SELECT 1 FROM x02_grant").first() is None)
            now = datetime.now(UTC)
            self.scopes = tuple(
                sorted(
                    {
                        "global_monthly": now.strftime("%Y-%m"),
                        "global_daily": now.date().isoformat(),
                        "project": "x02",
                        "task": "x02-single",
                    }.items()
                )
            )
            for tier, key in self.scopes:
                self.budget.configure(tier, key, 0)
            mode = self.control.operation_mode()
            snapshot = self.control.snapshot()
            _require(mode.mode == "APPROVAL" and snapshot.status == "RUNNING")
            req = CallRequest(
                _CONTEXT.mission_id,
                "1",
                _CONTEXT.task_id,
                "A02",
                1,
                "x02-actor",
                self.endpoint.reference,
                MODEL,
                "x02-test-only",
                digest(payload()),
                self.scopes,
                "x02-permission-v1",
                _QUOTE.version,
                snapshot.fencing_token,
                uuid4().hex,
                now + timedelta(minutes=2),
                None,
                INPUT_LIMIT,
                OUTPUT_LIMIT,
            )
            binding = ApprovalBinding(
                "model-call:" + req.authorization_digest,
                req.endpoint,
                req.permission_version,
                0,
                req.expires_at,
            )
            approval = self.approvals.submit("agent", binding)
            self.approvals.decide(
                "admin", approval.approval_id, decision="APPROVED", evidence="X02 test only"
            )
            req = replace(req, approval_id=approval.approval_id)
            with self.engine.begin() as conn:
                conn.exec_driver_sql(
                    "INSERT INTO x02_grant VALUES(1,?,?,?,?,?,?,1,0)",
                    (
                        req.intent_key,
                        _hash(req.metadata()),
                        req.approval_id,
                        req.authorization_digest,
                        req.lease,
                        mode.revision,
                    ),
                )
                self._grant(conn, req)
            return req

    def accounts(self):
        return {tier: self.budget.account(tier, key) for tier, key in self.scopes}

    def revoke(self):
        with self.engine.begin() as conn:
            _require(
                conn.exec_driver_sql("UPDATE x02_grant SET enabled=0 WHERE enabled=1").rowcount == 1
            )

    def invoke(self, request: CallRequest):
        with self._lock:
            _require(not self._closed)
            with self.engine.connect() as conn:
                self._grant(conn, request)
            self.gate.reserve(request, payload())
            return self._resume(request)


def recover(root: Path, request: CallRequest):
    """Reconcile the original slot only. Never create, renew or route an operation."""
    _require(offline() and (root / "x02.db").is_file())
    host = _Authority(root)
    try:
        return host._resume(request)
    except (SQLAlchemyError, ValueError, TypeError, KeyError, ResearchRoleRejected) as exc:
        raise CallRejected("invalid X02 recovery evidence") from exc
    finally:
        host.engine.dispose()
