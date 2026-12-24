"""Synthetic-only tests for a single, purpose-bound Host.2 readiness statement."""

import os
import socket
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from poc.dashboard.model_access import Access
from poc.dashboard.t12_readiness import issue_readiness
from poc.dashboard.workspace_library import Library
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_custody import origin_digest
from poc.model_gateway.x02_execution_review import ReviewWindow
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_preparation import receive_delivery
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import Layout, make_plan
from poc.model_gateway.x02_signatures import verify_document
from poc.security.recovery import RecoveryCheck
from poc.security.workspace_vault import WorkspaceVault
from scripts.t12_workspace_precheck import account_binding

from . import test_t12_workspace_precheck as local
from .test_t12_custody import Case
from .test_t12_preparation import _proofs

site = local.site
pytestmark = pytest.mark.skipif(os.name != "nt", reason="native account binding requires DPAPI")


@pytest.fixture
def prepared(site, tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("test must not open a channel or read an installed credential")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket.socket, "connect", offline)
    root, home, synthetic = site
    owner = home.name
    h = Case(tmp_path)
    r = h.r
    r["account_id"] = owner

    def observe():
        return account_binding(root, owner)

    r["custody"]["origin"] = origin_digest(observe())
    receipt = h.install(h.seal(current=observe, provide=lambda: synthetic))
    monkeypatch.setattr(WorkspaceVault, "get", offline)
    installation = h.sign("system", "installed", receipt)
    rates = FlashRates(**r["rates"])
    service = Layout(h.root, h.root, h.root, h.root, False).service(r)
    target = ProbeTarget.register_flash(
        service, revision=1, peer=r["peer"], source=r["source"], rates=rates, basis=USAGE_BASIS
    )
    plan = make_plan(SimpleNamespace(read_registry=lambda: r, target=lambda _: target))
    now = datetime.now(UTC)
    pending = {
        "approval_id": "3" * 32,
        "plan_digest": digest(_encode(plan)),
        "stopped_at": now.isoformat(),
        "stop_fence": 0,
    }
    # These are the existing isolated test observations, never formal evidence.
    checks = _proofs(
        SimpleNamespace(
            pending=pending,
            audit={"checks": [v.value for v in RecoveryCheck], "observed_at": now.isoformat()},
        )
    )
    library = Library(root / "library.sqlite3")
    with library.transaction() as db:
        db.execute(
            "INSERT INTO personal_model_access VALUES (?,1,?,?,'INSTALLED',?,NULL,0)",
            (owner, 5, r["custody"]["origin"], "2" * 32),
        )
    window = ReviewWindow(
        now - timedelta(minutes=1), now + timedelta(hours=2), now + timedelta(minutes=10), 5, rates
    )
    args = {
        "root": root,
        "plan": plan,
        "pending": pending,
        "request": h.sign("requester", "request", plan),
        "observations": checks,
        "owner": owner,
        "trusted_registry": deepcopy(r),
        "installation": installation,
        "window": window,
        "remaining_fen": 5,
    }
    return h, args, Access(root, library)


def test_one_reservation_and_idempotent_verified_receipt(prepared):
    host, args, access = prepared
    user = {"id": args["owner"], "username": "superadmin"}
    received = []

    def attest(payload):
        received.append(deepcopy(payload))
        # Never hold the account database open across an independent signer.
        assert access.view(user)["heldFen"] == 1
        with pytest.raises(CallRejected):
            issue_readiness(**args, sign_readiness=lambda _: pytest.fail("re-entry"))
        return host.sign("system", "readiness", payload)

    signed = issue_readiness(**args, sign_readiness=attest)
    assert len(received) == 1
    proof = verify_document(signed, host.r["keys"]["system"], "readiness")
    assert proof == received[0]
    assert proof["plan_digest"] == args["pending"]["plan_digest"]
    assert len(proof["checks"]) == 8
    for name, item in args["observations"].items():
        assert proof["checks"][name] == {
            "passed": True,
            "artifact_sha256": digest(item["evidence"]),
        }
    plan = args["plan"]
    event = UsageEvent(
        plan["run"],
        user["id"],
        datetime.now(UTC).date().isoformat(),
        host.r["source"],
        host.r["model"],
        "A02",
        plan["request"]["stage"],
        args["window"].rates,
        120,
        5,
        12,
        108,
    )

    def accept(fact):
        message = {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(fact)}
        return receive_delivery(
            args["root"], host.sign("system", "usage", message), trusted_plan=plan
        )

    with pytest.raises(CallRejected):
        accept(replace(event, event_id="a" * 32))
    assert access.view(user)["heldFen"] == 1
    assert accept(event) and not accept(event)
    current = access.view(user)
    assert current["heldFen"] == 0 and current["usedFen"] == 1
    assert current["remainingFen"] == 4
    with pytest.raises(CallRejected):
        issue_readiness(**args, sign_readiness=attest)
    assert len(received) == 1


def test_no_signing_or_holds_until_every_gate_passes(prepared):
    host, args, access = prepared
    checks = args["observations"]
    owner = args["owner"]
    faults = [
        {"owner": "d" * 32},
        {"request": host.sign("system", "request", args["plan"])},
        {"installation": None},
        {"trusted_registry": {**host.r, "base_url": "https://api.deepseek.com/v1"}},
        {"remaining_fen": 0},
        {"pending": {**args["pending"], "stop_fence": 1}},
        {"plan": {**args["plan"], "calls": 2}},
    ]
    for key in checks:
        faults.append({"observations": {k: v for k, v in checks.items() if k != key}})
    key = next(iter(checks))
    for bad in (
        {"check": "other"},
        {"passed": False},
        {"evidence": b""},
        {"approval_id": "9" * 32},
    ):
        faults.append({"observations": {**checks, key: {**checks[key], **bad}}})
    for fault in faults:
        with pytest.raises(CallRejected):
            issue_readiness(**{**args, **fault}, sign_readiness=lambda _: pytest.fail("unverified"))
    assert access.view({"id": owner})["heldFen"] == 0


@pytest.mark.parametrize(
    "error", ["role", "purpose", "changed", "fault", "paused", "registry", "fence"]
)
def test_untrusted_reply_retains_single_hold_and_prevents_retry(prepared, error):
    host, args, access = prepared
    owner = args["owner"]
    signed = []

    def wrong(payload):
        signed.append(True)
        if error == "fault":
            raise RuntimeError("private signer diagnostic")
        if error == "changed":
            payload["plan_digest"] = "f" * 64
        if error == "fence":
            args["pending"]["stop_fence"] += 1
        if error == "paused":
            with access.library.transaction() as db:
                db.execute(
                    "UPDATE personal_model_access SET state='PAUSED',version=version+1,monthFen=0 WHERE owner=?",
                    (owner,),
                )
        if error == "registry":
            args["trusted_registry"]["keys"]["system"] = host.r["keys"]["requester"]
        return host.sign(
            "requester" if error in ("role", "registry") else "system",
            "usage" if error == "purpose" else "readiness",
            payload,
        )

    for _ in range(2):
        with pytest.raises(CallRejected) as caught:
            issue_readiness(**args, sign_readiness=wrong)
        assert "private signer" not in str(caught.value)
    assert len(signed) == 1 and access.view({"id": owner})["heldFen"] == 1
