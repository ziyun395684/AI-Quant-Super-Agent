"""T12 diagnostics on a synthetic, one-shot route. No real endpoint or account."""

import json
import os
import socket
import ssl
from contextlib import closing

import pytest

from poc.model_gateway import x02_channel as channel
from poc.model_gateway import x02_relay as child
from poc.model_gateway import x02_station as station
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.usage import UsageEvent
from poc.model_gateway.x02_preparation import delivery_payload
from poc.model_gateway.x02_protocol import REF, build_request, digest
from poc.model_gateway.x02_provider import DIAGNOSTICS, send_once
from poc.model_gateway.x02_registration import request_for
from scripts import t12_operator as op
from scripts import t12_relay as relay

from . import test_t12_relay as tls
from . import test_t12_unknown as unknown
from . import test_workspace_console as workspace
from . import test_x02_host
from . import test_x02_user_policy as policy

flash = policy.flash
host_lab = policy.host_lab
user_station = policy.user_station
prepared = unknown.prepared
site = unknown.site
workspace_site = workspace.site
stopped = unknown.stopped
native_account = pytest.mark.skipif(os.name != "nt", reason="Windows account binding and DPAPI")


@pytest.mark.parametrize(
    "failure,stage",
    [
        (401, "HTTP_AUTH"),
        (402, "HTTP_BUDGET"),
        (429, "HTTP_LIMIT"),
        (503, "HTTP_SERVICE"),
        (307, "HTTP_REDIRECT"),
        (422, "HTTP_REQUEST"),
        (418, "HTTP_OTHER"),
        ("model", "MODEL"),
        ("missing", "USAGE"),
        ("thinking", "COMPLETION"),
        ("connect", "CHANNEL"),
    ],
)
def test_unknown_has_only_bounded_diagnostic(user_station, monkeypatch, failure, stage):
    host = user_station
    host.approve()
    calls = []
    if type(failure) is int:

        def reject(handler):
            # Drain the synthetic POST before closing. On Windows, unread input
            # can reset the connection before the client sees the test status.
            size = int(handler.headers["Content-Length"])
            assert 0 < size <= 2048 and len(handler.rfile.read(size)) == size
            calls.append(1)
            handler.send_response(failure, "private-provider-text")
            handler.send_header("Content-Type", "text/plain")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        monkeypatch.setattr(test_x02_host.Receiver, "do_POST", reject)
    elif failure == "connect":

        def fail(*args):
            calls.append(1)
            raise OSError("private-provider-text")

        monkeypatch.setattr(station, "open_channel", fail)
    else:
        host.flash.fault = failure
    result = station.execute("execute", lab_root=host.root, diagnose=True)
    assert result["state"] == "UNKNOWN" and result["diagnostic"] == stage
    assert "private-provider-text" not in str(result)
    assert host.do("status")["control"] == "STOPPED"
    assert host.do("recover") == {k: v for k, v in result.items() if k != "diagnostic"}
    with pytest.raises(CallRejected):
        host.do("execute")
    assert len(host.flash.requests) + len(calls) == 1


@native_account
def test_stage_survives_relay_and_local_reconciliation(stopped):
    *_, saved, calls = stopped
    saved["response"]["diagnostic"] = "HTTP_AUTH"
    line = json.dumps(saved["response"]).encode() + b"\n"
    assert relay._result(line, 3, relay.LIVE, True)["diagnostic"] == "HTTP_AUTH"
    result = op._run("reconcile-unknown")
    assert result == op._run("result") and result["diagnostic"] == "HTTP_AUTH"
    assert result["state"] == "UNKNOWN" and result["retry"] is False
    assert "认证" in op._report(result)
    assert calls == ["status", "receipt", "usage"]


@native_account
@pytest.mark.parametrize("value", ["raw response", "a" * 96, None, {}, False, "HTTP_AUTH\n"])
def test_failure_text_cannot_cross_boundary(value, stopped):
    *_, saved, calls = stopped
    saved["response"]["diagnostic"] = value
    with pytest.raises(CallRejected):
        relay._result(json.dumps(saved["response"]).encode() + b"\n", 3, relay.LIVE, True)
    with pytest.raises(CallRejected):
        op._run("reconcile-unknown")
    assert "usage" not in calls


