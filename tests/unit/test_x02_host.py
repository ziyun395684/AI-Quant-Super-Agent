"""End-to-end saved-credential test using an owned, single local fixture socket."""

from __future__ import annotations

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from poc.dashboard.model_config_service import build_model_config_service
from poc.model_gateway.call_gate import CallPolicy, CallRejected, PriceQuote
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_offline import OfflineA02
from poc.model_gateway.x02_protocol import REF, digest
from poc.security.approval import ApprovalBinding
from poc.security.control import SafetyControlError


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        lab = self.server.lab
        data = self.rfile.read(int(self.headers["Content-Length"]))
        lab.requests.append(
            (
                self.path,
                self.headers.get("Authorization") == "Bearer " + lab.synthetic,
                digest(data),
            )
        )
        text = _encode({"method": "BAD" if lab.invalid else "MOMENTUM", "ref": REF}).decode()
        wire = _encode(
            {
                "id": "test-reply-A02",
                "object": "chat.completion",
                "model": "demo-v7",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": text},
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 12, "total_tokens": 62},
            }
        )
        lab.bill = {
            "intent": lab.req.intent_key,
            "request_digest": digest(data),
            "response_digest": digest(wire),
            "service_id": "test-reply-A02",
            "input_tokens": 50,
            "output_tokens": 12,
            "actual_minor": lab.amount,
            "charge_basis": "FIXTURE_V1",
        }
        self.send_response(lab.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(wire)))
        self.end_headers()
        self.wfile.write(wire)


class Lab:
    synthetic = "only-a-fixture-value"
    invalid = False
    amount = 0
    status = 200
    enabled = True
    bill = None
    connects = 0
    reads = 0

    def policy(self, conn, req):
        return CallPolicy(
            self.req.authorization_digest, self.quote, self.enabled, self.req.lease, 1, 2304
        )

    def connect(self, timeout):
        self.connects += 1
        channel = HTTPConnection(*self.server.server_address, timeout=timeout)
        channel.connect()
        return channel

    def approved(self, price=0, limit=0):
        from poc.model_gateway.x02_host import ProbeTarget

        authority = self.host
        self.quote = PriceQuote("fixture-price", price, price, 0)
        now = datetime.now(UTC)
        scopes = tuple(
            sorted(
                {
                    "global_daily": now.date().isoformat(),
                    "global_monthly": now.strftime("%Y-%m"),
                    "project": "x02",
                    "task": "x02-single",
                }.items()
            )
        )
        for tier, key in scopes:
            authority.budget.configure(tier, key, limit)
        self.target = ProbeTarget.freeze(
            self.service,
            revision=1,
            peer="127.0.0.1",
            endpoint="test-registry",
            basis="FIXTURE_V1",
            quote=self.quote,
            source="TEST_TRANSPORT",
        )
        draft = self.target.prepare(
            actor="x02-actor",
            scopes=scopes,
            fence=authority.control.snapshot().fencing_token,
            lease="test-lease",
            expires_at=now + timedelta(seconds=30),
        )
        binding = ApprovalBinding(
            "model-call:" + draft.authorization_digest,
            draft.endpoint,
            draft.permission_version,
            limit,
            draft.expires_at,
        )
        approval = authority.approvals.submit("agent", binding)
        authority.approvals.decide(
            "admin", approval.approval_id, decision="APPROVED", evidence="fixture only"
        )
        self.req = replace(draft, approval_id=approval.approval_id)
        return self.probe()

    def probe(self):
        from poc.model_gateway.x02_host import ConfiguredProbe

        return ConfiguredProbe(
            self.service,
            self.target,
            self.host.control,
            self.host.approvals,
            self.host.budget,
            policy=self.policy,
            channel=self.connect,
            meter=lambda request: self.bill,
            stop=self.host.stop,
        )


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    fixture = Lab()
    fixture.requests = []
    with (
        HTTPServer(("127.0.0.1", 0), Receiver) as server,
        OfflineA02(tmp_path / "authority") as host,
    ):
        fixture.host = host
        fixture.service = build_model_config_service(tmp_path / "cfg.db")
        fixture.server = server
        server.lab = fixture
        fixture.config = {
            "provider": "custom",
            "base_url": f"http://127.0.0.1:{server.server_port}/v1",
            "model": "demo-v7",
            "enabled": True,
            "max_tokens": 128,
            "timeout_seconds": 2.0,
        }
        fixture.service.update_role("A02", **fixture.config, api_key=fixture.synthetic)
        get = fixture.service.secrets.get

        def check(ref):
            fixture.reads += 1
            return get(ref)

        monkeypatch.setattr(fixture.service.secrets, "get", check)
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            yield fixture
        finally:
            server.shutdown()
            worker.join(2)


