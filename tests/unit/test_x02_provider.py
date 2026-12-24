"""Synthetic A02 meter and preconnected socket-pair checks. No provider, DNS, or key store."""

from __future__ import annotations

import socket
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection

import pytest

from poc.model_gateway.call_gate import CallRejected, CallRequest
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import REF, RESPONSE_BYTES, build_request, digest
from poc.model_gateway.x02_provider import send_once, verify_reply

MODEL = "fixture-v1"
PATH = "/v1/chat/completions"
PAYLOAD = build_request(MODEL, 128)
WIRE = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"


def _reply():
    request = CallRequest(
        "x02",
        "1",
        "single",
        "A02",
        1,
        "fixture",
        "endpoint",
        MODEL,
        "check",
        digest(PAYLOAD),
        (
            ("global_daily", "2026-12-24"),
            ("global_monthly", "2026-12"),
            ("project", "x02"),
            ("task", "single"),
        ),
        "v1",
        "price-v1",
        1,
        "lease",
        datetime.now(UTC) + timedelta(minutes=1),
        "a" * 32,
        256,
        128,
    )
    response = {
        "id": "reply-1",
        "object": "chat.completion",
        "created": 42,
        "model": MODEL,
        "system_fingerprint": None,
        "service_tier": "default",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "logprobs": None,
                "message": {
                    "role": "assistant",
                    "refusal": None,
                    "annotations": [],
                    "content": _encode({"method": "MOMENTUM", "ref": REF}).decode(),
                },
            }
        ],
        "usage": {
            "prompt_tokens": 42,
            "completion_tokens": 12,
            "total_tokens": 54,
            "prompt_tokens_details": {"cached_tokens": 2, "audio_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": 0},
        },
    }
    meter = {
        "intent": request.intent_key,
        "service_id": "reply-1",
        "request_digest": digest(PAYLOAD),
        "response_digest": digest(_encode(response)),
        "input_tokens": 42,
        "output_tokens": 12,
        "charge_basis": "FIXTURE_V1",
        "actual_minor": 3,
    }
    return request, response, meter


@pytest.mark.parametrize("amount", [0, 3])
def test_v33_t12_x02_provider_valid_meter(amount):
    request, response, meter = _reply()
    raw = _encode(response)
    meter["actual_minor"] = amount
    verified = verify_reply(raw, request, meter)
    assert all(verified[k] == v for k, v in meter.items())
    assert verified["response_bytes"] == len(raw)
    assert verified["decision"] == {"method": "MOMENTUM", "ref": REF}
    response["choices"][0]["message"]["content"] = '{"method":"OUT_OF_SCOPE"}'
    raw = _encode(response)
    verified = verify_reply(raw, request, {**meter, "response_digest": digest(raw)})
    assert verified["decision"] is None and verified["actual_minor"] == amount


@pytest.mark.parametrize(
    "key,value",
    [
        ("service_id", "other"),
        ("response_digest", "0" * 64),
        ("request_digest", "0" * 64),
        ("intent", "different"),
        ("actual_minor", False),
        ("actual_minor", -1),
        ("actual_minor", 2**63),
        ("actual_minor", None),
        ("actual_minor", 1.0),
        ("input_tokens", 42.0),
        ("output_tokens", 13),
        ("charge_basis", ""),
        ("other", True),
    ],
)
def test_v33_t12_x02_provider_rejects_mismatched_meter(key, value):
    request, response, meter = _reply()
    with pytest.raises(CallRejected):
        verify_reply(_encode(response), request, {**meter, key: value})


@pytest.mark.parametrize(
    "case",
    [
        "drift",
        "multiple",
        "tools",
        "refusal",
        "length",
        "counter",
        "boolean",
        "duplicate",
        "unknown",
        "oversize",
        "excess_cached",
        "oversize_text",
        "malformed",
        "bad_epoch",
    ],
)
def test_v33_t12_x02_provider_rejects_untrusted_reply(case):
    request, response, meter = _reply()
    choice = response["choices"][0]
    if case == "drift":
        response["model"] = "unapproved"
    if case == "multiple":
        response["choices"].append(choice)
    if case == "tools":
        choice["message"]["tool_calls"] = [{}]
    if case == "refusal":
        choice["message"]["refusal"] = "refusal"
    if case == "length":
        choice["finish_reason"] = "length"
    if case == "counter":
        response["usage"]["total_tokens"] -= 1
    if case == "boolean":
        choice["index"] = False
    if case == "unknown":
        response["charge_basis"] = "FREE"
    if case == "excess_cached":
        response["usage"]["prompt_tokens_details"]["cached_tokens"] = 44
    if case == "oversize_text":
        choice["message"]["content"] = "a" * 257
    if case == "bad_epoch":
        response["created"] = True
    raw = _encode(response)
    if case == "duplicate":
        raw = b'{"id":"other",' + raw[1:]
    if case == "oversize":
        raw += b" " * RESPONSE_BYTES
    if case == "malformed":
        raw = b"[]"
    with pytest.raises(CallRejected):
        verify_reply(raw, request, {**meter, "response_digest": digest(raw)})


