"""One ephemeral, local HTTP fixture for the X-02 offline adapter only."""

from __future__ import annotations

import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer
from uuid import uuid4

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import OUTPUT_BYTES, REF, RESPONSE_BYTES, build_request, digest

MODEL = "x02-test-v1"
BASIS = "X02_TEST_ZERO_V1"
INPUT_LIMIT = 2048
OUTPUT_LIMIT = 256
TIMEOUT = 1.0
WIRE_LIMIT = RESPONSE_BYTES
_ROUTE = "/v1/chat/completions"
_LOOP = "127.0.0.1"


def offline() -> bool:
    return (
        os.getenv("AQS_PROFILE") == "LAB_OFFLINE"
        and os.getenv("LAB_OFFLINE") == "1"
        and not os.getenv("AQS_V33_LAB_HOST")
    )


def payload() -> bytes:
    return build_request(MODEL, OUTPUT_LIMIT)


_VALID = _encode({"ref": REF, "method": "MOMENTUM"}).decode()
_TEXTS = {
    "wrong_ref": _VALID.replace(REF, "X02-UNTRUSTED"),
    "bad_method": _VALID.replace("MOMENTUM", "FORBIDDEN"),
    "duplicate": _VALID.replace("{", '{"method":"MOMENTUM",'),
    "repair": _VALID[:-1] + ",}",
    "self_report": _VALID[:-1] + ',"actual_minor":0,"success":true}',
    "empty": "",
    "over_limit": "a" * (OUTPUT_BYTES + 1),
}
_METER_CASES = {
    "tokenized",
    "meter_conflict",
    "float_tokens",
    "bool_tokens",
    "negative_tokens",
    "input_over",
    "output_over",
    "wrong_total",
    "no_basis",
    "wrong_basis",
    "fee_bool",
}
CASES = (
    frozenset(_TEXTS)
    | _METER_CASES
    | {
        "success",
        "redirect",
        "refused",
        "missing_usage",
        "bad_usage",
        "wrong_id",
        "wrong_model",
        "timeout",
        "broken",
        "oversize",
        "fee_unknown",
        "fee_positive",
        "reply_mismatch",
        "lost",
    }
)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        fixture = self.server.fixture
        fixture.received += 1
        if (
            self.path != _ROUTE
            or self.headers.get("Content-Length") != str(len(payload()))
            or self.headers.get("X-Test-Intent") != fixture.intent
            or self.headers.get("Content-Type") != "application/json"
            or self.headers.get("Authorization") is not None
            or self.headers.get("Transfer-Encoding") is not None
            or fixture.received != 1
        ):
            self.send_error(400)
            return
        raw = self.rfile.read(len(payload()))
        if raw != payload():
            self.send_error(400)
            return
        case = fixture.case
        code = {"redirect": 307, "refused": 403}.get(case, 200)
        text = _TEXTS.get(case, _VALID)
        call_id = "test-" + uuid4().hex
        # Separate synthetic counts. Keep the original one-byte fixture as a control.
        incoming, outgoing = (37, 11) if case in _METER_CASES else (len(raw), len(text.encode()))
        incoming = {"float_tokens": 37.0, "bool_tokens": True, "input_over": INPUT_LIMIT + 1}.get(
            case, incoming
        )
        outgoing = {"negative_tokens": -1, "output_over": OUTPUT_LIMIT + 1}.get(case, outgoing)
        usage = {"prompt_tokens": incoming, "completion_tokens": outgoing}
        usage["total_tokens"] = sum(usage.values())
        if case == "wrong_total":
            usage["total_tokens"] += 1
        response = {
            "id": call_id,
            "model": MODEL,
            "object": "chat.completion",
            "usage": usage,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }
            ],
        }
        # Only the fixture host supplies measurement, never the content of the role reply.
        expected = _encode(response)
        fixture.meter = {
            "intent": fixture.intent,
            "request_digest": digest(raw),
            "response_digest": digest(expected),
            "service_id": call_id,
            "input_tokens": incoming,
            "output_tokens": outgoing + int(case == "meter_conflict"),
            "actual_minor": {"fee_unknown": None, "fee_positive": 1, "fee_bool": False}.get(
                case, 0
            ),
            "charge_basis": "OTHER" if case == "wrong_basis" else BASIS,
        }
        if case == "no_basis":
            del fixture.meter["charge_basis"]
        if case == "timeout":
            fixture.closed.wait(TIMEOUT + 0.3)
            return
        if case == "lost":
            return
        if case == "missing_usage":
            del response["usage"]
        if case == "bad_usage":
            usage["prompt_tokens"] = True
        if case == "wrong_id":
            response["id"] = "test-" + uuid4().hex
        if case == "wrong_model":
            response["model"] = "other"
        if case == "reply_mismatch":
            response["choices"][0]["message"]["content"] = _TEXTS["wrong_ref"]
        body = {"broken": b"{", "oversize": b"x" * (WIRE_LIMIT + 1)}.get(case, _encode(response))
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "application/json")
        if case == "redirect":
            self.send_header("Location", "/forbidden")
        self.end_headers()
        self.wfile.write(body)


