"""Exercise the worker's native T17 DAG on isolated synthetic stock windows."""

import json
from dataclasses import replace

import pytest

from poc.research.autonomous_mission import replay_frozen_round
from poc.research.mission_service import LabHostScope, MissionService, MissionServiceError
from poc.research.mission_spec import MissionLimits, MissionSpec
from poc.scheduler.task_requests import load_task_request, load_task_result
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import OperationBlocked
from scripts.run_autonomous_research import (
    _V2_CALENDAR,
    _V2_REFS,
    _V2_SYMBOLS,
    _v2_mock,
    _workspace_prepare,
)


@pytest.fixture
def native(tmp_path):
    files = _workspace_prepare(tmp_path, write=True, initialize=True)
    host = LabHostScope(
        **_V2_REFS,
        symbols=_V2_SYMBOLS[:1],
        calendar=_V2_CALENDAR,
        root=files["root"],
        store=files["store"],
        journal=files["journal"],
        control=files["control"],
        v2_mock=_v2_mock,
    )
    auth = ServerAuthorizer(
        lambda key: Principal("fixture", Role.HUMAN_ADMIN, "fixture") if key == "fixture" else None
    )
    service = MissionService((host,), auth, "fixture", pipeline="AUTONOMOUS_V2")
    spec = MissionSpec(
        **_V2_REFS,
        schema="MissionSpec.v33",
        mission_id="v33-t31-native",
        mode="AUTONOMOUS",
        market="STOCK",
        periods=("1d",),
        model_source="MOCK",
        data_kind="SYNTHETIC",
        memory_mode="VALIDATED_PLUS_OWN_PREVIOUS",
        limits=MissionLimits(4, 1, 1, 120, 12, 9000, 1, 1, 1800, 0),
        allow_real_transport=False,
        allow_blind=False,
        allow_live_orders=False,
    )
    try:
        yield service, spec, host
    finally:
        files["journal"].engine.dispose()


def test_v33_t31_native_four_rounds_reopen_and_replay(native):
    service, spec, host = native
    mid = spec.mission_id
    assert service.plan(spec)["reason"] == "UNSUPPORTED_LAB_CAPACITY"

    def active(conn, mission_id):
        assert conn.engine is host.journal.engine and mission_id == mid

    assert service.for_worker(active).start(spec)["state"] == "RUNNING"
    seen = set()
    previous = None
    for number in range(1, 5):
        result = service.for_worker(active).tick(mid)
        assert result["state"] == ("COMPLETED" if number == 4 else "RUNNING"), result
        assert len(result["round_refs"]) == number
        assert result["usage"]["model_calls"] == 5 * number
        assert result["usage"]["cost_minor"] == 0
        frozen = service.archive(mid)["archives"][-1]["archive"]
        assert frozen["mission_id"] == mid and frozen["round_no"] == number
        assert frozen["strategy"]["version"] == number
        assert len(frozen["nodes"]) == 9
        for node in frozen["nodes"]:
            tid = node["task_id"]
            assert tid not in seen
            seen.add(tid)
            assert node["state"] == "SUCCEEDED"
            assert load_task_request(host.journal, tid).payload["round_no"] == number
            assert load_task_result(host.journal, tid).digest == node["result_digest"]
        replay = replay_frozen_round(frozen, parent=previous)
        assert replay["terminal_status"] == "BACKTESTED"
        assert replay["parent_check"] == ("VERIFIED" if previous else "NOT_RUN")
        assert replay["evaluation"]["ledger_digest"] == frozen["evaluation"]["ledger_digest"]
        previous = frozen
    with pytest.raises(ValueError):
        replay_frozen_round(previous, parent=service.archive(mid)["archives"][0]["archive"])


def test_v33_t31_native_no_unguarded_dispatch_or_mode_upgrade(native):
    service, spec, host = native
    mid = spec.mission_id
    worker = service.for_worker(lambda conn, mission_id: None)
    for unsupported in (
        replace(spec, model_source="TEST_TRANSPORT"),
        replace(spec, limits=replace(spec.limits, rounds=17)),
        replace(spec, market="FUTURES"),
    ):
        assert worker.plan(unsupported)["state"] == "BLOCKED"
    with pytest.raises(MissionServiceError):
        MissionService((host,)).for_worker(lambda conn, mission_id: None)
    brief = replace(spec, limits=replace(spec.limits, rounds=1))
    worker.start(brief)
    with pytest.raises(MissionServiceError):
        service.tick(mid)
    with pytest.raises(MissionServiceError):
        service.run(brief)
    with pytest.raises(MissionServiceError):
        worker.run(brief)
    assert service.status(mid)["usage"]["dispatch_ticks"] == 0
    assert worker.tick(mid)["state"] == "COMPLETED"


