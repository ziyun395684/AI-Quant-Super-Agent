"""Cross-module account preparation with temporary databases. No real transport or signer."""

import os
import socket
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_custody import origin_digest, verify_installation
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_preparation import prepare_readiness
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import Layout, make_plan
from poc.security.recovery import RecoveryCheck
from scripts.t12_workspace_precheck import workspace_binding

from . import test_t12_workspace_precheck as local
from .test_t12_custody import Case

site = local.site
pytestmark = pytest.mark.skipif(os.name != "nt", reason="native current-user workspace")


def test_source_master_change_invalidates_existing_binding(site):
    root, _, _ = site
    before = workspace_binding(root)
    master = root / ".secrets" / "accounts-v1.secret"
    info = master.stat()
    os.utime(master, ns=(info.st_atime_ns, info.st_mtime_ns - 10_000_000))
    assert workspace_binding(root)["key_generation"] != before["key_generation"]


def test_workspace_to_protected_approval_preparation(site, tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("unexpected connection")

    monkeypatch.setattr(socket.socket, "connect", offline)
    root, home, synthetic = site

    def source():
        return workspace_binding(root)

    h = Case(tmp_path)
    h.r["account_id"] = home.name
    h.r["custody"]["origin"] = origin_digest(source())
    packet = h.seal(current=source, provide=lambda: synthetic)
    proof = h.install(packet)
    endorsement = h.sign("system", "installed", proof)
    verify_installation(h.root, h.r, endorsement)
    svc = Layout(h.root, h.root, h.root, h.root, False).service(h.r)
    assert svc.secrets.get("role-model-A02") == synthetic

    # Build only the public plan from the installed fixture, never an execution authority.
    def frozen(registry):
        return ProbeTarget.register_flash(
            svc,
            revision=1,
            peer=registry["peer"],
            source=registry["source"],
            rates=FlashRates(**registry["rates"]),
            basis=USAGE_BASIS,
        )

    plan = make_plan(SimpleNamespace(read_registry=lambda: h.r, target=frozen))
    assert plan["generation_binding"] == proof["generation"]
    now = datetime.now(UTC).isoformat()
    pending = {
        "approval_id": "4" * 32,
        "plan_digest": digest(_encode(plan)),
        "stopped_at": now,
        "stop_fence": 0,
    }
    observations = {
        name.value: {
            "check": name.value,
            "passed": True,
            "plan_digest": pending["plan_digest"],
            "approval_id": pending["approval_id"],
            "observed_at": now,
            "evidence": ("example-" + name.value).encode(),
        }
        for name in RecoveryCheck
    }

    def draft(**options):
        return prepare_readiness(
            plan,
            pending,
            h.sign("requester", "request", plan),
            observations,
            trusted_registry=h.r,
            current_origin=source,
            **options,
        )

    with pytest.raises(CallRejected):
        draft()
    with pytest.raises(CallRejected):
        draft(installation=h.sign("system", "installed", {**proof, "generation": "e" * 64}))
    with pytest.raises(CallRejected):
        draft(installation=h.sign("requester", "installed", proof))
    assert draft(installation=endorsement)["plan_digest"] == pending["plan_digest"]
    # The workspace path must also enforce its own monthly ceiling. Independent
    # role authentication by itself cannot grant budget.
    from poc.dashboard.model_access import Access
    from poc.dashboard.workspace_library import Library

    personal = Access(root, Library(root / "library.sqlite3"))
    owner = {"id": home.name, "username": "superadmin"}

    def personal_check():
        return personal.prepare_readiness(
            plan,
            pending,
            h.sign("requester", "request", plan),
            observations,
            trusted_registry=h.r,
            installation=endorsement,
        )

    with pytest.raises(CallRejected):
        personal_check()
    with personal.library.transaction() as db:
        db.execute(
            "INSERT INTO personal_model_access VALUES (?,1,?,?,'INSTALLED',?,NULL,0)",
            (home.name, h.r["limit_fen"], h.r["custody"]["origin"], "2" * 32),
        )
    assert personal_check()["plan_digest"] == pending["plan_digest"]
    assert personal.view(owner)["remainingFen"] == 0
    with pytest.raises(CallRejected):
        personal_check()
    master = root / ".secrets" / "accounts-v1.secret"
    info = master.stat()
    os.utime(master, ns=(info.st_atime_ns, info.st_mtime_ns - 10_000_000))
    with pytest.raises(CallRejected):
        draft(installation=endorsement)
