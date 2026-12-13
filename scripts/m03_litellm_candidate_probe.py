"""Offline-only LiteLLM candidate comparison against a fixed local mock.

This is a candidate probe, not a production adapter or security sandbox. It uses a
synthetic API key, fixed request bytes, loopback-only socket connections, no router,
no configured fallback, and zero SDK retries.
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

REQUEST_MARKER = "respond"
MOCK_TOKEN = "synthetic-not-a-credential"


class MockState:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.statuses: list[int] = []
        self.blocked_external_hosts: list[str] = []
        self.lock = threading.Lock()


state = MockState()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        with state.lock:
            state.requests.append(payload)
            status = state.statuses.pop(0) if state.statuses else 200
        if status == 200:
            body = {
                "id": "chatcmpl-synthetic-01",
                "object": "chat.completion",
                "created": 1,
                "model": "test-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"label":"review","summary":"Fixed Mock output"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 2,
                    "completion_tokens": 1,
                    "total_tokens": 3,
                },
            }
        else:
            body = {"error": {"message": "fixed synthetic failure", "type": "server_error"}}
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, _format: str, *_args: object) -> None:
        return


def _loopback_only(address: object) -> None:
    if not isinstance(address, tuple) or not address:
        state.blocked_external_hosts.append("non-ip")
        raise RuntimeError("non-IP network connection denied by candidate probe")
    host = str(address[0]).split("%", 1)[0].lower()
    if host not in {"127.0.0.1", "::1", "localhost"}:
        state.blocked_external_hosts.append(host)
        raise RuntimeError("non-loopback network connection denied by candidate probe")


def main() -> int:
    import os

    os.environ["LITELLM_MODE"] = "PRODUCTION"  # prevent DEV-mode dotenv loading
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    os.environ["LITELLM_TELEMETRY"] = "false"

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def guarded_connect(sock: socket.socket, address: object) -> Any:
        _loopback_only(address)
        return original_connect(sock, address)

    def guarded_connect_ex(sock: socket.socket, address: object) -> Any:
        _loopback_only(address)
        return original_connect_ex(sock, address)

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/v1"

    try:
        import litellm
        from openai import APIStatusError

        litellm.telemetry = False
        litellm.set_verbose = False
        litellm.success_callback = []
        litellm.failure_callback = []

        response = litellm.completion(
            model="openai/test-model",
            messages=[{"role": "user", "content": REQUEST_MARKER}],
            api_base=base_url,
            api_key=MOCK_TOKEN,
            timeout=3,
            num_retries=0,
        )
        content = response.choices[0].message.content
        usage = response.usage
        if content != '{"label":"review","summary":"Fixed Mock output"}':
            raise AssertionError(f"unexpected fixed response: {content!r}")
        if (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) != (2, 1, 3):
            raise AssertionError(f"unexpected synthetic usage: {usage!r}")
        if len(state.requests) != 1:
            raise AssertionError(f"expected one request, got {len(state.requests)}")
        request = state.requests[-1]
        if request.get("messages", [{}])[-1].get("content") != REQUEST_MARKER:
            raise AssertionError("fixed synthetic request marker was not transmitted")
        if request.get("model") != "test-model":
            raise AssertionError(f"unexpected routed model: {request.get('model')!r}")

        with state.lock:
            state.statuses.append(500)
        before = len(state.requests)
        try:
            litellm.completion(
                model="openai/test-model",
                messages=[{"role": "user", "content": REQUEST_MARKER}],
                api_base=base_url,
                api_key=MOCK_TOKEN,
                timeout=3,
                num_retries=0,
            )
        except APIStatusError as expected_error:
            failure_error_type = type(expected_error).__name__
        else:
            raise AssertionError("fixed HTTP 500 response unexpectedly succeeded")
        attempts = len(state.requests) - before
        if state.blocked_external_hosts:
            raise AssertionError("candidate attempted a non-loopback connection")
        if attempts != 1:
            raise AssertionError(
                f"SDK made {attempts} attempts after HTTP 500; expected exactly one"
            )

        print(
            json.dumps(
                {
                    "status": "PASS",
                    "candidate": __import__("importlib.metadata", fromlist=["version"]).version(
                        "litellm"
                    ),
                    "success_requests": 1,
                    "fixed_response": content,
                    "synthetic_usage": {
                        "input_tokens": usage.prompt_tokens,
                        "output_tokens": usage.completion_tokens,
                    },
                    "failure_requests": attempts,
                    "failure_error_type": failure_error_type,
                    "sdk_retries": 0,
                    "configured_fallbacks": 0,
                    "external_connections": "0 observed; process-level loopback guard active",
                    "credentials": "synthetic placeholder only",
                },
                sort_keys=True,
            )
        )
        return 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        socket.socket.connect = original_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = original_connect_ex  # type: ignore[method-assign]


if __name__ == "__main__":
    raise SystemExit(main())
