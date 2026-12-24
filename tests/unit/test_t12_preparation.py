"""Controlled host handoff with temporary account IDs, synthetic prices and loopback."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.research_roles import _encode

from . import test_workspace_console as workspace
from . import test_x02_user_policy as policy

host_lab = policy.host_lab
flash = policy.flash
user_station = policy.user_station
site = workspace.site


def test_account_host_preflight_reads_only_metadata(user_station, monkeypatch):
    from poc.model_gateway.x02_preparation import inspect_host
    from poc.model_gateway.x02_registration import _SyntheticStore

    monkeypatch.setattr(_SyntheticStore, "get", lambda *_: pytest.fail("unexpected secret read"))
    root = user_station.root
    check = inspect_host(lab_root=root)
    assert check["configuration"] == "MATCH"
    assert check["source"] == "TEST_TRANSPORT" and check["metering"] == "PROVIDER_USAGE"
    assert check["authorized"] is False and check["fee_limit_minor"] == 0
    assert check["real"] == "NOT_RUN" and check["state"] == "WAIT_EXT"
    assert not (root / "state" / "authority.sqlite3").exists()
    assert not user_station.flash.requests and "keys" not in str(check)


@pytest.mark.parametrize("fault", ["cap", "time", "registration", "account"])
def test_preflight_rejects_mismatches(user_station, fault):
    from poc.model_gateway.x02_preparation import inspect_host

    r = user_station.registry
    if fault == "cap":
        r["limit_fen"] -= 1
    if fault == "time":
        r["valid_until"] = datetime.now(UTC).isoformat()
    if fault == "registration":
        r["keys"]["system"] = r["keys"]["requester"]
    if fault == "account":
        r["account_id"] = "b" * 32
    user_station.save()
    with pytest.raises(CallRejected):
        inspect_host(lab_root=user_station.root)
    assert not user_station.flash.requests


def _proofs(h):
    return {
        name: {
            "check": name,
            "plan_digest": h.pending["plan_digest"],
            "approval_id": h.pending["approval_id"],
            "observed_at": h.audit["observed_at"],
            "passed": True,
            "evidence": ("fixture-" + name).encode(),
        }
        for name in h.audit["checks"]
    }


def draft(host, evidence):
    from poc.model_gateway.x02_preparation import prepare_readiness

    return prepare_readiness(
        host.plan,
        host.pending,
        (host.inbox / "request.json").read_bytes(),
        evidence,
        trusted_registry=host.registry,
    )


def test_system_draft_works_only_with_separate_signature(user_station):
    h = user_station
    h.submit()
    record = draft(h, _proofs(h))
    h.stage("requester", "readiness", record)
    with pytest.raises(CallRejected):
        h.do("approve")
    h.stage("system", "readiness", record)
    assert h.do("approve")["phase"] == "READY"
    h.stage("requester", "stop", {"run": h.plan["run"]})
    h.do("stop")
    assert not h.flash.requests


@pytest.mark.parametrize(
    "bad",
    [
        "expired",
        "future",
        "approval",
        "plan",
        "untrusted",
        "empty",
        "false",
        "check",
        "missing",
        "calls",
        "origin",
    ],
)
def test_independent_evidence_required(user_station, bad):
    h = user_station
    h.submit()
    checks = _proofs(h)
    key = next(iter(checks))
    check = checks[key]
    if bad in {"expired", "future"}:
        check["observed_at"] = (
            datetime.now(UTC) + timedelta(hours=1 if bad == "future" else -1)
        ).isoformat()
    if bad == "approval":
        check["approval_id"] = "a" * 32
    if bad == "plan":
        check["plan_digest"] = "c" * 64
    if bad == "untrusted":
        h.registry["keys"]["system"] = "b" * 64
    if bad == "empty":
        check["evidence"] = b""
    if bad == "false":
        check["passed"] = 1
    if bad == "check":
        check["check"] = "other"
    if bad == "missing":
        checks.pop(key)
    if bad == "calls":
        h.plan["calls"] = 2
    if bad == "origin":
        h.stage("system", "request", h.plan)
    with pytest.raises(CallRejected):
        draft(h, checks)
    assert h.do("status")["phase"] == "PENDING" and not h.flash.requests


def test_signed_usage_delivery(site, flash, tmp_path):
    from poc.dashboard.workspace_console import record_account_usage
    from poc.model_gateway.x02_preparation import delivery_payload, verify_delivery

    c, _, a, b, root = site
    host = policy.UserStation(flash, tmp_path, account_id=a["user"]["id"])
    host.approve()
    with pytest.raises(CallRejected):
        delivery_payload(lab_root=host.root)
    host.do("execute")
    payload = delivery_payload(lab_root=host.root)
    assert b"fixture-call" not in _encode(payload)

    def read(value, signer="system", owner=a["user"]["id"], source="TEST_TRANSPORT"):
        return verify_delivery(
            host.sign(signer, "usage", value),
            owner=owner,
            system_key=host.registry["keys"]["system"],
            source=source,
        )

    event = read(payload)
    assert asdict(event) == payload["usage"]
    assert record_account_usage(root, event) and not record_account_usage(root, read(payload))
    assert (
        workspace.action(c, "GET", workspace.ROOT + "/usage", a["token"]).json()["rows"][0]["calls"]
        == 1
    )
    for altered in (
        {"signer": "requester"},
        {"owner": b["user"]["id"]},
        {"source": "CONTROLLED_HOST"},
    ):
        with pytest.raises(CallRejected):
            read(payload, **altered)
    for changed in (
        {"actual_minor": 1},
        {"task": "other"},
        {"output_tokens": 999},
        {"input_tokens": False},
        {"rates": None},
        {"source": "MOCK"},
    ):
        with pytest.raises(CallRejected):
            read({**payload, "usage": {**payload["usage"], **changed}})
    assert len(flash.requests) == 1
