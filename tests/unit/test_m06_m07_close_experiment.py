import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Barrier

import pytest

from poc.backtest.synthetic_close_accounting import CloseStep, FixedThreshold
from poc.data.synthetic_pit import (
    CloseRevision,
    NotAvailable,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research.synthetic_close_experiment import SyntheticCloseExperiment
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    RegistrationConflict,
    StopReason,
    SyntheticExperimentRegister,
)

NOW = datetime(2024, 2, 1, tzinfo=UTC)


@pytest.fixture
def inputs(tmp_path):
    path = tmp_path / "close-experiment.sqlite"
    store = SyntheticSnapshotStore(path)
    rows = []
    for index, price in enumerate((110, 115, 90)):
        event = NOW - timedelta(days=3 - index)
        available = event + timedelta(minutes=1)
        rows.append(CloseRevision(PointKey("SYNTH-CLOSE", event), available, available, price))
    source = SyntheticCloseVersion(dataset_version=1, batches=[SyntheticBatch(tuple(rows))])
    steps = tuple(
        CloseStep(row.available_at, store.save(source.freeze((row.key,), as_of=row.available_at)))
        for row in rows
    )
    return path, {
        "protocol_id": "SYNTH-CLOSE",
        "attempt_id": "SYNTH-ATTEMPT",
        "frozen_at": NOW,
        "hypothesis_ref": "a" * 64,
        "steps": steps,
        "config": FixedThreshold(1000, 100, 2),
    }


def test_exact_plan_and_completed_result_persist_after_reopen(inputs):
    path, args = inputs
    experiment = SyntheticCloseExperiment(path, clock=lambda: NOW)
    result_ref = experiment.run(**args)
    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    assert (attempt.outcome.kind, attempt.outcome.detail) == (OutcomeKind.COMPLETED, result_ref)
    assert attempt.started_at == NOW
    parameters = json.loads(register.evidence(attempt.protocol.parameters_ref))
    assert [step["snapshot_id"] for step in parameters["steps"]] == [
        step.snapshot_id for step in args["steps"]
    ]
    assert parameters["config"] == {
        "initial_cash": 1000,
        "threshold_ticks": 100,
        "fee_per_change": 2,
    }
    payload = register.evidence(result_ref)
    assert sha256(payload).hexdigest() == result_ref
    assert [point["equity"] for point in json.loads(payload)["result"]["points"]] == [
        1000,
        998,
        973,
    ]

    with pytest.raises(RegistrationConflict):
        experiment.run(**(args | {"config": FixedThreshold(1000, 101, 2)}))
    assert register.attempts(args["protocol_id"]) == (attempt,)


def test_pit_rejection_is_retained_with_frozen_parameters(inputs):
    path, args = inputs
    first, *rest = args["steps"]
    args["steps"] = (
        replace(first, decision_time=first.decision_time - timedelta(minutes=1)),
        *rest,
    )
    experiment = SyntheticCloseExperiment(path, clock=lambda: NOW)
    with pytest.raises(NotAvailable, match="exact decision"):
        experiment.run(**args)

    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    assert (attempt.outcome.kind, attempt.outcome.detail) == (
        OutcomeKind.FAILED,
        StopReason.INVALID_INPUT,
    )
    payload = json.loads(register.evidence(attempt.protocol.parameters_ref))
    assert payload["steps"][0]["decision_time"] == args["steps"][0].decision_time.isoformat(
        timespec="microseconds"
    )


def test_simultaneous_redelivery_has_one_execution_claim(inputs):
    path, args = inputs
    experiment = SyntheticCloseExperiment(path, clock=lambda: NOW)
    gate = Barrier(2)

    def deliver():
        gate.wait(timeout=5)
        try:
            return experiment.run(**args)
        except RegistrationConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: deliver(), range(2)))
    assert results.count(None) == 1
    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    assert attempt.outcome.detail in results


def test_terminal_insert_failure_rolls_back_result_and_preserves_attempt(inputs):
    path, args = inputs
    experiment = SyntheticCloseExperiment(path, clock=lambda: NOW)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TRIGGER reject_completion BEFORE INSERT ON synthetic_attempt_outcomes "
            "BEGIN SELECT RAISE(ABORT, 'fixed test failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="fixed test failure"):
        experiment.run(**args)

    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    assert attempt.outcome is None
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT digest FROM synthetic_experiment_evidence").fetchall() == [
            (attempt.protocol.parameters_ref,)
        ]
    with pytest.raises(RegistrationConflict):
        experiment.run(**args)


def test_dual_reconciliation_is_required_and_persisted(inputs):
    path, args = inputs
    result = SyntheticCloseExperiment(path, clock=lambda: NOW).run(**args)
    register = SyntheticExperimentRegister(path)
    evidence = json.loads(register.evidence(result))
    assert evidence["schema"] == 2
    assert evidence["reconciliation"] == "EXACT_MATCH"


