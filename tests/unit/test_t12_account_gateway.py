"""T12 isolated account plan through the actual gate, provider, ledger and dashboard."""

import json
from contextlib import closing

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_meter import bill_payload

from . import test_flash_gateway as gateway
from . import test_workspace_console as workspace
from . import test_x02_host
from . import test_x02_user_policy as policy

user_station = policy.user_station
flash = policy.flash
host_lab = policy.host_lab
site = workspace.site


@pytest.mark.parametrize("fault", [None, "content"])
def test_v33_t12_estimated_receipt_persists(user_station, fault):
    host = user_station
    host.flash.fault = fault
    host.approve()
    result = host.do("execute")
    assert result["state"] == "SETTLED" and result["actual_minor"] is None
    assert result["outcome"] == ("INVALID_ROLE" if fault else "VALID_ROLE")
    assert result["estimated_micro_fen"] == 1440000 and result["budget_minor"] == 2
    assert result["metering"] == "PROVIDER_USAGE"
    assert host.do("recover") == result
    with closing(host.database()) as db:
        receipt = json.loads(db.execute("SELECT receipt FROM aqs_model_call_intent").fetchone()[0])
        assert receipt["budget_minor"] == 2 and "actual_minor" not in receipt
    with pytest.raises(CallRejected):
        host.do("audit")
    with pytest.raises(CallRejected):
        host.do("execute")
    assert len(host.flash.requests) == 1 and host.do("status")["control"] != "RUNNING"


@pytest.mark.parametrize("fault", ["model", "count", "missing", "thinking"])
def test_v33_t12_estimated_unknown_never_releases_or_resends(user_station, fault):
    host = user_station
    host.flash.fault = fault
    host.approve()
    result = host.do("execute")
    assert result["state"] == "UNKNOWN" and result["actual_minor"] is None
    assert host.do("recover") == result and len(host.flash.requests) == 1
    assert host.do("status")["control"] != "RUNNING"
    with closing(host.database()) as db:
        assert db.execute("SELECT status,amount_cents FROM aqs_budget_reservations").fetchone() == (
            "UNKNOWN",
            95,
        )


@pytest.mark.parametrize("valid", [True, False])
def test_v33_t12_selected_statement_is_mandatory(flash, tmp_path, monkeypatch, valid):
    host = policy.UserStation(flash, tmp_path, metered=True)

    def respond(handler):
        gateway.receive(handler)
        facts = bill_payload(flash.req, flash.bill)
        key = "meter" if valid else "system"
        (host.inbox / "meter" / (flash.req.approval_id + ".json")).write_bytes(
            host.sign(key, "meter", facts)
        )

    monkeypatch.setattr(test_x02_host.Receiver, "do_POST", respond)
    host.approve()
    result = host.do("execute")
    assert result["state"] == ("SETTLED" if valid else "UNKNOWN")
    assert result["actual_minor"] == (2 if valid else None)
    if valid:
        assert result["metering"] == "INDEPENDENT_BILL"
        assert host.do("audit")["matched"] is True
    assert host.do("recover") == result and len(flash.requests) == 1


@pytest.mark.parametrize("fault", [None, "missing"])
def test_v33_t12_gateway_to_account(flash, tmp_path, site, fault):
    from poc.dashboard.workspace_console import sync_usage

    c, admin, a, b, root = site
    flash.fault = fault
    host = policy.UserStation(flash, tmp_path, account_id=a["user"]["id"])
    host.approve()
    with pytest.raises(CallRejected):
        sync_usage(root, host.root)
    assert not flash.requests
    host.do("execute")
    assert sync_usage(root, host.root)
    assert not sync_usage(root, host.root)
    path = workspace.ROOT + "/usage"
    facts = workspace.action(c, "GET", path, a["token"]).json()
    assert workspace.action(c, "GET", path, b["token"]).json() == {"rows": []}
    review = workspace.ROOT + "/admin/accounts/" + a["user"]["id"] + "/usage"
    assert workspace.action(c, "GET", review, admin["token"]).json() == facts
    assert "fixture-call-2" not in json.dumps(facts)
    (row,) = facts["rows"]
    assert row["calls"] == 1 and row["source"] == "TEST_TRANSPORT"
    assert row["unknownCalls"] == int(bool(fault))
    assert row["estimatedCny"] == (None if fault else "0.01440000")
    assert row["totalTokens"] == (None if fault else 70)
    assert len(flash.requests) == 1


@pytest.mark.parametrize("unavailable", [False, True])
def test_v33_t12_automatic_projection_after_stop(site, flash, tmp_path, unavailable):
    from poc.model_gateway.x02_station import execute

    c, _, a, _, root = site
    host = policy.UserStation(flash, tmp_path, account_id=a["user"]["id"])
    host.approve()
    delivered = []

    def receive(event):
        from poc.dashboard.workspace_console import record_account_usage

        delivered.append(host.do("status")["control"])
        if unavailable:
            raise OSError("synthetic projection outage")
        record_account_usage(root, event)

    outcome = execute("execute", lab_root=host.root, usage_sink=receive)
    assert delivered == ["STOPPED"]
    assert outcome["state"] == "SETTLED"
    assert outcome["usage_sync"] == ("PENDING" if unavailable else "RECORDED")
    assert "outage" not in str(outcome)
    path = workspace.ROOT + "/usage"

    def rows():
        return workspace.action(c, "GET", path, a["token"]).json()["rows"]

    assert len(rows()) == (0 if unavailable else 1)
    unavailable = False
    assert execute("recover", lab_root=host.root, usage_sink=receive)["usage_sync"] == "RECORDED"
    assert len(flash.requests) == 1 and rows()[0]["calls"] == 1


@pytest.mark.parametrize(
    "defect", ["scope", "settled", "key", "unknown_tier", "reserve_tier", "history"]
)
def test_unknown_projection_requires_complete_held_budget(user_station, defect):
    host = user_station
    host.approve()
    host.flash.fault = "missing"
    assert host.do("execute")["state"] == "UNKNOWN"
    from poc.model_gateway.x02_station import account_usage

    initial = account_usage(lab_root=host.root)
    assert initial.input_tokens is initial.output_tokens is initial.estimated_micro_fen is None
    queries = {
        "scope": "UPDATE aqs_budget_reservations SET scope_keys='{}'",
        "settled": "UPDATE aqs_budget_reservations SET settled_cents=1",
        "key": "UPDATE aqs_budget_reservations SET idempotency_key='fixture-other-attempt'",
        "unknown_tier": ("DELETE FROM aqs_budget_ledger WHERE action='UNKNOWN' AND tier='project'"),
        "reserve_tier": (
            "UPDATE aqs_budget_ledger SET amount_cents=1 WHERE action='RESERVE' "
            "AND tier='global_daily'"
        ),
        "history": "DELETE FROM aqs_model_call_events WHERE state='UNKNOWN'",
    }
    with closing(host.database()) as db:
        assert db.execute(queries[defect]).rowcount == 1
        db.commit()
    with pytest.raises(CallRejected):
        account_usage(lab_root=host.root)
    assert len(host.flash.requests) == 1
