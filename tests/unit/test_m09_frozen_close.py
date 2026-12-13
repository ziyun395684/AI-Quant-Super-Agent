from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion, NotAvailable
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_frozen_close import frozen_close_marks
from poc.replay.synthetic_ledger import LedgerRejected

NOW = datetime(2026, 1, 2, tzinfo=UTC)


def fixture(tmp_path, delayed=False):
    row = CloseRevision(PointKey("SYNTH-A", NOW), NOW, NOW + timedelta(minutes=int(delayed)), 105)
    version = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch((row,)),))
    store = SyntheticSnapshotStore(tmp_path / "marks.sqlite")
    return store, store.save(version.freeze((row.key,), as_of=NOW))


def test_frozen_close_mark(tmp_path):
    store, key = fixture(tmp_path)
    assert frozen_close_marks(store, key, decision_time=NOW, tick_size=Decimal(".1"), instruments=frozenset({"SYN_A"})) == {"SYN_A": Decimal("10.5")}


def test_future_snapshot_rejected(tmp_path):
    store, key = fixture(tmp_path)
    with pytest.raises(NotAvailable):
        frozen_close_marks(store, key, decision_time=NOW-timedelta(seconds=1), tick_size=Decimal(".1"), instruments=frozenset({"SYN_A"}))


def test_missing_instrument_rejected(tmp_path):
    store, key = fixture(tmp_path)
    with pytest.raises(LedgerRejected, match="lacks"):
        frozen_close_marks(store, key, decision_time=NOW, tick_size=Decimal(".1"), instruments=frozenset({"SYN_B"}))


def test_delayed_ingestion_rejected(tmp_path):
    store, key = fixture(tmp_path, delayed=True)
    with pytest.raises(LedgerRejected, match="ingested"):
        frozen_close_marks(store, key, decision_time=NOW, tick_size=Decimal(".1"), instruments=frozenset({"SYN_A"}))
