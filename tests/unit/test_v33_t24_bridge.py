"""T24 F02 — an accepted asset → memory link must be visible to audit vetoes."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from poc.assets.synthetic_registry import AssetState, SyntheticAssetRegistry
from poc.audit.synthetic_review import SyntheticReviewLedger
from poc.memory.synthetic_store import (
    MemoryRejected,
    MemoryType,
    MemoryVisibility,
    SyntheticMemoryStore,
)
from poc.research.synthetic_invalidation_bridge import (
    PropagationRejected,
    SyntheticInvalidationBridge,
)

from .test_m08_synthetic_review_ledger import record
from .test_v33_t20_invalidation import LATER, NOW
from .test_v33_t24_veto import veto


def _assets(db, audit):
    ledger = SyntheticReviewLedger(audit)
    assets = SyntheticAssetRegistry(db, ledger)
    first = record()
    ledger.append(first)
    assets.register("SYNTH-A", "e" * 64, "1" * 64, event_id="SYNTH-REG", now=NOW)
    assets.attach_review("SYNTH-A", first.review_id, event_id="SYNTH-ATT", now=NOW)
    return assets


def _memories(db):
    store = SyntheticMemoryStore(db)
    for key, source in (("LESSON", "3"), ("UNRELATED", "5")):
        store.add(
            key,
            MemoryType.STRATEGY,
            "A02",
            MemoryVisibility.SHARED,
            "verified synthetic lesson",
            source * 64,
            experiment_digest="4" * 64,
            created_at=NOW,
            confidence=0.75,
            event_id="CREATED_" + key,
        )
        store.verify(key, reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="V_" + key)
    return store


def _legacy_link(db):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE synthetic_asset_memory_links (asset_id TEXT NOT NULL, "
            "memory_id TEXT NOT NULL, PRIMARY KEY(asset_id, memory_id))"
        )
        conn.execute("INSERT INTO synthetic_asset_memory_links VALUES('SYNTH-A','LESSON')")


@pytest.mark.parametrize(
    ("links", "memory"),
    [
        ("links.db", "research.db"),
        ("audit.db", "research.db"),
        ("research.db", "other.db"),
        ("other.db", "other.db"),
        ("legacy.db", "research.db"),
    ],
)
def test_v33_t24_unbound_bridge_rejected_before_writing(tmp_path, links, memory):
    assets = _assets(tmp_path / "research.db", tmp_path / "audit.db")
    memories = _memories(tmp_path / memory)
    if links == "legacy.db":
        _legacy_link(tmp_path / links)
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    for _ in range(2):
        with pytest.raises(PropagationRejected, match="research database"):
            SyntheticInvalidationBridge(tmp_path / links, assets, memories)
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize("separate_audit", [True, False])
@pytest.mark.parametrize("legacy", [True, False])
def test_v33_t24_veto_covers_persisted_links_after_reopen(tmp_path, separate_audit, legacy):
    db = tmp_path / "research.db"
    audit = tmp_path / "audit.db" if separate_audit else db
    assets, memories = _assets(db, audit), _memories(db)
    if legacy:
        _legacy_link(db)
    else:
        for _ in range(2):
            SyntheticInvalidationBridge(db, assets, memories).link("SYNTH-A", "LESSON", as_of=NOW)
    rejection = veto(record())
    digest = SyntheticReviewLedger(audit, research_database=db).append(rejection)
    reopened = SyntheticReviewLedger(audit, research_database=db)
    assert reopened.append(rejection) == digest
    assets, memories = SyntheticAssetRegistry(db, reopened), SyntheticMemoryStore(db)
    assert assets.get("SYNTH-A").state == AssetState.INVALIDATED
    with pytest.raises(MemoryRejected):
        memories.get("LESSON", actor="A02", as_of=LATER)
    assert memories.get("LESSON", actor="A02", as_of=NOW)
    assert memories.get("UNRELATED", actor="A02", as_of=LATER)
    with pytest.raises(PropagationRejected):
        SyntheticInvalidationBridge(db, assets, memories).link("SYNTH-A", "UNRELATED", as_of=NOW)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT * FROM synthetic_asset_memory_links").fetchall() == [
            ("SYNTH-A", "LESSON")
        ]
        assert conn.execute(
            "SELECT memory_id FROM synthetic_memory_events WHERE event_type='INVALIDATED'"
        ).fetchall() == [("LESSON",)]


def test_v33_t24_relative_memory_cannot_drift_to_another_store(tmp_path, monkeypatch):
    db = tmp_path / "research.db"
    assets = _assets(db, tmp_path / "audit.db")
    monkeypatch.chdir(tmp_path)
    bridge = SyntheticInvalidationBridge(db, assets, _memories(Path(db.name)))
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    _memories(Path(db.name))
    with pytest.raises(PropagationRejected, match="research database"):
        bridge.link("SYNTH-A", "LESSON", as_of=NOW)
    with closing(sqlite3.connect(db)) as conn:
        assert not conn.execute("SELECT * FROM synthetic_asset_memory_links").fetchall()
