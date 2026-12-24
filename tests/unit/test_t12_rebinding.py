"""Offline-only enrollment to Host.2 binding, using the disposable T12 fixture."""

import copy
import os
import socket
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_rebinding import installation_payload
from poc.security.workspace_vault import WorkspaceVault

from .test_t12_custody import Case


@pytest.fixture
def installed(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("no network or credential read permitted during binding")

    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    host = Case(tmp_path)
    r = host.r
    old_user, old_system = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    old = e.plan(
        r["account_id"],
        r["custody"]["origin"],
        r["base_url"],
        r["timeout_seconds"],
        r["custody"]["max_output_tokens"],
        e.pub(old_user),
        e.pub(old_system),
        r["custody"]["recipient"],
    )
    body = c.intent(old)
    grants = e.sign(old_user, "supply", body), e.sign(old_system, "supply_gate", body)
    packet = c.seal(old, grants=grants, current=lambda: host.origin, provide=host.supply)
    signed = e.sign(old_system, "sealed", c.installation_manifest(old, packet))
    receipt = c.install(
        host.root, old, packet, recipient=host.private, grants=grants, manifest=signed
    )
    record = e.bundle(old, grants, signed, e.sign(old_system, "installed", receipt))
    monkeypatch.setattr(WorkspaceVault, "get", forbidden)
    monkeypatch.setattr(e, "sign", forbidden)
    return host, copy.deepcopy(old), record, receipt


def test_payload_only_frozen_to_new_registration_and_original_generations(installed, monkeypatch):
    h, pins, record, old = installed
    before = copy.deepcopy((pins, record, h.r))
    # A historical installation remains verifiable; this never renews its original grant.
    monkeypatch.setattr(e, "now", lambda: datetime.now(UTC) + timedelta(days=1))
    with pytest.raises(CallRejected):
        c.intent(pins)
    payload = installation_payload(h.root, pins, record, h.r, current_origin=lambda: h.origin)
    assert (pins, record, h.r) == before and h.reads == 1
    assert payload == {
        **c.intent(h.r),
        "generation": old["generation"],
        "master_generation": old["master_generation"],
    }
    assert payload["calls"] == 0 and payload["purpose"] == "LOCAL_A02_INSTALL_ONLY"
    assert payload["registry_digest"] != old["registry_digest"]
    # Neither the raw payload nor an historical installation signature is executable.
    for raw in (_encode(payload), bytes.fromhex(record["installed"])):
        with pytest.raises(CallRejected):
            c.verify_installation_record(h.r, raw, old["generation"])
    # Only the existing isolated test authority can provide a test signature.
    verified = h.sign("system", "installed", payload)
    c.verify_installation_record(h.r, verified, old["generation"])
    c.verify_installation(h.root, h.r, verified)
    assert not (h.root / "account-proof.json").exists()


def test_incompatible_registration_cannot_reuse_installation(installed):
    h, pins, record, _ = installed
    r = h.r
    altered = [
        pins,
        {**r, "source": "TEST_TRANSPORT"},
        {**r, "schema": "AQS.T12.Host.1"},
        {**r, "account_id": "b" * 32},
        {**r, "peer": "127.0.0.1"},
        {**r, "limit_fen": 0},
        {**r, "timeout_seconds": 12},
        {**r, "base_url": r["base_url"] + "/v1"},
        {**r, "revision": True},
        {**r, "model": "other"},
        {**r, "valid_until": r["valid_from"]},
        {**r, "custody": {**r["custody"], "origin": "e" * 64}},
        {**r, "custody": {**r["custody"], "recipient": "e" * 64}},
        {**r, "custody": {**r["custody"], "max_output_tokens": 128}},
        {**r, "keys": {**r["keys"], "system": r["keys"]["requester"]}},
    ]
    for key in pins["keys"].values():
        for role in ("requester", "system", "meter"):
            altered.append({**r, "keys": {**r["keys"], role: key}})
    for target in altered:
        with pytest.raises(CallRejected):
            installation_payload(h.root, pins, record, target, current_origin=lambda: h.origin)


def test_does_not_accept_changed_origin_or_historical_record(installed):
    h, pins, record, _ = installed

    def faulty():
        raise OSError("private diagnostic")

    for origin in (lambda: None, faulty, lambda: {**h.origin, "key_generation": "5" * 64}):
        with pytest.raises(CallRejected) as caught:
            installation_payload(h.root, pins, record, h.r, current_origin=origin)
        assert "private diagnostic" not in str(caught.value)
    for field in record:
        with pytest.raises(CallRejected):
            installation_payload(
                h.root, pins, {**record, field: None}, h.r, current_origin=lambda: h.origin
            )
    with pytest.raises(CallRejected):
        installation_payload(
            h.root, {**pins, "revision": 2}, record, h.r, current_origin=lambda: h.origin
        )


def test_an_independently_valid_new_source_still_requires_new_installation(installed):
    h, pins, record, _ = installed
    new = {**h.origin, "revision": h.origin["revision"] + 1, "key_generation": "f" * 64}
    other = {**h.r, "custody": {**h.r["custody"], "origin": c.origin_digest(new)}}
    c.verify_origin(other, lambda: new)
    with pytest.raises(CallRejected):
        installation_payload(h.root, pins, record, other, current_origin=lambda: new)


@pytest.mark.parametrize("target", ["role", "master", "registry"])
def test_recheck_against_signed_generations_after_observing_source(installed, target):
    h, pins, record, _ = installed

    def changed_during_check():
        if target == "registry":
            h.r["keys"]["system"] = pins["keys"]["system"]
        else:
            path = (
                h.root / ".secrets" / "accounts-v1.secret"
                if target == "master"
                else h.root / "owners" / h.r["account_id"] / ".secrets" / "role-model-A02.secret"
            )
            info = path.stat()
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns - 10_000_000))
        return h.origin

    with pytest.raises(CallRejected):
        installation_payload(h.root, pins, record, h.r, current_origin=changed_during_check)
