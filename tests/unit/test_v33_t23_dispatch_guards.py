"""Real graph interruptions and live family limits after a sealed evaluation."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from poc.backtest import lab_stock_evaluation as api
from poc.model_gateway.research_roles_v2 import read_role_calls
from poc.research import autonomous_mission as mission
from poc.research import opportunity_probe, opportunity_search, stock_graph
from poc.research.mission_service import MissionService
from poc.research.trial_ledger import TrialLedger
from poc.scheduler.agent_roster import AgentId
from scripts.run_autonomous_research import _v2_mock

from .test_m04_agent_dispatcher import graph_fixture
from .test_r2_stock_evaluation import evaluation_fixture


def trial_count(app):
    with closing(sqlite3.connect(app._lineage)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='aqs_training_trials'").fetchone():
            return db.execute("SELECT count(*) FROM aqs_training_trials").fetchone()[0]
        return 0


@pytest.mark.parametrize("role", [AgentId.A02, AgentId.A04])
@pytest.mark.parametrize("loss", ["pause", "expiry", "stop"])
def test_v33_t23_revoked_role_cannot_start_next_action(tmp_path, monkeypatch, role, loss):
    svc, spec, host = graph_fixture(tmp_path, "return")
    clock = [int(stock_graph.time())]
    monkeypatch.setattr(stock_graph, "time", lambda: clock[0])
    events = []

    def late(req, messages):
        response = _v2_mock(req, messages)
        if req.role is role:
            state = app.read()
            if loss == "pause":
                app.pause()
                app.resume()
            elif loss == "expiry":
                clock[0] = state["nodes"][state["current"]]["deadline"] + 1
            else:
                svc.stop(spec.mission_id)
            events.append(loss)
        return response

    def unexpected(*args, **kwargs):
        events.append("new work")
        raise AssertionError("action after revocation")

    owner, action = (
        (mission, "begin_lineage")
        if role is AgentId.A02
        else (opportunity_search, "run_comparison")
    )
    monkeypatch.setattr(owner, action, unexpected)
    host = replace(host, v2_mock=late)
    svc = MissionService((host,), svc._authorizer, "local-fixture", pipeline="AUTONOMOUS_V2")
    app = svc.open_graph(spec)
    end = app.run()
    assert events == [loss] and trial_count(app) == 0
    assert len(read_role_calls(host.control, spec.mission_id)) == (3 if role is AgentId.A02 else 4)
    if loss == "stop":
        assert end["status"] == "STOPPED" and "archive" not in end["outputs"]
    else:
        assert end["status"] == "FAILED"
        assert end["reason"] == ("DISPATCH_INTERRUPTED" if loss == "pause" else "LEASE_EXPIRED")
        assert end["outputs"]["archive"]["payload"]["detail"]["failure"]
    assert app.run() == end


@pytest.mark.parametrize(
    "boundary,next_action",
    [
        ("replay_strategy", "replay_strategy"),
        ("compile_strategy_artifact", "seal_candidate"),
        ("seal_candidate", "scan_lab_stocks"),
        ("scan_lab_stocks", "evaluate_candidate_oos"),
    ],
)
def test_v33_t23_revocation_between_computations(tmp_path, monkeypatch, boundary, next_action):
    svc, spec, _ = graph_fixture(tmp_path, "arm")
    app = svc.open_graph(spec)
    for _ in range(5 if boundary == "replay_strategy" else 6):
        state = app.step()
    assert state["current"] == ("build" if boundary == "replay_strategy" else "evaluate")
    owner = opportunity_probe.runtime if boundary == "replay_strategy" else mission
    original = getattr(owner, boundary)
    events = []

    def revoke(*args, **kwargs):
        value = original(*args, **kwargs)
        events.append(boundary)
        app.pause()
        app.resume()
        return value

    def unexpected(*args, **kwargs):
        events.append(next_action)
        raise AssertionError("second action")

    monkeypatch.setattr(owner, boundary, revoke)
    if next_action != boundary:
        monkeypatch.setattr(owner, next_action, unexpected)
    state = app.run()
    assert events == [boundary]
    assert state["status"] == "FAILED" and state["reason"] == "DISPATCH_INTERRUPTED"
    assert trial_count(app) == (0 if boundary == "replay_strategy" else 1)
    assert (
        not app._paths["ledger_path"].exists()
        or not TrialLedger(app._paths["ledger_path"]).protocol_ids()
    )


@pytest.mark.parametrize("limit,steps", [(36, 7), (18, 7), (18, 10)])
def test_v33_t23_live_capacity_and_immutable_history(tmp_path, limit, steps):
    svc, spec, host = graph_fixture(tmp_path, "earlier", limit=limit)
    app = svc.open_graph(spec)
    for _ in range(steps):
        state = app.step()
    assert state["current"] == ("risk" if steps == 7 else "archive")
    pid = state["outputs"]["evaluate"]["payload"]["detail"]["protocol_id"]
    original = api.read_stock_assessment(pid, **app._paths)
    second = replace(
        evaluation_fixture(shift=600), symbol=host.graph.study.symbol, trial_limit=limit
    )
    later = api.run_stock_assessment(second, **app._paths)
    assert later["family_statistical_trials"] == 18
    assert api.read_stock_assessment(pid, **app._paths) == original
    result = app.run()
    if limit == 18:
        assert result["reason"] == "FAMILY_LIMIT" and result["status"] == "FAILED"
        assert "decide" not in result["outputs"]
        assert result["outputs"]["archive"]["payload"]["detail"]["failure"]
        assert len(read_role_calls(host.control, spec.mission_id)) == 4
    else:
        assert result["status"] == "COMPLETED"
    assert svc.open_graph(spec).run() == result


@pytest.mark.parametrize("phase", ["A09", "decide"])
def test_v33_t23_limit_during_or_after_archive_blocks_success(tmp_path, phase):
    svc, spec, host = graph_fixture(tmp_path, "latecap", limit=18)
    other = replace(evaluation_fixture(shift=600), symbol=host.graph.study.symbol, trial_limit=18)

    def exhaust():
        later = api.run_stock_assessment(other, **app._paths)
        assert later["limit_reached"] and later["family_statistical_trials"] == 18

    app = svc.open_graph(spec)
    invoke = app._runner._call_role

    def after_settlement(req):
        response = invoke(req)
        if phase == "A09" and req.role is AgentId.A09:
            exhaust()
        return response

    app._runner._call_role = after_settlement
    if phase == "decide":
        for _ in range(11):
            state = app.step()
        assert state["current"] == "decide"
        exhaust()
    end = app.run()
    assert end["status"] == "FAILED" and end["reason"] == "FAMILY_LIMIT"
    if phase == "A09":
        assert end["outputs"]["archive"]["payload"]["detail"]["failure"] is True
        assert "decide" not in end["outputs"]
    else:
        assert end["outputs"]["archive"] == state["outputs"]["archive"]
        assert end["outputs"]["decide"]["payload"]["status"] != "PASS"
    assert svc.open_graph(spec).run() == end
    assert len(read_role_calls(host.control, spec.mission_id)) == 5


@pytest.mark.parametrize(
    "boundary", ["role", "registry", "seal", "oos", "replay", "train", "stress"]
)
def test_v33_t23_revocation_inside_reserved_operations(tmp_path, monkeypatch, boundary):
    from poc.backtest import outer_study
    from poc.model_gateway.research_roles_v2 import V2CallLedger
    from poc.research import strategy_runtime as rt
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    svc, spec, host = graph_fixture(tmp_path, "reserve")
    app = svc.open_graph(spec)
    for _ in range(1 if boundary == "role" else 6):
        state = app.step()
    assert state["current"] == ("scan" if boundary == "role" else "evaluate")
    register = SyntheticExperimentRegister
    owner, name, target, action = {
        "role": (V2CallLedger, "reserve", app._runner._call_role.__self__, "_mock"),
        "registry": (rt, "_self_test_digest", rt, "register_artifact_v2"),
        "seal": (rt, "_revalidate_artifact", register, "seal_candidate"),
        "oos": (register, "claim_start", rt, "replay_strategy"),
        "replay": (rt, "replay_strategy", register, "finish"),
        "train": (TrialLedger, "begin", api, "score_window"),
        "stress": (TrialLedger, "begin", outer_study, "stock_stress_case"),
    }[boundary]
    before, after = getattr(owner, name), getattr(target, action)
    events = []

    def interrupt(*args, **kwargs):
        value = before(*args, **kwargs)
        if boundary == "stress" and kwargs["stage"] != "DIAGNOSTIC":
            return value
        events.append(app.pause()["status"])
        app.resume()
        return value

    def watch(*args, **kwargs):
        events.append(args[2].kind.value if action == "finish" else action)
        return after(*args, **kwargs)

    monkeypatch.setattr(owner, name, interrupt)
    monkeypatch.setattr(target, action, watch)
    end = app.run()
    assert end["reason"] == "DISPATCH_INTERRUPTED" and end["status"] == "FAILED"
    assert events == (["PAUSED", "CANCELLED"] if boundary == "replay" else ["PAUSED"])
    if boundary == "role":
        (call,) = read_role_calls(host.control, spec.mission_id)
        assert call["status"] == "REJECTED" and call["transport"]["state"] == "NOT_SENT"
        detail = end["outputs"]["archive"]["payload"]["detail"]
        assert detail["model_calls"] == 0 and detail["not_sent_calls"] == [call["call_id"]]
    if boundary in ("oos", "replay"):
        with closing(sqlite3.connect(app._runner._db)) as db:
            (protocol,) = db.execute("SELECT id FROM synthetic_protocols").fetchone()
        (attempt,) = register(app._runner._db).attempts(protocol)
        assert attempt.outcome.kind == "CANCELLED"
    if boundary in ("train", "stress"):
        ledger = TrialLedger(app._paths["ledger_path"])
        (pid,) = ledger.protocol_ids()
        last = ledger.export(pid)["attempts"][-1]
        assert last["state"] == "FAILED" and "result" not in last["evidence"]
    assert app.run() == end