def test_old_receipt_does_not_infer_provider_or_cost():
    assert op._EXPLANATIONS.keys() == DIAGNOSTICS
    text = op._report(op._unknown_result())
    assert "未记录" in text and "未知" in text and "预留" in text
    assert "认证" not in text and "重发" in text
    assert "无" in op._report({"state": "NO_VERIFIED_RESULT", "retry": False})


@pytest.fixture
def settled_attempt(stopped, monkeypatch):
    args, access, _, _, control, usage, saved, calls = stopped
    rates = args["window"].rates
    usage.update(input_tokens=50, output_tokens=20, hit=40, miss=10)
    result = saved["response"]
    result.update(
        state="SETTLED",
        outcome="VALID_ROLE",
        service_id="synthetic-local",
        response_digest="a" * 64,
        price_version=rates.version,
        cache_hit_tokens=40,
        cache_miss_tokens=10,
        input_tokens=50,
        output_tokens=20,
        estimated_micro_fen=rates.micro_fen(40, 10, 20),
        budget_minor=1,
    )
    proof = result.copy()
    host = op._host

    def recover(action, vols):
        if action == "recover":
            assert calls[-2:] == ["status", "receipt"]
            calls.append("recover")
            return proof
        assert action in ("status", "receipt")
        return host(action, vols)

    monkeypatch.setattr(op, "_host", recover)
    return access, saved, calls, control, proof, usage


@native_account
def test_settled_marker_interruption_recovers_once(settled_attempt, monkeypatch):
    access, saved, calls, _, _, _ = settled_attempt
    with monkeypatch.context() as patch:

        def interrupt(*unused):
            raise OSError("marker unavailable")

        patch.setattr(op.ui, "private_write", interrupt)
        with pytest.raises(OSError):
            op._run("reconcile-settled")
    assert "result" not in saved
    with access.library.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0] == 1
    recovered = op._run("reconcile-settled")
    assert recovered["outcome"] == "VALID_ROLE" and recovered["retry"] is False
    assert "回复有效" in op._report(op._run("result"))
    with pytest.raises(CallRejected):
        op._run("reconcile-settled")
    with access.library.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0] == 1
    assert calls == ["status", "receipt", "recover", "usage"] * 2


@native_account
def test_settled_marker_cannot_replace_an_unknown_event(settled_attempt):
    access, saved, _, _, _, usage = settled_attempt
    prior = dict(
        usage,
        rates=FlashRates(**usage["rates"]),
        input_tokens=None,
        output_tokens=None,
        hit=None,
        miss=None,
    )
    assert access.library.record_usage(UsageEvent(**prior))
    with pytest.raises(ValueError, match="conflicting usage receipt"):
        op._run("reconcile-settled")
    assert "result" not in saved
    with access.library.transaction() as db:
        (row,) = db.execute("SELECT inputTokens, estimatedMicroFen FROM model_usage").fetchall()
        assert tuple(row) == (None, None)


@native_account
@pytest.mark.parametrize(
    "fault", ["outcome", "usage", "approval", "intent", "unknown", "hold", "profile"]
)
def test_no_settled_marker_without_matching_proof(settled_attempt, monkeypatch, fault):
    access, saved, calls, control, proof, usage = settled_attempt
    if fault == "outcome":
        proof["outcome"] = "INVALID_ROLE"
    elif fault == "usage":
        usage["input_tokens"] = None
    elif fault == "approval":
        control["approval_id"] = "0" * 32
    elif fault == "intent":
        proof["intent"] = saved["response"]["intent"] = "0" * 64
    elif fault == "unknown":
        saved["response"]["state"] = "UNKNOWN"
    elif fault == "hold":
        with access.library.transaction() as db:
            db.execute("UPDATE personal_model_holds SET fen=fen+1")
    else:
        monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    with pytest.raises(CallRejected):
        op._run("reconcile-settled")
    assert "result" not in saved and "usage" not in calls
    if fault != "outcome":
        assert "recover" not in calls
    with access.library.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0] == 0


