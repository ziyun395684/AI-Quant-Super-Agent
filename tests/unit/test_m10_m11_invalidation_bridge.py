from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.assets.synthetic_registry import SyntheticAssetRegistry, AssetState
from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger
from poc.memory.synthetic_store import MemoryRejected, MemoryStatus, MemoryType, MemoryVisibility, SyntheticMemoryStore
from poc.research.synthetic_invalidation_bridge import (
    PropagationRejected, SyntheticInvalidationBridge,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)
D1 = sha256(b"candidate").hexdigest()
D2 = sha256(b"code").hexdigest()
D3 = sha256(b"source").hexdigest()


def setup(tmp_path):
    db = tmp_path / "cross-module.sqlite"
    reviews = SyntheticReviewLedger(db)
    assets = SyntheticAssetRegistry(db, reviews)
    memories = SyntheticMemoryStore(db)
    bridge = SyntheticInvalidationBridge(db, assets, memories)
    assets.register("SYNTH-ASSET", D1, D2, event_id="SYNTH-REG", now=NOW)
    memories.add("MEMORY_01", MemoryType.STRATEGY, "A02", MemoryVisibility.SHARED,
                 "candidate research knowledge", D3, experiment_digest=D1,
                 created_at=NOW, confidence=0.8, event_id="EVENT_CREATE")
    memories.verify("MEMORY_01", reviewer_agent="A06", verified_at=NOW,
                    accepted=True, event_id="EVENT_VERIFY")
    bridge.link("SYNTH-ASSET", "MEMORY_01", as_of=NOW)
    return assets, memories, bridge


def test_asset_invalidation_propagates_to_linked_memory(tmp_path):
    assets, memories, bridge = setup(tmp_path)
    assert bridge.request_invalidation(
        "SYNTH-ASSET", "SOURCE_INVALIDATED", event_id="SYNTH-INVALIDATE", at=NOW + timedelta(days=1)
    ) == 1
    assert assets.get("SYNTH-ASSET").state == AssetState.INVALIDATED
    with pytest.raises(MemoryRejected, match="verified valid"):
        memories.get("MEMORY_01", actor="A02", as_of=NOW + timedelta(days=2))
    assert bridge.pending() == 0


def test_exact_invalidation_redelivery_is_idempotent(tmp_path):
    assets, memories, bridge = setup(tmp_path)
    args = dict(asset_id="SYNTH-ASSET", reason="SOURCE_INVALIDATED",
                event_id="SYNTH-INVALIDATE", at=NOW + timedelta(days=1))
    assert bridge.request_invalidation(**args) == 1
    assert bridge.request_invalidation(**args) == 0
    assert bridge.pending() == 0


def test_outbox_intent_is_durable_before_asset_transition(tmp_path):
    assets, memories, bridge = setup(tmp_path)
    bridge.enqueue_invalidation(
        "SYNTH-ASSET", "SOURCE_INVALIDATED", event_id="SYNTH-INVALIDATE",
        at=NOW + timedelta(days=1),
    )
    assert bridge.pending() == 1
    assert bridge.drain() == 1
    assert bridge.pending() == 0
    assert assets.get("SYNTH-ASSET").state == AssetState.INVALIDATED


def test_event_id_cannot_be_reused_for_another_reason(tmp_path):
    _, _, bridge = setup(tmp_path)
    bridge.request_invalidation(
        "SYNTH-ASSET", "SOURCE_INVALIDATED", event_id="SYNTH-INVALIDATE", at=NOW
    )
    with pytest.raises(PropagationRejected, match="conflict"):
        bridge.request_invalidation(
            "SYNTH-ASSET", "DATA_REVOKED", event_id="SYNTH-INVALIDATE", at=NOW
        )


def test_partial_propagation_recovers_when_memory_already_invalidated(tmp_path):
    assets, memories, bridge = setup(tmp_path)
    at = NOW + timedelta(days=1)
    bridge.enqueue_invalidation('SYNTH-ASSET', 'SOURCE_INVALIDATED', event_id='SYNTH-INVALIDATE', at=at)
    reason_digest = sha256(b'SYNTH-ASSET:SOURCE_INVALIDATED:SYNTH-INVALIDATE').hexdigest()
    memory_event = 'INV_' + sha256(b'SYNTH-INVALIDATE:MEMORY_01').hexdigest()[:24].upper()
    memories.invalidate('MEMORY_01', reason_digest=reason_digest, at=at, event_id=memory_event)
    assert bridge.drain() == 1
    assert bridge.pending() == 0
    assert assets.get('SYNTH-ASSET').state == AssetState.INVALIDATED


def test_bridge_rejects_link_to_another_agents_private_memory(tmp_path):
    db = tmp_path / 'private-link.sqlite'
    reviews = SyntheticReviewLedger(db)
    assets = SyntheticAssetRegistry(db, reviews)
    memories = SyntheticMemoryStore(db)
    bridge = SyntheticInvalidationBridge(db, assets, memories)
    assets.register('SYNTH-ASSET', D1, D2, event_id='SYNTH-REG', now=NOW)
    memories.add('MEMORY_02', MemoryType.STRATEGY, 'A03', MemoryVisibility.PRIVATE,
                 'private', D3, experiment_digest=D1, created_at=NOW,
                 confidence=.7, event_id='EVENT_PRIVATE')
    with pytest.raises(MemoryRejected):
        bridge.link('SYNTH-ASSET', 'MEMORY_02', as_of=NOW)


def test_pending_invalidation_blocks_new_links_and_conflicting_intents(tmp_path):
    _, _, bridge = setup(tmp_path)
    bridge.enqueue_invalidation("SYNTH-ASSET", "SOURCE_INVALIDATED",
                                event_id="SYNTH-INVALIDATE", at=NOW)
    with pytest.raises(PropagationRejected, match="requested"):
        bridge.link("SYNTH-ASSET", "MEMORY_01", as_of=NOW)
    with pytest.raises(PropagationRejected, match="already"):
        bridge.enqueue_invalidation("SYNTH-ASSET", "DATA_REVOKED",
                                    event_id="SYNTH-SECOND", at=NOW)
    assert bridge.pending() == 1
    assert bridge.drain() == 1


def test_reopen_after_asset_commit_before_memory_effect(tmp_path, monkeypatch):
    assets, memories, bridge = setup(tmp_path)
    at = NOW + timedelta(days=1)
    bridge.enqueue_invalidation("SYNTH-ASSET", "SOURCE_INVALIDATED",
                                event_id="SYNTH-INVALIDATE", at=at)
    def fail(*args, **kwargs):
        raise RuntimeError("injected memory outage")
    with monkeypatch.context() as patch:
        patch.setattr(memories, "invalidate", fail)
        with pytest.raises(RuntimeError, match="outage"):
            bridge.drain()
    assert assets.get("SYNTH-ASSET").state == AssetState.INVALIDATED
    assert bridge.pending() == 1
    reopened = SyntheticInvalidationBridge(tmp_path / "cross-module.sqlite", assets, memories)
    assert reopened.drain() == 1
    assert reopened.pending() == 0
    with pytest.raises(MemoryRejected):
        memories.get("MEMORY_01", actor="A02", as_of=at)
