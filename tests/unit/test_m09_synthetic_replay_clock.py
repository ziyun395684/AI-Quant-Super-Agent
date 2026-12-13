import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest

from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion
from poc.data.synthetic_snapshot_store import SnapshotIntegrityError, SyntheticSnapshotStore
from poc.replay.synthetic_replay_clock import ReplayConflict, ReplayCursor, SyntheticReplayClock

RUN = "SYNTH-REPLAY"
BASE = datetime(2026, 1, 2, 12, tzinfo=UTC)


def make_snapshots(database, *, version=1):
    store = SyntheticSnapshotStore(database)
    rows = tuple(
        CloseRevision(
            PointKey(symbol, BASE + timedelta(minutes=minute - 1)),
            BASE + timedelta(minutes=minute),
            BASE + timedelta(minutes=minute),
            50 + minute,
        )
        for symbol, minute in (("SYNTH-A", 1), ("SYNTH-B", 1), ("SYNTH-A", 2))
    )
    dataset = SyntheticCloseVersion(dataset_version=version, batches=(SyntheticBatch(rows),))
    return tuple(store.save(dataset.freeze((row.key,), as_of=row.available_at)) for row in rows)


def test_virtual_clock_sequence_and_redelivery_survive_reopen(tmp_path):
    database = tmp_path / "replay.sqlite"
    snapshots = make_snapshots(database)
    clock = SyntheticReplayClock(database)
    digest = clock.freeze(RUN, snapshots)
    assert clock.cursor(RUN) == ReplayCursor(0, None, None)
    assert clock.advance(RUN, 1, snapshots[0])
    assert clock.cursor(RUN) == ReplayCursor(1, BASE + timedelta(minutes=1), snapshots[0])
    assert clock.advance(RUN, 2, snapshots[1])
    assert clock.cursor(RUN) == ReplayCursor(2, BASE + timedelta(minutes=1), snapshots[1])
    reopened = SyntheticReplayClock(database)
    assert reopened.freeze(RUN, snapshots) == digest
    assert not reopened.advance(RUN, 1, snapshots[0])
    assert not reopened.advance(RUN, 2, snapshots[1])
    assert reopened.advance(RUN, 3, snapshots[2])
    assert reopened.cursor(RUN) == ReplayCursor(3, BASE + timedelta(minutes=2), snapshots[2])


def test_out_of_order_conflicting_and_replaced_inputs_are_rejected(tmp_path):
    database = tmp_path / "replay.sqlite"
    a, b, c = make_snapshots(database)
    _, _, other_version = make_snapshots(database, version=2)
    clock = SyntheticReplayClock(database)
    with pytest.raises(ReplayConflict, match="backward"):
        clock.freeze(RUN, (c, a))
    with pytest.raises(ReplayConflict, match="single data version"):
        clock.freeze(RUN, (a, other_version))
    clock.freeze(RUN, (a, b, c))
    with pytest.raises(ReplayConflict, match="already frozen"):
        clock.freeze(RUN, (b, a, c))
    with pytest.raises(ReplayConflict, match="gap"):
        clock.advance(RUN, 2, b)
    with pytest.raises(ReplayConflict, match="does not match"):
        clock.advance(RUN, 1, b)
    assert clock.cursor(RUN) == ReplayCursor(0, None, None)


def test_competing_workers_advance_a_frozen_tick_once(tmp_path):
    database = tmp_path / "replay.sqlite"
    snapshots = make_snapshots(database)
    clock = SyntheticReplayClock(database)
    clock.freeze(RUN, snapshots)
    barrier = Barrier(2, timeout=5)

    def advance(_):
        barrier.wait()
        return clock.advance(RUN, 1, snapshots[0])

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(advance, range(2))) == [False, True]
    assert clock.cursor(RUN).sequence == 1


def test_corrupted_snapshot_does_not_advance_clock(tmp_path):
    database = tmp_path / "replay.sqlite"
    snapshots = make_snapshots(database)
    clock = SyntheticReplayClock(database)
    clock.freeze(RUN, snapshots)
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_snapshots SET manifest = ? WHERE id = ?", (b"damaged", snapshots[0])
        )
    with pytest.raises(SnapshotIntegrityError):
        clock.advance(RUN, 1, snapshots[0])
    assert clock.cursor(RUN) == ReplayCursor(0, None, None)


def test_completed_plan_requires_exact_order_and_intact_snapshots(tmp_path):
    database = tmp_path / "replay.sqlite"
    snapshots = make_snapshots(database)
    clock = SyntheticReplayClock(database)
    digest = clock.freeze(RUN, snapshots)
    for index, snapshot in enumerate(snapshots, 1):
        assert clock.advance(RUN, index, snapshot)
    assert clock.completed_plan_digest(RUN, snapshots) == digest
    with pytest.raises(ReplayConflict, match="requested snapshot plan"):
        clock.completed_plan_digest(RUN, (snapshots[1], snapshots[0], snapshots[2]))
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute(
            "UPDATE synthetic_snapshots SET manifest = ? WHERE id = ?", (b"damaged", snapshots[0])
        )
    with pytest.raises(SnapshotIntegrityError):
        clock.completed_plan_digest(RUN, snapshots)