def _tls_response(tmp_path, monkeypatch, body):
    """Use the real relay TLS client and a strictly in-memory provider."""

    def forbid(*args, **kwargs):
        pytest.fail("external network is forbidden")

    with monkeypatch.context() as patch:
        patch.setattr(socket.socket, "connect", forbid)
        patch.setattr(socket, "create_connection", forbid)
        patch.setattr(socket, "getaddrinfo", forbid)
        patch.setattr(channel, "_dial", forbid)
        patch.setattr(tls.base, "NAME", tls.HOST)
        server, pem = tls.base.fixture_cert(tmp_path)
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.load_verify_locations(cadata=pem)
        endpoint = tls.FakeEndpoint(server, False, body)

        def pipe(line, deadline):
            if line == tls.OPEN.rstrip(b"\n"):
                return tls.OK.rstrip(b"\n")
            if line == b"READ":
                return endpoint.recv(16384).hex().encode("ascii")
            assert line.startswith(b"TLS ")
            endpoint.sendall(bytes.fromhex(line[4:].decode("ascii")))

        patch.setattr(child, "_pipe", pipe)
        patch.setattr(child, "_environment", lambda profile: None)
        patch.setattr(channel, "_tls_context", lambda: client)
        patch.setenv("AQS_T12_RELAY", "STDIO_V1")
        patch.setenv("AQS_PROFILE", child.LIVE)
        patch.delenv("LAB_OFFLINE", raising=False)
        payload = build_request(tls.TARGET.model, tls.TARGET.output_limit)
        with closing(channel.open_channel(tls.TARGET, 2)) as conn:
            reply = send_once(
                conn, tls.TARGET.verify_channel(conn), payload, "synthetic-rehearsal-only", 1.5
            )
        assert endpoint.count == 1 and reply == body
        return payload, reply


@native_account
@pytest.mark.parametrize("valid", [True, False])
def test_loopback_to_receipt_and_workspace(tmp_path, monkeypatch, flash, workspace_site, valid):
    c, _, a, b, root = workspace_site
    host = policy.UserStation(flash, tmp_path, account_id=a["user"]["id"])
    host.registry.update(
        rates={"version": "fixture-only", "hit": 2, "miss": 100, "output": 400}, limit_fen=1
    )
    host.save()
    content = json.dumps({"ref": REF, "method": "MOMENTUM"}) if valid else "{}"
    body = json.dumps(
        {
            "id": "synthetic-response",
            "created": 42,
            "object": "chat.completion",
            "model": tls.TARGET.model,
            "system_fingerprint": "synthetic",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "logprobs": None,
                    "message": {"role": "assistant", "content": content},
                }
            ],
            "usage": {
                "prompt_tokens": 50,
                "completion_tokens": 20,
                "total_tokens": 70,
                "prompt_cache_hit_tokens": 40,
                "prompt_cache_miss_tokens": 10,
                "prompt_tokens_details": {"cached_tokens": 40},
            },
        }
    ).encode()
    payload, reply = _tls_response(tmp_path, monkeypatch, body)
    calls = []

    def respond(handler):
        calls.append(handler.rfile.read(int(handler.headers["Content-Length"])))
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(reply)))
        handler.end_headers()
        handler.wfile.write(reply)

    monkeypatch.setattr(test_x02_host.Receiver, "do_POST", respond)
    host.approve()
    result = station.execute("execute", lab_root=host.root, diagnose=True)
    assert calls == [payload]
    assert result["state"] == "SETTLED" and "diagnostic" not in result
    assert result["outcome"] == ("VALID_ROLE" if valid else "INVALID_ROLE")
    assert result["response_digest"] == digest(reply)
    assert result["intent"] == request_for(host.plan).intent_key
    assert host.cli("recover") == result

    def read(action, vols):
        if action == "status":
            return host.do("status")
        assert action == "receipt"
        return delivery_payload(lab_root=host.root)

    def sign(action, vols, anchor, data):
        assert action == "usage"
        return host.sign("system", action, data).hex()

    monkeypatch.setattr(op, "_host", read)
    monkeypatch.setattr(op, "_worker", sign)
    monkeypatch.setattr(op, "_read_home", lambda: root)
    folder = root.parent / "t12-host2-execution-261225"
    folder.mkdir()
    reg = {"system": host.registry["keys"]["system"], "anchor": {}}
    output = op._archive(root, folder, reg, {}, host.plan, result)
    assert output["control"] == "STOPPED" and output["retry"] is False
    report = op._report(op._run("result"))
    assert ("回复有效" if valid else "未通过") in report
    assert "50 Token" in report and "20 Token" in report
    path = workspace.ROOT + "/usage"
    (row,) = workspace.action(c, "GET", path, a["token"]).json()["rows"]
    assert row["calls"] == 1 and row["totalTokens"] == 70
    assert row["estimatedCny"] == "0.00009080" and row["source"] == "TEST_TRANSPORT"
    assert workspace.action(c, "GET", path, b["token"]).json() == {"rows": []}
    assert calls == [payload]
