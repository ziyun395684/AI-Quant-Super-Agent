import pytest
from sqlalchemy import create_engine

from poc.scheduler.agent_dispatcher import DispatchRejected, SyntheticAgentDispatcher
from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import TaskState, TransitionDenied

RESULT = "a" * 64
CHECKPOINT = "b" * 64


def setup(path):
    engine = create_engine(f"sqlite+pysqlite:///{path}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    dispatcher = SyntheticAgentDispatcher(journal)
    return engine, journal, dispatcher


def test_dispatch_routes_and_claims_correct_agent_lease(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "dispatch.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    dispatch = dispatcher.claim("task-1", WorkType.BACKTEST, revision=0, now=10)
    assert dispatch.assignment.agent_id is AgentId.A05
    assert dispatch.lease.worker_id == "A05"
    assert journal.load("task-1").state is TaskState.RUNNING
    engine.dispose()


def test_dispatch_supports_heartbeat_checkpoint_and_success(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "lifecycle.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    dispatch = dispatcher.claim("task-1", WorkType.STRATEGY_IMPLEMENTATION, revision=0, now=10)
    dispatch = dispatcher.heartbeat(dispatch, now=12)
    dispatch = dispatcher.checkpoint(dispatch, CHECKPOINT, now=13)
    finished = dispatcher.succeed(dispatch, RESULT, now=14)
    assert finished.state is TaskState.SUCCEEDED
    assert finished.result == RESULT
    assert finished.checkpoint == CHECKPOINT
    engine.dispose()


def test_expired_or_replaced_lease_cannot_complete(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "expired.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=5, retry_delay=2, now=10)
    dispatch = dispatcher.claim("task-1", WorkType.BACKTEST, revision=0, now=10)
    journal.transition("task-1", __import__("poc.scheduler.task_journal", fromlist=["Command"]).Command(
        __import__("poc.scheduler.task_journal", fromlist=["Action"]).Action.EXPIRE, 1, 15
    ))
    with pytest.raises(DispatchRejected):
        dispatcher.succeed(dispatch, RESULT, now=16)
    engine.dispose()


def test_tool_allowlist_rejected_before_task_claim(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "tools.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    from poc.scheduler.agent_roster import RoutingRejected
    with pytest.raises(RoutingRejected):
        dispatcher.claim("task-1", WorkType.STRATEGY_IMPLEMENTATION, revision=0, now=10,
                         required_tools=frozenset({"broker.live_order"}))
    assert journal.load("task-1").state is TaskState.READY
    engine.dispose()


def test_dispatch_receipt_cannot_be_used_for_another_task(tmp_path):
    from dataclasses import replace

    engine, journal, dispatcher = setup(tmp_path / "wrong-task.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    journal.create("task-2", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    dispatch = dispatcher.claim("task-1", WorkType.BACKTEST, revision=0, now=10)
    forged = replace(
        dispatch,
        assignment=replace(dispatch.assignment, task_id="task-2"),
    )
    with pytest.raises(DispatchRejected):
        dispatcher.succeed(forged, RESULT, now=11)
    engine.dispose()


def test_assignment_survives_restart_and_cannot_be_rerouted(tmp_path):
    from poc.scheduler.task_journal import Action, Command
    path = tmp_path / "binding.sqlite"
    engine, journal, dispatcher = setup(path)
    journal.create("task-1", max_attempts=2, lease_duration=5, retry_delay=2, now=10)
    dispatcher.claim("task-1", WorkType.BACKTEST, revision=0, now=10)
    journal.transition("task-1", Command(Action.EXPIRE, 1, 15))
    engine.dispose()
    engine, journal, dispatcher = setup(path)
    current = journal.load("task-1")
    with pytest.raises(TransitionDenied, match="assignment mismatch"):
        dispatcher.claim("task-1", WorkType.HYPOTHESIS, revision=current.revision, now=20)
    with pytest.raises(TransitionDenied, match="assignment mismatch"):
        journal.transition("task-1", Command(Action.CLAIM, current.revision, 20, worker_id="A05"))
    receipt = dispatcher.claim("task-1", WorkType.BACKTEST, revision=current.revision, now=20)
    assert receipt.lease.worker_id == "A05"
    engine.dispose()


def test_forged_tool_scope_cannot_complete(tmp_path):
    from dataclasses import replace
    engine, journal, dispatcher = setup(tmp_path / "forged.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    receipt = dispatcher.claim("task-1", WorkType.BACKTEST, revision=0, now=10)
    forged = replace(receipt, assignment=replace(receipt.assignment, required_tools=frozenset({"broker.live_order"})))
    with pytest.raises(DispatchRejected, match="durable binding"):
        dispatcher.succeed(forged, RESULT, now=11)
    assert journal.load("task-1").state is TaskState.RUNNING
    engine.dispose()


def test_journal_rejects_invalid_first_assignment(tmp_path):
    from poc.scheduler.task_journal import Action, Command
    engine, journal, _dispatcher = setup(tmp_path / "invalid.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    with pytest.raises(TransitionDenied, match="assignment policy"):
        journal.transition("task-1", Command(Action.CLAIM, 0, 10, worker_id="A02"),
                           assignment={"agent_id": "A02", "work_type": "BACKTEST", "required_tools": []})
    assert journal.assignment("task-1") is None
    assert journal.load("task-1").state is TaskState.READY
    engine.dispose()


def test_dependencies_gate_claim_and_survive_restart(tmp_path):
    path = tmp_path / "dependencies.sqlite"
    engine, journal, dispatcher = setup(path)
    args = {"max_attempts": 2, "lease_duration": 10, "retry_delay": 2, "now": 10}
    journal.create("parent", **args)
    journal.create("child", depends_on=("parent",), **args)
    with pytest.raises(TransitionDenied, match="dependency"):
        dispatcher.claim("child", WorkType.BACKTEST, revision=0, now=10)
    assert journal.assignment("child") is None
    engine.dispose()
    engine, journal, dispatcher = setup(path)
    parent = dispatcher.claim("parent", WorkType.DATA_RESEARCH, revision=0, now=10)
    dispatcher.succeed(parent, RESULT, now=11)
    child = dispatcher.claim("child", WorkType.BACKTEST, revision=0, now=12)
    assert child.task.state is TaskState.RUNNING
    engine.dispose()


def test_invalid_dependencies_do_not_create_task(tmp_path):
    engine, journal, _dispatcher = setup(tmp_path / "invalid-deps.sqlite")
    args = {"max_attempts": 1, "lease_duration": 10, "retry_delay": 2, "now": 10}
    for deps in [("child",), ("missing",), ("missing", "missing")]:
        with pytest.raises(TransitionDenied):
            journal.create("child", depends_on=deps, **args)
        with pytest.raises(TransitionDenied):
            journal.load("child")
    engine.dispose()


def test_failed_parent_blocks_downstream(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "failed-deps.sqlite")
    args = {"max_attempts": 1, "lease_duration": 10, "retry_delay": 2, "now": 10}
    journal.create("parent", **args)
    journal.create("child", depends_on=("parent",), **args)
    parent = dispatcher.claim("parent", WorkType.DATA_RESEARCH, revision=0, now=10)
    dispatcher.fail(parent, now=11)
    with pytest.raises(TransitionDenied, match="dependency"):
        dispatcher.claim("child", WorkType.BACKTEST, revision=0, now=12)
    engine.dispose()


def test_recover_claim_uses_persisted_route_after_restart(tmp_path):
    from poc.scheduler.task_journal import Action, Command
    path = tmp_path / "recover-route.sqlite"
    engine, journal, dispatcher = setup(path)
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    first = dispatcher.claim("task-1", WorkType.BACKTEST, revision=0, now=10,
                              required_tools=frozenset({"backtest.run.synthetic"}))
    journal.transition("task-1", Command(Action.EXPIRE, first.task.revision, 20))
    engine.dispose()
    engine, journal, dispatcher = setup(path)
    current = journal.load("task-1")
    recovered = dispatcher.recover_claim("task-1", revision=current.revision, now=22)
    assert recovered.assignment == first.assignment
    assert recovered.lease.generation == 2
    assert recovered.lease.worker_id == "A05"
    engine.dispose()


def test_recovery_does_not_accept_missing_or_corrupt_assignment(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "missing-route.sqlite")
    journal.create("task-1", max_attempts=2, lease_duration=10, retry_delay=2, now=10)
    with pytest.raises(DispatchRejected, match="missing or malformed"):
        dispatcher.recover_claim("task-1", revision=0, now=10)
    engine.dispose()


def graph_fixture(
    tmp_path,
    name,
    *,
    mode="CANDIDATE",
    audit=True,
    replay=True,
    limit=36,
    compute=60,
    calls=12,
    memory=None,
    shift=0,
    shock=False,
    deadline=None,
):
    from dataclasses import replace
    from time import time

    from poc.research.mission_service import MissionService
    from poc.research.stock_graph import ContractGate, StockGraphHost

    from .test_r2_stock_evaluation import evaluation_fixture
    from .test_v33_t20_experience import prepare

    service, spec = prepare(tmp_path, name, memory, shift=shift, compute=compute, calls=calls)
    base = service._scopes[0]
    study = evaluation_fixture(
        shift=500, **({"outcome": (100, 110, 5000, 2500, 140, 139, 120)} if shock else {})
    )
    graph = StockGraphHost(
        study=replace(study, mission=name, symbol=base.symbols[0], trial_limit=limit),
        approval_until=int(time()) + 300 if deadline is None else deadline,
        mode=mode,
        audit=ContractGate(AgentId.A06) if audit else None,
        replay=ContractGate(AgentId.A08) if replay else None,
    )
    spec = replace(spec, limits=replace(spec.limits, strategy_trials_per_round=10))
    host = replace(base, graph=graph)
    return (
        MissionService((host,), service._authorizer, "local-fixture", pipeline="AUTONOMOUS_V2"),
        spec,
        host,
    )


def test_v33_t23_ten_roles_real_mission_and_contracts(tmp_path):
    from poc.research.autonomous_mission import read_role_calls

    svc, spec, host = graph_fixture(tmp_path, "all")
    app = svc.open_graph(spec)
    state = app.run()
    assert state["status"] == "COMPLETED", state.get("reason")
    outputs = state["outputs"]
    assert {v["owner"] for v in outputs.values()} == {r.value for r in AgentId}
    assert all(v["mission"] == spec.mission_id and v["round_no"] == 1 for v in outputs.values())
    details = {k: v["payload"]["detail"] for k, v in outputs.items()}
    assert details["audit"]["source"] == details["replay"]["source"] == "CONTRACT_FIXTURE"
    assert details["evaluate"]["summary"]["fills"] > 0
    assert details["evaluate"]["compute_runs"] == 42
    assert details["risk"]["assessment"] == "EXPLORATORY_PASS"
    assert not details["archive"]["promotion_allowed"]
    assert details["decide"]["action"] == "WAIT_NEW_DATA"
    assert len(read_role_calls(host.control, spec.mission_id)) == 5
    assert svc.open_graph(spec).run() == state
    assert len(read_role_calls(host.control, spec.mission_id)) == 5
    with pytest.raises(ValueError):
        svc.run(spec)


@pytest.mark.parametrize(
    "options,failed",
    [
        ({"audit": False}, "audit"),
        ({"replay": False}, "replay"),
        ({"calls": 1}, "select"),
        ({"limit": 9}, "risk"),
        ({"shock": True}, "risk"),
        ({"compute": 41}, "build"),
    ],
)
def test_v33_t23_failure_ends_in_one_archive(tmp_path, options, failed):
    svc, spec, _ = graph_fixture(tmp_path, "bad", **options)
    app = svc.open_graph(spec)
    state = app.run()
    assert state["status"] == "FAILED"
    outputs = state["outputs"]
    assert outputs[failed]["payload"]["status"] != "PASS"
    assert outputs["archive"]["payload"]["detail"]["failure"]
    assert "decide" not in outputs
    if failed in ("build", "select"):
        assert "evaluate" not in outputs
    if failed in ("risk", "select", "build"):
        assert "audit" not in outputs
    if failed != "replay":
        assert "replay" not in outputs
    assert app.run() == state


def test_v33_t23_exploration_pause_and_no_silent_escalation(tmp_path):
    svc, spec, _ = graph_fixture(tmp_path, "explore", mode="EXPLORATION", audit=False, replay=False)
    app = svc.open_graph(spec)
    app.step()
    paused = app.pause()
    assert paused["status"] == "PAUSED" and app.run() == paused
    app.resume()
    result = app.run()
    assert result["status"] == "COMPLETED"
    assert "audit" not in result["outputs"] and "replay" not in result["outputs"]
    detail = result["outputs"]["archive"]["payload"]["detail"]
    assert set(detail["missing"]) == {"A06", "A08"} and not detail["promotion_allowed"]


def test_v33_t23_emergency_stop_no_side_effect(tmp_path):
    from poc.research.autonomous_mission import read_role_calls

    svc, spec, host = graph_fixture(tmp_path, "stopped")
    app = svc.open_graph(spec)
    app.step()
    app.step()
    stopped = app.stop()
    assert stopped["status"] == "STOPPED"
    before = read_role_calls(host.control, spec.mission_id)
    assert len(before) == 1 and app.run() == stopped
    assert read_role_calls(host.control, spec.mission_id) == before
    assert "archive" not in app.read()["outputs"]


@pytest.mark.parametrize("done", [3, 8, 9])
def test_v33_t23_revoke_consumed_memory_blocks_next_invocation(tmp_path, done):
    from datetime import UTC, datetime

    from poc.memory.synthetic_store import ReviewedMemory
    from poc.research.autonomous_mission import read_role_calls

    from .test_v33_t20_experience import run_case

    db = tmp_path / "reviewed.sqlite"
    _, origin, *_ = run_case(tmp_path, "source", db)
    memory = ReviewedMemory(db)
    key = "KM" + origin[:30].upper()
    memory.approve(key, reviewer="A06", now=datetime.now(UTC))
    svc, spec, host = graph_fixture(tmp_path, "adopt", shift=40, memory=db)
    app = svc.open_graph(spec)
    for _ in range(done):
        app.step()
    assert app.read()["outputs"]["select"]["payload"]["detail"]["decision"]["memory_refs"] == [key]
    before = read_role_calls(host.control, spec.mission_id)
    memory.invalidate(key, reason="REVOKED", now=datetime.now(UTC))
    result = app.run()
    assert result["status"] == "FAILED"
    assert ("evaluate" in result["outputs"]) == (done >= 7)
    if done >= 8:
        failure = result["outputs"]["audit" if done == 8 else "replay"]["payload"]
        assert failure["detail"]["source"] == "NOT_EXECUTED"
        assert "decide" not in result["outputs"]
    assert result["reason"] == "MEMORY_DEPENDENCY_INVALID"
    assert before == read_role_calls(host.control, spec.mission_id)


@pytest.mark.parametrize("fault", ["last_call", "lost_evidence", "restart", "rejected"])
def test_v33_t23_archive_boundary_never_retries_model(tmp_path, fault):
    import sqlite3
    from contextlib import closing
    from dataclasses import replace

    from poc.research.autonomous_mission import read_role_calls
    from poc.research.mission_service import MissionService
    from scripts.run_autonomous_research import _v2_mock

    svc, spec, host = graph_fixture(tmp_path, "archive", calls=4 if fault == "last_call" else 12)
    if fault == "rejected":

        def reject(req, messages):
            reply = _v2_mock(req, messages)
            if req.role is AgentId.A09:
                return replace(reply, summary=reply.summary.replace("KEEP", "REJECT"))
            return reply

        host = replace(host, v2_mock=reject)
        svc = MissionService((host,), svc._authorizer, "local-fixture", pipeline="AUTONOMOUS_V2")
    app = svc.open_graph(spec)
    for _ in range(10):
        app.step()
    assert app.read()["current"] == "archive"
    if fault == "lost_evidence":
        with closing(sqlite3.connect(app._paths["execution_path"])) as db, db:
            db.execute("DELETE FROM outer_execution WHERE stage='OUTER'")
    if fault == "restart":
        app = svc.open_graph(spec)
    state = app.run()
    assert state["status"] == "FAILED" and "decide" not in state["outputs"]
    assert state["outputs"]["archive"]["payload"]["detail"]["failure"] is True
    assert app.run() == state
    count = len(read_role_calls(host.control, spec.mission_id))
    if fault in ("lost_evidence", "restart"):
        assert count == 4
    if fault == "rejected":
        assert count == 5 and state["reason"] == "A09_REJECTED"


def test_v33_t23_shared_study_refuses_renamed_mission_before_role_call(tmp_path):
    from dataclasses import replace

    from poc.research.autonomous_mission import read_role_calls
    from poc.research.mission_service import MissionService

    shared = tmp_path / "memory.db"

    def open_case(name):
        svc, spec, host = graph_fixture(tmp_path, name)
        host = replace(host, memory_database=shared)
        owner = MissionService((host,), svc._authorizer, "local-fixture", pipeline="AUTONOMOUS_V2")
        return owner.open_graph(spec), host

    first, _ = open_case("first")
    assert first.run()["status"] == "COMPLETED"
    other, host = open_case("other")
    state = other.run()
    assert state["status"] == "FAILED" and state["reason"] == "STUDY_UNAVAILABLE"
    assert not read_role_calls(host.control, "other") and "scan" not in state["outputs"]


def test_v33_t23_expired_before_any_model(tmp_path):
    from poc.research.autonomous_mission import read_role_calls

    svc, spec, host = graph_fixture(tmp_path, "expired", deadline=1)
    state = svc.open_graph(spec).run()
    assert state["status"] == "FAILED" and state["reason"] == "APPROVAL_EXPIRED"
    assert list(state["outputs"]) == ["archive"]
    assert not read_role_calls(host.control, spec.mission_id)


def test_v33_t23_last_approval_terminalizes_decide(tmp_path):
    from .test_v33_t23_journal import advance, handler, register

    journal = register(tmp_path, approval=90)
    advance(journal, "archive")
    journal.step("m", now=90, handler=handler)
    state = journal.step("m", now=91, handler=handler)
    assert (
        state["status"] == "FAILED" and state["outputs"]["archive"]["payload"]["detail"]["failure"]
    )
    assert state["nodes"]["decide"]["state"] == "cancelled"


def test_v33_t23_stop_mid_diagnostic_keeps_only_failure(tmp_path, monkeypatch):
    from poc.backtest import outer_study
    from poc.research.trial_ledger import TrialLedger

    svc, spec, _ = graph_fixture(tmp_path, "stopmid")
    app = svc.open_graph(spec)
    score = outer_study.stock_stress_case

    def stop(*args, **kw):
        result = score(*args, **kw)
        svc.stop(spec.mission_id)
        return result

    monkeypatch.setattr(outer_study, "stock_stress_case", stop)
    state = app.run()
    assert state["status"] == "STOPPED" and "archive" not in state["outputs"]
    ledger = TrialLedger(app._paths["ledger_path"])
    (pid,) = ledger.protocol_ids()
    book = ledger.export(pid)
    assert book["compute_runs"] == 6
    assert book["attempts"][-1]["state"] == "FAILED"
    assert "result" not in book["attempts"][-1]["evidence"]


@pytest.mark.parametrize("reason", ["LEASE_EXPIRED", "DISPATCH_INTERRUPTED"])
def test_v33_t23_expired_inflight_lease_stops_next_computation(tmp_path, monkeypatch, reason):
    from time import time

    from poc.backtest import outer_study
    from poc.research import stock_graph
    from poc.research.trial_ledger import TrialLedger

    svc, spec, _ = graph_fixture(tmp_path, "delayed")
    app = svc.open_graph(spec)
    clock = [int(time())]
    monkeypatch.setattr(stock_graph, "time", lambda: clock[0])
    cases = []
    original = outer_study.stock_stress_case

    def late(case, *args, **kw):
        cases.append(case)
        result = original(case, *args, **kw)
        if reason == "LEASE_EXPIRED":
            clock[0] = app.read()["nodes"]["evaluate"]["deadline"] + 1
        else:
            app.pause()
            app.resume()
        return result

    monkeypatch.setattr(outer_study, "stock_stress_case", late)
    state = app.run()
    assert state["status"] == "FAILED" and state["reason"] == reason
    ledger = TrialLedger(app._paths["ledger_path"])
    (pid,) = ledger.protocol_ids()
    book = ledger.export(pid)
    assert len(cases) == 1 and book["compute_runs"] == 6
    assert book["attempts"][-1]["state"] == "FAILED"
    assert not any(a["stage"] == "OUTER" for a in book["attempts"])
