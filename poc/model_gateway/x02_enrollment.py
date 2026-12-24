"""Local A02 installation only. No dispatch, readiness, pricing or execution authority."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_preflight import FLASH_BASES
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_registration import instant, require
from poc.model_gateway.x02_signatures import verify_document

SCHEMA = "AQS.T12.LocalEnrollment.1"


def now():
    return datetime.now(UTC)


def pub(key):
    return key.public_key().public_bytes_raw().hex()


def sign(key, purpose, body):
    """No generic signing endpoint. Never sign a host request or a recovery approval."""
    require(purpose in {"supply", "supply_gate", "sealed", "installed"})
    require(
        body["schema"] == SCHEMA
        and body["purpose"] == "LOCAL_A02_INSTALL_ONLY"
        and body["calls"] == 0
    )
    require(now() < instant(body["valid_until"]))
    message = b"AQS.T12.v1\0" + purpose.encode("ascii") + b"\0" + _encode(body)
    return _encode({"payload": body, "signature": key.sign(message).hex()})


def plan(owner, origin, base, timeout, tokens, user, system, recipient):
    start = now() - timedelta(seconds=5)
    r = {
        "schema": SCHEMA,
        "account_id": owner,
        "source": "CONTROLLED_HOST",
        "model": "deepseek-flash",
        "base_url": base,
        "revision": 1,
        "timeout_seconds": timeout,
        "valid_from": start.isoformat(),
        "valid_until": (start + timedelta(minutes=10)).isoformat(),
        "keys": {"requester": user, "system": system},
        "custody": {"origin": origin, "recipient": recipient, "max_output_tokens": tokens},
    }
    validate(r)
    return r


def validate(r, *, historical=False):
    require(
        type(r) is dict
        and set(r)
        == {
            "schema",
            "account_id",
            "source",
            "model",
            "base_url",
            "revision",
            "timeout_seconds",
            "valid_from",
            "valid_until",
            "keys",
            "custody",
        }
    )
    require(
        r["schema"] == SCHEMA
        and r["source"] == "CONTROLLED_HOST"
        and r["model"] == "deepseek-flash"
    )
    require(re.fullmatch("[a-f0-9]{32}", r["account_id"]) and r["base_url"] in FLASH_BASES)
    require(type(r["revision"]) is int and r["revision"] == 1)
    require(type(r["timeout_seconds"]) in (float, int) and 1 <= r["timeout_seconds"] <= 30)
    start, stop = instant(r["valid_from"]), instant(r["valid_until"])
    observed = now()
    require(start <= observed and start < stop <= start + timedelta(minutes=10))
    require(historical or observed < stop)
    keys, c = r["keys"], r["custody"]
    require(type(keys) is dict and set(keys) == {"requester", "system"})
    require(type(c) is dict and set(c) == {"origin", "recipient", "max_output_tokens"})
    fields = [*keys.values(), c["origin"], c["recipient"]]
    require(all(type(v) is str and re.fullmatch("[a-f0-9]{64}", v) and int(v, 16) for v in fields))
    require(
        len(set(fields)) == 4
        and type(c["max_output_tokens"]) is int
        and 1 <= c["max_output_tokens"] <= 256
    )
    return {
        "schema": SCHEMA,
        "purpose": "LOCAL_A02_INSTALL_ONLY",
        "calls": 0,
        "registry_digest": digest(_encode(r)),
        "origin": c["origin"],
        "recipient": c["recipient"],
        "valid_until": r["valid_until"],
    }


def bundle(r, grants, manifest, proof):
    return {
        "registration": r,
        "supply": grants[0].hex(),
        "supply_gate": grants[1].hex(),
        "sealed": manifest.hex(),
        "installed": proof.hex(),
    }


def verify(root, pins, record):
    """Only verify an existing installation. Never reopen expired permission to install."""
    from poc.model_gateway.x02_custody import _installed

    try:
        require(set(record) == {"registration", "supply", "supply_gate", "sealed", "installed"})
        require(_encode(pins) == _encode(record["registration"]))
        body = validate(pins, historical=True)
        for purpose in ("supply", "supply_gate", "sealed", "installed"):
            key = pins["keys"]["requester" if purpose == "supply" else "system"]
            payload = verify_document(bytes.fromhex(record[purpose]), key, purpose)
            expected = body
            if purpose == "sealed":
                packet = payload["packet_digest"]
                require(re.fullmatch("[a-f0-9]{64}", packet))
                expected = {**body, "packet_digest": packet}
            elif purpose == "installed":
                expected = _installed(root, pins, historical=True)
            require(_encode(payload) == _encode(expected))
    except Exception:  # noqa: BLE001 - never disclose record contents
        raise CallRejected("invalid installation proof") from None