@pytest.mark.parametrize("price,amount", [(0, 0), (1000, 1)])
def test_v33_t12_saved_key_only_after_permit(lab, price, amount):
    lab.amount = amount
    probe = lab.approved(price, 10 if price else 0)
    assert lab.connects == lab.reads == 0
    result = probe.run(lab.req)
    assert result["state"] == "SETTLED" and result["outcome"] == "VALID_ROLE"
    assert result["source"] == "TEST_TRANSPORT" and result["actual_minor"] == amount
    assert result["service_id"] == "test-reply-A02" and result["input_tokens"] == 50
    assert result["output_tokens"] == 12 and result["revision"] == 1
    assert lab.probe().run(lab.req) == result
    assert lab.requests == [("/v1/chat/completions", True, lab.req.message_digest)]
    assert lab.connects == lab.reads == 1
    assert lab.synthetic not in json.dumps(result) + json.dumps(lab.service.list_audits())
    for tier, key in lab.req.scopes:
        assert lab.host.budget.account(tier, key)["spent_cents"] == amount


@pytest.mark.parametrize(
    "field,value",
    [
        ("model", "unknown"),
        ("approval_id", None),
        ("actor", "other"),
        ("role", "A01"),
        ("permission_version", "unbound"),
        ("attempt", 2),
        ("endpoint", "another"),
        ("lease", "expired"),
    ],
)
def test_v33_t12_host_rejects_unbound(lab, field, value):
    probe = lab.approved()
    with pytest.raises((CallRejected, ValueError)):
        probe.run(replace(lab.req, **{field: value}))
    assert not lab.requests and lab.reads == lab.connects == 0


@pytest.mark.parametrize("cause", ["stop", "revoked", "changed", "rotated", "expired"])
def test_v33_t12_host_recheck(lab, cause, monkeypatch):
    probe = lab.approved()
    if cause == "stop":
        lab.host.stop()
    if cause == "revoked":
        lab.enabled = False
    if cause == "changed":
        lab.service.update_role("A02", **{**lab.config, "model": "demo-v8"})
        lab.reads = 0
    if cause == "rotated":
        lab.service.secrets.put("role-model-A02", "other-fixture-value")
    if cause == "expired":
        monkeypatch.setattr(probe.gate, "clock", lambda: lab.req.expires_at)
    with pytest.raises((CallRejected, SafetyControlError, ValueError)):
        probe.run(lab.req)
    assert not lab.requests and lab.reads == lab.connects == 0


@pytest.mark.parametrize(
    "case", ["no-bill", "wrong-basis", "over-charge", "redirect", "unexpected-id"]
)
def test_v33_t12_host_unknown_does_not_resend(lab, case):
    probe = lab.approved()
    if case == "redirect":
        lab.status = 302
    if case == "no-bill":
        probe.meter = lambda _: None
    if case == "wrong-basis":
        probe.meter = lambda _: {**lab.bill, "charge_basis": "OTHER"}
    if case == "over-charge":
        lab.amount = 1
    if case == "unexpected-id":
        probe.meter = lambda _: {**lab.bill, "service_id": "mismatch"}
    result = probe.run(lab.req)
    assert result["state"] == "UNKNOWN" and result["actual_minor"] is None
    assert lab.host.control.snapshot().status != "RUNNING"
    assert lab.probe().run(lab.req) == result
    assert lab.connects == len(lab.requests) == 1


def test_v33_t12_host_no_repair_on_invalid_role(lab):
    lab.invalid = True
    lab.amount = 1
    result = lab.approved(1000, 10).run(lab.req)
    assert result["outcome"] == "INVALID_ROLE" and result["state"] == "SETTLED"
    assert result["actual_minor"] == 1 and len(lab.requests) == 1


def test_v33_t12_concurrent_single_send(lab):
    probe = lab.approved()
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(probe.run, [lab.req] * 3))
    assert len(lab.requests) == lab.connects == lab.reads == 1
    assert any(r["outcome"] == "VALID_ROLE" for r in results)


@pytest.mark.parametrize("change", ["stop", "revoke", "stale", "other_channel", "expiry"])
def test_v33_t12_recheck_after_channel_open(lab, change):
    probe = lab.approved()

    def race(timeout):
        connection = lab.connect(timeout)
        if change == "stop":
            lab.host.stop()
        elif change == "revoke":
            lab.enabled = False
        elif change == "stale":
            lab.service.secrets.put("role-model-A02", "rotated-fixture-value")
        elif change == "expiry":
            probe.gate.clock = lambda: lab.req.expires_at
        else:
            connection.host = "different.invalid"
        return connection

    probe.channel = race
    assert probe.run(lab.req)["state"] == "UNKNOWN"
    assert lab.reads == 0 and not lab.requests
    assert lab.host.control.snapshot().status != "RUNNING"


