"""No public lookup or actual connection in the offline test suite."""

import socket
import ssl
from io import BytesIO

import pytest

from poc.model_gateway.call_gate import CallRejected
from scripts import t12_handshake as h


def dns(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [dns("127.0.0.1")],
        [dns("1.1.1.1"), dns("10.0.0.4")],
        [dns("224.0.0.1")],
        [dns("203.0.113.1")],
        [dns("::1")],
        [(*dns("1.1.1.1")[:-1], ("1.1.1.1", 80))],
    ],
)
def test_reject_before_connect(rows):
    with pytest.raises(CallRejected):
        h.select_peer(rows)


def test_pins_one_official_peer(monkeypatch):
    seen = []

    def lookup(*args):
        seen.append(args)
        return [dns("1.1.1.1"), dns("8.8.8.8")]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    assert h.resolve() == ("1.1.1.1", 443)
    assert seen == [("api.deepseek.com", 443, socket.AF_INET, socket.SOCK_STREAM)]


@pytest.mark.parametrize(
    "bad",
    [b"", b"GET / HTTP/1.1", b"0" * 65538, b"01", b"17zz\n"],
    ids=["empty", "http", "long", "unterminated", "nonhex"],
)
def test_bad_channel_frames(bad):
    with pytest.raises(CallRejected):
        h.frame(BytesIO(bad))


def test_client_does_not_accept_bad_certificate_or_http(monkeypatch):
    monkeypatch.delenv("SSLKEYLOGFILE", raising=False)
    out = BytesIO()
    with pytest.raises((CallRejected, ssl.SSLError)):
        h.handshake(BytesIO(b"485454502f312e310d0a\n"), out)
    out.seek(0)
    hello = h.frame(out)
    assert out.read() == b"READ\n"
    assert b"api.deepseek.com" in hello and hello.startswith(b"\x16\x03")
    assert b"Authorization" not in hello and b"GET " not in hello


def test_no_debug_key_file(monkeypatch):
    monkeypatch.setenv("SSLKEYLOGFILE", "blocked")
    with pytest.raises(CallRejected):
        h.handshake(BytesIO(), BytesIO())
