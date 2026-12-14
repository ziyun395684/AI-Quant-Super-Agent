import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from poc.backtest.synthetic_close_accounting import CloseStep, FixedThreshold
from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.events.store import OutboxStore
from poc.replay.synthetic_replay_clock import ReplayConflict, SyntheticReplayClock
from poc.replay.synthetic_runtime import SyntheticReplayRuntime
from poc.research.synthetic_admission import (
    BundleRejected,
    Finding,
    Gate,
    GateEvidence,
    prerequisite_digest,
)
from poc.research.synthetic_close_experiment import SyntheticCloseExperiment
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister
from poc.research.synthetic_research_handoff import (
    HandoffRejected,
    SyntheticResearchHandoff,
    protocol_artifact,
)
from poc.scheduler.task_journal import Action, Command, SyntheticTaskJournal
from poc.scheduler.task_state import TaskState, TransitionDenied
from poc.security.synthetic_audit_submission import SubmissionArtifacts, SyntheticAuditSubmissions

NOW = datetime(2026, 1, 6, tzinfo=UTC)
PROTOCOL = "SYNTH-PROTOCOL"
TASK = "SYNTH-TASK"
SUBMISSION = "SYNTH-SUBMISSION"
CANDIDATE = "SYNTH-CANDIDATE"
REPLAY = "SYNTH-REPLAY"


def _snapshots(database):
    store = SyntheticSnapshotStore(database)
    rows = []
    for index, ticks in enumerate((110, 115, 90)):
        event = NOW - timedelta(days=3 - index)
        available = event + timedelta(minutes=1)
        rows.append(CloseRevision(PointKey("SYNTH-CLOSE", event), available, available, ticks))
    dataset = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(tuple(rows)),))
    return tuple(
        CloseStep(row.available_at, store.save(dataset.freeze((row.key,), as_of=row.available_at)))
        for row in rows
    )


@pytest.fixture
def components(tmp_path):
    database = tmp_path / "handoff.sqlite"
    engine = create_engine(f"sqlite:///{database}")
    try:
        tasks = SyntheticTaskJournal(engine)
        tasks.initialize()
        tasks.create(TASK, now=0, max_attempts=1, lease_duration=10, retry_delay=1)
        active = tasks.transition(TASK, Command(Action.CLAIM, 0, 1, worker_id="fixture-worker"))
        attempt_register = SyntheticExperimentRegister(database)
        audit = SyntheticAuditSubmissions(database)
        replay = SyntheticReplayClock(database)
        handoff = SyntheticResearchHandoff(tasks, attempt_register, audit, replay)
        yield database, engine, tasks, active, attempt_register, audit, replay, handoff
    finally:
        engine.dispose()


def _run(database, steps, *, cash=1000):
    return SyntheticCloseExperiment(database, clock=lambda: NOW).run(
        protocol_id=PROTOCOL,
        attempt_id=TASK,
        frozen_at=NOW,
        hypothesis_ref="a" * 64,
        steps=steps,
        config=FixedThreshold(cash, 100, 2),
    )


def _gate_records(submission, result, replay):
    refs = {Gate.G3: result, Gate.G7_A: replay}
    records = tuple(
        GateEvidence(
            gate, Finding.PASS, submission, refs.get(gate, "b" * 64), NOW, NOW + timedelta(days=1)
        )
        for gate in Gate
        if gate is not Gate.R
    )
    review = GateEvidence(
        Gate.R,
        Finding.PASS,
        submission,
        "c" * 64,
        NOW,
        NOW + timedelta(days=1),
        prerequisite_digest(records),
    )
    return (*records, review)