class _Server(TCPServer):
    allow_reuse_address = False

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(TIMEOUT)
        return conn, addr

    def handle_error(self, request, client_address):
        # Unusable or interrupted delivery produces no trusted receipt.
        self.fixture.handler_error = True


class TestEndpoint:
    """Own the listening socket for the entire exchange. No URL or port as input."""

    def __init__(self, case, claim):
        if not offline() or type(case) is not str or case not in CASES:
            raise CallRejected("offline case required")
        self.case = case
        self.received = 0
        self.meter = None
        self.intent = None
        self.handler_error = False
        self.closed = threading.Event()
        self._claim = claim
        self._server = _Server((_LOOP, 0), _Handler)
        self._server.fixture = self
        self._server.timeout = TIMEOUT
        self._worker = None
        self._instance = uuid4().hex
        self._address = self._server.socket.getsockname()
        self.reference = self._binding()

    def _binding(self):
        return "x02:" + digest(
            _encode([self._instance, self._address, self.case, MODEL, TIMEOUT, WIRE_LIMIT])
        )

    def live(self):
        return (
            offline()
            and not self.closed.is_set()
            and self.reference == self._binding()
            and self._server.socket.getsockname() == self._address
            and self._address[0] == _LOOP
        )

    def close(self):
        self.closed.set()
        if self._worker is not None:
            self._worker.join(TIMEOUT * 2 + 0.5)
        self._server.server_close()
        if self._worker is not None and self._worker.is_alive():
            raise RuntimeError("test endpoint still running")

    def exchange(self, request, body):
        if (
            not self.live()
            or self.intent is not None
            or type(body) is not bytes
            or body != payload()
            or request.endpoint != self.reference
        ):
            raise CallRejected("unregistered test endpoint or payload")
        self._claim(request)
        self.intent = request.intent_key
        wire = (
            f"POST {_ROUTE} HTTP/1.1\r\nHost: {_LOOP}:{self._address[1]}\r\n"
            f"X-Test-Intent: {self.intent}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii") + body
        self._worker = threading.Thread(target=self._server.handle_request, daemon=True)
        self._worker.start()
        deadline = time.monotonic() + TIMEOUT
        # A single numeric AF_INET connection. No resolver, proxy, redirect or retry logic.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(TIMEOUT)
            client.connect(self._address)
            client.settimeout(max(0, deadline - time.monotonic()))
            client.sendall(wire)
            data = bytearray()
            while len(data) <= WIRE_LIMIT:
                client.settimeout(max(0, deadline - time.monotonic()))
                chunk = client.recv(WIRE_LIMIT + 1 - len(data))
                if not chunk:
                    break
                data.extend(chunk)
        header, sep, raw = bytes(data).partition(b"\r\n\r\n")
        lines = header.split(b"\r\n")
        if (
            not sep
            or len(data) > WIRE_LIMIT
            or time.monotonic() > deadline
            or lines[0] != b"HTTP/1.0 200 OK"
            or len(lines) != 5
            or lines[-2:]
            != [f"Content-Length: {len(raw)}".encode(), b"Content-Type: application/json"]
            or not lines[1].startswith(b"Server: ")
            or not lines[2].startswith(b"Date: ")
            or self.handler_error
            or self.received != 1
        ):
            raise CallRejected("no complete bounded test reply")
        return raw
