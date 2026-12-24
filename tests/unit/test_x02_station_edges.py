"""One-shot isolation, incident recovery and independently denied inputs."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.x02_meter import bill_payload

from . import test_x02_station as t12

host_lab = t12.host_lab
flash = t12.flash
station = t12.station


def _db(host):
    return sqlite3.connect(host.root / "state" / "authority.sqlite3")


def test_t12_digest_alone_cannot_claim_independent_pass(station):
    station.submit()
    check = "independent_audit"
    station.audit["checks"][check] = "a" * 64
    station.sign_approval()
    with pytest.raises(CallRejected):
        station.do("approve")


def test_t12_recovery_verifies_authority(station):
    station.approve()
    assert station.do("execute")["state"] == "SETTLED"
    with closing(_db(station)) as db:
        db.execute("UPDATE bound_approval_records SET decision_actor='other'")
        db.commit()
    for action in ("audit", "recover"):
        with pytest.raises(CallRejected):
            station.do(action)
    assert len(station.flash.requests) == 1


def test_t12_partial_arm_closes_control(station, monkeypatch):
    from poc.security.application import SafetyControlApplication

    def fail(*args, **kwargs):
        raise OSError

    station.submit()
    monkeypatch.setattr(SafetyControlApplication, "switch_global_mode", fail)
    with pytest.raises(CallRejected):
        station.do("approve")
    assert station.do("status")["control"] != "RUNNING"


def test_t12_no_shared_approval_for_two_instances(station):
    station.approve()

    def attempt(_):
        try:
            return station.do("execute")["state"]
        except CallRejected:
            return "DENIED"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ["DENIED", "SETTLED"]
    assert len(station.flash.requests) == 1


def test_t12_meter_replaced_after_approval(station, monkeypatch):
    import poc.model_gateway.x02_station as module

    original = module.open_channel

    def change(*args):
        directory = station.inbox / "meter"
        directory.rename(station.inbox / "previous")
        directory.mkdir()
        return original(*args)

    monkeypatch.setattr(module, "open_channel", change)
    station.approve()
    result = station.do("execute")
    assert result["state"] == "UNKNOWN" and len(station.flash.requests) == 1
    assert station.do("audit")["matched"] is False


def test_t12_late_proof_cannot_clear_unknown(station):
    station.approve()
    station.flash.fault = "wrong_signer"
    assert station.do("execute")["state"] == "UNKNOWN"
    req = station.flash.req
    statement = bill_payload(req, station.flash.bill)
    path = station.inbox / "meter" / (req.approval_id + ".json")
    path.write_bytes(station.sign("meter", "meter", statement))
    assert station.do("audit") == {"statement_minor": 2, "matched": False, "state": "UNKNOWN"}
    assert station.do("recover")["state"] == "UNKNOWN"
    assert len(station.flash.requests) == 1