@pytest.mark.parametrize("change", [{"role": "A00"}, {"max_input_tokens": 41}, {"attempt": 2}])
def test_v33_t12_x02_provider_role_and_scope(change):
    request, response, meter = _reply()
    request = replace(request, **change)
    with pytest.raises(CallRejected):
        verify_reply(_encode(response), request, {**meter, "intent": request.intent_key})


@pytest.fixture
def preconnected(monkeypatch):
    connection = HTTPConnection("fixture.invalid")
    connection.sock, server = socket.socketpair()
    monkeypatch.setattr(connection, "connect", lambda: pytest.fail("unexpected connect"))
    server.settimeout(1)
    with server:
        try:
            yield connection, server
        finally:
            connection.close()


@pytest.mark.parametrize("with_key", [True, False])
def test_v33_t12_x02_provider_send_once(preconnected, with_key, capsys):
    conn, server = preconnected
    conn.set_debuglevel(1)
    server.sendall(WIRE)
    key = "fixture-only" if with_key else None
    assert send_once(conn, PATH, PAYLOAD, key, 1) == b"{}"
    assert "fixture-only" not in capsys.readouterr().out
    assert conn.sock is None
    with pytest.raises(CallRejected):
        send_once(conn, PATH, PAYLOAD, key, 1)
    received = b"".join(iter(lambda: server.recv(4096), b""))
    header, body = received.split(b"\r\n\r\n", 1)
    assert header.startswith(b"POST /v1/chat/completions HTTP/1.1\r\n")
    assert header.count(b"Authorization: Bearer fixture-only") == int(with_key)
    assert body == PAYLOAD


@pytest.mark.parametrize(
    "case",
    [
        "path",
        "dot",
        "query",
        "proxy",
        "key",
        "prompt",
        "timeout",
        "nan",
        "absolute",
    ],
)
def test_v33_t12_x02_provider_refuses_before_send(preconnected, case):
    conn, server = preconnected
    path = {
        "path": "//other/chat/completions",
        "dot": "/../chat/completions",
        "query": PATH + "?p=1",
        "absolute": "https://other" + PATH,
    }.get(case, PATH)
    if case == "proxy":
        conn._tunnel_host = "unexpected.invalid"
    key = "fixture-only\r\nFoo: bar" if case == "key" else None
    payload = b'{"prompt":"other"}' if case == "prompt" else PAYLOAD
    timeout = {"timeout": 0, "nan": float("nan")}.get(case, 1)
    with pytest.raises(CallRejected) as error:
        send_once(conn, path, payload, key, timeout)
    assert "fixture-only" not in str(error.value)
    assert server.recv(4096) == b""


@pytest.mark.parametrize(
    "response",
    [
        WIRE.replace(b"200 OK", b"307 Redirect\r\nLocation: /other"),
        WIRE.replace(b"200 OK", b"403 Denied"),
        WIRE.replace(b"application/json", b"text/html"),
        WIRE.replace(b"Length: 2", b"Length: 9000"),
        WIRE.replace(b"Length: 2", b"Length: 4"),
        WIRE.replace(b"Length: 2", b"Length: 2\r\nContent-Length: 2"),
        WIRE.replace(b"Length: 2", b"Length: 2\r\nTransfer-Encoding: chunked"),
        WIRE.replace(b"Length: 2", b"Length: 2\r\nContent-Encoding: gzip"),
    ],
)
def test_v33_t12_x02_provider_rejects_http(preconnected, response):
    conn, server = preconnected
    server.sendall(response)
    server.shutdown(socket.SHUT_WR)
    with pytest.raises(CallRejected):
        send_once(conn, PATH, PAYLOAD, None, 1)
    assert conn.sock is None
    assert b"".join(iter(lambda: server.recv(4096), b"")).count(b"POST ") == 1


def test_v33_t12_x02_provider_chunked_json(preconnected):
    conn, server = preconnected
    server.sendall(
        WIRE.replace(b"Content-Length: 2", b"Transfer-Encoding: chunked").replace(
            b"{}", b"2\r\n{}\r\n0\r\n\r\n"
        )
    )
    assert send_once(conn, PATH, PAYLOAD, None, 1) == b"{}"


@pytest.mark.parametrize("drip_body", [True, False])
def test_v33_t12_x02_provider_deadline_is_absolute(preconnected, drip_body):
    conn, server = preconnected
    stop = threading.Event()
    wire = WIRE
    if drip_body:
        server.sendall(WIRE.replace(b"Length: 2", b"Length: 80\r\nConnection: close")[:-2])
        wire = b"x" * 80

    def drip():
        for byte in wire:
            if stop.wait(0.02):
                return
            try:
                server.sendall(bytes([byte]))
            except OSError:
                return

    writer = threading.Thread(target=drip)
    writer.start()
    try:
        start = time.monotonic()
        with pytest.raises(CallRejected):
            send_once(conn, PATH, PAYLOAD, None, 0.1)
        assert time.monotonic() - start < 0.8
        assert conn.sock is None
    finally:
        stop.set()
        writer.join(1)
