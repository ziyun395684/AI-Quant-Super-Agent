"""Independent meter checks with disposable Ed25519 identities and synthetic bills only."""

import os
import stat
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.model_gateway.call_gate import CallRejected, CallRequest
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_meter import SignedMeter, bill_payload
from poc.model_gateway.x02_protocol import INPUT_BYTES, build_request, digest

RATES = FlashRates("synthetic-v1", 1000, 40000, 50000)
MODEL = "deepseek-flash"


def envelope(key, payload, purpose=b"meter"):
    signature = key.sign(b"AQS.T12.v1\0" + purpose + b"\0" + _encode(payload))
    return _encode({"payload": payload, "signature": signature.hex()})


@pytest.fixture
def request_a02():
    return CallRequest(
        "x02",
        "1",
        "single",
        "A02",
        1,
        "op",
        FLASH_ENDPOINT,
        MODEL,
        "A02_SYNTHETIC_CONNECTION",
        digest(build_request(MODEL, 256)),
        (
            ("global_daily", "day"),
            ("global_monthly", "month"),
            ("project", "x02"),
            ("task", "probe"),
        ),
        "a" * 64,
        RATES.version,
        3,
        "lease",
        datetime.now(UTC) + timedelta(seconds=30),
        "b" * 32,
        INPUT_BYTES,
        256,
    )


@pytest.fixture
def facts(request_a02):
    return {
        "intent": request_a02.intent_key,
        "request_digest": request_a02.message_digest,
        "response_digest": digest(b"synthetic reply"),
        "service_id": "independent-1",
        "input_tokens": 50,
        "output_tokens": 20,
        "actual_minor": 2,
        "charge_basis": FLASH_BASIS,
        "cache_hit_tokens": 40,
        "cache_miss_tokens": 10,
        "price_version": RATES.version,
    }


@pytest.fixture
def issuer():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def inbox(tmp_path):
    directory = tmp_path / "inbox"
    directory.mkdir()
    return directory


@pytest.fixture
def meter(inbox, issuer):
    return SignedMeter(inbox, issuer.public_key().public_bytes_raw().hex(), RATES, timeout=1)


@pytest.fixture
def slot(inbox, request_a02):
    return inbox / f"{request_a02.approval_id}.json"


def test_v33_t12_meter_independent_evidence_is_readonly(request_a02, meter, issuer, facts, slot):
    data = envelope(issuer, bill_payload(request_a02, facts))
    slot.write_bytes(data)
    before = slot.stat().st_mtime_ns
    returned = meter(request_a02)
    assert returned == facts
    returned["actual_minor"] = 0
    assert meter.audit(request_a02) == facts
    assert slot.stat().st_mtime_ns == before and slot.read_bytes() == data
    assert list(slot.parent.iterdir()) == [slot]


@pytest.mark.parametrize(
    "change",
    [
        {"actor": "other"},
        {"approval_id": "f" * 32},
        {"lease": "reissued"},
        {"fence": 4},
        {"permission_version": "c" * 64},
        {"max_input_tokens": 256},
        {"approval_id": None},
        {"purpose": "another-call"},
        {"stage": "another"},
        {"price_version": "revoked"},
        {"model": "deepseek-v4-flash"},
        {"endpoint": "other"},
        {"attempt": 2},
    ],
)
def test_v33_t12_meter_nontransferable_authority(change, request_a02, meter, issuer, facts, slot):
    raw = envelope(issuer, bill_payload(request_a02, facts))
    other = replace(request_a02, **change)
    (slot.parent / f"{other.approval_id}.json").write_bytes(raw)
    with pytest.raises(CallRejected):
        meter.audit(other)


@pytest.mark.parametrize(
    "change",
    [
        {"intent": "f" * 64},
        {"request_digest": "e" * 64},
        {"response_digest": "bad"},
        {"service_id": "unexpected private detail"},
        {"service_id": "x" * 97},
        {"price_version": "another"},
        {"charge_basis": "FREE"},
        {"actual_minor": 3},
        {"output_tokens": -1},
        {"input_tokens": 51},
        {"output_tokens": True},
        {"cache_hit_tokens": 40.0},
        {"actual_minor": 2.0},
        {"actual_minor": False},
        {"cache_miss_tokens": 11},
        {"cache_miss_tokens": -5, "cache_hit_tokens": 55},
        {"input_tokens": 2100, "cache_hit_tokens": 2090, "actual_minor": 4},
        {"output_tokens": 257, "actual_minor": 14},
        {"extra": "unexpected private detail"},
    ],
)
def test_v33_t12_meter_signed_invalid_bills_refused(
    change, request_a02, meter, issuer, facts, slot
):
    payload = bill_payload(request_a02, facts)
    payload["facts"].update(change)
    slot.write_bytes(envelope(issuer, payload))
    with pytest.raises(CallRejected) as exc:
        meter(request_a02)
    assert "private" not in str(exc.value) and str(slot) not in str(exc.value)


