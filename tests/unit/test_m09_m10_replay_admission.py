"""M09 replay runtime feeds Gate G7-A evidence into M10 research admission."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_matching import SyntheticBar, SyntheticLimitOrder, match_limit_order
from poc.replay.synthetic_runtime import ReplayRuntimeConflict, SyntheticReplayRuntime
from poc.research.synthetic_admission import (
    Finding,
    Gate,
    GateEvidence,
    check_research_evidence,
    prerequisite_digest,
)

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
ACCOUNT = "SYNTH-ADMISSION"
RUN = "SYNTH-ADMISSION-RUN"
ORDER_RUN = "0123456789abcdef0123456789abcdef"


def _snapshots(database):
    rows = tuple(
        CloseRevision(
            PointKey("SYNTH-A", BASE + timedelta(minutes=index)),
            BASE + timedelta(minutes=index + 1),
            BASE + timedelta(minutes=index + 1),
            100 + index,
        )
        for index in (0, 1, 2)
    )
    dataset = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(rows),))
    store = SyntheticSnapshotStore(database)
    return tuple(store.save(dataset.freeze((row.key,), as_of=row.available_at)) for row in rows)


def _fill():
    order = SyntheticLimitOrder(
        run_id=ORDER_RUN,
        ordinal=1,
        instrument="SYN_A",
        side="BUY",
        quantity_lots=2,
        limit_price=Decimal(10),
        submitted_at=BASE,
    )
    bar = SyntheticBar(
        instrument="SYN_A",
        event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1),
        open=Decimal(10),
        high=Decimal(11),
        low=Decimal(9),
        close=Decimal(10),
        volume_lots=10,
    )
    fill = match_limit_order(
        order, bar, replay_time=BASE + timedelta(minutes=1), tick_size="0.01", fee_rate="0.001"
    )
    assert fill is not None
    return fill


def _completed_run(database=None, tmp_path=None):
    database = database or tmp_path / "admission.sqlite"
    ids = _snapshots(database)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT)
    assert runtime.advance_tick(RUN, 2, ids[1], account_id=ACCOUNT, fill=_fill())
    assert runtime.advance_tick(RUN, 3, ids[2], account_id=ACCOUNT)
    return database, runtime


def _evidence(replay_digest, version="a" * 64, now=BASE):
    expires = now + timedelta(days=1)
    records = tuple(
        GateEvidence(gate, Finding.PASS, version, replay_digest, now, expires)
        for gate in Gate
        if gate is not Gate.R
    )
    review = GateEvidence(
        Gate.R, Finding.PASS, version, "c" * 64, now, expires, prerequisite_digest(records)
    )
    return version, (*records, review)


def test_completion_digest_requires_every_frozen_tick(tmp_path):
    database = tmp_path / "partial.sqlite"
    ids = _snapshots(database)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT)
    with pytest.raises(ReplayRuntimeConflict, match="not complete"):
        runtime.completion_digest(RUN, account_id=ACCOUNT)


def test_completion_digest_binds_account_and_is_reproducible(tmp_path):
    database, runtime = _completed_run(tmp_path=tmp_path)
    digest = runtime.completion_digest(RUN, account_id=ACCOUNT)
    assert digest == SyntheticReplayRuntime(database).completion_digest(RUN, account_id=ACCOUNT)
    with pytest.raises(ReplayRuntimeConflict, match="binding mismatch"):
        runtime.completion_digest(RUN, account_id="SYNTH-OTHER")


def test_completion_digest_changes_when_ledger_effects_differ(tmp_path):
    _database, runtime = _completed_run(tmp_path=tmp_path)
    digest = runtime.completion_digest(RUN, account_id=ACCOUNT)
    _, other = _completed_run(database=tmp_path / "rerun.sqlite")
    other.ledger.create_account(ACCOUNT, "100000")  # unchanged: same replay, same digest
    assert other.completion_digest(RUN, account_id=ACCOUNT) == digest
    altered = tmp_path / "altered.sqlite"
    ids = _snapshots(altered)
    changed = SyntheticReplayRuntime(altered)
    changed.ledger.create_account(ACCOUNT, "999999")
    changed.clock.freeze(RUN, ids)
    assert changed.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT)
    assert changed.advance_tick(RUN, 2, ids[1], account_id=ACCOUNT, fill=_fill())
    assert changed.advance_tick(RUN, 3, ids[2], account_id=ACCOUNT)
    assert changed.completion_digest(RUN, account_id=ACCOUNT) != digest


def test_replay_digest_satisfies_g7a_admission_evidence(tmp_path):
    _, runtime = _completed_run(tmp_path=tmp_path)
    replay_digest = runtime.completion_digest(RUN, account_id=ACCOUNT)
    version, records = _evidence(replay_digest)
    assert check_research_evidence(version, records, now=BASE + timedelta(hours=1)) == (
        prerequisite_digest(records[:-1])
    )
    assert next(record.artifact for record in records if record.gate is Gate.G7_A) == replay_digest
