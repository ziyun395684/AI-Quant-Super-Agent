"""Host.2 offline image self-check. Only built-in synthetic data and ephemeral identities."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from poc.model_gateway import _x02_lab_verify
from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.x02_protocol import REF, build_request, digest
from poc.model_gateway.x02_registration import USER_SCHEMA
from poc.model_gateway.x02_station import account_usage, execute
from poc.security.model_secret_store import LocalModelSecretStore
from poc.security.recovery import RecoveryCheck

OWNER = "1" * 32
MODEL = "deepseek-flash"
SOURCE = "TEST_TRANSPORT"


def check(ok):
    if not ok:
        raise ValueError("isolated synthetic check failed")


def _openssl(*args, fds=()):
    check(_x02_lab_verify.enabled())
    return subprocess.run(
        ["/usr/bin/openssl", *args],
        env={"OPENSSL_CONF": "/dev/null"},
        pass_fds=fds,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=3,
        check=True,
    ).stdout


@contextmanager
def _lab_identity():
    """One generated test identity held in anonymous memory for this fixture only."""
    with _x02_lab_verify._fd(_openssl("genpkey", "-algorithm", "ED25519")) as fd:
        path = f"/proc/self/fd/{fd}"
        pub = _openssl("pkey", "-in", path, "-pubout", "-outform", "DER", fds=(fd,))
        check(len(pub) == 44 and pub.startswith(bytes.fromhex("302a300506032b6570032100")))

        def sign(message):
            with _x02_lab_verify._fd(message) as body:
                return _openssl(
                    "pkeyutl",
                    "-sign",
                    "-inkey",
                    path,
                    "-rawin",
                    "-in",
                    f"/proc/self/fd/{body}",
                    fds=(fd, body),
                )

        yield pub[-32:].hex(), sign


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.server.requests += 1
        check(self.server.requests == 1 and self.path == "/v1/chat/completions")
        check(self.headers.get("Authorization") == "Bearer synthetic-t12-loopback")
        expected = build_request(MODEL, 256)
        check(int(self.headers["Content-Length"]) == len(expected))
        check(self.rfile.read(len(expected)) == expected)
        wire = _encode(
            {
                "id": "account-lab-a02",
                "model": MODEL,
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": _encode({"ref": REF, "method": "MOMENTUM"}).decode(),
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 200,
                    "prompt_cache_hit_tokens": 400,
                    "prompt_cache_miss_tokens": 600,
                    "total_tokens": 1201 if self.server.invalid_usage else 1200,
                },
            }
        )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(wire)))
        self.end_headers()
        self.wfile.write(wire)


def _tiers(root):
    with closing(
        sqlite3.connect((root / "state/authority.sqlite3").as_uri() + "?mode=ro", uri=True)
    ) as db:
        return db.execute(
            "SELECT limit_cents,reserved_cents,spent_cents FROM aqs_budget_accounts ORDER BY tier"
        ).fetchall()


def _prepare(root, server, keys):
    from poc.model_gateway.x02_preparation import inspect_host, prepare_readiness

    inbox = root / "inbox"
    owner = root / "config/owners" / OWNER
    for folder in (inbox, owner, root / "state"):
        folder.mkdir(parents=True, mode=0o700)
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"
    settings = RoleModelConfigService(
        owner / "models.sqlite3", LocalModelSecretStore(owner / ".secrets")
    )
    settings.update_role(
        "A02",
        provider="deepseek",
        model=MODEL,
        base_url=base,
        max_tokens=256,
        timeout_seconds=30,
        enabled=True,
        api_key="account-lab-synthetic-placeholder",
    )
    now = datetime.now(UTC)
    registry = {
        "schema": USER_SCHEMA,
        "account_id": OWNER,
        "source": SOURCE,
        "peer": "127.0.0.1",
        "model": MODEL,
        "base_url": base,
        "revision": 1,
        "limit_fen": 1,
        "timeout_seconds": 30,
        "valid_from": (now - timedelta(seconds=1)).isoformat(),
        "valid_until": (now + timedelta(minutes=5)).isoformat(),
        "keys": {role: pair[0] for role, pair in keys.items()},
        "rates": {"version": "synthetic-only", "hit": 2, "miss": 100, "output": 200},
    }
    (root / "registry.json").write_bytes(_encode(registry))
    preflight = inspect_host(lab_root=root, expected_owner=OWNER)
    check(preflight["configuration"] == "MATCH" and not preflight["authorized"])
    check(not any((root / "state").iterdir()) and server.requests == 0)
    plan = execute("init", lab_root=root)
    check(
        plan["registry"] == registry
        and plan["schema"] == USER_SCHEMA
        and plan["calls"] == 1
        and plan["retries"] == 0
        and plan["stop_after_attempt"] is True
        and plan["data"] == "SYNTHETIC"
        and plan["user_authorization"]["metering"] == "PROVIDER_USAGE"
        and plan["request"]["message_digest"] == digest(build_request(MODEL, 256))
    )

    def verify_parties(op, purpose, data, wrong, right):
        file = inbox / (purpose + ".json")
        message = b"AQS.T12.v1\0" + purpose.encode() + b"\0" + _encode(data)
        for signer in (wrong, right):
            sig = keys[signer][1](message)
            file.write_bytes(_encode({"payload": data, "signature": sig.hex()}))
            if signer == wrong:
                _denied(op, root)
                check(_tiers(root) == [(0, 0, 0)] * 4 and server.requests == 0)
        return execute(op, lab_root=root)

    pending = verify_parties("submit", "request", plan, "system", "requester")
    check(pending["plan_digest"] == digest(_encode(plan)) and pending["stop_fence"] == 0)
    check(execute("status", lab_root=root)["control"] == "STOPPED")
    # Synthetic check evidence is scoped to this specific loopback plan. No real issuer.
    observations = {
        item.value: {
            "approval_id": pending["approval_id"],
            "plan_digest": pending["plan_digest"],
            "observed_at": datetime.now(UTC).isoformat(),
            "passed": True,
            "check": item.value,
            "evidence": _encode([SOURCE, pending["plan_digest"], item.value]),
        }
        for item in RecoveryCheck
    }
    evidence = prepare_readiness(
        plan,
        pending,
        (inbox / "request.json").read_bytes(),
        observations,
        trusted_registry=registry,
    )
    ready = verify_parties("approve", "readiness", evidence, "requester", "system")
    check(ready["control"] == "RUNNING" and ready["phase"] == "READY" and server.requests == 0)
    return preflight["configuration"]


def _denied(command, root):
    try:
        execute(command, lab_root=root)
    except CallRejected:
        return
    raise ValueError("unexpected execution permission")


def exercise(root, keys, *, invalid_usage=False):
    from poc.model_gateway.x02_preparation import delivery_payload, verify_delivery

    check(offline() and set(keys) == {"requester", "system"} and not any(root.iterdir()))
    with TCPServer(("127.0.0.1", 0), Fixture) as server:
        server.invalid_usage = invalid_usage
        server.requests = 0
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            precheck = _prepare(root, server, keys)
            projected = []
            result = execute("execute", lab_root=root, usage_sink=projected.append)
            replay = execute("recover", lab_root=root, usage_sink=projected.append)
            check(result == replay and result["usage_sync"] == "RECORDED")
            event = account_usage(lab_root=root)
            body = delivery_payload(lab_root=root)
            sig = keys["system"][1](b"AQS.T12.v1\0usage\0" + _encode(body))
            receipt = _encode({"payload": body, "signature": sig.hex()})
            check(
                verify_delivery(receipt, owner=OWNER, system_key=keys["system"][0], source=SOURCE)
                == event
            )
            check(projected == [event, event] and event.owner == OWNER and event.source == SOURCE)
            _denied("execute", root)
            stopped = execute("status", lab_root=root)["control"]
            check(server.requests == 1 and stopped == "STOPPED")
            check(
                result["source"] == SOURCE
                and result["actual_minor"] is None
                and result["metering"] == "PROVIDER_USAGE"
            )
            if invalid_usage:
                check(result["state"] == "UNKNOWN" and _tiers(root) == [(1, 1, 0)] * 4)
                check(
                    event.input_tokens is event.output_tokens is event.estimated_micro_fen is None
                )
            else:
                check(result["state"] == "SETTLED" and _tiers(root) == [(1, 0, 1)] * 4)
                check(result["outcome"] == "VALID_ROLE" and result["budget_minor"] == 1)
                check(event.estimated_micro_fen == result["estimated_micro_fen"] == 100800)
                check(
                    (event.input_tokens, event.output_tokens, event.hit, event.miss)
                    == (1000, 200, 400, 600)
                )
            return {
                "source": event.source,
                "precheck": precheck,
                "delivery": "VERIFIED",
                "state": result["state"],
                "control": stopped,
                "retry": "BLOCKED",
                "wrong_user": "BLOCKED",
                "wrong_system": "BLOCKED",
                "loopback_requests": server.requests,
                "metering": result["metering"],
                "total_tokens": None if invalid_usage else event.input_tokens + event.output_tokens,
                "estimated_micro_fen": event.estimated_micro_fen,
                "actual_minor": result["actual_minor"],
                "recovery_equal": result == replay,
            }
        finally:
            server.shutdown()
            worker.join(timeout=2)


def _environment():
    check(_x02_lab_verify.enabled() and sys.flags.isolated and sys.dont_write_bytecode)
    check(os.getuid() == os.getgid() == 10001 and os.statvfs("/").f_flag & os.ST_RDONLY)
    check([name for _, name in socket.if_nameindex()] == ["lo"])
    check(len(Path("/proc/net/route").read_text().splitlines()) == 1)
    check(
        not any(
            Path(p).exists()
            for p in (
                "/data",
                "/etc/aqs-t12",
                "/run/aqs-t12",
                "/var/lib/aqs-t12",
                "/var/run/docker.sock",
            )
        )
    )
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    check(int(status["NoNewPrivs"]) == 1 and int(status["CapEff"], 16) == 0)
    check(
        any(
            l.split()[4] == "/tmp" and " - tmpfs " in l
            for l in Path("/proc/self/mountinfo").read_text().splitlines()
        )
    )
    cg = Path("/sys/fs/cgroup")
    limits = {
        k: (cg / k).read_text().strip()
        for k in ("memory.max", "memory.swap.max", "pids.max", "cpu.max")
    }
    check(
        (limits["memory.max"], limits["memory.swap.max"], limits["pids.max"])
        == ("201326592", "0", "24")
    )
    quota, period = map(int, limits["cpu.max"].split())
    check(quota * 2 == period)
    check(ROOT == Path("/opt/aqs"))
    manifest = json.loads((ROOT / "lab-manifest.json").read_text())
    files = {p.relative_to(ROOT).as_posix(): p for p in ROOT.rglob("*") if p.is_file()}
    check(files.keys() == manifest.keys() | {"lab-manifest.json"})
    for name, sha in manifest.items():
        path = files[name]
        check(
            path.resolve() == path and path.stat().st_uid == 0 and digest(path.read_bytes()) == sha
        )
    check(importlib.metadata.version("SQLAlchemy") == "2.1.9")
    check(importlib.metadata.version("typing_extensions") == "4.16.0")
    _denied("execute", None)
    return {
        "net": "lo",
        "limits": limits,
        "verified_files": len(manifest),
        "openssl": ssl.OPENSSL_VERSION,
        "manifest_sha256": hashlib.sha256((ROOT / "lab-manifest.json").read_bytes()).hexdigest(),
    }


def main():
    report = {"authorized": False, "fee_limit_minor": 0, "real": "NOT_RUN", "state": "WAIT_EXT"}
    stage = "environment"
    try:
        check(len(sys.argv) == 1)
        report.update(_environment())
        os.umask(0o077)
        for mode in ("valid", "bad_usage"):
            stage = mode
            with (
                tempfile.TemporaryDirectory(dir="/tmp") as tmp,
                _lab_identity() as user,
                _lab_identity() as system,
            ):
                report[mode] = exercise(
                    Path(tmp),
                    {"requester": user, "system": system},
                    invalid_usage=mode == "bad_usage",
                )
        report["result"] = "PASS"
        report["memory_peak"] = int(Path("/sys/fs/cgroup/memory.peak").read_text())
    except Exception as exc:  # noqa: BLE001 - never log evidence, identifiers, paths or key material
        report.update(result="BLOCKED", stage=stage, error=type(exc).__name__)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["result"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