def test_durable_handoff_after_restart_then_checks_full_ordered_replay_and_veto(components):
    database, engine, _, active, register, audit, replay, _ = components
    steps = _snapshots(database)
    result = _run(database, steps)
    engine.dispose()
    tasks = SyntheticTaskJournal(engine)
    register = SyntheticExperimentRegister(database)
    handoff = SyntheticResearchHandoff(tasks, register, audit, replay)
    completed = handoff.record_outcome(
        TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2
    )
    assert (completed.state, completed.result) == (TaskState.SUCCEEDED, result)
    with pytest.raises(TransitionDenied):
        handoff.record_outcome(TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2)
    assert len(OutboxStore(engine).authoritative_events()) == 3

    protocol = register.attempts(PROTOCOL)[0].protocol
    artifacts = SubmissionArtifacts(
        b"synthetic-fixed-threshold-next-close-v1",
        register.evidence(protocol.parameters_ref),
        b"fixture dependency manifest",
        protocol_artifact(protocol),
    )
    submission = audit.freeze(SUBMISSION, CANDIDATE, artifacts)
    snapshots = tuple(step.snapshot_id for step in steps)
    replay_digest = replay.freeze(REPLAY, snapshots)
    assert replay.advance(REPLAY, 1, snapshots[0])
    evidence = _gate_records(submission, result, replay_digest)
    args = {
        "task_id": TASK,
        "protocol_id": PROTOCOL,
        "submission_id": SUBMISSION,
        "candidate_id": CANDIDATE,
        "replay_id": REPLAY,
        "artifacts": artifacts,
        "evidence": evidence,
        "now": NOW,
    }
    with pytest.raises(ReplayConflict, match="did not complete"):
        handoff.check_candidate(**args)

    replay = SyntheticReplayClock(database)
    handoff = SyntheticResearchHandoff(tasks, register, audit, replay)
    assert not replay.advance(REPLAY, 1, snapshots[0])
    for index, snapshot in enumerate(snapshots[1:], 2):
        assert replay.advance(REPLAY, index, snapshot)
    receipt = handoff.check_candidate(**args)
    assert (receipt.result_digest, receipt.submission_digest, receipt.replay_digest) == (
        result,
        submission,
        replay_digest,
    )

    vetoed = tuple(
        replace(record, finding=Finding.VETO) if record.gate is Gate.G6 else record
        for record in evidence
    )
    with pytest.raises(BundleRejected, match="veto"):
        handoff.check_candidate(**(args | {"evidence": vetoed}))
    with pytest.raises(BundleRejected, match="independent R"):
        handoff.check_candidate(**(args | {"evidence": evidence[:-1]}))
    with pytest.raises(HandoffRejected, match="different experiment result"):
        handoff.check_candidate(
            **(args | {"evidence": _gate_records(submission, "d" * 64, replay_digest)})
        )
    with pytest.raises(HandoffRejected, match="different replay evidence"):
        handoff.check_candidate(
            **(args | {"evidence": _gate_records(submission, result, "d" * 64)})
        )
    with pytest.raises(HandoffRejected, match="frozen research protocol"):
        handoff.check_candidate(
            **(args | {"artifacts": replace(artifacts, code=b"foreign code fixture")})
        )


def test_failed_experiment_is_retained_and_cannot_pass_handoff(components):
    database, engine, tasks, active, register, _, _, handoff = components
    with pytest.raises(ValueError, match="cannot borrow"):
        _run(database, _snapshots(database), cash=1)
    outcome = register.attempts(PROTOCOL)[0].outcome
    assert outcome.kind is OutcomeKind.FAILED
    failed = handoff.record_outcome(
        TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2
    )
    assert failed == tasks.load(TASK)
    assert (failed.state, failed.result) == (TaskState.FAILED, None)
    assert [row["event_type"] for row in OutboxStore(engine).authoritative_events()] == [
        "synthetic.task.created",
        "synthetic.task.claim",
        "synthetic.task.fail",
    ]
    with pytest.raises(HandoffRejected, match="successful task must agree"):
        handoff.check_candidate(
            task_id=TASK,
            protocol_id=PROTOCOL,
            submission_id=SUBMISSION,
            candidate_id=CANDIDATE,
            replay_id=REPLAY,
            artifacts=SubmissionArtifacts(b"code", b"param", b"deps", b"protocol"),
            evidence=(),
            now=NOW,
        )


def test_corrupted_experiment_result_cannot_complete_m04_task(components):
    database, engine, tasks, active, _, _, _, handoff = components
    result = _run(database, _snapshots(database))
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_experiment_evidence SET payload = ? WHERE digest = ?",
            (b"damaged result", result),
        )
    with pytest.raises(ValueError, match="invalid synthetic experiment evidence"):
        handoff.record_outcome(TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2)
    assert tasks.load(TASK) == active
    assert len(OutboxStore(engine).authoritative_events()) == 2


def test_m16_restore_between_experiment_commit_and_task_handoff(components):
    database, engine, tasks, active, _, _, _, original = components
    result = _run(database, _snapshots(database))
    backup = database.with_name("research-backup.sqlite")
    restored = database.with_name("research-restored.sqlite")

    with (
        closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(backup)) as destination,
    ):
        source.backup(destination)

    original.record_outcome(TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2)
    assert len(OutboxStore(engine).authoritative_events()) == 3

    with (
        closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(restored)) as destination,
    ):
        source.backup(destination)
        assert destination.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert destination.execute("PRAGMA foreign_key_check").fetchall() == []

    recovered_engine = create_engine(f"sqlite:///{restored}")
    try:
        recovered_tasks = SyntheticTaskJournal(recovered_engine)
        recovered_attempts = SyntheticExperimentRegister(restored)
        recovered = SyntheticResearchHandoff(
            recovered_tasks,
            recovered_attempts,
            SyntheticAuditSubmissions(restored),
            SyntheticReplayClock(restored),
        )
        assert recovered_tasks.load(TASK) == active
        assert recovered_attempts.attempts(PROTOCOL)[0].outcome.detail == result
        assert len(OutboxStore(recovered_engine).authoritative_events()) == 2
        completed = recovered.record_outcome(
            TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2
        )
        assert completed == tasks.load(TASK)
        with pytest.raises(TransitionDenied, match="stale"):
            recovered.record_outcome(
                TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2
            )
        source_events = OutboxStore(engine).authoritative_events()
        restored_events = OutboxStore(recovered_engine).authoritative_events()
        assert [row["event_id"] for row in source_events[:2]] == [
            row["event_id"] for row in restored_events[:2]
        ]
        assert [(row["aggregate_version"], row["payload"]) for row in source_events] == [
            (row["aggregate_version"], row["payload"]) for row in restored_events
        ]
    finally:
        recovered_engine.dispose()