@pytest.mark.parametrize("phase", ["reserve", "dispatch", "ack", "settled"])
def test_v33_t12_host_recover_once(lab, phase, monkeypatch):
    from poc.model_gateway.x02_protocol import build_request

    probe = lab.approved(1000, 10)
    lab.amount = 1
    req = lab.req
    if phase == "reserve":
        probe.gate.reserve(req, build_request(req.model, req.max_output_tokens))
    elif phase == "settled":
        probe.run(req)
    else:

        def crash(*args):
            raise RuntimeError("fixture crash")

        monkeypatch.setattr(
            probe.gate, "_accept_receipt" if phase == "dispatch" else "_settle", crash
        )
        with pytest.raises(RuntimeError, match="fixture crash"):
            probe.run(req)
    count = len(lab.requests)
    result = lab.probe().run(req, recover=True)
    assert result["state"] == {"reserve": "CANCELLED", "dispatch": "UNKNOWN"}.get(phase, "SETTLED")
    assert lab.probe().run(req) == result
    assert len(lab.requests) == count == int(phase != "reserve")
    for tier, key in req.scopes:
        acc = lab.host.budget.account(tier, key)
        assert acc["spent_cents"] == int(phase in ("ack", "settled"))
        assert acc["reserved_cents"] == (3 if phase == "dispatch" else 0)


def test_v33_t12_reject_changed_proof(lab):
    probe = lab.approved()
    probe.run(lab.req)
    with lab.host.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE x02_provider_receipts SET service_id='different-id'")
    with pytest.raises(CallRejected):
        lab.probe().run(lab.req)
    assert len(lab.requests) == 1


def test_v33_t12_test_source_refuses_wrong_profile(lab, monkeypatch):
    probe = lab.approved()
    monkeypatch.delenv("LAB_OFFLINE")
    with pytest.raises(CallRejected):
        probe.run(lab.req)
    assert not lab.requests and lab.reads == lab.connects == 0


def test_v33_t12_requires_receipt_before_success(lab):
    probe = lab.approved()
    with lab.host.engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER lose_send BEFORE INSERT ON aqs_model_call_events "
            "WHEN NEW.state='X02_SEND' BEGIN SELECT RAISE(IGNORE); END"
        )
    assert probe.run(lab.req)["state"] == "UNKNOWN"
    assert not lab.requests and lab.reads == lab.connects == 0


@pytest.mark.parametrize("damage", ["X02_SEND", "SETTLED", "ACKNOWLEDGED", "reservation", "ledger"])
def test_v33_t12_recover_checks_proof_and_charges(lab, damage):
    lab.amount = 1
    probe = lab.approved(1000, 10)
    probe.run(lab.req)
    with lab.host.engine.begin() as conn:
        if damage == "reservation":
            changed = conn.exec_driver_sql("UPDATE aqs_budget_reservations SET settled_cents=2")
        elif damage == "ledger":
            changed = conn.exec_driver_sql(
                "UPDATE aqs_budget_ledger SET amount_cents=2 WHERE tier='task' AND action='SETTLE'"
            )
        else:
            changed = conn.exec_driver_sql(
                "UPDATE aqs_model_call_events SET reason='missing' WHERE state=?", (damage,)
            )
        assert changed.rowcount == 1
    with pytest.raises(CallRejected):
        lab.probe().run(lab.req, recover=True)
    assert len(lab.requests) == 1


def test_v33_t12_mid_rotation_snapshot_not_usable(lab, monkeypatch):
    from poc.model_gateway.role_model_config import ModelConfigRejected
    from poc.model_gateway.x02_host import ProbeTarget

    probe = lab.approved()
    put = lab.service.secrets.put

    def rotate(*args):
        hint = put(*args)
        with pytest.raises((ModelConfigRejected, CallRejected)):
            ProbeTarget.freeze(
                lab.service,
                revision=1,
                peer="127.0.0.1",
                endpoint="test-registry",
                basis="FIXTURE_V1",
                quote=lab.quote,
                source="TEST_TRANSPORT",
            )
        return hint

    monkeypatch.setattr(lab.service.secrets, "put", rotate)
    lab.service.update_role(
        "A02",
        **{**lab.config, "base_url": "http://127.0.0.1:1/other"},
        api_key=secrets.token_hex(24),
    )
    with pytest.raises(CallRejected):
        probe.run(lab.req)
    assert not lab.requests


def test_v33_t12_legacy_version_and_failed_save(lab):
    import sqlite3
    from contextlib import closing

    from poc.model_gateway.connection_check import saved_role
    from poc.model_gateway.role_model_config import ModelConfigRejected

    svc = lab.service
    before = svc.get_role("A02")
    with closing(sqlite3.connect(svc.database)) as db, db:
        db.execute("ALTER TABLE role_model_key_versions RENAME TO old_fixture_versions")
        db.execute(
            "CREATE TRIGGER reject_update BEFORE UPDATE ON role_model_configs "
            "BEGIN SELECT RAISE(ABORT,'simulated failure'); END"
        )
    assert saved_role(svc, "A02", 1) == before
    with pytest.raises(ModelConfigRejected):
        svc.update_role("A02", **lab.config, api_key=secrets.token_hex(24))
    assert saved_role(svc, "A02", 1) == before
    assert svc.secrets.get("role-model-A02") == lab.synthetic
    assert not lab.requests
