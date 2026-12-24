"""No issuer or private file on the Linux host. Exercise dispatch and failure boundaries."""

import subprocess
import sys
from contextlib import contextmanager

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_signatures import verify_document


@pytest.fixture
def signed(monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    monkeypatch.setenv("AQS_T12_LAB_VERIFY", "openssl")
    key = Ed25519PrivateKey.generate()
    body = {"source": "TEST_TRANSPORT"}
    message = b"AQS.T12.v1\0meter\0" + _encode(body)
    sig = key.sign(message)
    doc = _encode({"payload": body, "signature": sig.hex()})
    pub = key.public_key()
    der = pub.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return (doc, pub.public_bytes_raw().hex(), "meter"), (der, sig, message)


@pytest.mark.parametrize("fault", ["profile", "lab", "host", "default", "platform"])
def test_default_or_nonlab_keeps_standard_verifier(monkeypatch, signed, fault):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected lab backend")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(sys, "platform", "win32" if fault == "platform" else "linux")
    if fault == "profile":
        monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    if fault == "lab":
        monkeypatch.delenv("LAB_OFFLINE")
    if fault == "host":
        monkeypatch.setenv("AQS_V33_LAB_HOST", "1")
    if fault == "default":
        monkeypatch.delenv("AQS_T12_LAB_VERIFY")
    args, _ = signed
    assert verify_document(*args) == {"source": "TEST_TRANSPORT"}
    with pytest.raises(CallRejected):
        verify_document(args[0], args[1], "approve")


@pytest.mark.parametrize("fault", ["ok", "missing", "timeout", "rejected"])
def test_lab_verifier_has_no_fallback(monkeypatch, signed, fault):
    from poc.model_gateway import _x02_lab_verify as lab

    args, materials = signed
    calls = []
    data = {}

    @contextmanager
    def fake_fd(raw):
        fd = 5 + len(data)
        data[fd] = raw
        yield fd

    def invoke(command, **opts):
        calls.append(command)
        assert command[:4] == ["/usr/bin/openssl", "pkeyutl", "-verify", "-pubin"]
        assert "-rawin" in command and "-sign" not in command
        assert opts["pass_fds"] == (5, 6, 7) and not opts.get("shell")
        assert tuple(data.values()) == materials
        for field, fd in [("-inkey", 5), ("-sigfile", 6), ("-in", 7)]:
            assert command[command.index(field) + 1] == f"/proc/self/fd/{fd}"
        assert opts["env"] == {"OPENSSL_CONF": "/dev/null"} and 0 < opts["timeout"] <= 3
        if fault == "missing":
            raise FileNotFoundError
        if fault == "timeout":
            raise subprocess.TimeoutExpired(command, 2)
        if fault == "rejected":
            raise subprocess.CalledProcessError(1, command)
        assert opts["check"] is True
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(lab, "_fd", fake_fd)
    monkeypatch.setattr(subprocess, "run", invoke)
    if fault == "ok":
        assert verify_document(*args) == {"source": "TEST_TRANSPORT"}
    else:
        with pytest.raises(CallRejected):
            verify_document(*args)
    assert len(calls) == 1
