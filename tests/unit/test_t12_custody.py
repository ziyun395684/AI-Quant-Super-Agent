"""Only disposable identities, isolated stores, and a synthetic A02 value. No transport."""

import os
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import USER_SCHEMA, registry_schema

FAKE = "temporary-synthetic-custody-only"
OWNER = "a" * 32


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("no network in provisioning")

    monkeypatch.setattr(socket, "getaddrinfo", reject)
    monkeypatch.setattr(socket.socket, "connect", reject)
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setenv("LAB_OFFLINE", "1")


class Case:
    def __init__(self, root):
        from poc.model_gateway.x02_custody import origin_digest

        self.keys = {role: Ed25519PrivateKey.generate() for role in ("requester", "system")}
        self.private = X25519PrivateKey.generate()
        self.root = root / "dedicated"
        self.root.mkdir(mode=0o700)
        self.origin = {
            "owner_digest": digest(OWNER.encode()),
            "provider": "deepseek",
            "model": "deepseek-flash",
            "base_url": "https://api.deepseek.com",
            "revision": 5,
            "key_generation": "1" * 64,
            "timeout_seconds": 30.0,
            "max_output_tokens": 256,
        }
        now = datetime.now(UTC)
        self.r = {
            "schema": USER_SCHEMA,
            "account_id": OWNER,
            "source": "CONTROLLED_HOST",
            "model": self.origin["model"],
            "base_url": self.origin["base_url"],
            "revision": 1,
            "peer": "1.1.1.1",
            "timeout_seconds": 30.0,
            "rates": {"version": "synthetic-only", "hit": 2, "miss": 100, "output": 200},
            "limit_fen": 1,
            "valid_from": (now - timedelta(seconds=5)).isoformat(),
            "valid_until": (now + timedelta(minutes=5)).isoformat(),
            "keys": {k: v.public_key().public_bytes_raw().hex() for k, v in self.keys.items()},
            "custody": {
                "origin": origin_digest(self.origin),
                "recipient": self.private.public_key().public_bytes_raw().hex(),
                "max_output_tokens": 256,
            },
        }
        self.reads = 0

    def sign(self, role, purpose, body):
        msg = b"AQS.T12.v1\0" + purpose.encode() + b"\0" + _encode(body)
        return _encode({"payload": body, "signature": self.keys[role].sign(msg).hex()})

    def supply(self):
        self.reads += 1
        return FAKE

    def grants(self):
        from poc.model_gateway.x02_custody import intent

        body = intent(self.r)
        return self.sign("requester", "supply", body), self.sign("system", "supply_gate", body)

    def seal(self, **kwargs):
        from poc.model_gateway.x02_custody import seal

        args = {"grants": self.grants(), "current": lambda: self.origin, "provide": self.supply}
        return seal(self.r, **{**args, **kwargs})

    def install(self, raw, **kwargs):
        from poc.model_gateway.x02_custody import install, installation_manifest

        args = {
            "recipient": self.private,
            "grants": self.grants(),
            "manifest": self.sign("system", "sealed", installation_manifest(self.r, raw)),
        }
        return install(self.root, self.r, raw, **{**args, **kwargs})


@pytest.fixture
def scenario(tmp_path):
    return Case(tmp_path)


def test_signed_installation_is_owner_only_and_separate(scenario):
    from poc.model_gateway.x02_custody import verify_installation
    from poc.model_gateway.x02_registration import Layout

    h = scenario
    sealed = h.seal()
    assert type(sealed) is bytes and FAKE.encode() not in sealed and h.reads == 1
    body = h.install(sealed)
    assert FAKE not in str(body) and h.reads == 1
    assert all(FAKE.encode() not in f.read_bytes() for f in h.root.rglob("*") if f.is_file())
    attestation = h.sign("system", "installed", body)
    verify_installation(h.root, h.r, attestation)
    with pytest.raises(CallRejected):
        verify_installation(h.root, h.r, h.sign("requester", "installed", body))
    with pytest.raises(CallRejected):
        h.install(sealed)
    service = Layout(Path("unused"), h.root, Path("unused"), Path("unused"), False).service(h.r)
    assert service.secrets.get("role-model-A02") == FAKE
    assert service.get_role("A02").revision == 1
    assert body["generation"] != h.origin["key_generation"]
    assert sorted(p.name for p in (h.root / "owners").iterdir()) == [OWNER]
    assert sorted(p.name for p in (h.root / "owners" / OWNER / ".secrets").iterdir()) == [
        "role-model-A02.secret"
    ]


