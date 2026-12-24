"""Separate, time-bounded local installation and persistent owner-only proof."""

import copy
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_registration import registry_schema


@pytest.fixture
def pair():
    u, s = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    recv = X25519PrivateKey.generate()
    r = e.plan(
        "a" * 32, "1" * 64, "https://api.deepseek.com", 30.0, 256, e.pub(u), e.pub(s), e.pub(recv)
    )
    return r, u, s, recv


@pytest.mark.parametrize(
    "fault",
    [
        "extra",
        "old",
        "future",
        "duration",
        "same",
        "endpoint",
        "zero",
        "owner",
        "tokens",
        "system",
        "receiver",
    ],
)
def test_no_wrong_intent(pair, fault):
    r, u, _, _ = pair
    now = datetime.now(UTC)
    if fault == "extra":
        r["limit_fen"] = 1
    if fault == "old":
        r["valid_until"] = (now - timedelta(seconds=3)).isoformat()
    if fault == "future":
        r["valid_from"] = (now + timedelta(seconds=5)).isoformat()
    if fault == "duration":
        r["valid_until"] = (now + timedelta(minutes=31)).isoformat()
    if fault == "same":
        r["keys"]["system"] = e.pub(u)
    if fault == "endpoint":
        r["base_url"] = "https://example.com"
    if fault == "zero":
        r["custody"]["origin"] = "0" * 64
    if fault == "owner":
        r["account_id"] = "other"
    if fault == "tokens":
        r["custody"]["max_output_tokens"] = True
    if fault == "system":
        r["keys"]["meter"] = "2" * 64
    if fault == "receiver":
        r["custody"]["recipient"] = e.pub(u)
    with pytest.raises(CallRejected):
        c.intent(r)


def test_short_install_and_long_lived_proof(pair, tmp_path, monkeypatch):
    r, user, system, receiver = pair
    with pytest.raises(CallRejected):
        registry_schema(r)
    assert not set(r) & {"rates", "peer", "limit_fen"}
    fields = {
        "provider": "deepseek",
        "model": r["model"],
        "base_url": r["base_url"],
        "owner_digest": c.digest(r["account_id"].encode()),
        "revision": 1,
        "key_generation": "4" * 64,
        "timeout_seconds": 30.0,
        "max_output_tokens": 256,
    }
    r["custody"]["origin"] = c.origin_digest(fields)
    body = c.intent(r)
    assert body["calls"] == 0
    grants = e.sign(user, "supply", body), e.sign(system, "supply_gate", body)
    for bad in ((grants[1], grants[0]), (grants[0], e.sign(user, "supply_gate", body))):
        with pytest.raises(CallRejected):
            c.seal(r, grants=bad, current=lambda: fields, provide=lambda: pytest.fail("early read"))
    pkt = c.seal(r, grants=grants, current=lambda: fields, provide=lambda: "synthetic-install-test")
    signed = e.sign(system, "sealed", c.installation_manifest(r, pkt))
    root = tmp_path / "dedicated"
    root.mkdir(mode=0o700)
    receipt = c.install(root, r, pkt, recipient=receiver, grants=grants, manifest=signed)
    with pytest.raises(CallRejected):
        c.install(root, r, pkt, recipient=receiver, grants=grants, manifest=signed)
    proof = e.bundle(r, grants, signed, e.sign(system, "installed", receipt))
    pins = copy.deepcopy(r)
    e.verify(root, pins, proof)
    for k in proof:
        wrong = copy.deepcopy(proof)
        wrong[k] = None
        with pytest.raises(CallRejected):
            e.verify(root, pins, wrong)
    peer = copy.deepcopy(pins)
    peer["account_id"] = "c" * 32
    with pytest.raises(CallRejected):
        e.verify(root, peer, proof)
    monkeypatch.setattr(e, "now", lambda: datetime.now(UTC) + timedelta(days=2))
    with pytest.raises(CallRejected):
        c.intent(r)
    e.verify(root, pins, proof)
    (root / "owners" / r["account_id"] / ".secrets" / "role-model-A02.secret").touch()
    with pytest.raises(CallRejected):
        e.verify(root, pins, proof)


def test_enrollment_never_signs_execution(pair):
    r, user, _, _ = pair
    for p in ("request", "readiness", "approve", "stop", "bill", "usage"):
        with pytest.raises(CallRejected):
            e.sign(user, p, c.intent(r))
