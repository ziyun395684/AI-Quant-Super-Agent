"""Offline T12 parent/child protocol and real TLS over synthetic memory streams."""

import io
import json
import socket
import ssl
import time
from dataclasses import replace
from http.client import HTTPSConnection
from types import SimpleNamespace

import pytest

from poc.model_gateway import x02_channel as ch
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_host import USAGE_BASIS
from poc.model_gateway.x02_protocol import build_request
from poc.model_gateway.x02_provider import send_once

from . import test_x02_channel as base

TARGET = replace(base.TEMPLATE, basis=USAGE_BASIS)
PEER = TARGET.peer
HOST = "api.deepseek.com"
OPEN = b"OPEN " + PEER.encode() + b"\n"
OK = b"PIN " + PEER.encode() + b"\n"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("No real network")

    monkeypatch.setattr(socket.socket, "connect", forbid)
    monkeypatch.setattr(socket, "create_connection", forbid)
    monkeypatch.setattr(socket, "getaddrinfo", forbid)
    monkeypatch.setenv("AQS_T12_RELAY", "STDIO_V1")
    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    monkeypatch.delenv("LAB_OFFLINE", raising=False)


def test_v33_t12_no_fallback(monkeypatch):
    def direct(*args):
        pytest.fail("relay must never fall back to direct")

    monkeypatch.setattr(ch, "_dial", direct)
    for profile in ["", "v1", "STDIO_V1"]:
        monkeypatch.setenv("AQS_T12_RELAY", profile)
        with pytest.raises(CallRejected):
            ch.open_channel(TARGET, 2)


def test_lab_rejects_real_relay(monkeypatch):
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setenv("LAB_OFFLINE", "1")
    with pytest.raises(CallRejected):
        ch.open_channel(base.local(3456), 1)


def test_explicit_relay_does_not_accept_generic_connection():
    with pytest.raises(CallRejected):
        TARGET.verify_channel(HTTPSConnection(HOST))


def test_v33_t12_parent_rejects_lab(monkeypatch):
    from scripts.t12_relay import relay

    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setenv("LAB_OFFLINE", "1")
    with pytest.raises(CallRejected):
        relay(None, PEER, 1)


class FakeEndpoint:
    def __init__(self, context, redirect, body=b"{}"):
        self.body = body
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.connection = context.wrap_bio(self.incoming, self.outgoing, server_side=True)
        self.inbound = b""
        self.redirect = redirect
        self.closed = False
        self.wire = []
        self.count = 0

    def getpeername(self):
        return (PEER, 443)

    def settimeout(self, timeout):
        assert 0 < timeout <= 5

    def recv(self, size):
        return self.outgoing.read(size)

    def sendall(self, data):
        self.wire.append(data)
        self.incoming.write(data)
        try:
            self.connection.do_handshake()
            self.inbound += self.connection.read(4096)
        except ssl.SSLWantReadError:
            return
        if not self.inbound.endswith(build_request(TARGET.model, TARGET.output_limit)):
            return
        self.count += 1
        assert self.count == 1
        status = (
            b"307 Temporary Redirect\r\nLocation: http://other.invalid/"
            if self.redirect
            else b"200 OK"
        )
        self.connection.write(
            b"HTTP/1.1 "
            + status
            + b"\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(self.body)).encode("ascii")
            + b"\r\n\r\n"
        )
        self.connection.write(self.body)

    def close(self):
        self.closed = True


def settled():
    return {
        "state": "SETTLED",
        "outcome": "VALID_ROLE",
        "intent": "f" * 64,
        "source": "CONTROLLED_HOST",
        "metering": "PROVIDER_USAGE",
        "actual_minor": None,
        "response_digest": "8" * 64,
        "service_id": "synthetic",
        "price_version": "lab",
        "estimated_micro_fen": 3400,
        "input_tokens": 30,
        "cache_hit_tokens": 13,
        "cache_miss_tokens": 17,
        "output_tokens": 5,
        "budget_minor": 1,
    }