@pytest.mark.parametrize(
    "fault",
    [
        "rotated",
        "owner",
        "model",
        "url",
        "timeout",
        "revision",
        "output",
        "expiry",
        "role",
        "duplicate",
        "foreign_recipient",
        "endpoint",
        "cost",
        "public",
        "missing",
        "unexpected",
    ],
)
def test_binding_errors_never_consume_input(scenario, fault):
    h = scenario
    grants = h.grants()
    if fault == "rotated":
        h.origin["key_generation"] = "0" * 64
    if fault == "owner":
        h.r["account_id"] = "b" * 32
    if fault == "model":
        h.r["model"] = "deepseek-v4-flash"
    if fault == "url":
        h.r["base_url"] = "https://invalid.invalid"
    if fault == "timeout":
        h.r["timeout_seconds"] = 31
    if fault == "revision":
        h.origin["revision"] += 1
    if fault == "output":
        h.r["custody"]["max_output_tokens"] = 257
    if fault == "expiry":
        h.r["valid_until"] = datetime.now(UTC).isoformat()
    if fault == "role":
        grants = grants[::-1]
    if fault == "duplicate":
        h.r["keys"]["system"] = h.r["keys"]["requester"]
    if fault == "foreign_recipient":
        h.r["custody"]["recipient"] = "7" * 64
    if fault == "endpoint":
        h.r["peer"] = "127.0.0.1"
    if fault == "cost":
        h.r["limit_fen"] = 2
    if fault == "public":
        h.r["custody"]["recipient"] = h.r["keys"]["system"]
    if fault == "missing":
        del h.r["custody"]
    if fault == "unexpected":
        h.origin["extra"] = FAKE
    with pytest.raises(CallRejected) as err:
        h.seal(grants=grants)
    assert h.reads == 0 and FAKE not in str(err.value)
    assert not list(h.root.iterdir())


@pytest.mark.parametrize(
    "fault",
    [
        "key",
        "manifest",
        "tamper",
        "reauthenticated",
        "wrong_destination",
        "existing",
        "mixed",
        "extra",
    ],
)
def test_import_denied_before_creating_files(scenario, fault, tmp_path):
    h = scenario
    packet = h.seal()
    args = {}
    if fault == "key":
        args["recipient"] = X25519PrivateKey.generate()
    if fault == "manifest":
        args["manifest"] = h.sign("requester", "sealed", {})
    if fault == "tamper":
        args["manifest"] = h.sign("system", "sealed", {"digest": "b" * 64})
    if fault == "reauthenticated":
        packet = packet[:-1] + bytes([packet[-1] ^ 1])
    if fault == "wrong_destination":
        h.r["account_id"] = "b" * 32
    if fault == "existing":
        (h.root / "keep").write_text("preserve")
    if fault == "mixed":
        args["grants"] = h.grants()[::-1]
    if fault == "extra":
        h.root = h.root / ".." / "dedicated"
    before = list(h.root.iterdir())
    with pytest.raises(CallRejected) as err:
        h.install(packet, **args)
    assert list(h.root.iterdir()) == before and FAKE not in str(err.value)


@pytest.mark.parametrize("which", ["master", "a02", "registry", "owner", "database"])
def test_install_receipt_is_bound_to_live_versions(scenario, which):
    from poc.model_gateway.x02_custody import verify_installation

    h = scenario
    proof = h.sign("system", "installed", h.install(h.seal()))
    folder = h.root / "owners" / OWNER
    if which == "master":
        (h.root / ".secrets" / "accounts-v1.secret").touch()
    if which == "a02":
        (folder / ".secrets" / "role-model-A02.secret").touch()
    if which == "database":
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(folder / "models.sqlite3")) as db, db:
            db.execute("UPDATE role_model_configs SET enabled=0 WHERE agent_id='A02'")
    if which == "registry":
        h.r["rates"]["hit"] += 1
    if which == "owner":
        h.r["custody"]["origin"] = "7" * 64
    with pytest.raises(CallRejected):
        verify_installation(h.root, h.r, proof)


def test_unbound_registry_and_source_switch_are_refused(scenario):
    h = scenario
    assert registry_schema(h.r) == USER_SCHEMA
    with pytest.raises(CallRejected):
        registry_schema({k: v for k, v in h.r.items() if k != "custody"})

    def rotate():
        h.origin["revision"] += 1
        return h.supply()

    with pytest.raises(CallRejected):
        h.seal(provide=rotate)
    assert h.reads == 1 and not list(h.root.iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows path policy")
def test_remote_destination_denied_before_any_path_lookup(scenario, monkeypatch):
    h = scenario
    packet = h.seal()
    h.root = Path(r"\\not-used.invalid\not-a-share\account")

    def deny(*args, **kwargs):
        pytest.fail("a non-local path must not reach the filesystem")

    with monkeypatch.context() as patch:
        for name in ("resolve", "lstat", "stat", "iterdir"):
            patch.setattr(Path, name, deny)
        with pytest.raises(CallRejected):
            h.install(packet)
