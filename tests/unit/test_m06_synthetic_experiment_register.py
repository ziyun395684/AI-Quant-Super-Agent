import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest

from poc.data.synthetic_pit import (
    CloseRevision,
    NotAvailable,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SnapshotIntegrityError, SyntheticSnapshotStore
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    FrozenProtocol,
    OutcomeKind,
    RegistrationConflict,
    StopReason,
    SyntheticExperimentRegister,
)

EVENT = datetime(2024, 1, 2, 7, tzinfo=UTC)
CUTOFF = EVENT + timedelta(minutes=1)
START = CUTOFF + timedelta(minutes=1)
END = START + timedelta(minutes=1)
PROTOCOL = "SYNTH-PROTOCOL-1"
ATTEMPT = "SYNTH-ATTEMPT-1"


def digest(label):
    return hashlib.sha256(label.encode()).hexdigest()


@pytest.fixture
def ledger(tmp_path):
    db = tmp_path / "research.sqlite"
    key = PointKey("SYNTH-BAR", EVENT)
    row = CloseRevision(key, CUTOFF, CUTOFF, 123)
    dataset = SyntheticCloseVersion(dataset_version=1, batches=[SyntheticBatch((row,))])
    snapshots = SyntheticSnapshotStore(db)
    first = snapshots.save(dataset.freeze([key], as_of=CUTOFF))
    second = snapshots.save(dataset.freeze([key], as_of=CUTOFF + timedelta(days=1)))
    protocol = FrozenProtocol(
        PROTOCOL,
        CUTOFF,
        digest("hypothesis"),
        digest("rules"),
        digest("code"),
        digest("parameters"),
        (first,),
    )
    return db, SyntheticExperimentRegister(db), protocol, second


def test_requires_frozen_protocol_and_rejects_chronological_inversions(ledger):
    _, register, protocol, _ = ledger
    with pytest.raises(KeyError):
        register.start(ATTEMPT, PROTOCOL, started_at=START)
    outcome = AttemptOutcome(END, OutcomeKind.COMPLETED, digest("artifact"))
    with pytest.raises(KeyError):
        register.finish(ATTEMPT, outcome)
    register.freeze(protocol)
    with pytest.raises(ValueError, match="precedes frozen"):
        register.start(ATTEMPT, PROTOCOL, started_at=CUTOFF - timedelta(microseconds=1))
    assert register.attempts(PROTOCOL) == ()
    register.start(ATTEMPT, PROTOCOL, started_at=CUTOFF)
    with pytest.raises(ValueError, match="precedes attempt"):
        register.finish(ATTEMPT, replace(outcome, finished_at=CUTOFF - timedelta(microseconds=1)))
    assert register.attempts(PROTOCOL)[0].outcome is None


def test_future_missing_and_corrupt_snapshot_rejected_before_registration(ledger):
    db, register, protocol, later = ledger
    with pytest.raises(NotAvailable):
        register.freeze(replace(protocol, snapshot_ids=(*protocol.snapshot_ids, later)))
    with pytest.raises(KeyError):
        register.freeze(replace(protocol, snapshot_ids=(digest("nonexistent"),)))
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_snapshots SET manifest = ? WHERE id = ?",
            (b"broken", protocol.snapshot_ids[0]),
        )
    with pytest.raises(SnapshotIntegrityError):
        register.freeze(protocol)
    with pytest.raises(KeyError):
        register.attempts(PROTOCOL)


def test_frozen_protocol_and_attempt_ids_cannot_be_rebound_or_edited(ledger):
    _, register, protocol, _ = ledger
    register.freeze(protocol)
    register.freeze(protocol)
    with pytest.raises(RegistrationConflict):
        register.freeze(replace(protocol, evaluation_ref=digest("after watching results")))
    register.start(ATTEMPT, PROTOCOL, started_at=START)
    register.start(ATTEMPT, PROTOCOL, started_at=START)
    with pytest.raises(RegistrationConflict):
        register.start(ATTEMPT, PROTOCOL, started_at=END)
    new_protocol = replace(
        protocol, protocol_id="SYNTH-PROTOCOL-2", parameters_ref=digest("new parameters")
    )
    register.freeze(new_protocol)
    with pytest.raises(RegistrationConflict):
        register.start(ATTEMPT, new_protocol.protocol_id, started_at=START)
    assert register.attempts(new_protocol.protocol_id) == ()
    assert len(register.attempts(PROTOCOL)) == 1
    assert register.attempts(PROTOCOL)[0].protocol == protocol


def test_all_attempts_including_failure_cancellation_and_unfinished_are_recovered(ledger):
    db, register, protocol, later = ledger
    protocol = replace(
        protocol, frozen_at=CUTOFF + timedelta(days=1), snapshot_ids=(later, *protocol.snapshot_ids)
    )
    register.freeze(protocol)
    kinds = (
        AttemptOutcome(protocol.frozen_at, OutcomeKind.FAILED, StopReason.FIXTURE_ERROR),
        AttemptOutcome(protocol.frozen_at, OutcomeKind.CANCELLED, StopReason.CANCEL_REQUESTED),
        None,
        AttemptOutcome(protocol.frozen_at, OutcomeKind.COMPLETED, digest("artifact")),
    )
    for idx, outcome in enumerate(kinds):
        attempt = f"SYNTH-ATTEMPT-{idx}"
        register.start(attempt, PROTOCOL, started_at=protocol.frozen_at)
        if outcome:
            register.finish(attempt, outcome)
            register.finish(attempt, outcome)
    reopened = SyntheticExperimentRegister(db)
    records = reopened.attempts(PROTOCOL)
    assert tuple(row.outcome for row in records) == kinds
    assert all(row.protocol == protocol for row in records)
    snapshots = SyntheticSnapshotStore(db)
    assert [
        snapshots.get(ref).read(decision_time=protocol.frozen_at)[0].close_ticks
        for ref in protocol.snapshot_ids
    ] == [123, 123]
    with pytest.raises(RegistrationConflict):
        reopened.finish(records[0].attempt_id, kinds[3])
    assert reopened.attempts(PROTOCOL) == records


def test_concurrent_conflicting_terminal_submissions_have_one_winner(ledger):
    _, register, protocol, _ = ledger
    register.freeze(protocol)
    register.start(ATTEMPT, PROTOCOL, started_at=START)
    gate = Barrier(2)

    def finish(outcome):
        gate.wait(timeout=5)
        try:
            register.finish(ATTEMPT, outcome)
        except RegistrationConflict:
            return None
        return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                finish,
                (
                    AttemptOutcome(END, OutcomeKind.COMPLETED, digest("artifact")),
                    AttemptOutcome(END, OutcomeKind.FAILED, StopReason.INVALID_INPUT),
                ),
            )
        )
    assert results.count(None) == 1
    assert register.attempts(PROTOCOL)[0].outcome == next(item for item in results if item)


def test_only_synthetic_ids_and_typed_terminal_evidence(ledger):
    _, _, protocol, _ = ledger
    with pytest.raises(ValueError, match="synthetic"):
        replace(protocol, protocol_id="PROD-PROTOCOL")
    with pytest.raises(ValueError, match="distinct"):
        replace(protocol, snapshot_ids=protocol.snapshot_ids * 2)
    with pytest.raises(ValueError, match="content reference"):
        AttemptOutcome(END, OutcomeKind.COMPLETED, "not-an-artifact")
    with pytest.raises(ValueError):
        AttemptOutcome(END, OutcomeKind.FAILED, digest("not-a-stop-reason"))
