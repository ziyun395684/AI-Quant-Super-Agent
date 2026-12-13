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