@pytest.mark.parametrize(
    "case", ["valid", "redirect", "untrusted", "wrong_host", "tls_only", "tls12"]
)
def test_v33_t12_actual_tls_no_network(monkeypatch, tmp_path, case):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue

    from poc.model_gateway import x02_relay as child
    from scripts import t12_relay as parent

    probe = case == "tls_only"
    profile = child.PROBE if probe else child.LIVE
    if case != "wrong_host":
        monkeypatch.setattr(base, "NAME", HOST)
    server, pem = base.fixture_cert(tmp_path)
    if case == "tls12":
        server.maximum_version = ssl.TLSVersion.TLSv1_2
    names = []
    server.sni_callback = lambda _, name, _ctx: names.append(name)
    remote = FakeEndpoint(server, case == "redirect")
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if case != "untrusted":
        client.load_verify_locations(cadata=pem)
    calls = []

    def connect(peer, deadline):
        assert peer == PEER and time.monotonic() < deadline
        calls.append(peer)
        assert len(calls) == 1
        return remote

    def env(value):
        assert value == profile

    outgoing, incoming = Queue(), Queue()

    def pipe(line, deadline):
        assert time.monotonic() < deadline
        outgoing.put(line + b"\n")
        if not line.startswith(b"TLS "):
            result = incoming.get(timeout=2)
            assert result.endswith(b"\n")
            return result[:-1]

    proc = SimpleNamespace(
        stdin=SimpleNamespace(write=incoming.put, flush=lambda: None),
        stdout=SimpleNamespace(readline=lambda n: outgoing.get(timeout=3), read=lambda n: b""),
        wait=lambda timeout: 2 if case in {"untrusted", "wrong_host", "redirect"} else 0,
    )
    monkeypatch.setattr(child, "_pipe", pipe)
    monkeypatch.setattr(child, "_environment", env)
    monkeypatch.setattr(ch, "_tls_context", lambda: client)
    monkeypatch.setattr(parent, "_connect", connect)

    def test_child():
        if probe:
            payload = child._probe()
            assert payload["state"] == "TLS_ONLY"
        else:
            payload = {"operation": "execute", "state": "BLOCKED", "retry": False}
            if case in ("untrusted", "wrong_host"):
                with pytest.raises(CallRejected):
                    ch.open_channel(TARGET, 2)
            else:
                connection = ch.open_channel(TARGET, 2)
                assert connection.auto_open is False
                assert not hasattr(connection.sock, "getpeername")
                with pytest.raises(CallRejected):
                    replace(TARGET, peer="1.1.1.1").verify_channel(connection)
                path = TARGET.verify_channel(connection)

                def send():
                    return send_once(
                        connection,
                        path,
                        build_request(TARGET.model, TARGET.output_limit),
                        "synthetic-rehearsal-only",
                        1.5,
                    )

                if case == "redirect":
                    with pytest.raises(CallRejected):
                        send()
                else:
                    assert send() == b"{}"
                    payload = settled()
                with pytest.raises(CallRejected):
                    send()
        outgoing.put(json.dumps(payload).encode() + b"\n")
        return payload

    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(parent._drive, proc, PEER, time.monotonic() + 5, profile)
        assert test_child() == result.result(timeout=5)
    assert names == [HOST] and calls == [PEER] and remote.closed
    assert b"synthetic-rehearsal-only" not in b"".join(remote.wire)
    if case in ("valid", "tls12", "redirect"):
        assert remote.count == 1
        assert b"Authorization: Bearer synthetic-rehearsal-only" in remote.inbound
        assert remote.inbound.startswith(b"POST /v1/chat/completions HTTP/1.1")
    else:
        assert remote.inbound == b""


def process(raw, code=0):
    return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(raw), wait=lambda timeout: code)


@pytest.mark.parametrize(
    "peer",
    ["::1", "10.0.0.1", "127.0.0.1", "224.0.0.1", "169.254.169.254", "localhost", "8.8.8.8\n"],
)
def test_reject_nonpublic_or_invalid_peer(peer):
    from scripts import t12_relay as p

    with pytest.raises((CallRejected, ValueError)):
        p._drive(process(OPEN), peer, time.monotonic() + 1, p.LIVE)


@pytest.mark.parametrize(
    "line",
    [
        b"PROBE\n",
        b"OPEN 1.1.1.1\n",
        b"OPEN 8.8.8.8:443\n",
        b"READ\n",
        b"TLS 160301000101\n",
        b"",
        json.dumps(settled()).encode() + b"\n",
    ],
)
def test_refuse_mismatched_command(line):
    from scripts import t12_relay as p

    with pytest.raises(CallRejected):
        p._drive(process(line), PEER, time.monotonic() + 1, p.LIVE)


