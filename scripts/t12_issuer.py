"""Disconnected execution authority for the local Host.2 installation.

Only this container can mount the execution identity. No HTTP or credential API.
"""

from __future__ import annotations

import os
import socket
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.dashboard.t12_observations import validate_observations
from poc.model_gateway import x02_custody as c
from poc.model_gateway import x02_enrollment as e
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_preparation import prepare_readiness, verify_delivery
from poc.model_gateway.x02_protocol import digest
from poc.model_gateway.x02_rebinding import installation_payload
from poc.model_gateway.x02_registration import Layout, instant, require
from poc.model_gateway.x02_signatures import verify_document
from scripts.t12_enroll_agent import get, mount, publish, send

HISTORY = Path("/history")
DATA = Path("/data")
AUTH = Path("/authority")
REG = Path("/etc/aqs-t12")
INBOX = Path("/run/aqs-t12")
LEDGER = Path("/var/lib/aqs-t12")


def deliver(path, raw):
    publish(path, raw)
    if os.name == "posix":
        path.chmod(0o640)


def _seal(key, purpose, obj):
    require(purpose in {"installed", "readiness", "usage"})
    body = b"AQS.T12.v1\0" + purpose.encode("ascii") + b"\0" + _encode(obj)
    return _encode({"payload": obj, "signature": key.sign(body).hex()})


def prove(key, record, registry, observed):
    """Match the trusted historical install, both generations and current report."""
    pins = record["registration"]
    baseline = e.validate(pins, historical=True)
    current = c.intent(registry)
    require(registry["keys"]["system"] == e.pub(key))
    # intent() independently recomputes the exact ceiling using the frozen price.
    require(set(registry["keys"]) == {"requester", "system"})
    require("verification_tokens" in registry or registry["limit_fen"] == 1)
    require(
        set(registry["keys"].values()).isdisjoint({*pins["keys"].values(), *baseline_values(pins)})
    )
    for name in (
        "account_id",
        "source",
        "model",
        "base_url",
        "revision",
        "timeout_seconds",
        "custody",
    ):
        require(_encode(registry[name]) == _encode(pins[name]))
    old = verify_document(bytes.fromhex(record["installed"]), pins["keys"]["system"], "installed")
    require(
        _encode(old)
        == _encode({**baseline, **{k: old.get(k) for k in ("generation", "master_generation")}})
    )
    expected = {
        **current,
        "generation": old["generation"],
        "master_generation": old["master_generation"],
    }
    require(_encode(expected) == _encode(observed))
    return _seal(key, "installed", expected)


def baseline_values(pins):
    return pins["custody"]["origin"], pins["custody"]["recipient"]


def bundle(observations):
    return {name: {**v, "evidence": v["evidence"].hex()} for name, v in observations.items()}


def ready(key, r, proof, plan, pending, request, origin, data, payload):
    require(e.pub(key) == r["keys"]["system"])
    observations = {
        name: {**v, "evidence": bytes.fromhex(v["evidence"])} for name, v in data.items()
    }
    validate_observations(observations, plan, pending, request=request, installation=proof)
    expected = prepare_readiness(
        plan,
        pending,
        request,
        observations,
        trusted_registry=r,
        current_origin=lambda: origin,
        installation=proof,
    )
    observed = instant(payload["observed_at"])
    require(
        max(instant(v["observed_at"]) for v in observations.values())
        <= observed
        <= datetime.now(UTC)
    )
    require(_encode({**expected, "observed_at": payload["observed_at"]}) == _encode(payload))
    return _seal(key, "readiness", payload)


def _read(path):
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and info.st_nlink == 1
        and not info.st_mode & 0o027
        and 0 < info.st_size <= 65536
    )
    return path.read_bytes()


def _empty(path):
    require(
        path.is_mount()
        and not path.is_symlink()
        and path.stat().st_uid == 0
        and not any(path.iterdir())
    )


def _new():
    for path in (AUTH, REG, INBOX, LEDGER):
        _empty(path)
    for path in (REG, INBOX):
        path.chmod(0o750)
        os.chown(path, 0, 10001)
    AUTH.chmod(0o700)
    LEDGER.chmod(0o700)
    os.chown(LEDGER, 10001, 10001)
    key = Ed25519PrivateKey.generate()
    binding = get()
    require(type(binding) is dict and set(binding) == {"history", "requester", "release"})
    require(
        all(
            type(v) is str and len(v) == 64 and len(bytes.fromhex(v)) == 32
            for v in binding.values()
        )
    )
    publish(AUTH / "key", _encode([binding, key.private_bytes_raw().hex()]))
    return e.pub(key)


