"""A lost return and an unavailable journal cannot establish non-dispatch."""

import json
import sqlite3
from copy import deepcopy
from dataclasses import replace

import pytest

from poc.model_gateway.research_roles_v2 import read_role_calls
from poc.research import autonomous_mission as mission
from poc.research import opportunity_search
from poc.research.mission_service import MissionService

from . import test_v33_mission_e2e as lab


@pytest.mark.parametrize("failure", ["sqlite", "absent", "timeout", "incomplete"])
def test_v33_t19_read_only_reconciliation(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(lab, "_TMP", tmp_path)
    env = lab._env("lost", mode="TEST_TRANSPORT", evaluation_config=True, monkeypatch=monkeypatch)
    host = replace(env["host"], explore=True)
    spec = env["spec"]
    gate = host.v2_call_gate
    service = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    invoke, lookup = gate.invoke, gate.recorded_result
    requests = []

    def lose(request, payload):
        requests.append(request)
        assert invoke(request, payload).state == "SETTLED"
        raise RuntimeError("return lost after settlement")

    def unavailable(request):
        assert request.intent_key == requests[0].intent_key
        if failure == "sqlite":
            raise sqlite3.OperationalError("read failed")
        if failure == "incomplete":
            return replace(lookup(request), receipt=None)
        if failure == "timeout":
            raise TimeoutError("lookup timeout")

    monkeypatch.setattr(gate, "invoke", lose)
    monkeypatch.setattr(gate, "recorded_result", unavailable)
    result = service.run(spec)
    (row,) = result["archives"]
    frozen = row["archive"]
    (call,) = frozen["role_calls"]
    usage = call["usage"]
    assert usage["sent"] is None and usage["state"] == "UNKNOWN"
    assert usage["intent_key"] == requests[0].intent_key
    assert usage["receipt"] is None and usage["reserved_units"] > 0
    assert call["error_code"] == "CALL_UNSETTLED"
    assert call["decision"] is call["response_digest"] is call["call_ref"] is None
    assert frozen["exploration"]["stats"]["unknown_dispatches"] == 1
    assert frozen["exploration"]["stats"]["compute_runs"] == 0
    assert result["state"] == "FAILED"
    for read in (service.status, service.archive):
        pending = read(spec.mission_id)["usage"]
        assert pending["unknown_dispatches"] == 1 and pending["settled"] == 0
        assert pending["reserved_units"] == usage["reserved_units"]
    (record,) = read_role_calls(host.control, spec.mission_id)
    assert record["transport"]["intent_key"] == usage["intent_key"]
    assert record["status"] == "REJECTED"
    with env["engine"].connect() as conn:
        key, request_hash, receipt = conn.exec_driver_sql(
            "SELECT intent_key, request_hash, receipt FROM aqs_model_call_intent WHERE state='SETTLED'"
        ).one()
        assert key == usage["intent_key"] and request_hash == usage["request_hash"]
        assert json.loads(receipt)["input_tokens"] == 8
    assert mission.replay_frozen_round(frozen)["digest"] == frozen["replay"]["digest"]
    for field, value in (
        ("sent", False),
        ("state", "NOT_SENT"),
        ("intent_key", "0" * 64),
        ("receipt", json.loads(receipt)),
        ("reserved_units", 0),
    ):
        bad = deepcopy(frozen)
        bad["role_calls"][0]["usage"][field] = value
        bad["replay"]["digest"] = mission._frozen_replay_digest(bad)
        with pytest.raises(ValueError):
            mission.replay_frozen_round(bad)
    bad = deepcopy(frozen)
    bad["exploration"]["stats"]["unknown_dispatches"] = 0
    bad["replay"]["digest"] = mission._frozen_replay_digest(bad)
    with pytest.raises(ValueError):
        mission.replay_frozen_round(bad)

    # A restart can read only the original request. No new permit or role decision.
    seen = []

    def recovered(request):
        seen.append(request.intent_key)
        return lookup(request)

    monkeypatch.setattr(gate, "recorded_result", recovered)
    restarted = MissionService(
        (replace(host, v2_permit=lambda *_: pytest.fail("requested a new grant")),),
        env["authorizer"],
        "local-fixture",
        pipeline="AUTONOMOUS_V2",
    )
    for output in (
        restarted.status(spec.mission_id),
        restarted.archive(spec.mission_id),
        restarted.run(spec),
    ):
        assert output["state"] == "FAILED" and output["round_refs"] == [row["digest"]]
        totals = output["usage"]
        assert totals["unknown_dispatches"] == totals["accepted_calls"] == 0
        assert totals["calls"] == totals["settled"] == totals["rejected_calls"] == 1
        assert totals["tokens"] == 16 and totals["reserved_units"] == usage["reserved_units"]
        assert totals["cost_minor"] == 0
        if "archives" in output:
            assert output["archives"] == [row]
            assert opportunity_search.digest(frozen) == row["digest"]
    assert seen and set(seen) == {key}
    assert len(requests) == len(env["sent"]) == 1


@pytest.mark.parametrize("missing", ["return", "receipt"])
def test_v33_t19_missing_result_rechecks_exact_intent(tmp_path, monkeypatch, missing):
    monkeypatch.setattr(lab, "_TMP", tmp_path)
    env = lab._env("empty", mode="TEST_TRANSPORT", evaluation_config=True, monkeypatch=monkeypatch)
    host = replace(env["host"], explore=True)
    gate = host.v2_call_gate
    invoke = gate.invoke

    def partial(request, payload):
        reply = invoke(request, payload)
        return None if missing == "return" else replace(reply, receipt=None)

    monkeypatch.setattr(gate, "invoke", partial)
    svc = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    result = svc.run(env["spec"])
    assert result["usage"]["tokens"] == 16
    assert result["usage"]["settled"] == 1
    (row,) = result["archives"]
    a = row["archive"]
    assert a["failure_codes"] == ["CALL_REJECTED"]
    assert a["role_calls"][0]["decision"] is None
    assert mission.replay_frozen_round(a)["digest"] == a["replay"]["digest"]
    assert svc.run(env["spec"]) == result
    assert len(env["sent"]) == 1


@pytest.mark.parametrize("unavailable", [False, True])
def test_v33_t19_insufficient_wire_grant_is_rejected_before_call(
    tmp_path, monkeypatch, unavailable
):
    monkeypatch.setattr(lab, "_TMP", tmp_path)
    env = lab._env("small", mode="TEST_TRANSPORT", evaluation_config=True, monkeypatch=monkeypatch)
    host = env["host"]
    gate = host.v2_call_gate
    permit = host.v2_permit
    reads = []

    def small(*args):
        return replace(permit(*args), max_input_tokens=5)

    original = gate.recorded_result

    def read(request):
        reads.append(request.intent_key)
        if unavailable:
            raise sqlite3.OperationalError("cannot read fixture")
        return original(request)

    monkeypatch.setattr(gate, "recorded_result", read)
    svc = MissionService(
        (replace(host, explore=True, v2_permit=small),),
        env["authorizer"],
        "local-fixture",
        pipeline="AUTONOMOUS_V2",
    )
    result = svc.run(env["spec"])
    (entry,) = result["archives"]
    frozen = entry["archive"]
    (call,) = frozen["role_calls"]
    assert frozen["failure_codes"] == ["INVALID_PERMIT"]
    assert call["usage"]["state"] == "NOT_SENT" and call["usage"]["sent"] is False
    assert result["usage"]["calls"] == result["usage"]["unknown_dispatches"] == 0
    assert result["usage"]["pending_units"] == 0 and not env["sent"] and not reads
    assert mission.replay_frozen_round(frozen)["digest"] == frozen["replay"]["digest"]