@pytest.mark.parametrize(
    "second",
    [
        OPEN,
        b"READ\n",
        b"TLS 16\n",
        b"TLS 170301000101\n",
        b"TLS 160301000501\n",
        b"TLS 1603010001010003030001aa\n",
        b"POST / HTTP/1.1\n",
        pytest.param(b"x" * 80000 + b"\n", id="oversized"),
    ],
)
def test_parent_rejects_duplicate_or_corrupt_frames(monkeypatch, second):
    from scripts import t12_relay as p

    closed = []
    conn = SimpleNamespace(
        getpeername=lambda: (PEER, 443),
        settimeout=lambda _: None,
        close=lambda: closed.append(True),
    )
    monkeypatch.setattr(p, "_connect", lambda *args: conn)
    proc = process(OPEN + second)
    with pytest.raises(CallRejected):
        p._drive(proc, PEER, time.monotonic() + 1, p.LIVE)
    assert proc.stdin.getvalue() == OK and closed == [True]


def test_expired_deadline():
    from scripts import t12_relay as p

    with pytest.raises(CallRejected):
        p._drive(process(OPEN), PEER, time.monotonic() - 1, p.LIVE)


@pytest.mark.parametrize("fault", ["connect", "write", "read"])
@pytest.mark.parametrize("terminal", ["unknown", "settled", "reopen", "missing", "extra"])
def test_transport_loss_preserves_only_host_unknown(monkeypatch, fault, terminal):
    from scripts import t12_relay as p

    calls = []

    def attempt(kind):
        calls.append(kind)
        if kind == fault:
            raise ConnectionResetError("private transport details")

    def connect(*unused):
        attempt("connect")
        return SimpleNamespace(
            getpeername=lambda: (PEER, 443),
            settimeout=lambda _: None,
            sendall=lambda data: attempt("write"),
            recv=lambda size: attempt("read"),
            close=lambda: calls.append("close"),
        )

    monkeypatch.setattr(p, "_connect", connect)
    obj = {
        "source": p.LIVE,
        "state": "UNKNOWN",
        "outcome": "UNKNOWN",
        "metering": USAGE_BASIS,
        "intent": "1" * 64,
        "actual_minor": None,
        "diagnostic": "CHANNEL",
    }
    raw = OPEN
    if fault != "connect":
        raw += b"TLS 160301000101\n"
        if fault == "write":
            raw += b"TLS 170303000103\n"
        raw += b"READ\n"
    if terminal == "reopen":
        raw += OPEN
    if terminal == "extra":
        obj["error"] = "private transport details"
    if terminal != "missing":
        raw += json.dumps(settled() if terminal == "settled" else obj).encode() + b"\n"
    proc = process(raw, 0 if terminal == "settled" else 3)
    if terminal == "unknown":
        assert p._drive(proc, PEER, time.monotonic() + 1, p.LIVE) == obj
    else:
        with pytest.raises(CallRejected):
            p._drive(proc, PEER, time.monotonic() + 1, p.LIVE)
    assert (
        calls
        == {
            "connect": ["connect"],
            "write": ["connect", "write", "close"],
            "read": ["connect", "write", "read", "close"],
        }[fault]
    )
    assert proc.stdin.getvalue() == (b"" if fault == "connect" else OK) + b"EOF\n"


@pytest.mark.parametrize("extra", [b"READ\n", b"TLS 170303000103\n"])
def test_peer_eof_forbids_more_network_io(monkeypatch, extra):
    from scripts import t12_relay as p

    io_calls = []
    tcp = SimpleNamespace(
        getpeername=lambda: (PEER, 443),
        settimeout=lambda _: None,
        sendall=lambda data: io_calls.append("write"),
        recv=lambda size: io_calls.append("read") or b"",
        close=lambda: io_calls.append("close"),
    )
    monkeypatch.setattr(p, "_connect", lambda *args: tcp)
    proc = process(OPEN + b"TLS 160301000101\nREAD\n" + extra)
    with pytest.raises(CallRejected):
        p._drive(proc, PEER, time.monotonic() + 1, p.LIVE)
    assert io_calls == ["write", "read", "close"]
    assert proc.stdin.getvalue() == OK + b"EOF\n"


def test_probe_error_never_turns_into_an_account_result(monkeypatch):
    from scripts import t12_relay as p

    def unavailable(*unused):
        raise ConnectionRefusedError

    monkeypatch.setattr(p, "_connect", unavailable)
    proc = process(b"PROBE\n")
    with pytest.raises(CallRejected):
        p._drive(proc, PEER, time.monotonic() + 1, p.PROBE)
    assert not proc.stdin.getvalue()