def _shape(action):
    require(os.name == "posix" and [n for _, n in socket.if_nameindex()] == ["lo"])
    require(os.getenv("AQS_PROFILE") == "T12_AUTHORITY" and not os.getenv("LAB_OFFLINE"))
    require(os.statvfs("/").f_flag & os.ST_RDONLY and not Path("/var/run/docker.sock").exists())
    modes = {
        "new": {AUTH, REG, INBOX, LEDGER},
        "observe": {HISTORY, DATA},
        "proof": {AUTH, HISTORY, REG},
        "publish": {REG, INBOX},
        "ready": {AUTH, REG, INBOX},
        "usage": {AUTH, REG, INBOX},
    }
    require(os.geteuid() == (10001 if action == "observe" else 0) and os.getegid() == 10001)
    require({p for p in (HISTORY, DATA, AUTH, REG, INBOX, LEDGER) if p.is_mount()} == modes[action])
    if action != "new":
        for p in modes[action]:
            mount(
                p,
                (action == "proof" and p == REG) or (action in ("ready", "publish") and p == INBOX),
                10001 if p == DATA else 0,
                0o700 if p in (AUTH, DATA) else 0o750,
            )


def _authority():
    require({x.name for x in AUTH.iterdir()} == {"key"})
    anchor, secret = _load(_read(AUTH / "key"))
    require(get() == anchor)
    return anchor, Ed25519PrivateKey.from_private_bytes(bytes.fromhex(secret))


def _handle(action):
    _shape(action)
    if action == "new":
        return _new()
    if action in ("observe", "proof"):
        record = _load(_read(HISTORY / "enrollment.json"))
        pins = record["registration"]
        receipt = digest(_encode(record))
        if action == "observe":
            r, origin, expected = get()
            require(receipt == expected)
            Layout(REG / "registry.json", DATA, LEDGER, INBOX, False)._check_account_mount(
                pins["account_id"]
            )
            return installation_payload(DATA, pins, record, r, current_origin=lambda: origin)
        anchor, key = _authority()
        r, observed = get()
        require(anchor["history"] == receipt and anchor["requester"] == r["keys"]["requester"])
        proof = prove(key, record, r, observed)
        require(not any(REG.iterdir()))
        deliver(REG / "account-proof.json", proof)
        deliver(REG / "registry.json", _encode(r))
        return proof.hex()
    r = _load(_read(REG / "registry.json"))
    proof = _read(REG / "account-proof.json")
    if action == "publish":
        purpose, raw = get()
        require(purpose in ("request", "stop"))
        doc = bytes.fromhex(raw)
        obj = verify_document(doc, r["keys"]["requester"], purpose)
        if purpose == "request":
            require(_encode(obj["registry"]) == _encode(r) and not any(INBOX.iterdir()))
        else:
            subject = verify_document(
                _read(INBOX / "request.json"), r["keys"]["requester"], "request"
            )
            require(obj == {"run": subject["run"]})
        deliver(INBOX / (purpose + ".json"), doc)
        return digest(doc)
    anchor, key = _authority()
    require(e.pub(key) == r["keys"]["system"] and anchor["requester"] == r["keys"]["requester"])
    request = _read(INBOX / "request.json")
    plan = verify_document(request, r["keys"]["requester"], "request")
    require(_encode(plan["registry"]) == _encode(r))
    if action == "ready":
        pending, origin, observations, payload = get()
        signed = ready(key, r, proof, plan, pending, request, origin, observations, payload)
        audit = _load(bytes.fromhex(observations["independent_audit"]["evidence"]))["facts"]
        image = _load(bytes.fromhex(observations["checkpoint_code"]["evidence"]))["facts"]["image"]
        require(
            anchor["release"] == digest(_encode([image, audit["independent"], audit["acceptance"]]))
        )
        require({p.name for p in INBOX.iterdir()} == {"request.json"})
        deliver(INBOX / "readiness.json", signed)
        return signed.hex()
    require(action == "usage")
    approval = verify_document(_read(INBOX / "readiness.json"), e.pub(key), "readiness")
    require(approval["plan_digest"] == digest(_encode(plan)))
    doc = _seal(key, "usage", get())
    event = verify_delivery(
        doc,
        owner=r["account_id"],
        system_key=e.pub(key),
        source=r["source"],
        output_limit=r.get("verification_tokens", 256),
    )
    require(event.event_id == plan["run"])
    return doc.hex()


if __name__ == "__main__":
    try:
        os.umask(0o077)
        require(len(sys.argv) == 2)
        send(_handle(sys.argv[1]))
    except Exception:  # noqa: BLE001 - keep identity and deployment information private
        sys.exit(2)