@pytest.mark.parametrize(
    "fault",
    [
        "role",
        "bare",
        "half",
        "other-key",
        "change",
        "short",
        "empty",
        "oversize",
        "extra",
        "duplicate",
        "expiry",
        "missing-field",
        "legacy",
    ],
)
def test_v33_t12_meter_requires_one_authenticated_statement(
    fault, request_a02, meter, issuer, facts, slot
):
    payload = bill_payload(request_a02, facts)
    raw = envelope(issuer, payload)
    if fault == "role":
        raw = envelope(issuer, payload, b"approve")
    elif fault == "bare":
        raw = _encode(facts)
    elif fault == "half":
        raw = raw[: len(raw) // 2]
    elif fault == "other-key":
        raw = envelope(Ed25519PrivateKey.generate(), payload)
    elif fault == "change":
        raw = raw.replace(b"independent-1", b"independent-2")
    elif fault == "short":
        raw = b"null"
    elif fault == "empty":
        raw = b""
    elif fault == "oversize":
        raw += b" " * 65536
    elif fault == "extra":
        raw = envelope(issuer, {**payload, "extra": "not allowed"})
    elif fault == "duplicate":
        raw = raw.replace(b'"input_tokens":50', b'"input_tokens":50,"input_tokens":50')
    elif fault == "expiry":
        altered = replace(request_a02, expires_at=request_a02.expires_at + timedelta(seconds=1))
        raw = envelope(issuer, bill_payload(altered, facts))
    elif fault == "missing-field":
        payload["facts"].pop("cache_hit_tokens")
        raw = envelope(issuer, payload)
    elif fault == "legacy":
        raw = _encode({"payload": payload, "signature": "00" * 64})
    slot.write_bytes(raw)
    with pytest.raises(CallRejected):
        meter(request_a02)


def test_v33_t12_meter_no_automatic_release_on_late_evidence(
    request_a02, meter, issuer, facts, slot
):
    expired = replace(request_a02, expires_at=datetime.now(UTC) - timedelta(seconds=2))
    slot.write_bytes(envelope(issuer, bill_payload(expired, facts)))
    with pytest.raises(CallRejected):
        meter(expired)
    assert meter.audit(expired) == facts


def test_v33_t12_meter_no_cross_slot_fallback(inbox, issuer, request_a02, facts, monkeypatch):
    import poc.model_gateway.x02_meter as x02

    wrong = inbox / "pending.json"
    wrong.write_bytes(envelope(issuer, bill_payload(request_a02, facts)))
    meter = SignedMeter(inbox, issuer.public_key().public_bytes_raw().hex(), RATES, timeout=0.08)
    elapsed = [0.0]
    monkeypatch.setattr(x02.time, "monotonic", lambda: elapsed[0])

    def advance(seconds):
        assert 0 < seconds <= 0.08
        elapsed[0] += seconds
        assert elapsed[0] < 0.1

    monkeypatch.setattr(x02.time, "sleep", advance)
    with pytest.raises(CallRejected):
        meter(request_a02)
    assert elapsed[0] == pytest.approx(0.08)


def test_v33_t12_meter_bounded_wait_for_atomic_publish(
    request_a02, meter, issuer, facts, slot, monkeypatch
):
    import poc.model_gateway.x02_meter as x02

    staged = slot.with_suffix(".incoming")
    staged.write_bytes(envelope(issuer, bill_payload(request_a02, facts)))
    monkeypatch.setattr(x02.time, "sleep", lambda _: staged.rename(slot))
    assert meter(request_a02) == facts


@pytest.mark.parametrize("timeout", [True, 0, -1, 31, float("nan"), float("inf"), None])
def test_v33_t12_meter_reject_invalid_timeout(timeout, issuer, inbox):
    with pytest.raises(CallRejected):
        SignedMeter(inbox, issuer.public_key().public_bytes_raw().hex(), RATES, timeout=timeout)


def test_v33_t12_meter_reject_link(request_a02, meter, issuer, facts, slot, monkeypatch):
    source = slot.with_suffix(".alias")
    source.write_bytes(envelope(issuer, bill_payload(request_a02, facts)))
    try:
        os.link(source, slot)
    except PermissionError:
        # Windows restricted workers can deny link creation. Inject only the
        # changed link count in that case. The signed bill remains valid.
        source.rename(slot)
        _inject_metadata(slot, monkeypatch, st_nlink=2)
    with pytest.raises(CallRejected):
        meter.audit(request_a02)


def _inject_metadata(path, monkeypatch, **changed):
    original = Path.lstat
    info = original(path)
    fields = {name: getattr(info, name) for name in dir(info) if name.startswith("st_")}
    metadata = SimpleNamespace(**{**fields, **changed})
    monkeypatch.setattr(Path, "lstat", lambda p: metadata if p == path else original(p))


@pytest.mark.parametrize(
    "metadata",
    [
        {"st_mode": stat.S_IFIFO},
        {"st_mode": stat.S_IFLNK},
        {"st_file_attributes": stat.FILE_ATTRIBUTE_REPARSE_POINT},
    ],
)
def test_v33_t12_meter_reject_special_files_before_open(
    request_a02,
    meter,
    issuer,
    facts,
    slot,
    metadata,
    monkeypatch,
):
    import poc.model_gateway.x02_meter as x02

    slot.write_bytes(envelope(issuer, bill_payload(request_a02, facts)))
    _inject_metadata(slot, monkeypatch, **metadata)
    monkeypatch.setattr(x02, "read_staged_file", lambda *_: pytest.fail("special file opened"))
    with pytest.raises(CallRejected):
        meter.audit(request_a02)


@pytest.mark.parametrize("change", [{"mission": "other"}, {"stage": "other"}, {"round_id": "2"}])
def test_v33_t12_meter_only_the_single_t12_request(request_a02, facts, change):
    with pytest.raises(CallRejected):
        bill_payload(replace(request_a02, **change), facts)


def test_v33_t12_meter_reject_unsafe_root_before_io(inbox, issuer):
    key = issuer.public_key().public_bytes_raw().hex()
    for invalid in (Path("relative"), inbox / ".." / "inbox", inbox / "missing"):
        with pytest.raises(CallRejected):
            SignedMeter(invalid, key, RATES, timeout=1)


def test_v33_t12_meter_reject_version_mismatch_before_wait(request_a02, meter, monkeypatch):
    import poc.model_gateway.x02_meter as x02

    monkeypatch.setattr(x02.time, "sleep", lambda _: pytest.fail("waited for mismatched bill"))
    with pytest.raises(CallRejected):
        meter(replace(request_a02, price_version="old"))


def test_v33_t12_meter_reject_directory(request_a02, meter, slot):
    slot.mkdir()
    with pytest.raises(CallRejected):
        meter.audit(request_a02)


def test_v33_t12_meter_reject_changed_inbox(request_a02, meter, issuer, facts, slot):
    slot.parent.rename(slot.parent.with_name("old"))
    slot.parent.mkdir()
    slot.write_bytes(envelope(issuer, bill_payload(request_a02, facts)))
    with pytest.raises(CallRejected):
        meter.audit(request_a02)


def test_v33_t12_meter_reject_file_replaced_during_verification(
    request_a02,
    meter,
    issuer,
    facts,
    slot,
    monkeypatch,
):
    import poc.model_gateway.x02_meter as x02

    slot.write_bytes(envelope(issuer, bill_payload(request_a02, facts)))
    verify = x02.verify_document

    def replace_after(*args, **kwargs):
        payload = verify(*args, **kwargs)
        second = slot.with_suffix(".replacement")
        second.write_bytes(
            envelope(issuer, bill_payload(request_a02, {**facts, "service_id": "new"}))
        )
        second.replace(slot)
        return payload

    monkeypatch.setattr(x02, "verify_document", replace_after)
    with pytest.raises(CallRejected):
        meter.audit(request_a02)
