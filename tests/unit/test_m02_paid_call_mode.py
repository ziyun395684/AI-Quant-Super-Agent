from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from poc.budget.ledger import BudgetLedger
from poc.security.approval import ApprovalBinding, BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from poc.security.paid_call import PaidCallRejected, PaidResearchGate

SERVICES = ("executor", "scheduler")
HUMAN = Principal("alice", Role.HUMAN_ADMIN, "human-credential")
AGENT = Principal("commander", Role.COMMANDER, "commander-credential")


def build(engine=None):
    engine = engine if engine is not None else create_engine("sqlite+pysqlite:///:memory:")

    def authenticate(token: str) -> Principal | None:
        return {HUMAN.credential_id: HUMAN, AGENT.credential_id: AGENT}.get(token)

    authorizer = ServerAuthorizer(authenticate)
    control = SafetyControl(engine, services=SERVICES, local_fixture=True)
    control.initialize()
    approvals = BoundApprovalLedger(
        engine,
        authorizer,
        verify_execution_start=lambda *_: True,
        verify_execution_result=lambda *_: True,
    )
    approvals.initialize()
    budget = BudgetLedger(engine)
    budget.initialize()
    scopes = {
        "global_monthly": "2026-12",
        "global_daily": "2026-12-14",
        "project": "project-a",
        "task": "task-a",
    }
    for tier, key in scopes.items():
        budget.configure(tier, key, 10000)
    return control, approvals, budget, scopes


def approved(approvals: BoundApprovalLedger, *, ceiling: int, minutes: int = 30) -> str:
    binding = ApprovalBinding(
        content="run paid research experiment",
        target="experiment:e-1",
        change_version="v1",
        budget_ceiling_minor=ceiling,
        expires_at=datetime.now(UTC) + timedelta(minutes=minutes),
    )
    request = approvals.submit(AGENT.credential_id, binding)
    approvals.decide(HUMAN.credential_id, request.approval_id, decision="APPROVED", evidence="go")
    return request.approval_id


@pytest.mark.parametrize("mode", ["AUTONOMOUS", "GUIDED"])
def test_non_approval_modes_reserve_without_approval(mode):
    control, approvals, budget, scopes = build()
    control.set_operation_mode(mode, actor="alice", reason="daily work", human_confirmed=True)
    gate = PaidResearchGate(control, approvals, budget)
    result = gate.authorize(idempotency_key="call-1", amount_cents=500, scope_keys=scopes)
    assert result.mode == mode
    assert result.approval_id is None
    assert result.reservation.amount_cents == 500


def test_approval_mode_rejects_calls_without_approval():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    gate = PaidResearchGate(control, approvals, budget)
    with pytest.raises(PaidCallRejected, match="bound human approval"):
        gate.authorize(idempotency_key="call-1", amount_cents=500, scope_keys=scopes)
    assert budget.account("task", "task-a")["reserved_cents"] == 0


def test_approval_mode_spends_within_the_approved_ceiling():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    approval_id = approved(approvals, ceiling=800)
    gate = PaidResearchGate(control, approvals, budget)
    result = gate.authorize(
        idempotency_key="call-1", amount_cents=800, scope_keys=scopes, approval_id=approval_id
    )
    assert result.approval_id == approval_id
    assert budget.account("task", "task-a")["reserved_cents"] == 800


