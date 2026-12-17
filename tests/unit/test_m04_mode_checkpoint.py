"""M04 9.2 slice: running tasks migrate to the global mode at safety checkpoints."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event

from poc.scheduler.mode_migration import ModeCheckpointGate
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import TaskState, TransitionDenied
from poc.security.control import OperationBlocked, SafetyControl

SERVICE = "executor"
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


def build():
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    control = SafetyControl(engine, services=(SERVICE,), local_fixture=True)
    control.initialize()
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    control.acknowledge_stopped(service_id=SERVICE, fencing_token=control.snapshot().fencing_token)
    control.recover(actor="local-test", reason="fixture start", human_confirmed=True)
    task = journal.create(
        "task-1",
        max_attempts=2,
        lease_duration=60,
        retry_delay=10,
        now=100,
        dedupe_key="task-1",
    )
    claimed = journal.transition(
        "task-1", Command(Action.CLAIM, revision=task.revision, now=100, worker_id="worker-1")
    )
    assert claimed.state is TaskState.RUNNING
    return engine, control, journal, claimed


def test_task_adopts_new_mode_revision_only_at_checkpoint():
    engine, control, journal, task = build()
    try:
        gate = ModeCheckpointGate(journal, control)
        first = gate.checkpoint(
            "task-1", lease=task.lease, digest=DIGEST_A, revision=task.revision, now=101
        )
        assert first.mode_revision == 0
        assert first.checkpoint == DIGEST_A

        control.set_operation_mode(
            "GUIDED", actor="alice", reason="human direction", human_confirmed=True
        )
        assert journal.load("task-1").mode_revision == 0
        second = gate.checkpoint(
            "task-1", lease=task.lease, digest=DIGEST_B, revision=first.revision, now=102
        )
        assert second.mode_revision == 1
        assert second.checkpoint == DIGEST_B
    finally:
        engine.dispose()


def test_emergency_stop_blocks_checkpoint_immediately():
    engine, control, journal, task = build()
    try:
        gate = ModeCheckpointGate(journal, control)
        control.stop(actor="local-test", reason="emergency")
        with pytest.raises(OperationBlocked, match="not running"):
            gate.checkpoint(
                "task-1", lease=task.lease, digest=DIGEST_A, revision=task.revision, now=101
            )
    finally:
        engine.dispose()


def test_invalid_mode_revision_is_rejected():
    engine, _control, journal, task = build()
    try:
        with pytest.raises(TransitionDenied, match="invalid mode revision"):
            journal.transition(
                "task-1",
                Command(
                    Action.CHECKPOINT,
                    revision=task.revision,
                    now=101,
                    lease=task.lease,
                    digest=DIGEST_A,
                    mode_revision=-1,
                ),
            )
    finally:
        engine.dispose()
