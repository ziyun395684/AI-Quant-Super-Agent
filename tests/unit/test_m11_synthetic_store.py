from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from poc.memory.synthetic_store import (
    MemoryRejected,
    MemoryStatus,
    MemoryType,
    MemoryVisibility,
    SyntheticMemoryStore,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)
SOURCE = sha256(b"source").hexdigest()
EXPERIMENT = sha256(b"experiment").hexdigest()


def add(store, memory_id="MEMORY_01", visibility=MemoryVisibility.SHARED, owner="A02"):
    return store.add(
        memory_id,
        MemoryType.STRATEGY,
        owner,
        visibility,
        "synthetic research note",
        SOURCE,
        experiment_digest=EXPERIMENT,
        created_at=NOW,
        confidence=0.9,
        event_id=f"EVENT_{memory_id}",
    )


def test_memory_is_pending_until_verified(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    with pytest.raises(MemoryRejected, match="verified valid"):
        store.get("MEMORY_01", actor="A03", as_of=NOW)
    verified = store.verify(
        "MEMORY_01",
        reviewer_agent="A06",
        verified_at=NOW + timedelta(hours=1),
        accepted=True,
        event_id="VERIFY_01",
    )
    assert verified.status is MemoryStatus.VALID
    assert store.get("MEMORY_01", actor="A03", as_of=NOW + timedelta(hours=1)) == verified


def test_private_memory_is_owner_only(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store, visibility=MemoryVisibility.PRIVATE)
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="VERIFY_01"
    )
    assert store.get("MEMORY_01", actor="A02", as_of=NOW).memory_id == "MEMORY_01"
    with pytest.raises(MemoryRejected, match="private"):
        store.get("MEMORY_01", actor="A03", as_of=NOW)


def test_restricted_audit_memory_is_not_visible_to_research_agents(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store, visibility=MemoryVisibility.RESTRICTED, owner="A06")
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="VERIFY_01"
    )
    assert store.get("MEMORY_01", actor="A06", as_of=NOW).memory_id == "MEMORY_01"
    with pytest.raises(MemoryRejected, match="restricted"):
        store.get("MEMORY_01", actor="A02", as_of=NOW)


def test_point_in_time_read_rejects_future_memory(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="VERIFY_01"
    )
    with pytest.raises(KeyError):
        store.get("MEMORY_01", actor="A02", as_of=NOW - timedelta(seconds=1))


def test_unaccepted_review_is_not_retrievable(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    item = store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=False, event_id="VERIFY_01"
    )
    assert item.status is MemoryStatus.REVIEW
    with pytest.raises(MemoryRejected):
        store.get("MEMORY_01", actor="A02", as_of=NOW)


def test_invalidation_prevents_future_retrieval(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="VERIFY_01"
    )
    store.invalidate(
        "MEMORY_01", reason_digest=SOURCE, at=NOW + timedelta(days=1), event_id="INVALIDATE_01"
    )
    with pytest.raises(MemoryRejected, match="verified valid"):
        store.get("MEMORY_01", actor="A02", as_of=NOW + timedelta(days=2))


def test_six_memory_classes_are_supported(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    for index, kind in enumerate(MemoryType, 1):
        store.add(
            f"MEMORY_{index:02d}",
            kind,
            "A02",
            MemoryVisibility.SHARED,
            f"note {index}",
            SOURCE,
            experiment_digest=EXPERIMENT,
            created_at=NOW,
            confidence=0.5,
            event_id=f"EVENT_{index:02d}",
        )
    assert len(list(MemoryType)) == 6


def test_conflicting_memory_id_reuse_is_rejected(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    with pytest.raises(MemoryRejected, match="different content"):
        store.add(
            "MEMORY_01",
            MemoryType.STRATEGY,
            "A02",
            MemoryVisibility.SHARED,
            "different content",
            SOURCE,
            experiment_digest=EXPERIMENT,
            created_at=NOW,
            confidence=0.9,
            event_id="EVENT_OTHER",
        )


def test_invalidation_preserves_historical_point_in_time_read(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store, visibility=MemoryVisibility.PRIVATE)
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="VERIFY_01"
    )
    invalidated_at = NOW + timedelta(days=2)
    store.invalidate("MEMORY_01", reason_digest=SOURCE, at=invalidated_at, event_id="INVALIDATE_01")
    historical = store.get("MEMORY_01", actor="A02", as_of=NOW + timedelta(days=1))
    assert historical.status is MemoryStatus.VALID
    with pytest.raises(MemoryRejected):
        store.get("MEMORY_01", actor="A02", as_of=invalidated_at + timedelta(seconds=1))


def test_rejected_review_never_becomes_valid_through_invalidation(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=False, event_id="VERIFY_01"
    )
    store.invalidate(
        "MEMORY_01", reason_digest=SOURCE, at=NOW + timedelta(days=2), event_id="INVALIDATE_01"
    )
    with pytest.raises(MemoryRejected, match="verified valid"):
        store.get("MEMORY_01", actor="A02", as_of=NOW + timedelta(days=1))


def test_future_verification_is_not_visible(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    store.verify(
        "MEMORY_01",
        reviewer_agent="A06",
        verified_at=NOW + timedelta(hours=1),
        accepted=True,
        event_id="VERIFY_01",
    )
    with pytest.raises(MemoryRejected, match="unavailable"):
        store.get("MEMORY_01", actor="A02", as_of=NOW)


def test_research_agent_cannot_approve_memory(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    with pytest.raises(MemoryRejected, match="independent"):
        store.verify(
            "MEMORY_01", reviewer_agent="A02", verified_at=NOW, accepted=True, event_id="VERIFY_01"
        )


def test_second_invalidation_cannot_move_original_cutoff(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    add(store)
    store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="VERIFY_01"
    )
    store.invalidate(
        "MEMORY_01", reason_digest=SOURCE, at=NOW + timedelta(days=1), event_id="INVALIDATE_01"
    )
    with pytest.raises(MemoryRejected, match="already invalidated"):
        store.invalidate(
            "MEMORY_01", reason_digest=SOURCE, at=NOW + timedelta(days=2), event_id="INVALIDATE_02"
        )
    with pytest.raises(MemoryRejected):
        store.get("MEMORY_01", actor="A02", as_of=NOW + timedelta(days=1, hours=1))
