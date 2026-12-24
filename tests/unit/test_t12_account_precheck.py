"""Operator preflight and trusted receipt receiver. Only ephemeral identities and stores."""

import json
from pathlib import Path

import pytest
import yaml

from poc.model_gateway.call_gate import CallRejected

from . import test_workspace_console as workspace
from . import test_x02_user_policy as policy

host_lab = policy.host_lab
flash = policy.flash
user_station = policy.user_station
site = workspace.site


@pytest.mark.parametrize("busy", [True, False])
def test_revocation_acknowledges_only_after_idle_check(user_station, busy):
    from contextlib import nullcontext

    from poc.model_gateway.x02_authority import worker_lock
    from poc.model_gateway.x02_registration import Layout

    h = user_station
    h.submit()
    h.stage("requester", "stop", {"run": h.plan["run"]})
    with worker_lock(Layout.locate(h.root)) if busy else nullcontext():
        result = h.do("stop")
        assert result["phase"] == "REVOKED" and result["fence"] > 0
        assert result["control"] == ("STOPPING" if busy else "STOPPED")
    for operation in ("approve", "execute", "recover"):
        with pytest.raises(CallRejected):
            h.do(operation)
    assert not h.flash.requests


def test_owner_probe_output(user_station, capsys):
    from poc.model_gateway.x02_preparation import report

    h = user_station
    owner = h.registry["account_id"]
    for candidate in (owner[::-1] + "1", None, "b" * 32 if owner != "b" * 32 else "c" * 32):
        assert report(candidate, lab_root=h.root) == 2
        body = json.loads(capsys.readouterr().out)
        assert body["configuration"] == "BLOCKED" and body["authorized"] is False
    assert report(owner, lab_root=h.root) == 0
    raw = capsys.readouterr().out
    assert owner not in raw and "keys" not in raw
    assert json.loads(raw)["configuration"] == "MATCH"
    assert not h.flash.requests


def test_precheck_deployment():
    path = Path(__file__).resolve().parents[2] / "infrastructure/t12/compose.account-check.yaml"
    spec = yaml.safe_load(path.read_text("utf-8"))
    svc = spec["services"]["precheck"]
    assert "aqs-local-console-data" not in str(spec)
    assert svc["read_only"] and svc["pull_policy"] == "never" and svc["network_mode"] == "none"
    assert svc["command"] == [] and svc["entrypoint"][-1] == "poc.model_gateway.x02_preparation"
    assert svc["cap_drop"] == ["ALL"] and svc["security_opt"] == ["no-new-privileges:true"]
    assert svc["user"] == "10001:10001" and "ports" not in svc
    assert set(spec["volumes"]) == {"account"}
    assert spec["volumes"]["account"]["external"] is True
    assert spec["volumes"]["account"]["name"].startswith("aqs-t12-account-${T12_OWNER_ID:?")
    assert svc["environment"]["AQS_T12_OWNER"].startswith("${T12_OWNER_ID:?")
    assert all(v["read_only"] for v in svc["volumes"])
    assert {v["target"] for v in svc["volumes"]} == {"/data", "/etc/aqs-t12"}
    assert all("noexec" in mount for mount in svc["tmpfs"])


def test_account_host_overlay_only_replaces_shared_volume_names():
    folder = Path(__file__).resolve().parents[2] / "infrastructure/t12"
    overlay = yaml.safe_load((folder / "compose.account-volumes.yaml").read_text("utf-8"))
    probe = yaml.safe_load((folder / "compose.account-check.yaml").read_text("utf-8"))
    assert set(overlay) == {"name", "volumes"} and overlay["name"] == "aqs-t12-account"
    assert set(overlay["volumes"]) == {"config", "state"}
    assert overlay["volumes"]["config"] == probe["volumes"]["account"]
    assert overlay["volumes"]["state"] == {
        "external": True,
        "name": "aqs-t12-ledger-${T12_OWNER_ID:?one approved account required}",
    }


def test_trusted_plan_only_delivery(site, flash, tmp_path):
    from poc.model_gateway.x02_preparation import delivery_payload, receive_delivery

    _, _, a, _, root = site
    h = policy.UserStation(flash, tmp_path, account_id=a["user"]["id"])
    h.approve()
    h.do("execute")
    payload = delivery_payload(lab_root=h.root)

    def receive(body, plan=h.plan):
        return receive_delivery(root, h.sign("system", "usage", body), trusted_plan=plan)

    data = payload["usage"]
    for fields in (
        {"event_id": "a" * 32},
        {"rates": {**data["rates"], "version": "other"}},
        {"day": "2000-01-01"},
    ):
        with pytest.raises(CallRejected):
            receive({**payload, "usage": {**data, **fields}})
    with pytest.raises(CallRejected):
        receive(payload, {**h.plan, "calls": 2})
    assert receive(payload) and not receive(payload)
    assert len(flash.requests) == 1
