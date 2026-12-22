"""T19-01C. Only a reproducible strategy diagnosis can justify a repair round."""

import json
import sqlite3
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from poc.research import autonomous_mission as mission
from poc.research import opportunity_search as search
from poc.research.mission_service import MissionService
from poc.scheduler.task_requests import failure_result
from scripts.run_autonomous_research import _v2_mock

from . import test_v33_mission_e2e as e2e
from . import test_v33_opportunities as lab


def _transport(tmp_path, patch, fault):
    patch.setattr(e2e, "_TMP", tmp_path)
    env = e2e._env(
        fault,
        mission_id=fault,
        mode="TEST_TRANSPORT",
        evaluation_config=True,
        variant="invalid_strategy_round1" if fault == "operator" else "normal",
        rounds=2,
        monkeypatch=patch,
    )
    host = env["host"]
    days = tuple(host.calendar[0] + timedelta(days=i) for i in range(48))
    host = replace(host, explore=True, calendar=days)
    rows = ["日期,股票代码,开盘,收盘,最高,最低,成交量"]
    for index, day in enumerate(days):
        i = index % 24
        price = lab.CLOSE[i] if i < 12 else 20 + i
        volume = lab.VOLUME[i] if i < 12 else 50 + i
        rows.append(f"{day.date()},000001,{price},{price},{price},{price},{volume}")
    (host.root / "000001.csv").write_text("\n".join(rows) + "\n", encoding="utf8")
    gate = host.v2_call_gate
    invoke, fixture = gate.invoke, gate.transport._fixture
    sent = []

    def dispatch(request, payload):
        sent.append((request.round_id, request.role))
        raw, inputs, outputs = fixture(request, payload)
        if (request.round_id, request.role) == ("1", "A04"):
            if fault == "timeout":
                raise TimeoutError
            if fault == "overrun":
                inputs = json.loads(payload)["role_limits"]["input"] + 1
            if fault == "json":
                raw = b"{"
            if fault == "error-envelope":
                raw = b'{"schema":"Error.v1","error":"transport timeout"}'
            if fault == "orphan":
                raw = b'{"entry":"gateway failed"}'
            if fault == "malformed":
                raw = e2e._raw({**json.loads(raw), "market": []}).encode()
            if fault == "field":
                body = json.loads(raw)
                body["entry"][1][1] = "bad_field"
                raw = e2e._raw(body).encode()
        return raw, inputs, outputs

    def lose(request, payload):
        result = invoke(request, payload)
        if (request.round_id, request.role) == ("1", "A04"):
            assert result.state == "SETTLED"
            raise RuntimeError("lost return")
        return result

    def unavailable(request):
        raise sqlite3.OperationalError("lookup unavailable")

    patch.setattr(gate.transport, "_fixture", dispatch)
    if fault in ("lost", "lost-read"):
        patch.setattr(gate, "invoke", lose)
    if fault == "lost-read":
        patch.setattr(gate, "recorded_result", unavailable)
    if fault == "quota":
        policy = gate.policy
        patch.setattr(gate, "policy", lambda c, r: replace(policy(c, r), max_calls=3))
    if fault == "permit":
        permit = host.v2_permit

        def invalid(request, attempt, digest):
            auth = permit(request, attempt, digest)
            return replace(auth, role="A01") if auth.role == "A04" else auth

        host = replace(host, v2_permit=invalid)
    service = MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")
    return service, env["spec"], sent


@pytest.mark.parametrize(
    "fault,reason,code,count",
    [
        ("lost", "ROLE_REJECTED", "CALL_REJECTED", 4),
        ("lost-read", "ROLE_REJECTED", "CALL_UNSETTLED", 4),
        ("timeout", "ROLE_REJECTED", "CALL_UNSETTLED", 4),
        ("permit", "ROLE_REJECTED", "INVALID_PERMIT", 3),
        ("json", "ROLE_REJECTED", "INVALID_JSON", 4),
        ("error-envelope", "ROLE_REJECTED", "UNKNOWN_TOP_LEVEL_FIELD", 4),
        ("malformed", "ROLE_REJECTED", "INVALID_OUTPUT", 4),
        ("orphan", "ROLE_REJECTED", "MISSING_KEY", 4),
        ("overrun", "ROLE_REJECTED", "TOKEN_BOUND_EXCEEDED", 4),
        ("operator", "STRATEGY_REJECTED", "UNKNOWN_OPERATOR", 4),
        ("quota", "BUDGET_EXHAUSTED", "BUDGET_EXHAUSTED", 3),
    ],
)
def test_v33_t19_a04_stop_without_repair(tmp_path, monkeypatch, fault, reason, code, count):
    service, spec, sent = _transport(tmp_path, monkeypatch, fault)
    result = service.run(spec)
    assert (result["state"], result["reason"]) == ("FAILED", reason)
    (row,) = result["archives"]
    archive = row["archive"]
    assert archive["failure_codes"] == [code]
    call = archive["role_calls"][-1]
    assert (call["role"], call["status"], call["error_code"]) == ("A04", "REJECTED", code)
    assert call["call_ref"] is call["decision"] is None
    if fault == "lost-read":
        assert call["usage"]["sent"] is None and call["usage"]["state"] == "UNKNOWN"
    if fault in ("lost", "overrun"):
        assert call["usage"]["state"] == "SETTLED" and call["raw"] is None
    assert archive["exploration"]["stats"]["compute_runs"] == 0
    assert bool(archive["exploration"]["capability_request"]) == (fault == "operator")
    assert archive["evaluation"] is archive["strategy"] is None
    assert mission.replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]
    for state in (
        service.status(spec.mission_id),
        service.tick(spec.mission_id),
        service.run(spec),
    ):
        assert (state["state"], state["reason"]) == ("FAILED", reason)
        assert len(state["round_refs"]) == 1
    assert sent == [("1", role) for role in ("A01", "A00", "A02", "A04")][:count]


