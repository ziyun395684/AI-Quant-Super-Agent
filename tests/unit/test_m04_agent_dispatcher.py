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
    engine, journal, dispatcher = setup(tmp_path / "invalid.sqlite")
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
    args = dict(max_attempts=2, lease_duration=10, retry_delay=2, now=10)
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
    engine, journal, dispatcher = setup(tmp_path / "invalid-deps.sqlite")
    args = dict(max_attempts=1, lease_duration=10, retry_delay=2, now=10)
    for deps in [("child",), ("missing",), ("missing", "missing")]:
        with pytest.raises(TransitionDenied):
            journal.create("child", depends_on=deps, **args)
        with pytest.raises(TransitionDenied):
            journal.load("child")
    engine.dispose()


def test_failed_parent_blocks_downstream(tmp_path):
    engine, journal, dispatcher = setup(tmp_path / "failed-deps.sqlite")
    args = dict(max_attempts=1, lease_duration=10, retry_delay=2, now=10)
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