def test_approval_mode_rejects_over_ceiling_pending_and_expired_approvals():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    gate = PaidResearchGate(control, approvals, budget)
    small = approved(approvals, ceiling=100)
    with pytest.raises(PaidCallRejected, match="ceiling"):
        gate.authorize(
            idempotency_key="call-1", amount_cents=200, scope_keys=scopes, approval_id=small
        )

    pending_binding = ApprovalBinding(
        content="another experiment",
        target="experiment:e-2",
        change_version="v1",
        budget_ceiling_minor=1000,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    pending = approvals.submit(AGENT.credential_id, pending_binding)
    with pytest.raises(PaidCallRejected, match="not approved"):
        gate.authorize(
            idempotency_key="call-2",
            amount_cents=200,
            scope_keys=scopes,
            approval_id=pending.approval_id,
        )

    stale = approved(approvals, ceiling=1000)
    future = datetime.now(UTC) + timedelta(minutes=45)
    with pytest.raises(PaidCallRejected, match="expired"):
        gate.authorize(
            idempotency_key="call-3",
            amount_cents=200,
            scope_keys=scopes,
            approval_id=stale,
            now=future,
        )
    assert budget.account("task", "task-a")["reserved_cents"] == 0


def test_approval_mode_still_honours_budget_limits():
    control, approvals, budget, scopes = build()
    control.set_operation_mode(
        "APPROVAL", actor="alice", reason="controlled phase", human_confirmed=True
    )
    approval_id = approved(approvals, ceiling=20000)
    gate = PaidResearchGate(control, approvals, budget)
    with pytest.raises(Exception, match="insufficient balance"):
        gate.authorize(
            idempotency_key="call-1", amount_cents=20000, scope_keys=scopes, approval_id=approval_id
        )


@pytest.fixture
def v33_t08_fixture(tmp_path):
    from hashlib import sha256

    from sqlalchemy import text

    from poc.model_gateway.call_gate import (
        CallGate,
        CallPolicy,
        CallRequest,
        PriceQuote,
        TransportReceipt,
    )

    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'gate.db'}")
    control, approvals, budget, scopes = build(engine)
    for service in SERVICES:
        control.acknowledge_stopped(
            service_id=service, fencing_token=control.snapshot().fencing_token
        )
    fence = control.recover(actor="alice", reason="fixture", human_confirmed=True).fencing_token
    now = datetime.now(UTC)
    scopes.update(global_monthly=now.strftime("%Y-%m"), global_daily=now.date().isoformat())
    for tier, key in scopes.items():
        budget.configure(tier, key, 1)
    request = CallRequest(
        mission="m1",
        round_id="r1",
        stage="plan",
        role="A00",
        attempt=1,
        actor="commander",
        endpoint="fixture-local",
        model="test-model",
        purpose="research",
        message_digest=sha256(b"hello").hexdigest(),
        scopes=tuple(sorted(scopes.items())),
        permission_version="p1",
        price_version="v1",
        fence=fence,
        lease="l1",
        expires_at=now + timedelta(minutes=30),
        approval_id=None,
        max_input_tokens=10,
        max_output_tokens=10,
    )
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE test_policy (version INTEGER NOT NULL)"))
        conn.execute(text("INSERT INTO test_policy VALUES (1)"))
    sends = []

    def policy(conn, req):
        version = conn.execute(text("SELECT version FROM test_policy")).scalar_one()
        return CallPolicy(
            request.authorization_digest,
            PriceQuote("v1" if version != 2 else "v2", 1, 1, 0),
            allowed=version != 3,
            lease="l1" if version != 4 else "l2",
            max_calls=4,
            max_tokens=80,
        )

    def transport(req, payload):
        sends.append(req.intent_key)
        return TransportReceipt(1, 1, 1, sha256(b"response").hexdigest())

    gate = CallGate(control, approvals, budget, policy=policy, transport=transport)
    gate.initialize()
    return gate, request, control, budget, approvals, scopes, sends, policy


def test_v33_t08_same_key_and_four_ledger_concurrency(v33_t08_fixture):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace

    from poc.budget.ledger import BudgetError
    from poc.model_gateway.call_gate import CallRejected

    gate, req, _, budget, _, scopes, sends, _ = v33_t08_fixture

    def run(r):
        try:
            return gate.invoke(r, b"hello")
        except (BudgetError, CallRejected):
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        out = list(pool.map(run, [req, replace(req, attempt=2)]))
    assert len(sends) == 1
    winner = req if out[0] is not None else replace(req, attempt=2)
    result = out[0] or out[1]
    assert result.state == "SETTLED"
    assert gate.invoke(winner, b"hello") == result
    with pytest.raises(CallRejected):
        gate.invoke(replace(winner, model="other"), b"hello")
    for tier, key in scopes.items():
        assert budget.account(tier, key) == {
            "limit_cents": 1,
            "spent_cents": 1,
            "reserved_cents": 0,
        }


