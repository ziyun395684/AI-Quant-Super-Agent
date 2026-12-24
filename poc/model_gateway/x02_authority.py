"""A single authority DB for one independently approved grant and its stop fence."""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import URL, create_engine, select

from poc.budget.ledger import BudgetLedger, accounts
from poc.model_gateway.call_gate import CallPolicy
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import (
    USER_SCHEMA,
    Layout,
    _regular,
    instant,
    recheck,
    request_for,
    require,
    snapshot,
    subject,
    validate_plan_policy,
)
from poc.model_gateway.x02_signatures import verify_document
from poc.security.application import SingleServiceControlApplication
from poc.security.approval import ApprovalBinding, BoundApprovalLedger
from poc.security.authz import Action, Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl, operation_mode
from poc.security.recovery import (
    CheckEvidence,
    RecoveryCheck,
    RecoveryEvidence,
    verify_recovery_evidence,
)
from poc.security.sandbox_fixture_staging import read_staged_file

_SERVICE = "t12-host"


class _StationAuthorizer(ServerAuthorizer):
    """The independently verified system decision is valid only on this one-shot host."""

    @staticmethod
    def _authorize_authenticated(principal, action):
        if principal.role is Role.T12_SYSTEM and action in {
            Action.APPROVE_AUTHORIZATION,
            Action.RECOVER_GLOBAL_RUN,
            Action.CHANGE_GLOBAL_MODE,
        }:
            return
        ServerAuthorizer._authorize_authenticated(principal, action)


@contextmanager
def worker_lock(layout: Layout):
    """Only one worker may dispatch or recover. Emergency stop never takes this lock."""
    path = layout.state / "worker.lock"
    with path.open("a+b") as handle:
        info = _regular(path)
        require(os.path.samestat(info, os.fstat(handle.fileno())))
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield lambda: not handle.closed and os.path.samestat(info, _regular(path))


def _binding(plan):
    req = request_for(plan)
    return ApprovalBinding(
        "model-call:" + req.authorization_digest,
        req.endpoint,
        req.permission_version,
        plan["registry"]["limit_fen"],
        req.expires_at,
    )


def _decision(record):
    return {
        "approval_id": record["id"],
        "plan": record["plan"],
        "audit_digest": digest(_encode(record["audit"])),
    }


def _proof(record):
    envelope = record["audit"]
    plan = record["plan"]
    checks = envelope["checks"]
    require(
        set(envelope)
        == {"approval_id", "plan_digest", "stop_fence", "observed_at", "valid_until", "checks"}
        and envelope["approval_id"] == record["id"]
        and envelope["plan_digest"] == digest(_encode(plan))
        and type(envelope["stop_fence"]) is int
        and envelope["stop_fence"] == 0
        and envelope["valid_until"] == plan["registry"]["valid_until"]
        and set(checks) == {c.value for c in RecoveryCheck}
        and all(
            type(v) is dict
            and set(v) == {"passed", "artifact_sha256"}
            and v["passed"] is True
            and isinstance(v["artifact_sha256"], str)
            and len(v["artifact_sha256"]) == 64
            and int(v["artifact_sha256"], 16) > 0
            for v in checks.values()
        )
    )
    observed, expiry = instant(envelope["observed_at"]), instant(envelope["valid_until"])
    require(instant(record["stopped_at"]) <= observed < expiry)
    return RecoveryEvidence(
        0,
        tuple(
            CheckEvidence(
                check,
                checks[check.value]["passed"],
                checks[check.value]["artifact_sha256"],
                observed,
                expiry,
            )
            for check in RecoveryCheck
        ),
    )


def _signer(plan, doc):
    if plan["schema"] == USER_SCHEMA:
        return {"request": "requester", "readiness": "system", "stop": "requester"}[doc]
    return {
        "request": "requester",
        "readiness": "auditor",
        "approve": "approver",
        "stop": "approver",
    }[doc]


def _attest(record, doc, expected):
    registry = record["plan"]["registry"]
    who = _signer(record["plan"], doc)
    key = registry["keys"][who]
    payload = verify_document(record[doc + "_doc"].encode(), key, doc)
    require(_encode(payload) == _encode(expected))
    return payload


