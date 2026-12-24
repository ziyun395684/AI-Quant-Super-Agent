"""No credentials or live transport. Exercise the enrollment to execution boundary."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.x02_execution_review import (
    ReviewWindow,
    candidate,
    review_frozen,
    single_cost,
)
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.model_gateway.x02_rebinding import installation_payload
from poc.model_gateway.x02_registration import Layout, make_plan

from . import test_t12_rebinding

installed = test_t12_rebinding.installed


@pytest.fixture
def window():
    now = datetime.now(UTC)
    return ReviewWindow(
        now - timedelta(seconds=10),
        now + timedelta(hours=7),
        now + timedelta(minutes=12),
        500,
        FlashRates("fixture-peak", 4, 200, 800),
    )


def build(installed, window, **kw):
    h, pins, _, _ = installed
    args = {
        "identity": h.r["keys"],
        "owner": h.r["account_id"],
        "current_origin": lambda: h.origin,
        "remaining_fen": 2,
        "peer": h.r["peer"],
    }
    return candidate(pins, window, **{**args, **kw})


def test_existing_installation_to_reviewed_frozen_request(installed, window):
    h, pins, record, _ = installed
    r = build(installed, window)
    today = datetime.fromisoformat(r["valid_from"])
    midnight = today.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    assert r["limit_fen"] == 1 and r["valid_until"] == min(window.tariff_end, midnight).isoformat()
    assert single_cost(window, 256, 1) == (614400, 1)
    proof = installation_payload(h.root, pins, record, r, current_origin=lambda: h.origin)
    assert proof["calls"] == 0
    signed = h.sign("system", "installed", proof)
    service = Layout(h.root, h.root, h.root, h.root, False).service(r)
    target = ProbeTarget.register_flash(
        service,
        revision=1,
        peer=r["peer"],
        source=r["source"],
        rates=window.rates,
        basis=USAGE_BASIS,
    )
    plan = make_plan(SimpleNamespace(read_registry=lambda: r, target=lambda _: target))

    def review(**kw):
        return review_frozen(
            {**plan, **kw},
            registry=r,
            installation=signed,
            window=window,
            current_origin=lambda: h.origin,
            remaining_fen=1,
        )

    report = review()
    assert report["role"] == "A02" and report["limit_fen"] == 1
    assert report["authorized"] is False and report["calls_sent"] == 0
    assert not any(s in str(report) for s in (r["account_id"], r["peer"], proof["generation"]))
    for patch in (
        {"calls": 2},
        {"retries": 1},
        {"data": "MARKET"},
        {"stop_after_attempt": False},
        {"generation_binding": "f" * 64},
        {"request": {**plan["request"], "message_digest": "a" * 64}},
        {"registry": {**r, "limit_fen": 2}},
    ):
        with pytest.raises(CallRejected):
            review(**patch)
    with pytest.raises(CallRejected):
        review_frozen(
            plan,
            registry=r,
            installation=bytes.fromhex(record["installed"]),
            window=window,
            current_origin=lambda: h.origin,
            remaining_fen=1,
        )
    with pytest.raises(CallRejected):
        review_frozen(
            plan,
            registry=r,
            installation=signed,
            window=replace(window, rates=FlashRates("new-version", 4, 200, 800)),
            current_origin=lambda: h.origin,
            remaining_fen=1,
        )


@pytest.mark.parametrize(
    "field,bad",
    [
        ("remaining_fen", 0),
        ("remaining_fen", True),
        ("remaining_fen", None),
        ("owner", "b" * 32),
        ("peer", "127.0.0.1"),
        ("peer", "0.0.0.0"),
        ("peer", "1.2.3.4:443"),
        ("peer", "::1"),
        ("current_origin", lambda: None),
        ("identity", {}),
    ],
)
def test_reject_bad_context(installed, window, field, bad):
    with pytest.raises(CallRejected):
        build(installed, window, **{field: bad})


def test_separate_signers_and_unchanged_window(installed, window):
    h, pins, _, _ = installed
    for identity in (
        pins["keys"],
        {**h.r["keys"], "system": pins["keys"]["requester"]},
        {**h.r["keys"], "meter": "1" * 64},
    ):
        with pytest.raises(CallRejected):
            build(installed, window, identity=identity)
    now = datetime.now(UTC)
    for patch in (
        {"ceiling_fen": 0},
        {"ceiling_fen": True},
        {"starts": now + timedelta(minutes=1)},
        {"deadline": now - timedelta(seconds=1)},
        {"tariff_end": now},
        {"tariff_end": now.replace(tzinfo=None)},
        {"deadline": now + timedelta(seconds=5)},
    ):
        with pytest.raises(CallRejected):
            build(installed, replace(window, **patch))
    r = build(installed, replace(window, tariff_end=window.deadline))
    assert (
        datetime.fromisoformat(r["valid_until"]) - datetime.fromisoformat(r["valid_from"])
    ).total_seconds() <= 1800
    r["custody"]["max_output_tokens"] = 99
    assert pins["custody"]["max_output_tokens"] == 256
    r["keys"]["requester"] = "a" * 64
    assert h.r["keys"]["requester"] != "a" * 64
