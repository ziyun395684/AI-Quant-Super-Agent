"""Fixed DeepSeek TLS precheck. There is no HTTP, request, account or vault interface."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

if __name__ == "__main__" and os.name == "nt":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.model_gateway.x02_channel import _public, _tls_context
from poc.model_gateway.x02_registration import require

HOST = "api.deepseek.com"
IMAGE = "sha256:ed9a926fb82a97401eb82b2044911957139c32eec73a53c5e9ffd6c8fcc67e06"
CONTEXT = "npipe:////./pipe/dockerDesktopLinuxEngine"


def select_peer(rows):
    require(0 < len(rows) <= 64)
    for family, kind, _, _, address in rows:
        require(family == socket.AF_INET and kind == socket.SOCK_STREAM and len(address) == 2)
        ip, port = address
        require(port == 443 and ipaddress.ip_address(ip).version == 4 and _public(ip))
    return rows[0][4]


def resolve():
    return select_peer(socket.getaddrinfo(HOST, 443, socket.AF_INET, socket.SOCK_STREAM))


def frame(stream):
    line = stream.readline(65538)
    require(3 <= len(line) <= 65537 and line.endswith(b"\n") and len(line) % 2 == 1)
    require(re.fullmatch(rb"[0-9a-f]+", line[:-1]))
    return bytes.fromhex(line[:-1].decode("ascii"))


def write_frame(stream, data):
    require(0 < len(data) <= 32768)
    stream.write(data.hex().encode("ascii") + b"\n")
    stream.flush()


def handshake(incoming, outgoing):
    """Only TLS handshake records. No application read/write and no client certificate."""
    recv, send = ssl.MemoryBIO(), ssl.MemoryBIO()
    conn = _tls_context().wrap_bio(recv, send, server_hostname=HOST)
    for _ in range(24):
        complete = False
        try:
            conn.do_handshake()
            complete = True
        except ssl.SSLWantReadError:
            pass
        if send.pending:
            write_frame(outgoing, send.read())
        if complete:
            require(conn.version() in ("TLSv1.2", "TLSv1.3") and conn.getpeercert())
            require(conn.selected_alpn_protocol() in (None, "http/1.1"))
            outgoing.write(conn.version().encode("ascii") + b"\n")
            outgoing.flush()
            return
        outgoing.write(b"READ\n")
        outgoing.flush()
        recv.write(frame(incoming))
    require(False)


def docker(*args):
    proc = subprocess.run(
        ["docker", "--context", "desktop-linux", *args],
        capture_output=True,
        timeout=12,
        check=False,
    )
    require(proc.returncode == 0)
    return proc.stdout.decode().strip()


def probe():
    require(os.name == "nt" and sys.flags.isolated and len(sys.argv) == 1)
    require(os.getenv("AQS_PROFILE") == "T12_TLS_ONLY" and not os.getenv("LAB_OFFLINE"))
    require(not any(os.getenv(k) for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "SSLKEYLOGFILE")))
    require(
        docker("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
        == CONTEXT
    )
    require(
        docker("image", "inspect", IMAGE, "--format", '{{.Id}} {{json (index .Config "Volumes")}}')
        == IMAGE + " null"
    )
    # The trusted client has no network interface except lo, no volumes and no input
    # other than TLS records from this one socket. No proxy, listening socket or retry.
    code = Path(__file__).read_text("utf-8")
    opts = [
        "run",
        "--rm",
        "-i",
        "--name",
        "aqs-t12-transport-check",
        "--network=none",
        "--pull=never",
        "--read-only",
        "--user",
        "10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--log-driver=none",
        "--pids-limit=16",
        "--memory=128m",
        "--memory-swap=128m",
        "--cpus=0.5",
        "--entrypoint",
        "python",
    ]
    address = resolve()
    print("DNS_PUBLIC", flush=True)
    with subprocess.Popen(
        ["docker", "--context", "desktop-linux", *opts, IMAGE, "-E", "-s", "-B", "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as client:
        timer = threading.Timer(25, client.kill)
        timer.start()
        try:
            deadline = time.monotonic() + 20
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(10)
                s.connect(address)
                require(s.getpeername() == address)
                print("TCP_443_PINNED", flush=True)
                for _ in range(50):
                    left = deadline - time.monotonic()
                    require(left > 0)
                    s.settimeout(left)
                    header = client.stdout.peek(1)[:1]
                    if header == b"R":
                        require(client.stdout.readline(6) == b"READ\n")
                        write_frame(client.stdin, s.recv(16384))
                    elif header == b"T":
                        version = client.stdout.readline(10)
                        require(version in (b"TLSv1.2\n", b"TLSv1.3\n"))
                        require(client.wait(timeout=5) == 0 and not client.stdout.read(1))
                        return version.decode().strip()
                    else:
                        s.sendall(frame(client.stdout))
                require(False)
        finally:
            client.stdin.close()
            if client.poll() is None:
                client.wait(5)
            timer.cancel()


if __name__ == "__main__":
    try:
        if os.name == "posix":
            require(os.geteuid() == 10001 and [n for _, n in socket.if_nameindex()] == ["lo"])
            require(
                os.statvfs("/").f_flag & os.ST_RDONLY and not Path("/var/run/docker.sock").exists()
            )
            require(
                not any(
                    Path(x).is_mount()
                    for x in ("/data", "/etc/aqs-t12", "/var/lib/aqs-t12", "/run/aqs-t12")
                )
            )
            handshake(sys.stdin.buffer, sys.stdout.buffer)
        else:
            version = probe()
            print(
                json.dumps(
                    {
                        "result": "PASS",
                        "host": HOST,
                        "tls": version,
                        "port": 443,
                        "network": "none",
                        "http_requests": 0,
                        "api_key": False,
                        "closed": True,
                        "real": "NOT_RUN",
                        "fee_limit_minor": 0,
                    }
                )
            )
    except Exception:  # noqa: BLE001 - TLS and subprocess diagnostics are not public
        print("TLS_CHECK_BLOCKED", file=sys.stderr)
        sys.exit(2)