def test_v33_t19_a04_repair_after_diagnosis(tmp_path, monkeypatch):
    service, spec, sent = _transport(tmp_path, monkeypatch, "field")
    first, second = [row["archive"] for row in service.run(spec)["archives"]]
    assert first["reason"] == "STRATEGY_REJECTED" and first["failure_codes"] == ["UNKNOWN_FIELD"]
    assert second["decision"]["action"] == "CHANGE_METHOD"
    assert ("2", "A04") in sent and second["evaluation"]
    mission.replay_frozen_round(second, parent=first)


def _broken_fixture(request, messages):
    if request.role.value == "A04" and request.round_no == 1:
        raise RuntimeError("mock failed before a response")
    return _v2_mock(request, messages)


def _relabel(archive, reason):
    copy = deepcopy(archive)
    copy["reason"] = reason
    for node in copy["nodes"]:
        if node["state"] == "FAILED":
            summary = f"{reason}:{copy['failure_codes'][0]}"
            node.update(
                terminal_reason=reason,
                summary=summary,
                result_digest=failure_result(summary).digest,
            )
        elif node["state"] == "CANCELLED":
            cancelled = failure_result(f"UPSTREAM_NOT_EXECUTED:{reason}")
            node.update(summary=cancelled.summary, result_digest=cancelled.digest)
    copy["exploration"]["stats"] = search.stats(copy, copy["exploration"])
    copy["replay"]["digest"] = mission._frozen_replay_digest(copy)
    return copy


def test_v33_t19_a04_technical_failure_cannot_be_relabelled(tmp_path):
    service, spec, _ = lab.build(tmp_path, "technical", rounds=2, mock=_broken_fixture)
    service.start(spec)
    service.tick(spec.mission_id)
    archive = service.archive(spec.mission_id)["archives"][0]["archive"]
    assert archive["failure_codes"] == ["FIXTURE_ERROR"]
    mission.replay_frozen_round(archive)
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_relabel(archive, "STRATEGY_REJECTED"))
    assert archive["reason"] == "ROLE_REJECTED"
    assert service.tick(spec.mission_id)["state"] == "FAILED"
    assert len(service.run(spec)["archives"]) == 1


def test_v33_t19_a04_parent_requires_actual_diagnosis(tmp_path):
    def repairable(request, messages):
        reply = _v2_mock(request, messages)
        if request.role.value == "A04" and request.round_no == 1:
            body = json.loads(reply.summary)
            body["entry"] = ["gt", ["field", "bad_field"], ["int", 1]]
            return replace(reply, summary=e2e._raw(body))
        if request.role.value == "A01" and request.round_no == 2:
            raise RuntimeError("stop before A00")
        return reply

    good, spec, _ = lab.build(tmp_path / "good", "parent", rounds=2, mock=repairable)
    parent, child = [entry["archive"] for entry in good.run(spec)["archives"]]
    assert parent["failure_codes"] == ["UNKNOWN_FIELD"]
    assert child["role_calls"][-1]["role"] == "A01"
    mission.replay_frozen_round(child, parent=parent)

    bad, spec, _ = lab.build(tmp_path / "bad", "parent", rounds=2, mock=_broken_fixture)
    bad.start(spec)
    bad.tick(spec.mission_id)
    failed = bad.archive(spec.mission_id)["archives"][0]["archive"]
    assert failed["failure_codes"] == ["FIXTURE_ERROR"]
    child["previous_archive_digest"] = search.digest(failed)
    child["replay"]["digest"] = mission._frozen_replay_digest(child)
    mission.replay_frozen_round(child)
    with pytest.raises(ValueError, match="parent continuation"):
        mission.replay_frozen_round(child, parent=failed)


@pytest.mark.parametrize(
    "status,reason", [("FAILED", "STRATEGY_REJECTED"), ("BACKTESTED", "BACKTEST_LOSS")]
)
def test_v33_t19_a04_direct_tick_checks_frozen_diagnosis(tmp_path, status, reason):
    service, spec, host = lab.build(tmp_path, "stale", rounds=2, mock=_broken_fixture)
    service.start(spec)
    service.tick(spec.mission_id)
    with host.control.engine.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE aqs_v33_rounds SET status=?, reason=? WHERE round_no=1", (status, reason)
        )
    for state in (
        service.status(spec.mission_id),
        service.tick(spec.mission_id),
        service.run(spec),
    ):
        assert (state["state"], state["reason"]) == ("BLOCKED", "ARCHIVE_EVIDENCE_MISMATCH")
        assert len(state["round_refs"]) == 1
