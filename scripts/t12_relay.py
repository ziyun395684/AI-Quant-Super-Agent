"""Windows operator for the isolated T12 host. No HTTP, decryption, or direct CLI.

Callers pin the host image, registration, role, network isolation and binary
Popen pipes independently. One invocation consumes a single dedicated child.
There is no listening socket, proxy, alternate destination, or retry.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
import time
from contextlib import suppress

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _load
from poc.model_gateway.x02_protocol import VERIFICATION_TOKENS
from poc.model_gateway.x02_provider import DIAGNOSTICS
from poc.model_gateway.x02_relay import FRAME, HOST, LIMIT, LIVE, PROBE, STEPS, peer_bytes
from scripts.t12_handshake import select_peer


def _require(ok):
    if not ok:
        raise CallRejected("T12 relay declined the exchange")


def _left(deadline):
    left = deadline - time.monotonic()
    _require(left > 0)
    return left


def _connect(peer, deadline):
    # Check the independently pinned address is still published by the one
    # approved host. Never connect to a different answer or follow a redirect.
    answers = socket.getaddrinfo(HOST, 443, socket.AF_INET, socket.SOCK_STREAM)
    select_peer(answers)
    address = (peer, 443)
    _require(address in [row[4] for row in answers])
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(_left(deadline))
        sock.connect(address)
        _require(sock.getpeername() == address)
        return sock
    except BaseException:
        sock.close()
        raise


def _records(line, first):
    _require(re.fullmatch(rb"TLS (?:[0-9a-f]{2}){1,32768}\n", line))
    raw = bytes.fromhex(line[4:-1].decode("ascii"))
    if first:
        _require(raw[:1] == b"\x16" and raw[5:6] == b"\x01")
    pos = 0
    while pos < len(raw):
        _require(
            pos + 5 <= len(raw)
            and raw[pos] in (20, 21, 22, 23)
            and raw[pos + 1 : pos + 3] in (b"\x03\x01", b"\x03\x03")
        )
        size = int.from_bytes(raw[pos + 3 : pos + 5], "big")
        _require(0 < size <= 18432)
        pos += 5 + size
    _require(pos == len(raw))
    return raw


def _result(line, code, profile, connected, output_limit=256):
    _require(0 < len(line) <= 4096 and line.endswith(b"\n"))
    obj = _load(line)
    _require(type(obj) is dict)
    if profile == PROBE:
        _require(code == 0 and connected)
        _require(set(obj) == {"tls", "state", "http_requests"} and obj["state"] == "TLS_ONLY")
        _require(
            obj["tls"] in ("TLSv1.2", "TLSv1.3")
            and type(obj["http_requests"]) is int
            and obj["http_requests"] == 0
        )
        return obj
    if code == 2:
        _require(
            obj == {"operation": "execute", "state": "BLOCKED", "retry": False}
            and obj["retry"] is False
        )
        return obj
    fields = {"state", "source", "outcome", "actual_minor", "metering", "intent"}
    _require(
        obj["source"] == LIVE
        and obj["metering"] == "PROVIDER_USAGE"
        and re.fullmatch("[0-9a-f]{64}", obj["intent"])
    )
    if code == 3:
        if "diagnostic" in obj:
            _require(
                obj["state"] == "UNKNOWN"
                and type(obj["diagnostic"]) is str
                and obj["diagnostic"] in DIAGNOSTICS
            )
            fields.add("diagnostic")
        _require(
            set(obj) == fields
            and obj["state"] == obj["outcome"]
            and obj["state"] in ("CANCELLED", "UNKNOWN")
        )
        actual = obj["actual_minor"]
        _require(
            actual is None if obj["state"] == "UNKNOWN" else type(actual) is int and actual == 0
        )
        return obj
    _require(
        connected
        and code == 0
        and obj["state"] == "SETTLED"
        and obj["outcome"] in ("VALID_ROLE", "INVALID_ROLE")
    )
    counts = {
        "input_tokens",
        "output_tokens",
        "cache_hit_tokens",
        "cache_miss_tokens",
        "budget_minor",
        "estimated_micro_fen",
    }
    _require(set(obj) == fields | counts | {"service_id", "price_version", "response_digest"})
    _require(
        obj["actual_minor"] is None and all(type(obj[f]) is int and obj[f] >= 0 for f in counts)
    )
    _require(
        0 < obj["input_tokens"] == obj["cache_hit_tokens"] + obj["cache_miss_tokens"] <= 2048
        and type(output_limit) is int
        and 1 <= output_limit <= VERIFICATION_TOKENS
        and obj["output_tokens"] <= output_limit
        and 0 < obj["budget_minor"] == (obj["estimated_micro_fen"] + 999999) // 1000000
        and re.fullmatch("[0-9a-f]{64}", obj["response_digest"])
        and re.fullmatch("[a-zA-Z0-9._:-]{1,96}", obj["service_id"])
        and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", obj["price_version"])
    )
    return obj


def _drive(proc, peer, deadline, profile, output_limit=256):
    pin = peer_bytes(peer)
    tcp = None
    sent = total = 0
    disconnected = eof_sent = False
    try:
        for _ in range(STEPS):
            _left(deadline)
            line = proc.stdout.readline(2 * FRAME + 6)
            _require(line.endswith(b"\n"))
            if line.startswith(b"{"):
                code = proc.wait(timeout=_left(deadline))
                _require(not proc.stdout.read(1))
                _left(deadline)
                result = _result(line, code, profile, sent > 0, output_limit)
                _require(not disconnected or result["state"] == "UNKNOWN")
                return result
            # Once a network error occurs, the sole remaining exchange is the
            # child's own terminal UNKNOWN. Never reconnect or invent a receipt.
            _require(not eof_sent)
            if tcp is None:
                _require(line == (b"PROBE\n" if profile == PROBE else b"OPEN " + pin + b"\n"))
                try:
                    tcp = _connect(peer, deadline)
                except OSError:
                    _require(profile == LIVE)
                    disconnected = eof_sent = True
                proc.stdin.write(b"EOF\n" if disconnected else b"PIN " + pin + b"\n")
                proc.stdin.flush()
                continue
            raw = None if line == b"READ\n" else _records(line, not sent)
            if raw is None:
                _require(sent > 0)
            else:
                # Bound even the queued frames discarded after a failed write.
                total += len(raw)
                sent += len(raw)
                _require(total <= LIMIT and sent <= FRAME)
            data = b""
            if not disconnected:
                try:
                    _require(tcp.getpeername() == (peer, 443))
                    tcp.settimeout(_left(deadline))
                    if raw is None:
                        data = tcp.recv(16384)
                    else:
                        tcp.sendall(raw)
                except OSError:
                    _require(profile == LIVE)
                    disconnected = True
            if raw is None:
                # A clean EOF may delimit a valid HTTP body. Only the final
                # projection can follow it, never another socket operation.
                eof_sent = not data
                total += len(data)
                _require(total <= LIMIT)
                proc.stdin.write((data.hex().encode("ascii") if data else b"EOF") + b"\n")
                proc.stdin.flush()
        _require(False)
    finally:
        if tcp is not None:
            with suppress(OSError):
                tcp.close()


def _operate(proc, peer, timeout, profile, output_limit=256):
    timer = None

    def expire():
        with suppress(OSError):
            if proc.poll() is None:
                proc.kill()

    try:
        _require(
            os.name == "nt"
            and sys.flags.isolated
            and os.getenv("AQS_PROFILE") == profile
            and not any(
                k in os.environ
                for k in (
                    "LAB_OFFLINE",
                    "AQS_V33_LAB_HOST",
                    "AQS_T12_LAB_VERIFY",
                    "DOCKER_HOST",
                    "DOCKER_CONTEXT",
                    "SSLKEYLOGFILE",
                )
            )
            and type(proc) is subprocess.Popen
            and proc.stdin
            and proc.stdout
            and not proc.text_mode
            and proc.stderr is None
            and type(timeout) in (int, float)
            and 0 < timeout <= 30
        )
        deadline = time.monotonic() + timeout
        timer = threading.Timer(timeout, expire)
        timer.start()
        _require(type(output_limit) is int and 1 <= output_limit <= VERIFICATION_TOKENS)
        return _drive(proc, peer, deadline, profile, output_limit)
    except Exception:  # noqa: BLE001 - no wire, peer diagnostics or uncontrolled host output
        raise CallRejected("T12 channel unavailable; check the ledger before recovery") from None
    finally:
        if timer is not None:
            timer.cancel()
        if type(proc) is subprocess.Popen:
            expire()
            with suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=2)
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    with suppress(OSError):
                        pipe.close()


def relay(proc, peer: str, timeout: float, *, output_limit=256) -> dict:
    """Return only a validated, terminal CLI projection. No retry or alternate channel."""
    return _operate(proc, peer, timeout, LIVE, output_limit)


def probe(proc, peer: str, timeout: float) -> dict:
    """For a separately approved account-free handshake in the no-volume probe child."""
    return _operate(proc, peer, timeout, PROBE)
