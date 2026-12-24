"""End-to-end review through two disposable identities. Never call a provider."""

import os
import secrets
import socket
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.dashboard.model_access import Access
from poc.dashboard.t12_readiness import issue_readiness
from poc.dashboard.workspace_console import initialize_workspace
from poc.dashboard.workspace_library import Library
from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_execution_review import candidate, issue_installation
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_preparation import receive_delivery
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import Layout, make_plan
from poc.model_gateway.x02_signatures import verify_document
from poc.security.recovery import RecoveryCheck
from poc.security.workspace_accounts import Accounts
from poc.security.workspace_vault import WorkspaceVault
from scripts import t12_request_consent as consent
from scripts.t12_review import budget
from scripts.t12_workspace_precheck import account_binding

from . import test_t12_execution_review as execution
from .test_t12_custody import Case
from .test_t12_preparation import _proofs

window = execution.window
installed = execution.installed


def test_only_independent_installation_and_bound_peer(installed, window):
    h, pins, record, _ = installed
    registry = execution.build(installed, window)

    def issue(**kw):
        args = {
            "current_origin": lambda: h.origin,
            "trusted_peer": registry["peer"],
            "window": window,
            "remaining_fen": 5,
            "sign_installed": lambda _: pytest.fail("no signature"),
        }
        return issue_installation(h.root, pins, record, registry, **{**args, **kw})

    with pytest.raises(CallRejected):
        issue(trusted_peer="8.8.8.8")
    with pytest.raises(CallRejected):
        issue(remaining_fen=0)
    for invalid in (
        lambda p: h.sign("requester", "installed", p),
        lambda p: h.sign("system", "readiness", p),
        lambda p: h.sign("system", "installed", {**p, "generation": "0" * 64}),
    ):
        with pytest.raises(CallRejected):
            issue(sign_installed=invalid)


@pytest.mark.skipif(os.name != "nt", reason="local Windows workspace")
def test_bound_installation_consent_readiness_and_usage(tmp_path, monkeypatch, window):
    def forbidden(*args, **kwargs):
        pytest.fail("no network or installed credential reads")

    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    root = tmp_path / "w#"
    password = secrets.token_urlsafe(24)
    initialize_workspace(root, "superadmin", password)
    accounts = Accounts(root / "accounts.sqlite3")
    login = accounts.login("superadmin", password)
    user = login["user"]
    accounts.logout(login["token"])
    owner = user["id"]
    access = Access(root, Library(root / "library.sqlite3"))
    access.run = lambda r, j: r == root and j["owner"] == owner
    synthetic = "synthetic-" + secrets.token_hex(15)
    _, job = access.save(user, {"key": synthetic, "monthFen": 6, "revision": 0, "version": 0})
    access.work(job)

    def source():
        return account_binding(root, owner)

    meta = source()

    def remaining():
        return budget(root, owner, meta, window)["available_fen"]

    assert remaining() == 6
    host = Case(tmp_path)
    old_user, old_system = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    pins = e.plan(
        owner,
        c.origin_digest(meta),
        meta["base_url"],
        meta["timeout_seconds"],
        meta["max_output_tokens"],
        e.pub(old_user),
        e.pub(old_system),
        e.pub(host.private),
    )
    intent = c.intent(pins)
    grants = (e.sign(old_user, "supply", intent), e.sign(old_system, "supply_gate", intent))
    packet = c.seal(pins, grants=grants, current=source, provide=lambda: synthetic)
    manifest = e.sign(old_system, "sealed", c.installation_manifest(pins, packet))
    receipt = c.install(
        host.root, pins, packet, recipient=host.private, grants=grants, manifest=manifest
    )
    record = e.bundle(pins, grants, manifest, e.sign(old_system, "installed", receipt))
    monkeypatch.setattr(WorkspaceVault, "get", forbidden)
    identity = host.r["keys"]
    peer = host.r["peer"]
    registry = candidate(
        pins,
        window,
        owner=owner,
        identity=identity,
        peer=peer,
        current_origin=source,
        remaining_fen=remaining(),
    )
    installation = issue_installation(
        host.root,
        pins,
        record,
        registry,
        window=window,
        remaining_fen=remaining(),
        current_origin=source,
        trusted_peer=peer,
        sign_installed=lambda p: host.sign("system", "installed", p),
    )
    c.verify_installation(host.root, registry, installation)
    target = ProbeTarget.register_flash(
        Layout(host.root, host.root, host.root, host.root, False).service(registry),
        revision=1,
        peer=peer,
        source=registry["source"],
        rates=window.rates,
        basis=USAGE_BASIS,
    )
    plan = make_plan(SimpleNamespace(read_registry=lambda: registry, target=lambda _: target))
    name = "LAB\\fixture"
    monkeypatch.setattr(consent, "_windows_user", lambda: name)
    monkeypatch.setattr(consent, "_attached", lambda: True)
    monkeypatch.setattr(consent.getpass, "getpass", lambda _: password)
    plan_id = digest(_encode(plan))
    monkeypatch.setattr("builtins.input", lambda _: "YES " + plan_id[:12])
    request = consent.request_consent(
        root,
        plan,
        windows_account=name,
        owner=owner,
        username=user["username"],
        pins=pins,
        identity=identity,
        registry=registry,
        installation=installation,
        window=window,
        remaining_fen=remaining,
        sign_request=lambda raw: host.sign("requester", "request", _load(raw)),
    )
    assert remaining() == 6
    now = datetime.now(UTC)
    pending = {
        "approval_id": "3" * 32,
        "plan_digest": plan_id,
        "stopped_at": now.isoformat(),
        "stop_fence": 0,
    }
    observations = _proofs(
        SimpleNamespace(
            pending=pending,
            audit={"checks": [v.value for v in RecoveryCheck], "observed_at": now.isoformat()},
        )
    )

    def gate(proofs):
        return issue_readiness(
            root,
            plan,
            pending,
            request,
            proofs,
            owner=owner,
            trusted_registry=registry,
            installation=installation,
            window=window,
            remaining_fen=remaining(),
            sign_readiness=lambda p: host.sign("system", "readiness", p),
        )

    with pytest.raises(CallRejected):
        gate({})
    assert remaining() == 6
    proof = verify_document(gate(observations), identity["system"], "readiness")
    assert len(proof["checks"]) == 8 and proof["plan_digest"] == plan_id
    assert access.view(user)["heldFen"] == 1
    with pytest.raises(CallRejected):
        gate(observations)
    event = UsageEvent(
        plan["run"],
        owner,
        now.date().isoformat(),
        registry["source"],
        registry["model"],
        "A02",
        plan["request"]["stage"],
        window.rates,
        120,
        5,
        12,
        108,
    )
    message = {"schema": "AQS.T12.AccountUsage.1", "usage": asdict(event)}
    raw = host.sign("system", "usage", message)
    assert receive_delivery(root, raw, trusted_plan=plan)
    assert not receive_delivery(root, raw, trusted_plan=plan)
    assert remaining() == 5 and access.view(user)["heldFen"] == 0
    assert budget(root, owner, meta, window)["window_remaining_fen"] == window.ceiling_fen - 1
