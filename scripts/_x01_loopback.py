"""Private X-01 process fixtures. No URL, key, arbitrary network target or proxy input."""

import hashlib
import http.client
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
from contextlib import ExitStack, closing
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from time import time_ns

LOOP = "127.0.0.1"
SYNTHETIC_REF = hashlib.sha256(b"X01-synthetic-only").hexdigest()
ROLES = ("A01", "A04")
PATH = "/v1/x01-fixture"


def checked_response(code, body):
    if code != 200 or not body or len(body) > 512:
        raise ValueError("fixture response refused")
    return body


def _emit(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


class Child:
    """Private pipes, no user environment, bound lifetime. Close only our own child."""

    def __init__(self, mode, cwd):
        env = {
            k: os.environ[k]
            for k in ("SystemRoot", "LAB_OFFLINE", "AQS_PROFILE")
            if k in os.environ
        }
        if (
            mode not in ("broker", "peer")
            or env.get("LAB_OFFLINE") != "1"
            or env.get("AQS_PROFILE") != "LAB_OFFLINE"
        ):
            raise ValueError("offline fixture only")
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-S", str(Path(__file__).resolve()), mode],
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.lock = threading.Lock()

    def rpc(self, operation, **values):
        with self.lock:
            self.process.stdin.write(json.dumps(dict(op=operation, **values)).encode() + b"\n")
            self.process.stdin.flush()
            line = self.process.stdout.readline(65537)
            if not line or len(line) > 65536:
                raise RuntimeError("X01 subprocess unavailable")
            return json.loads(line)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
            raise
        finally:
            self.process.stdout.close()
        if self.process.returncode:
            raise RuntimeError("X01 child did not exit cleanly")


class _LocalServer(TCPServer):
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        stream, addr = super().get_request()
        stream.settimeout(4)
        return stream, addr


def _peer():
    init = json.loads(sys.stdin.buffer.readline(1024))
    role, marker = init["role"], init["marker"]
    history = []
    redirect = 0

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            history.append({"method": "GET", "unexpected": True})
            self.send_error(405)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if 0 < length <= 4096 else b""
            ok = self.headers.get("X-AQS-Fixture") == marker
            packet = json.loads(raw) if raw else {}
            valid = (
                self.client_address[0] == LOOP
                and self.path == PATH
                and ok
                and packet.get("role") == role
                and marker.encode() not in raw
                and "Authorization" not in self.headers
            )
            code = (307 if redirect else 200) if valid else 400
            history.append(
                {
                    "at": time_ns(),
                    "method": "POST",
                    "received": hashlib.sha256(raw).hexdigest(),
                    "marker_matches": ok,
                    "status": code,
                    "bound": valid,
                }
            )
            self.send_response(code)
            if code == 307:
                self.send_header("Location", f"http://{LOOP}:{redirect}{PATH}")
            reply = (
                {"ref": SYNTHETIC_REF} if role == "A01" else {"operator": "MOMENTUM", "window": 2}
            )
            body = json.dumps(reply).encode() if code == 200 else b""
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _LocalServer((LOOP, 0), Receiver) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        _emit({"port": server.server_address[1], "pid": os.getpid(), "role": role})
        try:
            for raw in sys.stdin.buffer:
                cmd = json.loads(raw)
                if cmd["op"] == "redirect":
                    redirect = cmd["port"]
                _emit(history)
        finally:
            server.shutdown()
            thread.join(2)


def _transmit(key, raw, ports, markers, consumed):
    # No permission may be obtained from a pipe command alone. Read committed
    # authorization from the application's SQLite authority before opening a socket.
    with closing(sqlite3.connect("file:gate.db?mode=ro", uri=True)) as db:
        row = db.execute(
            "SELECT c.request_metadata FROM aqs_model_call_intent c "
            "JOIN x01_grants g ON g.intent=c.intent_key AND g.allowed=1 AND g.price=0 "
            "JOIN safety_control_state s ON s.status='RUNNING' "
            "AND s.fencing_token=json_extract(c.request_metadata,'$.fence') "
            "JOIN safety_operation_mode m ON m.mode='APPROVAL' AND m.revision=c.mode_revision "
            "WHERE c.intent_key=? AND c.state='DISPATCH_INTENT' AND c.bound_minor=0 "
            "AND approval_id IS NOT NULL AND reservation_id IS NULL",
            (key,),
        ).fetchone()
    digest = hashlib.sha256(raw).hexdigest()
    if not row or key in consumed:
        return {"error": "NO_DISPATCH"}
    meta = json.loads(row[0])
    role = meta["role"]
    if role not in ports:
        return {"error": "NO_ROUTE"}
    port = ports[role]
    endpoint = "role-endpoint:" + hashlib.sha256(f"http://{LOOP}:{port}/v1".encode()).hexdigest()
    if (
        meta["endpoint"] != endpoint
        or meta["message_digest"] != digest
        or meta["purpose"] != "research-role"
        or meta["model"] != "x01-synthetic"
        or len(raw) > 4096
        or json.loads(raw)["role"] != role
    ):
        return {"error": "NO_ROUTE"}
    consumed.add(key)
    # A single POST, no automatic retries, proxy discovery, DNS targets or redirect handling.
    conn = http.client.HTTPConnection(LOOP, port, timeout=4)
    try:
        conn.request("POST", PATH, body=raw, headers={"X-AQS-Fixture": markers[role]})
        response = conn.getresponse()
        code = response.status
        body = response.read(513) if code == 200 else b""
        return {"status": code, "body": body.decode("ascii"), "at": time_ns()}
    finally:
        conn.close()


def _broker():
    # Synthetic one-run labels exist only inside this process and the corresponding
    # receiver. The caller gets no label, key, path or request headers.
    with ExitStack() as stack:
        peers = {r: stack.enter_context(Child("peer", Path.cwd())) for r in ROLES}
        markers = {r: secrets.token_hex(24) for r in peers}
        endpoints = {r: p.rpc("init", role=r, marker=markers[r]) for r, p in peers.items()}
        ports = {r: d["port"] for r, d in endpoints.items()}
        consumed = set()
        for raw in sys.stdin.buffer:
            cmd = json.loads(raw)
            op = cmd["op"]
            if op == "registry":
                _emit(
                    {
                        "pid": os.getpid(),
                        "endpoints": endpoints,
                        "distinct": len(set(markers.values())) == 2,
                    }
                )
            elif op == "redirect":
                peers["A01"].rpc("redirect", port=ports["A04"] if cmd["enabled"] else 0)
                _emit(True)
            elif op == "history":
                _emit({r: p.rpc("history") for r, p in peers.items()})
            elif op == "send":
                try:
                    result = _transmit(
                        cmd["key"], cmd["payload"].encode("ascii"), ports, markers, consumed
                    )
                except (OSError, http.client.HTTPException, ValueError, sqlite3.Error):
                    result = {"error": "TRANSPORT_UNCERTAIN"}
                _emit(result)
            elif op == "isolation":
                # Only fixture-owned database files and the public report are inspected.
                samples = [Path(n).read_bytes() for n in ("gate.db", "config.db")] + [raw]
                _emit(not any(v.encode() in data for v in markers.values() for data in samples))
            else:
                raise ValueError("unknown fixture operation")


if __name__ == "__main__":
    if (
        not sys.flags.isolated
        or not sys.flags.no_site
        or os.getenv("LAB_OFFLINE") != "1"
        or os.getenv("AQS_PROFILE") != "LAB_OFFLINE"
    ):
        raise SystemExit(2)
    deadline = threading.Timer(180, os._exit, args=(124,))
    deadline.daemon = True
    deadline.start()
    {"broker": _broker, "peer": _peer}[sys.argv[1]]()
