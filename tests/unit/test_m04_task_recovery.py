"""Local verification: abnormal task quarantine and automatic re-assignment."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.scheduler.agent_dispatcher import SyntheticAgentDispatcher
from poc.scheduler.agent_roster import AgentId, WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_recovery import (
    RecoverySummary,
    SyntheticTaskRecovery,
    TaskRecoveryRejected,
)
from poc.scheduler.task_state import TaskState

CHECKPOINT = "b" * 64


def setup(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'recovery.sqlite'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    dispatcher = SyntheticAgentDispatcher(journal)
    recovery = SyntheticTaskRecovery(journal)
    return engine, journal, dispatcher, recovery


def events(engine, task_id: str) -> list[str]:
    with engine.connect() as conn:
        rows = (
            conn.exec_driver_sql(
                "SELECT kind FROM aqs_synthetic_task_recovery_events "
                "WHERE task_id = ? ORDER BY event_id",
                (task_id,),
            )
            .scalars()
            .all()
        )
    return list(rows)


def test_expired_lease_retries_then_auto_reassigns_after_delay(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        first = dispatcher.claim("T1", WorkType.BACKTEST, revision=0, now=100)
        assert first.assignment.agent_id is AgentId.A05

        summary = recovery.recover(111, max_expiries=2)
        assert summary == RecoverySummary(expired=("T1",), retried=("T1",))
        task = journal.load("T1")
        assert task.state is TaskState.RETRY_WAIT
        assert task.attempts == 1
        assert task.ready_at == 116
        assert task.lease is None

        assert recovery.recover(115).reassigned == ()
        second = recovery.recover(116)
        assert second == RecoverySummary(reassigned=("T1",))
        task = journal.load("T1")
        assert task.state is TaskState.RUNNING
        assert task.attempts == 2
        assert task.lease is not None and task.lease.worker_id == "A05"
        assert task.expires_at == 126
        assert events(engine, "T1") == ["lease_expired", "reassigned"]
    finally:
        engine.dispose()


def test_repeated_lease_expiry_quarantines_task_until_released(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=4, lease_duration=10, retry_delay=5, now=100)
        dispatch = dispatcher.claim("T1", WorkType.BACKTEST, revision=0, now=100)
        dispatcher.checkpoint(dispatch, CHECKPOINT, now=101)
        recovery.recover(111, max_expiries=2)
        recovery.recover(116, max_expiries=2)

        summary = recovery.recover(127, max_expiries=2)
        assert summary == RecoverySummary(quarantined=("T1",))
        task = journal.load("T1")
        assert task.state is TaskState.PAUSED
        assert task.lease is None
        assert task.attempts == 2
        assert task.checkpoint == CHECKPOINT
        assert recovery.is_quarantined("T1")
        record = recovery.quarantine_record("T1")
        assert record is not None
        assert record["reason"] == "repeated_lease_expiry"
        assert record["detail"] == "lease expired 2 time(s)"
        assert record["released_at"] is None
        assert journal.claim_next("worker-x", now=130) is None
        with pytest.raises(TaskRecoveryRejected, match="quarantined"):
            recovery.reassign("T1", now=130)
        assert events(engine, "T1") == ["lease_expired", "reassigned", "quarantined"]

        released = recovery.release("T1", now=130)
        assert released.state is TaskState.READY
        assert not recovery.is_quarantined("T1")
        record = recovery.quarantine_record("T1")
        assert record is not None and record["released_at"] is not None
        reassigned = recovery.reassign("T1", now=130)
        assert reassigned.assignment.agent_id is AgentId.A05
        assert journal.load("T1").attempts == 3
        assert events(engine, "T1")[-1] == "reassigned"
    finally:
        engine.dispose()


def test_exhausted_attempts_fail_instead_of_quarantining(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=1, lease_duration=10, retry_delay=5, now=100)
        dispatcher.claim("T1", WorkType.BACKTEST, revision=0, now=100)

        summary = recovery.recover(111, max_expiries=2)
        assert summary == RecoverySummary(expired=("T1",), failed=("T1",))
        task = journal.load("T1")
        assert task.state is TaskState.FAILED
        assert not recovery.is_quarantined("T1")
        with pytest.raises(TaskRecoveryRejected, match="terminal"):
            recovery.quarantine("T1", reason="late", now=112)
        assert recovery.recover(120) == RecoverySummary()
    finally:
        engine.dispose()


def test_quarantine_is_idempotent_and_release_requires_active_quarantine(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        journal.create("T2", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        dispatch = dispatcher.claim("T1", WorkType.BACKTEST, revision=0, now=100)
        dispatcher.checkpoint(dispatch, CHECKPOINT, now=101)

        paused = recovery.quarantine("T1", reason="worker_stuck", detail="no heartbeat", now=102)
        assert paused.state is TaskState.PAUSED
        assert paused.checkpoint == CHECKPOINT
        assert paused.lease is None
        assert recovery.quarantine("T1", reason="again", now=103).state is TaskState.PAUSED
        assert events(engine, "T1") == ["quarantined"]

        with pytest.raises(TaskRecoveryRejected, match="not quarantined"):
            recovery.release("T2", now=104)
        with pytest.raises(TaskRecoveryRejected, match="reason"):
            recovery.quarantine("T2", reason=" ", now=104)
    finally:
        engine.dispose()


def test_recover_quarantines_task_with_rejected_assignment(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        dispatcher.claim("T1", WorkType.BACKTEST, revision=0, now=100)
        recovery.recover(111, max_expiries=2)
        key = hashlib.sha256(b"T1").hexdigest()
        tampered = json.dumps({"agent_id": "A09", "work_type": "backtest", "required_tools": []})
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE aqs_synthetic_task_assignment SET binding = ? WHERE task_key = ?",
                (tampered, key),
            )

        summary = recovery.recover(116, max_expiries=2)
        assert summary == RecoverySummary(quarantined=("T1",))
        assert journal.load("T1").state is TaskState.PAUSED
        record = recovery.quarantine_record("T1")
        assert record is not None
        assert record["reason"] == "assignment_rejected"
        assert "role policy" in (record["detail"] or "")
        assert events(engine, "T1") == ["lease_expired", "quarantined"]
    finally:
        engine.dispose()


def test_recover_skips_unassigned_tasks_and_reassigns_failed_retries(tmp_path: Path) -> None:
    engine, journal, dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T-UNASSIGNED", max_attempts=2, lease_duration=10, retry_delay=5, now=100)
        journal.claim_next("worker-1", now=100)
        recovery.recover(111)
        assert recovery.recover(116).reassigned == ()
        assert journal.load("T-UNASSIGNED").state is TaskState.RETRY_WAIT

        journal.create("T-RETRY", max_attempts=3, lease_duration=10, retry_delay=5, now=100)
        dispatch = dispatcher.claim("T-RETRY", WorkType.BACKTEST, revision=0, now=100)
        dispatcher.fail(dispatch, now=101)
        assert journal.load("T-RETRY").state is TaskState.RETRY_WAIT
        assert recovery.recover(105).reassigned == ()
        assert recovery.recover(106).reassigned == ("T-RETRY",)
        task = journal.load("T-RETRY")
        assert task.state is TaskState.RUNNING
        assert task.attempts == 2
        assert task.lease is not None and task.lease.worker_id == "A05"
    finally:
        engine.dispose()


@pytest.mark.parametrize("bad_now", [-1, 1.5, True, "100"])
def test_invalid_timestamps_are_rejected(tmp_path: Path, bad_now) -> None:
    engine, journal, _dispatcher, recovery = setup(tmp_path)
    try:
        journal.create("T1", max_attempts=2, lease_duration=10, retry_delay=5, now=100)
        with pytest.raises(TaskRecoveryRejected, match="timestamp"):
            recovery.recover(bad_now)
        with pytest.raises(TaskRecoveryRejected, match="timestamp"):
            recovery.quarantine("T1", reason="x", now=bad_now)
    finally:
        engine.dispose()


def test_invalid_expiry_budget_is_rejected(tmp_path: Path) -> None:
    engine, _journal, _dispatcher, recovery = setup(tmp_path)
    try:
        for value in (0, -1, 1.5, True):
            with pytest.raises(TaskRecoveryRejected, match="max_expiries"):
                recovery.scan_expired(100, max_expiries=value)
    finally:
        engine.dispose()


@pytest.mark.parametrize("bad", ["gap", "spin", "request", "fee", "clock", "short", "work"])
def test_v33_t32_idle_observation_requires_real_evidence(bad):
    from scripts.t32_observe import validate_idle

    rows = [
        {
            "elapsed": i * 10,
            "utc": i * 10,
            "calls": 5,
            "tasks": 10,
            "archives": 1,
            "cost": 0,
            "queue": 0,
            "cpu": i / 100,
        }
        for i in range(181)
    ]
    validate_idle(rows)
    if bad == "short":
        rows.pop()
    elif bad == "gap":
        del rows[50:80]
    else:
        field = {"request": "calls", "fee": "cost", "clock": "utc", "spin": "cpu", "work": "tasks"}
        rows[89][field[bad]] += 30
    with pytest.raises(ValueError):
        validate_idle(rows)


@pytest.mark.parametrize(
    "change",
    [
        {"sends": 2},
        {"sends": 0},
        {"gate": ["RESERVED"]},
        {"cost": 1},
        {"reserved": 1},
        {"archives": 1},
        {"acks": 1},
        {"permits": 2},
        {"state": "WAITING"},
        {"duplicates": 1},
    ],
)
def test_v33_t32_uncertain_delivery_must_be_frozen(change):
    from scripts.t32_faults import verify_outcome

    observation = {
        "gate": ["UNKNOWN"],
        "sends": 1,
        "permits": 1,
        "duplicates": 0,
        "state": "STOPPED",
        "cost": 0,
        "reserved": 0,
        "archives": 0,
        "acks": 0,
    }
    verify_outcome("sent", observation)
    with pytest.raises(ValueError):
        verify_outcome("sent", observation | change)


@pytest.mark.parametrize("reason", ["low", "ram", "disk"])
def test_v33_t32_resource_hold_is_bounded(tmp_path, monkeypatch, reason):
    from scripts import t32_observe as host

    good = {"low": False, "available_kib": 3 * 1024 * 1024, "disk_free": 2**30}
    shortage = (
        good | {"low": {"low": True}, "ram": {"available_kib": 1}, "disk": {"disk_free": 1}}[reason]
    )
    clock = [0]
    pauses = []

    def delay(interval):
        pauses.append(interval)
        clock[0] += interval

    monkeypatch.setattr(host, "pressure", lambda _: shortage)
    with pytest.raises(TimeoutError):
        host.admit(tmp_path, "blocked", clock=lambda: clock[0], sleep=delay)
    assert 0 < sum(pauses) <= 60 and all(p > 0 for p in pauses)
    readings = iter((shortage, good))
    monkeypatch.setattr(host, "pressure", lambda _: next(readings))
    host.admit(tmp_path, "restored", clock=lambda: clock[0], sleep=delay)
    records = [json.loads(line) for line in (tmp_path / "admission.jsonl").read_text().splitlines()]
    assert [x["action"] for x in records[-3:]] == ["timeout", "pause", "admit"]
