import sqlite3
from contextlib import closing
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest

from poc.data.synthetic_pit import (
    CloseRevision,
    MissingPoint,
    NotAvailable,
    PointKey,
    QuarantinedPoint,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SnapshotIntegrityError, SyntheticSnapshotStore

EVENT = datetime(2024, 1, 2, 7, tzinfo=UTC)
PUBLIC = EVENT + timedelta(minutes=1)
CORRECTION = EVENT + timedelta(days=1)
KEY = PointKey("SYNTH-A", EVENT)
OTHER = PointKey("SYNTH-B", EVENT)


def revision(key=KEY, at=PUBLIC, close=100):
    return CloseRevision(key, at, at + timedelta(days=2), close)


def version(*batches, number=1):
    return SyntheticCloseVersion(dataset_version=number, batches=batches)


def test_rejects_future_event_and_late_publication_but_not_historical_backfill():
    source = version(SyntheticBatch((revision(),)))
    with pytest.raises(NotAvailable, match="event"):
        source.as_of(KEY, decision_time=EVENT - timedelta(microseconds=1))
    with pytest.raises(NotAvailable, match="revision"):
        source.as_of(KEY, decision_time=PUBLIC - timedelta(microseconds=1))
    assert source.as_of(KEY, decision_time=PUBLIC).close_ticks == 100
    assert source.as_of(KEY, decision_time=PUBLIC).row.ingested_at > PUBLIC


def test_exact_publication_boundary_and_old_version_remain_unchanged():
    original = SyntheticBatch((revision(),))
    corrected = SyntheticBatch((revision(at=CORRECTION, close=103),))
    old, new = version(original), version(corrected, original, number=2)
    assert old.as_of(KEY, decision_time=CORRECTION).close_ticks == 100
    assert new.as_of(KEY, decision_time=CORRECTION - timedelta(microseconds=1)).close_ticks == 100
    point = new.as_of(KEY, decision_time=CORRECTION)
    assert point.close_ticks == 103
    assert point.source_batch_id == corrected.batch_id


@pytest.mark.parametrize("bad_close", [None, 0, -1])
def test_invalid_revision_quarantined_no_fallback_even_for_partially_valid_request(bad_close):
    original = SyntheticBatch((revision(), revision(OTHER)))
    correction = SyntheticBatch((revision(at=CORRECTION, close=bad_close),))
    source = version(original, correction)
    assert source.as_of(KEY, decision_time=PUBLIC).close_ticks == 100
    with pytest.raises(QuarantinedPoint):
        source.as_of(KEY, decision_time=CORRECTION)
    with pytest.raises(QuarantinedPoint):
        source.freeze([OTHER, KEY], as_of=CORRECTION)
    assert source.as_of(OTHER, decision_time=CORRECTION).close_ticks == 100


def test_freeze_refuses_missing_late_or_redundant_required_keys():
    source = version(SyntheticBatch((revision(), revision(OTHER, at=CORRECTION))))
    missing = PointKey("SYNTH-ABSENT", EVENT)
    with pytest.raises(MissingPoint):
        source.freeze([KEY, missing], as_of=PUBLIC)
    with pytest.raises(NotAvailable):
        source.freeze([KEY, OTHER], as_of=PUBLIC)
    for keys in ([], [KEY, KEY]):
        with pytest.raises(ValueError, match="distinct required keys"):
            source.freeze(keys, as_of=PUBLIC)


def test_raw_batch_is_frozen_and_identical_rows_are_deduplicated_without_masking_conflict():
    raw = [revision(), revision()]
    duplicates, single = SyntheticBatch(raw), SyntheticBatch((raw[0],))
    raw.clear()
    assert len(duplicates.rows) == 2
    assert single.batch_id != duplicates.batch_id
    with pytest.raises(FrozenInstanceError):
        duplicates.rows = ()
    frozen = version(duplicates, single).freeze([KEY], as_of=PUBLIC)
    assert len(frozen.read(decision_time=PUBLIC)) == 1
    assert frozen.read(decision_time=PUBLIC)[0].source_batch_id == min(
        duplicates.batch_id, single.batch_id
    )
    with pytest.raises(ValueError, match="conflicting revisions"):
        version(duplicates, SyntheticBatch((revision(close=101),)))


def test_rejects_real_style_symbols_ambiguous_time_and_inconsistent_clocks():
    with pytest.raises(ValueError, match="synthetic"):
        PointKey("600000.SH", EVENT)
    with pytest.raises(ValueError, match="timezone-aware"):
        PointKey("SYNTH-A", datetime(2024, 1, 2))
    with pytest.raises(ValueError, match="chronology"):
        revision(at=EVENT - timedelta(minutes=1))
    with pytest.raises(ValueError, match="chronology"):
        CloseRevision(KEY, PUBLIC, EVENT, 100)
    with pytest.raises(ValueError, match="integer ticks"):
        revision(close=True)
    with pytest.raises(ValueError, match="timezone-aware"):
        version(SyntheticBatch((revision(),))).as_of(KEY, decision_time=datetime(2024, 1, 2))


def test_snapshot_content_address_deterministic_across_key_order_and_equivalent_cutoff():
    first, second = SyntheticBatch((revision(),)), SyntheticBatch((revision(OTHER),))
    cn = timezone(timedelta(hours=8))
    a = version(first, second).freeze([KEY, OTHER], as_of=PUBLIC)
    b = version(second, first).freeze([OTHER, KEY], as_of=PUBLIC.astimezone(cn))
    assert a.snapshot_id == b.snapshot_id
    assert [point.row.key for point in b.read(decision_time=PUBLIC)] == [KEY, OTHER]
    assert a.snapshot_id != version(first, second).freeze([KEY], as_of=PUBLIC).snapshot_id
    assert (
        a.snapshot_id
        != version(first, second, number=2).freeze([KEY, OTHER], as_of=PUBLIC).snapshot_id
    )


def test_durable_versions_reopen_without_overwrite_or_future_read(tmp_path):
    db = tmp_path / "snapshots.sqlite"
    original = SyntheticBatch((revision(),))
    update = SyntheticBatch((revision(at=CORRECTION, close=123),))
    before = version(original).freeze([KEY], as_of=PUBLIC)
    after = version(original, update, number=2).freeze([KEY], as_of=CORRECTION)
    store = SyntheticSnapshotStore(db)
    assert store.save(before) == before.snapshot_id
    assert store.save(before) == before.snapshot_id
    assert store.save(after) == after.snapshot_id != before.snapshot_id
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM synthetic_snapshots").fetchone() == (2,)
    reopened = SyntheticSnapshotStore(db)
    restored = reopened.get(before.snapshot_id)
    assert restored == before
    assert restored.snapshot_id == before.snapshot_id
    assert restored.read(decision_time=CORRECTION)[0].close_ticks == 100
    assert restored.read(decision_time=PUBLIC)[0].source_batch_id == original.batch_id
    new = reopened.get(after.snapshot_id)
    assert new.read(decision_time=CORRECTION)[0].close_ticks == 123
    with pytest.raises(NotAvailable):
        new.read(decision_time=CORRECTION - timedelta(microseconds=1))


def test_corrupt_snapshot_is_rejected_and_idempotent_save_does_not_hide_damage(tmp_path):
    db = tmp_path / "snapshots.sqlite"
    store = SyntheticSnapshotStore(db)
    before = version(SyntheticBatch((revision(),))).freeze([KEY], as_of=PUBLIC)
    other = version(SyntheticBatch((revision(close=101),))).freeze([KEY], as_of=PUBLIC)
    store.save(before)
    store.save(other)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_snapshots SET manifest = "
            "(SELECT manifest FROM synthetic_snapshots WHERE id = ?) WHERE id = ?",
            (other.snapshot_id, before.snapshot_id),
        )
    with pytest.raises(SnapshotIntegrityError):
        store.get(before.snapshot_id)
    with pytest.raises(SnapshotIntegrityError):
        store.save(before)
    with pytest.raises(KeyError):
        store.get("0" * 64)
    assert store.get(other.snapshot_id) == other