@pytest.mark.parametrize("change", ["stop", "price", "revoke", "lease", "expiry"])
def test_v33_t08_post_reserve_denial(v33_t08_fixture, change):
    from sqlalchemy import text

    gate, req, control, budget, _, scopes, sends, _ = v33_t08_fixture
    gate.reserve(req, b"hello")
    if change == "stop":
        control.stop(actor="alice", reason="fixture cancellation")
    elif change == "expiry":
        gate.clock = lambda: req.expires_at + timedelta(seconds=1)
    else:
        with budget.engine.begin() as conn:
            conn.execute(
                text("UPDATE test_policy SET version=:v"),
                {"v": {"price": 2, "revoke": 3, "lease": 4}[change]},
            )
    result = gate.dispatch(req, b"hello")
    assert result.state == "CANCELLED"
    assert sends == []
    assert all(budget.account(t, k)["reserved_cents"] == 0 for t, k in scopes.items())


def test_v33_t08_unknown_restart_and_reconciliation(v33_t08_fixture):
    from hashlib import sha256

    from poc.model_gateway.call_gate import CallGate, TransportReceipt

    gate, req, control, budget, approvals, scopes, sends, policy = v33_t08_fixture
    send = gate.transport

    def disconnect(r, payload):
        send(r, payload)
        raise ConnectionError("lost result")

    gate.transport = disconnect
    assert gate.invoke(req, b"hello").state == "UNKNOWN"
    restarted = CallGate(
        control,
        approvals,
        budget,
        policy=policy,
        transport=send,
        verify_reconciliation=lambda key, receipt: key == req.intent_key,
    )
    restarted.initialize()
    assert restarted.invoke(req, b"hello").state == "UNKNOWN"
    assert len(sends) == 1
    assert all(budget.account(t, k)["reserved_cents"] == 1 for t, k in scopes.items())
    receipt = TransportReceipt(1, 1, 1, sha256(b"response").hexdigest())
    settled = restarted.reconcile(req.intent_key, receipt)
    assert settled.state == "SETTLED"
    assert restarted.reconcile(req.intent_key, receipt) == settled
    assert all(
        budget.account(t, k)["spent_cents"] == 1 and budget.account(t, k)["reserved_cents"] == 0
        for t, k in scopes.items()
    )


def test_v33_t08_approval_ceiling_binding(v33_t08_fixture):
    from dataclasses import replace

    from poc.model_gateway.call_gate import CallRejected

    gate, req, control, budget, approvals, scopes, sends, _ = v33_t08_fixture
    control.set_operation_mode("APPROVAL", actor="alice", reason="fixture", human_confirmed=True)
    for tier, key in scopes.items():
        budget.configure(tier, key, 5)
    with pytest.raises(PaidCallRejected):
        gate.reserve(req, b"hello")
    binding = ApprovalBinding(
        f"model-call:{req.authorization_digest}",
        req.endpoint,
        req.permission_version,
        1,
        req.expires_at,
    )
    approval = approvals.submit(AGENT.credential_id, binding)
    approvals.decide(
        HUMAN.credential_id, approval.approval_id, decision="APPROVED", evidence="fixture"
    )
    req = replace(req, approval_id=approval.approval_id)
    assert gate.invoke(req, b"hello").state == "SETTLED"
    with pytest.raises(CallRejected, match="cumulative"):
        gate.reserve(replace(req, attempt=2), b"hello")
    with pytest.raises(PaidCallRejected, match="unified"):
        PaidResearchGate(control, approvals, budget).authorize(
            idempotency_key="legacy",
            amount_cents=1,
            scope_keys=scopes,
            approval_id=approval.approval_id,
        )
    assert len(sends) == 1


