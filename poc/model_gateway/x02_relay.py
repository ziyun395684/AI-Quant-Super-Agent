"""TLS inside a networkless Host.2. Its operator provides one pinned TCP connection.

Only TLS records traverse the transport pipe. The other end has no access to
the credentials, TLS context, HTTP headers or application data. Client and
operator have separate deadlines. No local listener, automatic retry or proxy.
"""

from __future__ import annotations

import io
import ipaddress
import json
import os
import re
import select
import socket
import ssl
import sys
import time
from pathlib import Path

from poc.model_gateway.call_gate import CallRejected

HOST = "api.deepseek.com"
MODE = "STDIO_V1"
PROBE = "T12_TLS_ONLY"
LIVE = "CONTROLLED_HOST"
FRAME = 32768
LIMIT = 128 * 1024
STEPS = 128


def _require(ok):
    if not ok:
        raise CallRejected("restricted A02 relay unavailable")


def peer_bytes(peer: str) -> bytes:
    from poc.model_gateway.x02_channel import _public

    _require(type(peer) is str and str(ipaddress.IPv4Address(peer)) == peer and _public(peer))
    return peer.encode("ascii")


def _environment(profile: str):
    _require(
        os.name == "posix"
        and os.geteuid() == 10001
        and os.getenv("AQS_PROFILE") == profile
        and os.getenv("AQS_T12_RELAY") == MODE
        and not any(
            k in os.environ for k in ("LAB_OFFLINE", "AQS_V33_LAB_HOST", "AQS_T12_LAB_VERIFY")
        )
        and [x[1] for x in socket.if_nameindex()] == ["lo"]
        and os.statvfs("/").f_flag & os.ST_RDONLY
        and not Path("/var/run/docker.sock").exists()
        and not sys.stdin.isatty()
        and not sys.stdout.isatty()
    )
    if profile == PROBE:
        _require(
            not any(
                Path(p).exists()
                for p in (
                    "/data",
                    "/etc/aqs-t12",
                    "/var/lib/aqs-t12",
                    "/run/aqs-t12",
                    "/authority",
                )
            )
        )


def _pipe(line: bytes, deadline: float):
    left = deadline - time.monotonic()
    _require(left > 0)
    output = sys.stdout.buffer
    output.write(line + b"\n")
    output.flush()
    if line.startswith(b"TLS "):
        return None
    # One reply per request, no prefetch of any future response.
    incoming = sys.stdin.buffer
    _require(select.select([incoming], [], [], left)[0])
    data = incoming.readline(2 * FRAME + 2)
    _require(data.endswith(b"\n") and time.monotonic() < deadline)
    return data[:-1]


class _Reader(io.RawIOBase):
    def __init__(self, channel):
        self._channel = channel

    def readable(self):
        return True

    def readinto(self, b):
        return self._channel._read(b)

    def close(self):
        self._channel._finished = True
        super().close()


class PinnedTLS:
    """Single HTTP request over an SSLObject, explicitly distinct from an IP socket."""

    def __init__(self, context, peer, deadline):
        self._probe = peer is None
        _environment(PROBE if self._probe else LIVE)
        _require(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname)
        line = b"PROBE" if self._probe else b"OPEN " + peer_bytes(peer)
        ack = _pipe(line, deadline)
        if self._probe:
            peer = ack.removeprefix(b"PIN ").decode("ascii")
        _require(ack == b"PIN " + peer_bytes(peer))
        self._deadline = deadline
        self._steps = self._total = 0
        self._closed = self._finished = self._reading = False
        self._incoming = ssl.MemoryBIO()
        self._outgoing = ssl.MemoryBIO()
        self._tls = context.wrap_bio(self._incoming, self._outgoing, server_hostname=HOST)
        self._peer = peer
        self._pump(self._tls.do_handshake)
        self._verify_tls()

    def _check_time(self):
        _require(not self._finished and time.monotonic() < self._deadline)

    def verify(self, peer):
        _require(not self._probe and peer == self._peer)
        self._verify_tls()

    def _verify_tls(self):
        self._check_time()
        _require(
            not self._closed
            and not self._reading
            and self._tls.server_hostname == HOST
            and self._tls.context.verify_mode == ssl.CERT_REQUIRED
            and self._tls.context.check_hostname
            and self._tls.getpeercert()
            and self._tls.version() in ("TLSv1.2", "TLSv1.3")
            and self._tls.selected_alpn_protocol() in (None, "http/1.1")
        )

    def _pump(self, operation):
        while True:
            self._check_time()
            self._steps += 1
            _require(self._steps <= STEPS)
            try:
                result = operation()
                complete = True
            except ssl.SSLWantReadError:
                complete = False
            if self._outgoing.pending:
                _require(self._outgoing.pending <= FRAME)
                raw = self._outgoing.read()
                self._total += len(raw)
                _require(self._total <= LIMIT)
                _pipe(b"TLS " + raw.hex().encode("ascii"), self._deadline)
            if complete:
                return result
            reply = _pipe(b"READ", self._deadline)
            if reply == b"EOF":
                self._incoming.write_eof()
            else:
                _require(re.fullmatch(rb"(?:[0-9a-f]{2}){1,32768}", reply))
                data = bytes.fromhex(reply.decode("ascii"))
                self._total += len(data)
                _require(self._total <= LIMIT)
                self._incoming.write(data)

    def settimeout(self, timeout):
        _require(0 < timeout <= 30)
        self._deadline = min(self._deadline, time.monotonic() + timeout)

    def sendall(self, data):
        _require(
            not self._probe and not self._closed and not self._reading and 0 < len(data) <= 8192
        )
        _require(self._pump(lambda: self._tls.write(data)) == len(data))

    def makefile(self, mode):
        _require(not self._probe and not self._closed and not self._reading and mode == "rb")
        self._reading = True
        return io.BufferedReader(_Reader(self))

    def _read(self, buffer):
        try:
            return self._pump(lambda: self._tls.read(len(buffer), buffer))
        except ssl.SSLZeroReturnError:
            return 0

    def shutdown(self, how):
        self._finished = True

    def close(self):
        # HTTPResponse retains a reader until a Connection: close reply has been read.
        self._closed = True
        if not self._reading:
            self._finished = True


def _probe():
    from poc.model_gateway.x02_channel import _tls_context

    channel = PinnedTLS(_tls_context(), None, time.monotonic() + 25)
    channel.close()
    return {"state": "TLS_ONLY", "tls": channel._tls.version(), "http_requests": 0}


if __name__ == "__main__":
    try:
        _require(len(sys.argv) == 1)
        print(json.dumps(_probe(), sort_keys=True))
    except Exception:  # noqa: BLE001 - no wire or account diagnostics cross the pipe
        sys.exit(2)