class Authority:
    def __init__(self, layout: Layout, owns_lock=None):
        self.layout = layout
        db = layout.state / "authority.sqlite3"
        info = _regular(db)
        if not layout.lab:
            require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0)
        self.engine = create_engine(
            URL.create("sqlite", database=str(db)), connect_args={"timeout": 3}
        )
        self.control = SafetyControl(self.engine, services=(_SERVICE,), local_fixture=layout.lab)
        self.budget = BudgetLedger(self.engine)
        self.identities = _StationAuthorizer(self._authenticate)
        self.approvals = BoundApprovalLedger(
            self.engine,
            self.identities,
            verify_execution_start=lambda *_: False,
            verify_execution_result=lambda *_: False,
        )
        self.busy = False
        self.app = SingleServiceControlApplication(
            self.control,
            self.identities,
            service_id=_SERVICE,
            verify_idle=lambda: not self.busy and owns_lock is not None and owns_lock(),
            recovery_evidence=lambda fence: _proof(self.record) if fence == 0 else None,
        )

    def _authenticate(self, token):
        # Tokens are fingerprints of verified, operation-bound signed envelopes.
        r = self.record
        for doc in ("request", self._decision_doc, "stop"):
            raw = r.get(doc + "_doc")
            if not raw or digest(raw.encode()) != token:
                continue
            who = _signer(self.plan, doc)
            if doc == "request":
                _attest(r, doc, r["plan"])
                role = Role.COMMANDER
            elif doc == "readiness":
                # The user explicitly authorized this service's single recovery and
                # mode in the signed plan. Both signatures and all checks are required.
                require(r["phase"] == "ARMING")
                self.verify()
                recheck(self.layout, self.plan)
                role = Role.T12_SYSTEM
            else:
                _attest(r, doc, _decision(r) if doc == "approve" else {"run": r["plan"]["run"]})
                role = Role.COMMANDER if who == "requester" else Role.HUMAN_ADMIN
            return Principal(subject(r["plan"]["registry"], who), role, token)
        return None

    @property
    def _decision_doc(self):
        return "readiness" if self.plan["schema"] == USER_SCHEMA else "approve"

    def _token(self, doc):
        return digest(self.record[doc + "_doc"].encode())

    def _import(self, doc):
        raw = read_staged_file(self.layout.inbox / (doc + ".json"), 65536)
        self.record[doc + "_doc"] = raw.decode("utf-8")

    def initialize(self, plan):
        self.control.initialize()
        self.approvals.initialize()
        self.budget.initialize()
        for tier, key in request_for(plan).scopes:
            self.budget.configure(tier, key, 0)
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE t12_host (slot INTEGER PRIMARY KEY CHECK (slot=1), record BLOB NOT NULL, revoked TEXT)"
            )
            conn.exec_driver_sql(
                "INSERT INTO t12_host(slot,record) VALUES (1,?)",
                (_encode({"plan": plan, "phase": "DRAFT"}),),
            )
        return plan

    def load(self):
        with self.engine.connect() as conn:
            self.previous = conn.exec_driver_sql(
                "SELECT record FROM t12_host WHERE slot=1"
            ).scalar_one()
        self.record = _load(self.previous)
        self.plan = self.record["plan"]
        validate_plan_policy(self.plan)
        self.registry = self.plan["registry"]
        require(
            self.registry["source"] == ("TEST_TRANSPORT" if self.layout.lab else "CONTROLLED_HOST")
        )

    def transition(self, phase):
        self.record["phase"] = phase
        encoded = _encode(self.record)
        with self.engine.begin() as conn:
            updated = conn.exec_driver_sql(
                "UPDATE t12_host SET record=? WHERE slot=1 AND record=? AND revoked IS NULL",
                (encoded, self.previous),
            )
            require(updated.rowcount == 1)
        self.previous = encoded

    def submit(self):
        require(self.record["phase"] == "DRAFT")
        recheck(self.layout, self.plan)
        self._import("request")
        _attest(self.record, "request", self.plan)
        token = self._token("request")
        stopped = self.app.confirm_single_service_stopped(token, fencing_token=0)
        require(stopped.status == "STOPPED")
        pending = self.approvals.submit(token, _binding(self.plan))
        self.record.update(
            id=pending.approval_id, stopped_at=stopped.updated_at.replace(tzinfo=UTC).isoformat()
        )
        self.transition("PENDING")
        return {
            "approval_id": pending.approval_id,
            "stopped_at": self.record["stopped_at"],
            "plan_digest": digest(_encode(self.plan)),
            "stop_fence": 0,
        }

    def approve(self):
        r = self.record
        require(r["phase"] == "PENDING")
        recheck(self.layout, self.plan)
        _attest(r, "request", self.plan)
        self._import("readiness")
        r["audit"] = verify_document(
            r["readiness_doc"].encode(),
            self.registry["keys"][_signer(self.plan, "readiness")],
            "readiness",
        )
        # Reject stale or noncanonical evidence before writing an approval or raising limits.
        verify_recovery_evidence(
            _proof(r),
            expected_fence=0,
            stopped_at=instant(r["stopped_at"]),
            now=datetime.now(UTC),
        )
        if self._decision_doc == "approve":
            self._import("approve")
            _attest(r, "approve", _decision(r))
        admin = self._token(self._decision_doc)
        self.transition("ARMING")
        try:
            return self._arm(admin)
        except BaseException:
            self.close_permit()
            raise

    def _arm(self, admin):
        r = self.record
        require(
            self.control.snapshot().status == "STOPPED"
            and self.control.snapshot().fencing_token == 0
        )
        approval = self.approvals.decide(admin, r["id"], decision="APPROVED", evidence=admin)
        require(approval.binding_json == _binding(self.plan).canonical_json())
        for tier, key in request_for(self.plan).scopes:
            self.budget.configure(tier, key, self.registry["limit_fen"])
        state = self.app.recover_global_run(admin, reason="approved one-shot T12", confirmed=True)
        require(state.status == "RUNNING" and state.fencing_token == 1)
        mode = self.app.switch_global_mode(
            admin, mode="APPROVAL", reason="signed A02 only", confirmed=True
        )
        r["mode_revision"] = mode.revision
        require(self.control.snapshot().status == "RUNNING")
        self.transition("READY")
        return self.status()

    def verify(self):
        r = self.record
        _attest(r, "request", self.plan)
        _attest(r, "readiness", r["audit"])
        _proof(r)
        if self._decision_doc == "approve":
            _attest(r, "approve", _decision(r))

    def policy(self, conn, req):
        r = self.record
        require(
            r["phase"] == "CLAIMED"
            and conn.exec_driver_sql(
                "SELECT record FROM t12_host WHERE slot=1 AND revoked IS NULL"
            ).scalar_one()
            == self.previous
        )
        self.verify()
        recheck(self.layout, self.plan)
        self.check_approval(conn, req)
        return CallPolicy(
            req.authorization_digest,
            snapshot(self.plan).quote,
            True,
            req.lease,
            1,
            req.max_input_tokens + req.max_output_tokens,
        )

    def check_approval(self, conn, req):
        r = self.record
        approved = self.approvals.get_in_transaction(conn, r["id"])
        require(
            approved.approval_state == "APPROVED"
            and approved.approval_id == req.approval_id
            and approved.binding_hash == _binding(self.plan).digest()
            and approved.requester == subject(self.registry, "requester")
            and approved.decision_actor
            == subject(self.registry, _signer(self.plan, self._decision_doc))
            and approved.decision_evidence == self._token(self._decision_doc)
            and approved.binding_json == _binding(self.plan).canonical_json()
            and req == request_for(self.plan, r["id"])
            and conn.execute(select(operation_mode.c.revision)).scalar_one() == r["mode_revision"]
        )
        limits = conn.execute(
            select(accounts.c.tier, accounts.c.scope_key, accounts.c.limit_cents)
        ).all()
        require(
            sorted(limits) == [(tier, key, self.registry["limit_fen"]) for tier, key in req.scopes]
        )

    def stop(self):
        self._import("stop")
        _attest(self.record, "stop", {"run": self.plan["run"]})

        def revoke(conn):
            changed = conn.exec_driver_sql(
                "UPDATE t12_host SET revoked=? WHERE slot=1", (self.record["stop_doc"],)
            )
            require(changed.rowcount == 1)

        self.app.request_emergency_stop(
            self._token("stop"), reason="signed T12 STOP", precondition=revoke
        )
        return self.status()

    def stop_on_unknown(self):
        if self.control.snapshot().status == "RUNNING":
            self.app.request_emergency_stop(self._token("request"), reason="T12 unknown cost")

    def close_permit(self):
        # The signed request explicitly delegates fail-closed stop after one attempt.
        token = self._token("request")
        state = self.control.snapshot()
        if state.status == "RUNNING":
            state = self.app.request_emergency_stop(token, reason="T12 single attempt closed")
        if state.status == "STOPPING":
            self.app.confirm_single_service_stopped(token, fencing_token=state.fencing_token)

    def status(self):
        with self.engine.connect() as conn:
            revoked = conn.exec_driver_sql("SELECT revoked FROM t12_host WHERE slot=1").scalar_one()
        current = self.control.snapshot()
        return {
            "run": self.plan["run"],
            "phase": "REVOKED" if revoked else self.record["phase"],
            "control": current.status,
            "fence": current.fencing_token,
            "approval_id": self.record.get("id"),
        }