def test_recover_committed_outcome_without_duplicate_events(components):
    database, engine, _tasks, active, _, _, _, handoff = components
    result = _run(database, _snapshots(database))
    args = {"lease": active.lease, "revision": active.revision, "now": 2}
    completed = handoff.recover_outcome(TASK, PROTOCOL, **args)
    assert completed.result == result
    assert handoff.recover_outcome(TASK, PROTOCOL, **args) == completed
    assert len(OutboxStore(engine).authoritative_events()) == 3
    with pytest.raises(HandoffRejected, match="lease identity"):
        handoff.recover_outcome(
            TASK, PROTOCOL, **(args | {"lease": replace(active.lease, generation=99)})
        )


def test_recover_failed_experiment_without_duplicate_events(components):
    database, engine, _tasks, active, _, _, _, handoff = components
    with pytest.raises(ValueError, match="cannot borrow"):
        _run(database, _snapshots(database), cash=1)
    args = {"lease": active.lease, "revision": active.revision, "now": 2}
    failed = handoff.recover_outcome(TASK, PROTOCOL, **args)
    assert failed.state is TaskState.FAILED
    assert handoff.recover_outcome(TASK, PROTOCOL, **args) == failed
    assert len(OutboxStore(engine).authoritative_events()) == 3


def test_recovery_rejects_conflicting_terminal_result(components):
    database, _engine, tasks, active, _, _, _, handoff = components
    _run(database, _snapshots(database))
    tasks.transition(
        TASK, Command(Action.SUCCEED, active.revision, 2, lease=active.lease, digest="f" * 64)
    )
    with pytest.raises(HandoffRejected, match="disagree"):
        handoff.recover_outcome(TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=3)


ACCOUNT = "SYNTH-HANDOFF"


def test_runtime_completion_digest_replaces_plan_digest_in_handoff(components):
    database, _engine, tasks, active, register, audit, replay, _ = components
    steps = _snapshots(database)
    result = _run(database, steps)
    completed = SyntheticResearchHandoff(tasks, register, audit, replay).record_outcome(
        TASK, PROTOCOL, lease=active.lease, revision=active.revision, now=2
    )
    assert completed.state is TaskState.SUCCEEDED
    protocol = register.attempts(PROTOCOL)[0].protocol
    artifacts = SubmissionArtifacts(
        b"synthetic-fixed-threshold-next-close-v1",
        register.evidence(protocol.parameters_ref),
        b"fixture dependency manifest",
        protocol_artifact(protocol),
    )
    submission = audit.freeze(SUBMISSION, CANDIDATE, artifacts)
    snapshots = tuple(step.snapshot_id for step in steps)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "1000000")
    replay.freeze(REPLAY, snapshots)
    for index, snapshot in enumerate(snapshots, 1):
        assert runtime.advance_tick(REPLAY, index, snapshot, account_id=ACCOUNT)
    runtime_digest = runtime.completion_digest(REPLAY, account_id=ACCOUNT)
    bound = SyntheticResearchHandoff(
        tasks, register, audit, replay, runtime=runtime, replay_account=ACCOUNT
    )
    args = {
        "task_id": TASK,
        "protocol_id": PROTOCOL,
        "submission_id": SUBMISSION,
        "candidate_id": CANDIDATE,
        "replay_id": REPLAY,
        "artifacts": artifacts,
        "now": NOW,
    }
    receipt = bound.check_candidate(
        **args, evidence=_gate_records(submission, result, runtime_digest)
    )
    assert receipt.replay_digest == runtime_digest
    plan_digest = replay.completed_plan_digest(REPLAY, snapshots)
    assert plan_digest != runtime_digest
    with pytest.raises(HandoffRejected, match="different replay evidence"):
        bound.check_candidate(**args, evidence=_gate_records(submission, result, plan_digest))
    with pytest.raises(ValueError, match="provided together"):
        SyntheticResearchHandoff(tasks, register, audit, replay, runtime=runtime)