def test_stale_dns_and_wrong_peer(monkeypatch):
    from scripts import t12_relay as p

    closed = []
    calls = []

    def resolve(host, port, af, kind):
        assert host == HOST and port == 443 and af == socket.AF_INET and kind == socket.SOCK_STREAM
        return [(af, kind, 0, "", (PEER, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(
        socket,
        "socket",
        lambda *args: SimpleNamespace(
            getpeername=lambda: ("1.1.1.1", 443),
            settimeout=lambda _: None,
            connect=calls.append,
            close=lambda: closed.append(True),
        ),
    )
    for peer in ["1.1.1.1", PEER]:
        with pytest.raises(CallRejected):
            p._connect(peer, time.monotonic() + 1)
    assert calls == [(PEER, 443)] and closed == [True]


@pytest.mark.parametrize(
    "bad",
    [
        {"prompt": "synthetic"},
        {"input_tokens": 6},
        {"metering": "INDEPENDENT_BILL"},
        {"output_tokens": 300},
        {"service_id": "secret\n"},
        {"budget_minor": 0},
        {"actual_minor": 1},
        {"state": "UNKNOWN"},
    ],
)
def test_refuses_untrusted_or_malformed_projection(bad):
    from scripts import t12_relay as p

    with pytest.raises(CallRejected):
        p._result(json.dumps({**settled(), **bad}).encode() + b"\n", 0, p.LIVE, True)


def test_refusals_without_dial():
    from scripts import t12_relay as p

    blocked = {"operation": "execute", "state": "BLOCKED", "retry": False}
    proc = process(json.dumps(blocked).encode() + b"\n", 2)
    assert p._drive(proc, PEER, time.monotonic() + 1, p.LIVE) == blocked
    assert not proc.stdin.getvalue()


@pytest.mark.parametrize("case", ["blocked", "hang", "extra", "malformed"])
def test_windows_pipe_deadline_and_early_rejection(case, monkeypatch):
    import os
    import subprocess
    import sys

    if os.name != "nt":
        pytest.skip("Windows operator")
    # No Docker and no sockets. The fake child has no way to produce OPEN.
    code = """
import os,subprocess,sys,time
sys.path.insert(0,os.getcwd())
from scripts.t12_relay import relay
from poc.model_gateway.call_gate import CallRejected
def no_sockets(name,args):
    if name.startswith("socket."):
        sys.exit(5)
sys.addaudithook(no_sockets)
case=sys.argv[1]
raw=b'{"operation":"execute","state":"BLOCKED","retry":false}\\n'
if case=="extra": raw+=b"unexpected"
if case=="malformed": raw=b"invalid\\n"
cmd="import sys,time; " + ("time.sleep(8)" if case=="hang" else f"sys.stdout.buffer.write({raw!r});sys.exit(2)")
proc=subprocess.Popen([sys.executable,"-I","-B","-c",cmd],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
started=time.monotonic()
try:
    result=relay(proc,"8.8.8.8",0.25 if case=="hang" else 3)
    assert case=="blocked" and result["state"]=="BLOCKED"
except CallRejected:
    assert case!="blocked"
assert proc.poll() is not None
assert proc.stdin.closed and proc.stdout.closed
assert time.monotonic()-started < 4
"""
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    monkeypatch.delenv("AQS_T12_LAB_VERIFY", raising=False)
    monkeypatch.delenv("SSLKEYLOGFILE", raising=False)
    p = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code, case], check=False, capture_output=True, timeout=15
    )
    assert p.returncode == 0, p.stderr


@pytest.mark.parametrize("state", ["UNKNOWN", "CANCELLED"])
def test_refuse_repeat_after_unpaid_or_uncertain(state):
    from scripts import t12_relay as p

    obj = {
        "source": p.LIVE,
        "state": state,
        "outcome": state,
        "metering": USAGE_BASIS,
        "intent": "1" * 64,
        "actual_minor": None if state == "UNKNOWN" else 0,
    }
    proc = process(json.dumps(obj).encode() + b"\n", 3)
    assert p._drive(proc, PEER, time.monotonic() + 1, p.LIVE) == obj
    assert not proc.stdin.getvalue()


def test_wrong_pin_rejected_before_tls(monkeypatch):
    from poc.model_gateway import x02_relay as child

    lines = []

    def respond(data, deadline):
        lines.append(data)
        return b"PIN 1.1.1.1"

    monkeypatch.setattr(child, "_environment", lambda _: None)
    monkeypatch.setattr(child, "_pipe", respond)
    with pytest.raises(CallRejected):
        ch.open_channel(TARGET, 1)
    assert lines == [OPEN.rstrip(b"\n")]
