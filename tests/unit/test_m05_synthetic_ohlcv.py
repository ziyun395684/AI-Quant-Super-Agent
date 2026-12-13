from datetime import UTC, datetime, timedelta
from decimal import Decimal
from dataclasses import replace
import sqlite3

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay.synthetic_matching import SyntheticBar

NOW = datetime(2026, 1, 2, tzinfo=UTC)


def fixture():
    return FrozenOHLCV(1, NOW, NOW, SyntheticBar("SYN_A", NOW, NOW, Decimal("10"),
                       Decimal("11"), Decimal("9"), Decimal("10.5"), 100), Decimal(".1"))


def test_roundtrip_and_version_identity(tmp_path):
    store = FrozenOHLCVStore(tmp_path / "bars.sqlite")
    item = fixture()
    key = store.save(item)
    assert store.save(item) == key
    assert store.get(key, decision_time=NOW) == item
    assert replace(item, dataset_version=2).snapshot_id != key


def test_future_and_delayed_ingestion_rejected(tmp_path):
    store = FrozenOHLCVStore(tmp_path / "bars.sqlite")
    item = fixture()
    with pytest.raises(ValueError, match="unavailable"):
        replace(item, ingested_at=NOW+timedelta(seconds=1))
    with pytest.raises(ValueError, match="newer"):
        store.get(store.save(item), decision_time=NOW-timedelta(seconds=1))


def test_off_tick_rejected():
    with pytest.raises(ValueError, match="off tick"):
        replace(fixture(), tick_size=Decimal(".3"))


def test_tampered_bytes_rejected(tmp_path):
    path = tmp_path / "bars.sqlite"
    store = FrozenOHLCVStore(path)
    key = store.save(fixture())
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE synthetic_ohlcv SET manifest=? WHERE id=?", (b"bad", key))
    with pytest.raises(ValueError, match="integrity"):
        store.get(key, decision_time=NOW)
