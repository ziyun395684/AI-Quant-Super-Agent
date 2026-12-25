"""Process-capable single-shot host. All signing keys, stores and meter facts are synthetic."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.model_gateway.call_gate import CallRejected, CallRequest
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import digest
from poc.security.recovery import RecoveryCheck

from . import test_flash_gateway as gateway
from . import test_x02_host

host_lab = gateway.host_lab
flash = gateway.flash


class Station:
    def __init__(self, flash, tmp_path):
        self.root = tmp_path / "host"
        self.inbox = self.root / "inbox"
        for part in ("inbox/meter", "state", "config"):
            (self.root / part).mkdir(parents=True)
        from poc.dashboard.model_config_service import build_model_config_service

        self.service = build_model_config_service(self.root / "config" / "model-config.sqlite3")
        self.test_key = secrets.token_hex(24)
        self.service.update_role("A02", **flash.config, api_key=self.test_key)
        self.keys = {
            k: Ed25519PrivateKey.generate() for k in ("requester", "approver", "auditor", "meter")
        }
        now = datetime.now(UTC)
        self.registry = {
            "source": "TEST_TRANSPORT",
            "model": gateway.MODEL,
            "base_url": flash.config["base_url"],
            "revision": 1,
            "peer": "127.0.0.1",
            "rates": asdict(gateway.RATES),
            "limit_fen": 95,
            "timeout_seconds": 30,
            "valid_from": (now - timedelta(seconds=3)).isoformat(),
            "valid_until": (now + timedelta(minutes=5)).isoformat(),
            "keys": {k: v.public_key().public_bytes_raw().hex() for k, v in self.keys.items()},
        }
        self.save()
        self.flash = flash

    def save(self):
        (self.root / "registry.json").write_bytes(_encode(self.registry))

    def sign(self, who, purpose, obj):
        signature = self.keys[who].sign(b"AQS.T12.v1\0" + purpose.encode() + b"\0" + _encode(obj))
        return _encode({"payload": obj, "signature": signature.hex()})

    def stage(self, who, purpose, obj):
        (self.inbox / (purpose + ".json")).write_bytes(self.sign(who, purpose, obj))

    def do(self, command):
        from poc.model_gateway.x02_station import execute

        return execute(command, lab_root=self.root)

    def cli(self, command, expected=0):
        done = subprocess.run(
            [sys.executable, "-B", "scripts/t12_host.py", command, "--lab-root", str(self.root)],
            capture_output=True,
            timeout=35,
            check=False,
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        assert done.returncode == expected, (done.stdout, done.stderr)
        assert not done.stderr and self.test_key.encode() not in done.stdout
        return json.loads(done.stdout)

    def submit(self):
        self.plan = self.do("init")
        self.stage("requester", "request", self.plan)
        self.pending = self.do("submit")
        self.audit = {
            "approval_id": self.pending["approval_id"],
            "plan_digest": digest(_encode(self.plan)),
            "observed_at": datetime.now(UTC).isoformat(),
            "stop_fence": 0,
            "valid_until": self.registry["valid_until"],
            "checks": {
                c.value: {"passed": True, "artifact_sha256": digest(c.value.encode())}
                for c in RecoveryCheck
            },
        }
        self.sign_approval()

    def sign_approval(self):
        self.stage("auditor", "readiness", self.audit)
        self.decision = {
            "approval_id": self.pending["approval_id"],
            "plan": self.plan,
            "audit_digest": digest(_encode(self.audit)),
        }
        self.stage("approver", "approve", self.decision)

    def approve(self):
        self.submit()
        result = self.do("approve")
        assert result["phase"] == "READY" and result["control"] == "RUNNING"
        req = {**self.plan["request"], "approval_id": self.pending["approval_id"]}
        req["expires_at"] = datetime.fromisoformat(req["expires_at"])
        req["scopes"] = tuple(tuple(v) for v in req["scopes"])
        self.flash.req = CallRequest(**req)


@pytest.fixture
def station(flash, tmp_path, monkeypatch):
    host = Station(flash, tmp_path)

    def receive(handler):
        from poc.model_gateway.x02_meter import bill_payload

        bearer = handler.headers.get("Authorization")
        gateway.receive(handler)
        flash.wire_auth = bearer
        if flash.fault != "lost":
            facts = bill_payload(flash.req, flash.bill)
            signer = "approver" if flash.fault == "wrong_signer" else "meter"
            target = host.inbox / "meter" / (flash.req.approval_id + ".json")
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(host.sign(signer, "meter", facts))
            tmp.replace(target)

    monkeypatch.setattr(test_x02_host.Receiver, "do_POST", receive)
    return host


def test_t12_process_executes_once_and_replays_after_exit(station):
    station.approve()
    result = station.cli("execute")
    assert result["state"] == "SETTLED" and result["actual_minor"] == 2
    assert result["outcome"] == "VALID_ROLE" and result["source"] == "TEST_TRANSPORT"
    assert station.cli("recover") == result
    station.cli("execute", 2)
    assert len(station.flash.requests) == 1
    assert station.flash.wire_auth == "Bearer synthetic-t12-loopback"
    assert station.do("status")["control"] != "RUNNING"
    assert station.do("audit")["matched"] is True


@pytest.mark.parametrize(
    "change", ["key", "cap", "endpoint", "revision", "model", "period", "profile"]
)
def test_invalid_registry(station, change):
    r = station.registry
    if change == "key":
        r["keys"]["approver"] = r["keys"]["requester"]
    elif change == "cap":
        r["limit_fen"] = 94
    elif change == "period":
        r["valid_until"] = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    else:
        r.update(
            {
                "endpoint": {"base_url": "https://api.deepseek.com/v1"},
                "revision": {"revision": 2},
                "model": {"model": "deepseek-v4-flash"},
                "profile": {"source": "CONTROLLED_HOST"},
            }[change]
        )
    station.save()
    with pytest.raises(CallRejected):
        station.do("init")
    assert not station.flash.requests


@pytest.mark.parametrize(
    "fault",
    ["missing", "late", "wrong_signer", "different_request", "wrong_approver", "wrong_fence"],
)
def test_approval_fails_closed(station, fault):
    station.submit()
    if fault == "missing":
        station.audit["checks"].pop("data_integrity")
    if fault == "late":
        station.audit["observed_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    if fault == "wrong_fence":
        station.audit["stop_fence"] = 1
    station.sign_approval()
    if fault == "wrong_signer":
        station.stage("approver", "readiness", station.audit)
    if fault == "different_request":
        station.decision["plan"]["request"]["max_output_tokens"] = 1
        station.stage("approver", "approve", station.decision)
    if fault == "wrong_approver":
        station.stage("requester", "approve", station.decision)
    with pytest.raises(CallRejected):
        station.do("approve")
    assert station.do("status")["control"] != "RUNNING"
    with pytest.raises(CallRejected):
        station.do("execute")
    assert not station.flash.requests


@pytest.mark.parametrize("fault", ["config", "policy", "stop", "before"])
def test_post_approval_drift_prevents_delivery(station, fault):
    if fault == "before":
        station.do("init")
    else:
        station.approve()
    if fault == "config":
        station.service.update_role("A02", **station.flash.config, api_key=secrets.token_hex(24))
    elif fault == "policy":
        station.registry["rates"]["hit"] += 1
        station.save()
    elif fault == "stop":
        station.stage("approver", "stop", {"run": station.plan["run"]})
        station.do("stop")
    with pytest.raises(CallRejected):
        station.do("execute")
    assert not station.flash.requests


@pytest.mark.parametrize("fault", ["wrong_signer", "model"])
def test_untrusted_result_fences_host(station, fault):
    station.approve()
    station.flash.fault = fault
    result = station.do("execute")
    assert result["state"] == "UNKNOWN" and result["actual_minor"] is None
    assert station.do("status")["control"] != "RUNNING"
    assert station.do("recover") == result
    assert len(station.flash.requests) == 1