def test_v33_t08_free_counts_and_unknown_price(v33_t08_fixture):
    from dataclasses import replace
    from hashlib import sha256

    from sqlalchemy import func, select

    from poc.budget.ledger import reservations
    from poc.model_gateway.call_gate import CallRejected, PriceQuote, TransportReceipt

    gate, req, _, budget, _, scopes, sends, policy = v33_t08_fixture
    for tier, key in scopes.items():
        budget.configure(tier, key, 0)
    gate.policy = lambda conn, r: replace(
        policy(conn, r), quote=PriceQuote("v1", 0, 0, 0), max_calls=1
    )
    gate.transport = lambda r, payload: (
        sends.append(r.intent_key) or TransportReceipt(0, 2, 3, sha256(b"free").hexdigest())
    )
    result = gate.invoke(req, b"hello")
    assert (
        result.reservation_id is None
        and result.state == "SETTLED"
        and result.receipt.input_tokens == 2
    )
    with budget.engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(reservations)).scalar_one() == 0
    with pytest.raises(CallRejected, match="usage cap"):
        gate.reserve(replace(req, attempt=2), b"hello")
    gate.policy = lambda conn, r: replace(policy(conn, r), quote=None)
    with pytest.raises(CallRejected, match="price"):
        gate.reserve(replace(req, attempt=2), b"hello")
    assert len(sends) == 1


def test_v33_t08_fault_before_intent_rolls_back(v33_t08_fixture, monkeypatch):
    from sqlalchemy import func, select

    from poc.model_gateway.call_gate import calls, events

    gate, req, _, budget, _, scopes, sends, _ = v33_t08_fixture
    original = budget.reserve_in_transaction

    def fail_after_reserve(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("fault before durable intent")

    monkeypatch.setattr(budget, "reserve_in_transaction", fail_after_reserve)
    with pytest.raises(RuntimeError, match="fault"):
        gate.reserve(req, b"hello")
    with budget.engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(calls)).scalar_one() == 0
        assert conn.execute(select(func.count()).select_from(events)).scalar_one() == 0
    assert sends == []
    assert all(budget.account(t, k)["reserved_cents"] == 0 for t, k in scopes.items())
    monkeypatch.setattr(budget, "reserve_in_transaction", original)
    assert gate.invoke(req, b"hello").state == "SETTLED"


def test_v33_t08_crash_after_intent_and_ack_before_settlement(v33_t08_fixture, monkeypatch):
    from dataclasses import replace

    from sqlalchemy import select

    from poc.budget.ledger import ledger
    from poc.model_gateway.call_gate import CallGate, CallRejected

    gate, req, control, budget, approvals, scopes, sends, policy = v33_t08_fixture
    for tier, key in scopes.items():
        budget.configure(tier, key, 3)
    transport = gate.transport

    class SimulatedCrash(BaseException):
        pass

    def crash(r, payload):
        transport(r, payload)
        raise SimulatedCrash

    gate.transport = crash
    with pytest.raises(SimulatedCrash):
        gate.invoke(req, b"hello")
    restart = CallGate(
        control,
        approvals,
        budget,
        policy=policy,
        transport=transport,
        verify_reconciliation=lambda key, receipt: key == req.intent_key,
    )
    restart.initialize()
    assert restart.invoke(req, b"hello").state == "UNKNOWN"
    assert len(sends) == 1
    with pytest.raises(CallRejected, match="unreconciled"):
        restart.invoke(replace(req, attempt=2), b"hello")
    from hashlib import sha256

    from poc.model_gateway.call_gate import TransportReceipt

    receipt = TransportReceipt(1, 1, 1, sha256(b"response").hexdigest())
    assert restart.reconcile(req.intent_key, receipt).state == "SETTLED"
    req2 = replace(req, attempt=2)
    old_settle = restart._settle

    def crash_after_ack(*_):
        raise SimulatedCrash

    monkeypatch.setattr(restart, "_settle", crash_after_ack)
    with pytest.raises(SimulatedCrash):
        restart.invoke(req2, b"hello")
    assert len(sends) == 2
    monkeypatch.setattr(restart, "_settle", old_settle)
    assert restart.invoke(req2, b"hello").state == "SETTLED"
    assert len(sends) == 2
    for tier, key in scopes.items():
        assert budget.account(tier, key) == {
            "limit_cents": 3,
            "spent_cents": 2,
            "reserved_cents": 0,
        }
        with budget.engine.connect() as conn:
            records = conn.execute(
                select(ledger.c.action, ledger.c.amount_cents).where(
                    ledger.c.tier == tier, ledger.c.scope_key == key
                )
            ).all()
        assert sorted(records) == [
            ("RESERVE", 1),
            ("RESERVE", 1),
            ("SETTLE", 1),
            ("SETTLE", 1),
            ("UNKNOWN", 1),
        ]


