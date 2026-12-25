"""Independent signing service, no external transport or live installation."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.dashboard.t12_observations import collect_observations
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_authority import _binding
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_preparation import prepare_readiness
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_rebinding import installation_payload
from poc.model_gateway.x02_registration import Layout, make_plan
from poc.model_gateway.x02_signatures import verify_document
from poc.security.recovery import RecoveryCheck
from scripts import t12_issuer as s

from . import test_t12_execution_review as ex
from . import test_t12_observations as sources
from .test_t12_preparation import _proofs

installed = ex.installed
window = ex.window
release = sources.release


def test_v33_t12_issuer_requires_history_and_actual_signed_plan(installed, window, release):
    h, pins, record, _ = installed
    key = Ed25519PrivateKey.generate()
    keys = {**h.r["keys"], "system": e.pub(key)}
    r = ex.build(installed, window, identity=keys)
    proof = installation_payload(h.root, pins, record, r, current_origin=lambda: h.origin)
    for bad in ({**proof, "calls": 1}, {**proof, "master_generation": "7" * 64}):
        with pytest.raises(CallRejected):
            s.prove(key, record, r, bad)
    with pytest.raises(CallRejected):
        s.prove(key, {**record, "installed": record["sealed"]}, r, proof)
    signed = s.prove(key, record, r, proof)
    assert verify_document(signed, keys["system"], "installed") == proof
    svc = Layout(h.root, h.root, h.root, h.root, False).service(r)
    target = ProbeTarget.register_flash(
        svc, revision=1, peer=r["peer"], source=r["source"], rates=window.rates, basis=USAGE_BASIS
    )
    plan = make_plan(SimpleNamespace(read_registry=lambda: r, target=lambda _: target))
    req = h.sign("requester", "request", plan)
    pending = {
        "approval_id": "4" * 32,
        "plan_digest": digest(_encode(plan)),
        "stopped_at": datetime.now(UTC).isoformat(),
        "stop_fence": 0,
    }
    observations = _proofs(
        SimpleNamespace(
            pending=pending,
            audit={
                "checks": [v.value for v in RecoveryCheck],
                "observed_at": datetime.now(UTC).isoformat(),
            },
        )
    )
    with pytest.raises(CallRejected):
        s.ready(key, r, signed, plan, pending, req, h.origin, s.bundle(observations), {})
    observations = collect_observations(
        plan,
        pending,
        req,
        trusted_registry=r,
        installation=signed,
        current_origin=lambda: h.origin,
        authority={
            "pending": pending,
            "status": {
                "run": plan["run"],
                "phase": "PENDING",
                "control": "STOPPED",
                "fence": 0,
                "approval_id": pending["approval_id"],
            },
            "request_sha256": digest(req),
            "installation_sha256": digest(signed),
            "binding_sha256": _binding(plan).digest(),
            "chain_sha256": digest(b"chain"),
            "observed_at": datetime.now(UTC).isoformat(),
            "scopes": dict(plan["request"]["scopes"]),
            "cause": "fail-closed initialization",
            "source": "CONTROLLED_HOST",
        },
        budget={
            "remaining_fen": 2,
            "window_remaining_fen": 2,
            "available_fen": 2,
            "single_limit_fen": 1,
            "max_micro_fen": window.rates.micro_fen(0, 2048, r["custody"]["max_output_tokens"]),
            "output_limit": r["custody"]["max_output_tokens"],
            "timeout_seconds": r["timeout_seconds"],
        },
        free_kib=3145728,
        runtime=sources._runtime(),
        audit=release,
    )
    payload = prepare_readiness(
        plan,
        pending,
        req,
        observations,
        trusted_registry=r,
        current_origin=lambda: h.origin,
        installation=signed,
    )
    data = s.bundle(observations)
    for mutation in ({**payload, "stop_fence": 1}, {**payload, "approval_id": "8" * 32}):
        with pytest.raises(CallRejected):
            s.ready(key, r, signed, plan, pending, req, h.origin, data, mutation)
    with pytest.raises(CallRejected):
        s.ready(
            key,
            r,
            signed,
            plan,
            pending,
            h.sign("system", "request", plan),
            h.origin,
            data,
            payload,
        )
    body = s.ready(key, r, signed, plan, pending, req, h.origin, data, payload)
    assert verify_document(body, keys["system"], "readiness") == payload
    with pytest.raises(CallRejected):
        s.ready(
            key,
            r,
            signed,
            plan,
            pending,
            req,
            h.origin,
            {**data, "root_cause": {**data["root_cause"], "evidence": "33"}},
            payload,
        )
    assert h.reads == 1


def test_v33_t12_inbox_never_overwrites_or_signs_other_requests(tmp_path):
    dest = tmp_path / "request.json"
    s.deliver(dest, b"first")
    with pytest.raises(FileExistsError):
        s.deliver(dest, b"second")
    assert dest.read_bytes() == b"first"