def test_v33_t31_native_lost_guard_no_dispatch_or_receipt(native):
    service, spec, host = native
    mid = spec.mission_id
    sent = []

    def revoke(request, messages):
        sent.append(request.role.value)
        return _v2_mock(request, messages)

    def lease(conn, mission_id):
        if sent:
            raise OperationBlocked("lease lost")

    service = MissionService(
        (replace(host, v2_mock=revoke),), service._authorizer, "fixture", pipeline="AUTONOMOUS_V2"
    )
    worker = service.for_worker(lease)
    worker.start(spec)
    with pytest.raises(OperationBlocked, match="lease lost"):
        worker.tick(mid)
    assert sent == ["A01"]
    result = service.archive(mid)
    assert result["state"] == "BLOCKED"
    assert result["usage"]["model_calls"] == 1
    assert not result["archives"]
    with pytest.raises(MissionServiceError):
        worker.tick(mid)


@pytest.mark.parametrize(("number", "action"), [(1, "NO_OP"), (2, "WAIT_NEW_DATA")])
def test_v33_t31_native_wait_consumes_one_window(native, number, action):
    service, spec, host = native
    mid = spec.mission_id

    def pause(request, messages):
        answer = _v2_mock(request, messages)
        if request.round_no == number and request.role.value == "A00":
            body = json.loads(answer.summary)
            body.update(
                action=action,
                selected_ref=None,
                expected_information=0.0,
                rejected_reasons={
                    topic: {"code": "LOWER_NOVELTY", "detail": "No new information"}
                    for topic in body["alternatives"]
                },
            )
            return replace(answer, summary=json.dumps(body, separators=(",", ":")))
        return answer

    service = MissionService(
        (replace(host, v2_mock=pause),), service._authorizer, "fixture", pipeline="AUTONOMOUS_V2"
    )
    worker = service.for_worker(lambda conn, mission_id: None)
    worker.start(spec)
    for _ in range(number):
        result = worker.tick(mid)
    assert result["state"] == "WAITING" and result["reason"] == f"A00_{action}"
    before = service.archive(mid)["archives"][-1]["archive"]
    assert before["evaluation"] is None and before["terminal_status"] == "NO_OP"
    assert worker.tick(mid)["state"] == "RUNNING"
    after = service.archive(mid)["archives"][-1]["archive"]
    assert after["window"]["train"][0] > before["window"]["oos"][-1]
    assert after["round_no"] == number + 1
    assert replay_frozen_round(after, parent=before)["terminal_status"] == "BACKTESTED"


def test_v33_t31_native_revision_respects_mission_compute_limit(native):
    service, spec, host = native
    bars = host.root / "000001.csv"
    lines = bars.read_text(encoding="utf-8").splitlines()
    for index, price in enumerate((20, 10, 5), 4):
        day = _V2_CALENDAR[index].date()
        lines[index + 1] = f"{day},000001,{price},{price},{price},{price},100"
    bars.write_text("\n".join(lines) + "\n", encoding="utf-8")
    worker = service.for_worker(lambda conn, mission_id: None)
    worker.start(replace(spec, limits=replace(spec.limits, max_compute_runs=4)))
    mid = spec.mission_id
    worker.tick(mid)
    previous = service.archive(mid)["archives"][0]["archive"]
    assert previous["reason"] == "BACKTEST_LOSS"
    result = worker.tick(mid)
    assert result["state"] == "FAILED" and result["reason"] == "BUDGET_EXHAUSTED"
    frozen = service.archive(mid)["archives"][1]["archive"]
    assert not any(call["role"] == "A04" for call in frozen["role_calls"])
    assert replay_frozen_round(frozen, parent=previous)["reason"] == "BUDGET_EXHAUSTED"