def test_v33_t08_concurrent_reserve_actual_four_level_limit(v33_t08_fixture):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace

    from poc.budget.ledger import BudgetExceeded

    gate, req, _, budget, _, scopes, sends, policy = v33_t08_fixture
    gate.policy = lambda conn, r: replace(policy(conn, r), max_concurrency=2)

    def reserve(r):
        try:
            gate.reserve(r, b"hello")
            return r
        except BudgetExceeded:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [r for r in pool.map(reserve, [req, replace(req, attempt=2)]) if r is not None]
    assert len(winners) == 1 and not sends
    assert all(budget.account(t, k)["reserved_cents"] == 1 for t, k in scopes.items())
    assert gate.dispatch(winners[0], b"hello").state == "SETTLED"
    assert len(sends) == 1


def test_v33_t08_duplicate_during_transport_then_stop(v33_t08_fixture):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from poc.model_gateway.call_gate import CallGate

    gate, req, control, budget, approvals, scopes, sends, policy = v33_t08_fixture
    entered, release = Event(), Event()
    original = gate.transport

    def blocked(r, payload):
        receipt = original(r, payload)
        entered.set()
        assert release.wait(5)
        return receipt

    gate.transport = blocked
    restarted = CallGate(control, approvals, budget, policy=policy, transport=original)
    with ThreadPoolExecutor(max_workers=1) as pool:
        in_flight = pool.submit(gate.invoke, req, b"hello")
        try:
            assert entered.wait(5)
            assert restarted.invoke(req, b"hello").state == "UNKNOWN"
            assert all(budget.account(t, k)["reserved_cents"] == 1 for t, k in scopes.items())
            control.stop(actor="alice", reason="stop already dispatched")
            assert len(sends) == 1
        finally:
            release.set()
        assert in_flight.result(timeout=5).state == "SETTLED"
    assert restarted.invoke(req, b"hello").state == "SETTLED"
    assert len(sends) == 1


def test_v33_t08_policy_exception_no_send(v33_t08_fixture):
    gate, req, _, budget, _, scopes, sends, policy = v33_t08_fixture

    def unavailable(*_):
        raise RuntimeError("authoritative lookup unavailable")

    gate.policy = unavailable
    with pytest.raises(RuntimeError):
        gate.reserve(req, b"hello")
    assert not sends and all(budget.account(t, k)["reserved_cents"] == 0 for t, k in scopes.items())
    gate.policy = policy
    assert gate.reserve(req, b"hello").state == "RESERVED"
    gate.policy = unavailable
    with pytest.raises(RuntimeError):
        gate.dispatch(req, b"hello")
    assert not sends and all(budget.account(t, k)["reserved_cents"] == 1 for t, k in scopes.items())


def test_v33_t08_over_bound_receipt_and_no_untrusted_reconcile(v33_t08_fixture):
    from dataclasses import replace

    from poc.model_gateway.call_gate import CallRejected

    gate, req, _, budget, _, scopes, sends, _ = v33_t08_fixture
    for tier, key in scopes.items():
        budget.configure(tier, key, 10)
    original = gate.transport
    gate.transport = lambda r, payload: replace(original(r, payload), actual_minor=2)
    result = gate.invoke(req, b"hello")
    assert result.state == "UNKNOWN" and result.reason == "BOUND_VIOLATION"
    with pytest.raises(CallRejected, match="attestation"):
        gate.reconcile(req.intent_key, None)
    with pytest.raises(CallRejected, match="unreconciled"):
        gate.reserve(replace(req, attempt=2), b"hello")
    assert len(sends) == 1 and all(
        budget.account(t, k)["reserved_cents"] == 1 for t, k in scopes.items()
    )