def test_reconciliation_failure_is_archived_without_success_evidence(inputs, monkeypatch):
    from poc.backtest import synthetic_batch_accounting as batch
    path, args = inputs
    original = batch.accounts_at_next_close
    def inconsistent(*a):
        result = original(*a)
        return replace(result, total_fees=result.total_fees+1)
    monkeypatch.setattr(batch, "accounts_at_next_close", inconsistent)
    with pytest.raises(batch.ReconciliationMismatch, match="total_fees"):
        SyntheticCloseExperiment(path, clock=lambda: NOW).run(**args)
    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    assert attempt.outcome.kind is OutcomeKind.FAILED
    assert attempt.outcome.detail == StopReason.RECONCILIATION_MISMATCH
    diagnostic = register.failure_diagnostic(args["attempt_id"])
    assert json.loads(diagnostic) == {
        "schema": 1, "kind": "RECONCILIATION_MISMATCH", "fields": ["total_fees"]
    }
    with closing(sqlite3.connect(path)) as conn:
        assert set(conn.execute("SELECT digest FROM synthetic_experiment_evidence").fetchall()) == {
            (attempt.protocol.parameters_ref,), (sha256(diagnostic).hexdigest(),)
        }


def test_success_has_no_failure_diagnostic(inputs):
    path, args = inputs
    SyntheticCloseExperiment(path, clock=lambda: NOW).run(**args)
    with pytest.raises(KeyError):
        SyntheticExperimentRegister(path).failure_diagnostic(args["attempt_id"])


def test_failure_diagnostic_insert_rolls_back_terminal_outcome(inputs, monkeypatch):
    from poc.backtest import synthetic_batch_accounting as batch
    path, args = inputs
    experiment = SyntheticCloseExperiment(path, clock=lambda: NOW)
    original = batch.accounts_at_next_close
    monkeypatch.setattr(batch, "accounts_at_next_close",
                        lambda *a: replace(original(*a), total_fees=99))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TRIGGER reject_diagnostic BEFORE INSERT ON synthetic_failure_diagnostics "
                     "BEGIN SELECT RAISE(ABORT, 'diagnostic failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="diagnostic failure"):
        experiment.run(**args)
    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    assert attempt.outcome is None
    with pytest.raises(KeyError):
        register.failure_diagnostic(args["attempt_id"])
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT digest FROM synthetic_experiment_evidence").fetchall() == [
            (attempt.protocol.parameters_ref,)
        ]



def test_failure_diagnostic_exact_retry_and_conflict(inputs, monkeypatch):
    from poc.backtest import synthetic_batch_accounting as batch
    path, args = inputs
    original = batch.accounts_at_next_close
    monkeypatch.setattr(batch, "accounts_at_next_close",
                        lambda *a: replace(original(*a), total_fees=99))
    with pytest.raises(batch.ReconciliationMismatch):
        SyntheticCloseExperiment(path, clock=lambda: NOW).run(**args)
    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    diagnostic = register.failure_diagnostic(attempt.attempt_id)
    register.finish(attempt.attempt_id, attempt.outcome, diagnostic=diagnostic)
    for changed in (None, b"changed"):
        with pytest.raises(RegistrationConflict):
            register.finish(attempt.attempt_id, attempt.outcome, diagnostic=changed)
    assert register.failure_diagnostic(attempt.attempt_id) == diagnostic


def test_legacy_failure_cannot_be_retroactively_annotated(inputs):
    from poc.research.synthetic_experiment_register import AttemptOutcome
    path, args = inputs
    first, *rest = args["steps"]
    args["steps"] = (replace(first, decision_time=first.decision_time - timedelta(minutes=1)), *rest)
    with pytest.raises(NotAvailable):
        SyntheticCloseExperiment(path, clock=lambda: NOW).run(**args)
    register = SyntheticExperimentRegister(path)
    (attempt,) = register.attempts(args["protocol_id"])
    legacy_id = "SYNTH-LEGACY"
    register.start(legacy_id, args["protocol_id"], started_at=NOW)
    outcome = AttemptOutcome(NOW, OutcomeKind.FAILED, StopReason.RECONCILIATION_MISMATCH)
    register.finish(legacy_id, outcome)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE synthetic_failure_diagnostics")
    register = SyntheticExperimentRegister(path)
    register.finish(legacy_id, outcome)
    with pytest.raises(RegistrationConflict):
        register.finish(legacy_id, outcome, diagnostic=b"late")
    with pytest.raises(KeyError):
        register.failure_diagnostic(legacy_id)


def test_failure_diagnostic_tamper_is_rejected(inputs, monkeypatch):
    from poc.backtest import synthetic_batch_accounting as batch
    path, args = inputs
    original = batch.accounts_at_next_close
    monkeypatch.setattr(batch, "accounts_at_next_close",
                        lambda *a: replace(original(*a), total_fees=99))
    with pytest.raises(batch.ReconciliationMismatch):
        SyntheticCloseExperiment(path, clock=lambda: NOW).run(**args)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE synthetic_experiment_evidence SET payload = ? WHERE digest IN "
                     "(SELECT digest FROM synthetic_failure_diagnostics)", (b"tampered",))
    with pytest.raises(ValueError, match="invalid synthetic experiment evidence"):
        SyntheticExperimentRegister(path).failure_diagnostic(args["attempt_id"])
