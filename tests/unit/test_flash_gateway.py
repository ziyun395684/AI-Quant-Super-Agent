"""T12 Flash uses the existing one-shot gate, a synthetic meter and a private local server."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT
from poc.model_gateway.x02_host import ProbeTarget
from poc.model_gateway.x02_protocol import REF, build_request, digest
from poc.security.approval import ApprovalBinding
from poc.security.paid_call import PaidCallRejected

from . import test_x02_host

host_lab = test_x02_host.lab

MODEL = "deepseek-flash"
# Synthetic fen per million tokens. The exaggerated values expose incorrect rounding.
RATES = FlashRates("test-2026-01", 1000, 40000, 50000)
BILL = 2  # ceil((40*1000 + 10*40000 + 20*50000) / 1_000_000)


def receive(handler):
    fixture = handler.server.lab
    body = handler.rfile.read(int(handler.headers["Content-Length"]))
    fixture.requests.append(
        (handler.path, handler.headers.get("Authorization") == "Bearer " + fixture.synthetic, body)
    )
    message = {
        "role": "assistant",
        "content": json.dumps({"ref": REF, "method": "MOMENTUM"}),
        "reasoning_content": None,
    }
    usage = {
        "prompt_tokens": 50,
        "completion_tokens": 20,
        "total_tokens": 70,
        "prompt_cache_hit_tokens": 40,
        "prompt_cache_miss_tokens": 10,
        "prompt_tokens_details": {"cached_tokens": 40},
        "completion_tokens_details": {"reasoning_tokens": 0},
    }
    answer = {
        "id": "fixture-call-2",
        "model": MODEL,
        "object": "chat.completion",
        "created": 42,
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        "usage": usage,
    }
    if fixture.fault == "content":
        message["content"] = "{}"
    elif fixture.fault == "thinking":
        message["reasoning_content"] = "unexpected"
    elif fixture.fault == "missing":
        usage.pop("prompt_cache_miss_tokens")
    elif fixture.fault == "model":
        answer["model"] = "deepseek-v4-flash"
    elif fixture.fault == "count":
        usage["prompt_cache_hit_tokens"] = 41
    wire = json.dumps(answer).encode()
    fixture.bill = {
        "intent": fixture.req.intent_key,
        "request_digest": digest(body),
        "response_digest": digest(wire),
        "service_id": "fixture-call-2",
        "input_tokens": 50,
        "output_tokens": 20,
        "actual_minor": BILL,
        "charge_basis": FLASH_BASIS,
        "cache_hit_tokens": 40,
        "cache_miss_tokens": 10,
        "price_version": RATES.version,
    }
    if fixture.fault == "version":
        fixture.bill["price_version"] = "other"
    elif fixture.fault == "charge":
        fixture.bill["actual_minor"] = 1
    elif fixture.fault == "split":
        fixture.bill.update(cache_hit_tokens=30, cache_miss_tokens=20)
    elif fixture.fault == "extra":
        fixture.bill["extra"] = True
    elif fixture.fault == "lost":
        fixture.bill = None
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(wire)))
    handler.end_headers()
    handler.wfile.write(wire)


@pytest.fixture
def flash(host_lab, monkeypatch):
    lab = host_lab
    monkeypatch.setattr(test_x02_host.Receiver, "do_POST", receive)
    lab.config.update(provider="deepseek", model=MODEL, max_tokens=1024, timeout_seconds=30)
    lab.service.update_role("A02", **lab.config, api_key=lab.synthetic)
    lab.reads = 0
    lab.fault = None
    return lab


def grant(flash, limit=100):
    host = flash.host
    flash.target = ProbeTarget.register_flash(
        flash.service, revision=2, peer="127.0.0.1", source="TEST_TRANSPORT", rates=RATES
    )
    flash.quote = flash.target.quote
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
        host.budget.configure(tier, key, limit)
    req = flash.target.prepare(
        actor="x02-actor",
        scopes=scopes,
        fence=host.control.snapshot().fencing_token,
        lease="offline-lease",
        expires_at=now + timedelta(seconds=30),
    )
    binding = ApprovalBinding(
        "model-call:" + req.authorization_digest,
        req.endpoint,
        req.permission_version,
        limit,
        req.expires_at,
    )
    approval = host.approvals.submit("agent", binding)
    host.approvals.decide(
        "admin", approval.approval_id, decision="APPROVED", evidence="synthetic only"
    )
    flash.req = replace(req, approval_id=approval.approval_id)
    return flash.probe()


@pytest.mark.parametrize("invalid", [True, False])
def test_v33_t12_flash_real_gate_single_delivery(flash, invalid):
    if invalid:
        flash.fault = "content"
    probe = grant(flash)
    assert flash.reads == flash.connects == 0
    assert flash.req.endpoint == FLASH_ENDPOINT and flash.req.max_output_tokens == 256
    result = probe.run(flash.req)
    assert result["state"] == "SETTLED" and result["source"] == "TEST_TRANSPORT"
    assert result["outcome"] == ("INVALID_ROLE" if invalid else "VALID_ROLE")
    assert result["actual_minor"] == BILL and result["price_version"] == RATES.version
    assert (result["cache_hit_tokens"], result["cache_miss_tokens"]) == (40, 10)
    assert flash.probe().run(flash.req, recover=True) == result
    assert flash.requests == [("/v1/chat/completions", True, build_request(MODEL, 256))]
    assert flash.reads == flash.connects == 1 and flash.synthetic not in json.dumps(result)
    for tier, key in flash.req.scopes:
        assert flash.host.budget.account(tier, key) == {
            "limit_cents": 100,
            "spent_cents": BILL,
            "reserved_cents": 0,
        }


@pytest.mark.parametrize(
    "fault",
    ["missing", "model", "thinking", "count", "version", "charge", "split", "extra", "lost"],
)
def test_v33_t12_flash_untrusted_receipt_stops(flash, fault):
    flash.fault = fault
    result = grant(flash).run(flash.req)
    assert result["state"] == "UNKNOWN" and result["actual_minor"] is None
    assert flash.host.control.snapshot().status != "RUNNING"
    assert flash.probe().run(flash.req, recover=True) == result and len(flash.requests) == 1
    for tier, key in flash.req.scopes:
        assert flash.host.budget.account(tier, key)["reserved_cents"] == 95


def test_v33_t12_flash_no_generic_fallback(flash):
    with pytest.raises(CallRejected):
        ProbeTarget.freeze(
            flash.service,
            revision=2,
            peer="127.0.0.1",
            endpoint=FLASH_ENDPOINT,
            basis=FLASH_BASIS,
            quote=RATES.quote(),
            source="TEST_TRANSPORT",
        )
    assert flash.reads == flash.connects == 0


def test_v33_t12_flash_every_rate_bound(flash):
    grant(flash)
    changed = replace(RATES, hit=1001)
    assert changed.quote() == RATES.quote()
    flash.target = replace(flash.target, flash_rates=changed)
    with pytest.raises(CallRejected):
        flash.probe().run(flash.req)
    assert flash.reads == flash.connects == 0


@pytest.mark.parametrize("limit", [0, 94])
def test_v33_t12_flash_worst_case_requires_budget(flash, limit):
    probe = grant(flash, limit)
    with pytest.raises((PaidCallRejected, CallRejected)):
        probe.run(flash.req)
    assert flash.reads == flash.connects == 0


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "custom"},
        {"model": "deepseek-chat"},
        {"base_url": "https://api.deepseek.com.example.invalid/v1"},
        {"base_url": "https://api.deepseek.com/v2"},
    ],
)
def test_v33_t12_flash_registration_must_match(flash, change):
    config = {**flash.config, "base_url": "https://api.deepseek.com/v1", **change}
    flash.service.update_role("A02", **config, api_key=flash.synthetic)
    flash.reads = 0
    with pytest.raises(CallRejected):
        ProbeTarget.register_flash(
            flash.service, revision=3, peer="8.8.8.8", source="CONTROLLED_HOST", rates=RATES
        )
    assert flash.reads == flash.connects == 0


def test_v33_t12_flash_no_live_channel_from_snapshot(flash):
    flash.config["base_url"] = "https://api.deepseek.com/v1"
    flash.service.update_role("A02", **flash.config, api_key=flash.synthetic)
    flash.reads = 0
    draft = ProbeTarget.register_flash(
        flash.service, revision=3, peer="8.8.8.8", source="CONTROLLED_HOST", rates=RATES
    )
    assert draft.model == MODEL and draft.base_url == flash.config["base_url"]
    assert draft.quote == RATES.quote() and draft.output_limit == 256
    assert flash.reads == flash.connects == 0
