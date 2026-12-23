"""T23 F05 · synthetic planning and dispatch must agree before any role runs."""

from dataclasses import replace

import pytest

from poc.research.autonomous_mission import read_role_calls
from poc.research.mission_service import MissionService

from .test_m04_agent_dispatcher import graph_fixture
from .test_v33_t20_experience import prepare


def _snapshot(root):
    return {
        path.relative_to(root): (
            path.stat().st_mtime_ns,
            path.read_bytes() if path.is_file() else None,
        )
        for path in root.rglob("*")
    }


@pytest.mark.parametrize("trials, compute", [(9, 42), (10, 41), (10, 42)])
def test_v33_t23_budget_boundary(tmp_path, trials, compute):
    svc, spec, host = graph_fixture(tmp_path, "boundary", compute=compute)
    spec = replace(spec, limits=replace(spec.limits, strategy_trials_per_round=trials))
    before = _snapshot(tmp_path)
    result = svc.plan(spec)
    assert result == svc.plan(spec)
    assert _snapshot(tmp_path) == before
    app = svc.open_graph(spec)
    assert not read_role_calls(host.control, spec.mission_id)
    assert not any(path.exists() for path in app._paths.values())
    state = app.run()
    if trials < 10 or compute < 42:
        assert state["status"] == "FAILED" and state["reason"] == "BUDGET_EXHAUSTED"
        assert not read_role_calls(host.control, spec.mission_id)
        assert not any(path.exists() for path in app._paths.values())
        assert "scan" not in state["outputs"]
        assert "evaluate" not in state["outputs"]
        build = state["nodes"]["build"]
        assert build["dispatched"] is False and build["attempts"] == 0
        admission = state["outputs"]["build"]
        assert admission["schema"] == "MissionAdmission.v1"
        assert admission["inputs"] == {"pool": state["outputs"]["pool"]["digest"]}
        detail = admission["payload"]["detail"]
        assert detail["reason"] == "BUDGET_EXHAUSTED" and detail["executed"] is False
        assert detail["workload"] == result["plan"]["workload"]
        assert state["outputs"]["archive"]["payload"]["detail"]["failure"]
        assert result["state"] == "BLOCKED" and result["reason"] == "BUDGET_EXHAUSTED"
        assert svc.open_graph(spec).run() == state
        assert not read_role_calls(host.control, spec.mission_id)
    else:
        assert state["status"] == "COMPLETED"
        actual = state["outputs"]["evaluate"]["payload"]["detail"]
        assert actual["statistical_trials"] == 10 and actual["compute_runs"] == 42
        assert result["state"] == "PLANNED"
    plan = result["plan"]
    assert plan["strategy_trials_per_round"] == 10 and plan["compute_runs_upper"] == 42
    assert plan["folds_per_round"] == 3 and plan["stress_per_round"] == 21
    counts = plan["workload"]
    assert counts["statistical_trials"] == 10 and counts["compute_runs"] == 42
    assert counts["candidate"]["statistical_trials"] == 1
    assert counts["candidate"]["compute_runs"] == 3
    assert counts["study"]["statistical_trials"] == 9
    assert counts["study"]["compute_runs"] == 39
    assert counts["study"]["folds"] == 3 and counts["study"]["stress_runs"] == 21


def test_v33_t23_budget_follows_registered_grid(tmp_path):
    svc, spec, host = graph_fixture(tmp_path, "shortgrid", compute=39)
    study = replace(host.graph.study, search_bps=(50, 200))
    host = replace(host, graph=replace(host.graph, study=study))
    svc = MissionService((host,), svc._authorizer, "local-fixture", pipeline="AUTONOMOUS_V2")
    spec = replace(spec, limits=replace(spec.limits, strategy_trials_per_round=7))
    plan = svc.plan(spec)
    assert plan["state"] == "PLANNED"
    assert plan["plan"]["strategy_trials_per_round"] == 7
    assert plan["plan"]["compute_runs_upper"] == 39
    state = svc.open_graph(spec).run()
    actual = state["outputs"]["evaluate"]["payload"]["detail"]
    assert actual["statistical_trials"] == 7 and actual["compute_runs"] == 39
    before = _snapshot(tmp_path)
    assert svc.plan(spec) == plan
    assert _snapshot(tmp_path) == before


def test_v33_t23_budget_rejects_known_study_limit(tmp_path):
    svc, spec, host = graph_fixture(tmp_path, "studycap", limit=8)
    before = _snapshot(tmp_path)
    result = svc.plan(spec)
    assert _snapshot(tmp_path) == before
    assert result["state"] == "BLOCKED" and result["reason"] == "STUDY_UNAVAILABLE"
    assert result["plan"]["workload"]["study"]["statistical_trials"] == 9
    state = svc.open_graph(spec).run()
    assert state["status"] == "FAILED" and state["reason"] == "STUDY_UNAVAILABLE"
    assert not read_role_calls(host.control, spec.mission_id)


def test_v33_t23_budget_without_graph_retains_single_candidate(tmp_path):
    svc, spec = prepare(tmp_path, "plain", None)
    result = svc.plan(spec)
    assert result["state"] == "PLANNED"
    assert result["plan"]["strategy_trials_per_round"] == 1
    assert result["plan"]["compute_runs_upper"] == spec.limits.max_compute_runs
    assert "workload" not in result["plan"]
