from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine

from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay.synthetic_matching import SyntheticBar
from poc.scheduler.guarded_local_task import GuardedLocalTaskRunner
from poc.scheduler.local_worker import LocalSyntheticWorker
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_requests import TaskRequestRejected, load_task_result, save_task_request
from poc.scheduler.task_state import TaskState, TransitionDenied
from poc.security.control import (
    OperationBlocked,
    SafetyControl,
    SafetyControlUnavailable,
    control_state,
)


@pytest.fixture
def lab(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'lab.db'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
    control.initialize()
    control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
    running = control.recover(actor="test", reason="isolated lab", human_confirmed=True)
    at = datetime(2026, 1, 5, tzinfo=UTC)
    store = FrozenOHLCVStore(tmp_path / "snapshots.db")
    bar = SyntheticBar("SYN_000001", at, at, Decimal(10), Decimal(12), Decimal(9), Decimal(11), 7)
    snapshot = store.save(FrozenOHLCV(1, at, at, bar, Decimal("0.01")))
    now = [100]
    runner = GuardedLocalTaskRunner(
        journal, control, store, fence=running.fencing_token, snapshots={"fixture": snapshot},
        decision_time=at + timedelta(seconds=1), clock=lambda: now[0],
    )
    try:
        yield journal, control, store, runner, snapshot, now
    finally:
        engine.dispose()


def enqueue(journal, *, kind="lab_snapshot_read", ref="fixture"):
    journal.create("lab-test", max_attempts=2, lease_duration=5, retry_delay=1, now=100)
    save_task_request(journal, "lab-test", kind=kind, payload={"snapshot_ref": ref})


def test_legacy_worker_cannot_synthesize_lab_result_before_request_exists(lab):
    journal, _, _, _, _, _ = lab
    journal.create("lab-test", max_attempts=2, lease_duration=5, retry_delay=1, now=100)
    assert LocalSyntheticWorker(journal).tick(100).empty
    assert journal.load("lab-test").state is TaskState.READY


def test_real_snapshot_calculation_is_published_once(lab):
    journal, _, _, runner, snapshot, _ = lab
    enqueue(journal)
    task = runner.tick("lab-test")
    result = load_task_result(journal, "lab-test")
    assert task.state is TaskState.SUCCEEDED
    assert result.ok and result.digest == task.result and result.evidence_digest == snapshot
    assert result.summary == "LAB close=11; open_to_close=1; volume_lots=7"
    assert runner.tick("lab-test") is None
    assert load_task_result(journal, "lab-test") == result


@pytest.mark.parametrize("kind,ref", [("unknown", "fixture"), ("lab_snapshot_read", "../private")])
def test_unknown_handler_and_unapproved_ref_are_denied(lab, kind, ref):
    journal, _, _, runner, _, _ = lab
    enqueue(journal, kind=kind, ref=ref)
    with pytest.raises(TaskRequestRejected):
        runner.tick("lab-test")
    assert journal.load("lab-test").attempts == 0
    assert load_task_result(journal, "lab-test") is None


@pytest.mark.parametrize("invalidate", ["stop", "cancel", "expire", "reclaim", "disconnect"])
def test_invalidated_execution_cannot_publish(lab, monkeypatch, invalidate):
    journal, control, store, runner, _, now = lab
    enqueue(journal)
    read = store.get

    def interrupt(*args, **kwargs):
        snapshot = read(*args, **kwargs)
        task = journal.load("lab-test")
        if invalidate == "stop":
            control.stop(actor="test", reason="stop before publish")
        elif invalidate == "disconnect":
            raise OSError("lost local data connection")
        elif invalidate == "cancel":
            journal.transition("lab-test", Command(Action.CANCEL, task.revision, now[0]))
        else:
            now[0] = task.expires_at
            if invalidate == "reclaim":
                expired = journal.transition("lab-test", Command(Action.EXPIRE, task.revision, now[0]))
                now[0] = expired.ready_at
                journal.transition(
                    "lab-test", Command(Action.CLAIM, expired.revision, now[0], worker_id="A03"),
                    assignment=journal.assignment("lab-test"),
                )
        return snapshot

    monkeypatch.setattr(store, "get", interrupt)
    error = {"stop": OperationBlocked, "disconnect": OSError}.get(invalidate, TransitionDenied)
    with pytest.raises(error):
        runner.tick("lab-test")
    assert load_task_result(journal, "lab-test") is None
    assert journal.load("lab-test").state is not TaskState.SUCCEEDED
    if invalidate == "disconnect":
        monkeypatch.setattr(store, "get", read)
        assert runner.tick("lab-test") is None
        now[0] = journal.load("lab-test").expires_at
        assert runner.tick("lab-test").state is TaskState.RETRY_WAIT


def test_missing_control_authority_prevents_publication(lab, monkeypatch):
    journal, _, store, runner, _, _ = lab
    enqueue(journal)
    read = store.get

    def lose_authority(*args, **kwargs):
        snapshot = read(*args, **kwargs)
        with journal.engine.begin() as conn:
            control_state.drop(conn)
        return snapshot

    monkeypatch.setattr(store, "get", lose_authority)
    with pytest.raises(SafetyControlUnavailable):
        runner.tick("lab-test")
    assert load_task_result(journal, "lab-test") is None
    assert journal.load("lab-test").state is TaskState.RUNNING


def test_stop_before_claim_does_not_read(lab, monkeypatch):
    journal, control, store, runner, _, _ = lab
    enqueue(journal)
    control.stop(actor="test", reason="stop before read")
    monkeypatch.setattr(store, "get", lambda *a, **kw: pytest.fail("unexpected data read"))
    with pytest.raises(OperationBlocked):
        runner.tick("lab-test")
    assert journal.load("lab-test").state is TaskState.READY


def test_ledger_write_failure_rolls_back_terminal_state(lab, monkeypatch):
    journal, _, _, runner, _, _ = lab
    enqueue(journal)

    def fail(*args, **kwargs):
        raise OSError("lost ledger connection")

    monkeypatch.setattr("poc.scheduler.guarded_local_task.record_task_result", fail)
    with pytest.raises(OSError, match="lost ledger connection"):
        runner.tick("lab-test")
    assert journal.load("lab-test").state is TaskState.RUNNING
    assert load_task_result(journal, "lab-test") is None
