import sqlite3
from contextlib import closing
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


def reviewed(tmp_path):
    from poc.memory.synthetic_store import ReviewedMemory

    return ReviewedMemory(tmp_path / "reviewed.sqlite")


def test_v33_t20_shared_cannot_be_read_by_unassigned_role(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "legacy.sqlite")
    record = add(store)
    store.verify(
        record.memory_id, reviewer_agent="A06", verified_at=NOW, accepted=True, event_id="V1"
    )
    with pytest.raises(MemoryRejected):
        store.get(record.memory_id, actor="A99", as_of=NOW)


DAY = timedelta(days=1)
HISTORY = datetime(2012, 1, 2, tzinfo=UTC)
ACCESS = {"actor": "A00", "scope": "STOCK", "research_at": HISTORY + DAY, "now": NOW}


def publish(store, **overrides):
    defaults = {
        "source": SOURCE,
        "kind": MemoryType.EXPERIMENT,
        "scope": "STOCK",
        "topic": "PRICE",
        "cause": "COST",
        "start": HISTORY - DAY,
        "end": HISTORY,
        "visible_at": HISTORY,
        "now": NOW,
        "expires_at": NOW + DAY,
        "counterexample": "SMALL_FEE",
        "retest": "FRESH_WINDOW",
        "versions": ("DATA_V1", "STRATEGY_V1"),
        "consumed_oos": True,
    }
    return store.publish(**(defaults | overrides))


def test_v33_t20_verified_next_window_only(tmp_path):
    store = reviewed(tmp_path)
    key = publish(store)
    assert store.search(**ACCESS, topic="PRICE") == []
    for role in ("A00", "A08", "A09"):
        with pytest.raises(MemoryRejected):
            store.approve(key, reviewer=role, now=NOW)
    store.approve(key, now=NOW)
    for change in (
        {"actor": "A02"},
        {"domain": "BLIND"},
        {"scope": "FUTURES"},
        {"research_at": HISTORY},
        {"now": NOW + DAY},
        {"now": NOW - timedelta(microseconds=1)},
    ):
        assert store.search(**(ACCESS | change), topic="PRICE") == []
        with pytest.raises(MemoryRejected):
            store.require(key, **(ACCESS | change))
    summary = store.require(key, **ACCESS)
    assert (summary["source"], summary["counterexample"]) == (SOURCE, "SMALL_FEE")
    assert store.search(**ACCESS, topic="PRICE") == [summary]
    assert "content" not in summary
    with pytest.raises(MemoryRejected):
        SyntheticMemoryStore(store.database).get(key, actor="A09", as_of=NOW)


def test_v33_t20_source_idempotent_no_rebind_or_revive(tmp_path):
    store = reviewed(tmp_path)
    key = publish(store)
    store.approve(key, now=NOW)
    restarted = reviewed(tmp_path)
    assert publish(restarted, now=NOW + timedelta(minutes=1)) == key
    with pytest.raises(MemoryRejected):
        publish(restarted, cause="SUCCESS")
    store.invalidate(key, reason="AUDIT_VETO", now=NOW)
    assert publish(restarted) == key
    assert restarted.search(**ACCESS, topic="PRICE") == []
    with pytest.raises(MemoryRejected):
        restarted.approve(key, now=NOW)


@pytest.mark.parametrize(
    "kind,cause",
    [
        (MemoryType.EXPERIMENT, "INTERRUPTED"),
        (MemoryType.EXPERIMENT, "CANCELLED"),
        (MemoryType.EXPERIMENT, "INFRASTRUCTURE"),
        (MemoryType.ENGINEERING, "INFRASTRUCTURE"),
        (MemoryType.WORK, "CHECKPOINT"),
        (MemoryType.HUMAN_DECISION, "RESTRICTION"),
    ],
)
def test_v33_t20_only_research_can_be_shared(tmp_path, kind, cause):
    store = reviewed(tmp_path)
    key = publish(store, kind=kind, cause=cause, consumed_oos=False, readers=())
    with pytest.raises(MemoryRejected):
        store.approve(key, now=NOW)
    assert store.search(**ACCESS, topic="PRICE") == []
    args = ACCESS | {"source": SOURCE, "actor": "A09", "checkpoint": "PRICE"}
    assert store.private_fact(key, **args)["cause"] == cause
    for changed in ({"source": EXPERIMENT}, {"scope": "OTHER"}, {"actor": "A00"}):
        with pytest.raises(MemoryRejected):
            store.private_fact(key, **(args | changed))
    if kind == MemoryType.WORK:
        with pytest.raises(MemoryRejected):
            store.private_fact(key, **(args | {"checkpoint": "LATER"}))
        store.invalidate(key, reason="FINISHED", now=NOW)
        with pytest.raises(MemoryRejected):
            store.private_fact(key, **args)


@pytest.mark.parametrize(
    "bad",
    [
        {"domain": "BLIND"},
        {"kind": MemoryType.STRATEGY, "cause": "INFRASTRUCTURE"},
        {"kind": MemoryType.MARKET, "cause": "CANCELLED"},
        {"owner": "A00"},
        {"versions": ()},
        {"counterexample": ""},
        {"retest": "a" * 161},
        {"readers": ("A99",)},
        {"visible_at": HISTORY - DAY},
        {"expires_at": NOW},
        {"now": NOW.replace(tzinfo=None)},
    ],
)
def test_v33_t20_reject_unsafe_summaries(tmp_path, bad):
    with pytest.raises(MemoryRejected):
        publish(reviewed(tmp_path), **bad)


def test_v33_t20_rank_only_after_filtering_and_record_reasons(tmp_path):
    store = reviewed(tmp_path)
    keys = []
    for i, cost in enumerate([30, 3, 1, 1]):
        key = publish(
            store,
            source=str(i) * 64,
            cost=cost,
            regime="T_PLUS_ONE",
            logic="MOMENTUM" if i == 0 else None,
            kind=MemoryType.STRATEGY if i == 0 else MemoryType.MARKET,
            readers=("A02",) if i == 3 else ("A00",),
        )
        store.approve(key, now=NOW)
        keys.append(key)
    assert [r["memory_id"] for r in store.search(**ACCESS, topic="PRICE")] == [keys[2], keys[0]]
    with closing(sqlite3.connect(store.database)) as conn:
        decisions = dict(conn.execute("SELECT memory_id, reason FROM reviewed_memory_decisions"))
        assert decisions[keys[3]] == "ROLE"
        assert decisions[keys[1]] == "DUPLICATE"
        assert decisions[keys[2]] == "SELECTED"


def test_v33_t20_review_rechecks_original_creation_evidence(tmp_path):
    store = reviewed(tmp_path)
    key = publish(store)
    with closing(sqlite3.connect(store.database)) as conn, conn:
        content = conn.execute("SELECT content FROM synthetic_memories").fetchone()[0]
        changed = content.replace("COST", "SUCCESS")
        conn.execute(
            "UPDATE synthetic_memories SET content=?,experiment_digest=?",
            (changed, sha256(changed.encode()).hexdigest()),
        )
    with pytest.raises(MemoryRejected):
        store.approve(key, now=NOW)
    assert not store.search(**ACCESS, topic="PRICE")


def derive(store, source, parents, offset=1, **overrides):
    start = HISTORY + offset * DAY
    return publish(
        store,
        **(
            {
                "source": source,
                "parents": parents,
                "start": start,
                "end": start + DAY,
                "visible_at": start + DAY,
                "expires_at": NOW + 4 * DAY,
                "parent_cutoff": start,
            }
            | overrides
        ),
    )


def test_v33_t20_derive_checks_each_parent_before_publish(tmp_path):
    store = reviewed(tmp_path)
    parent = publish(store)
    other = publish(store, source="b" * 64, readers=("A02",))
    store.approve(other, now=NOW)
    with pytest.raises(MemoryRejected):
        derive(store, EXPERIMENT, (parent,))
    store.approve(parent, now=NOW)
    for kwargs in (
        {"scope": "OTHER"},
        {"offset": 0},
        {"parent_cutoff": HISTORY + 3 * DAY},
        {"now": NOW - DAY},
        {"now": NOW + DAY},
    ):
        with pytest.raises(MemoryRejected):
            derive(store, EXPERIMENT, (parent,), **kwargs)
    with pytest.raises(MemoryRejected):
        derive(store, EXPERIMENT, (parent, other))
    child = derive(store, EXPERIMENT, (parent,))
    store.approve(child, now=NOW)
    assert store.require(child, **(ACCESS | {"research_at": HISTORY + 3 * DAY}))["parents"] == [
        parent
    ]


@pytest.mark.parametrize("fault", ["expired", "revoked", "tampered"])
def test_v33_t20_descendant_rechecks_all_ancestors(tmp_path, fault):
    store = reviewed(tmp_path)
    base = publish(store)
    store.approve(base, now=NOW)
    child = derive(store, EXPERIMENT, (base,))
    store.approve(child, now=NOW)
    leaf = derive(store, "d" * 64, (child,), 3)
    store.approve(leaf, now=NOW)
    pending = derive(store, "e" * 64, (child,), 3)
    query = ACCESS | {"research_at": HISTORY + 5 * DAY}
    assert store.require(leaf, **query)["source"] == "d" * 64
    if fault == "expired":
        query["now"] = NOW + DAY
    elif fault == "revoked":
        store.invalidate(base, reason="REVOKED", now=NOW)
    else:
        with closing(sqlite3.connect(store.database)) as conn, conn:
            conn.execute(
                "UPDATE synthetic_memory_events SET payload_digest=? WHERE memory_id=? AND event_type='A06_REVIEW'",
                (SOURCE, base),
            )
    with pytest.raises(MemoryRejected):
        store.require(leaf, **query)
    with pytest.raises(MemoryRejected):
        store.approve(pending, now=query["now"])
    assert not store.search(**query, topic="PRICE")
    failure = derive(store, "f" * 64, (child,), 3, cause="INFRASTRUCTURE", now=query["now"])
    assert (
        store.private_fact(failure, source="f" * 64, **(query | {"actor": "A09"}))["cause"]
        == "INFRASTRUCTURE"
    )


def test_v33_t20_prior_round_cutoff_must_belong_to_child(tmp_path):
    store = reviewed(tmp_path)
    publish(store)
    with pytest.raises(MemoryRejected):
        publish(
            store,
            source="e" * 64,
            prior_round=SOURCE,
            start=HISTORY - 3 * DAY,
            end=HISTORY - 2 * DAY,
            visible_at=HISTORY - 2 * DAY,
            parent_cutoff=HISTORY + DAY,
        )


def test_v33_t20_local_dashboard_reads_only_verified_shared_at_cutoff(tmp_path):
    store = SyntheticMemoryStore(tmp_path / "memory.sqlite")
    actor = "HUMAN-LOCAL"
    approved = NOW + timedelta(minutes=1)
    revoked = approved + timedelta(minutes=1)
    add(store)
    assert store.list_visible(actor=actor, as_of=NOW) == ()
    shared = store.verify(
        "MEMORY_01", reviewer_agent="A06", verified_at=approved, accepted=True, event_id="VERIFY_01"
    )
    for visibility in (MemoryVisibility.PRIVATE, MemoryVisibility.RESTRICTED):
        key = visibility.value
        add(store, key, visibility, owner=actor)
        store.verify(
            key, reviewer_agent="A06", verified_at=approved, accepted=True, event_id=f"VERIFY_{key}"
        )
        with pytest.raises(MemoryRejected):
            store.get(key, actor=actor, as_of=approved)
    for other in ("HUMAN-OTHER", "HUMAN-LOCAL-1", "A99"):
        assert store.list_visible(actor=other, as_of=approved) == ()
    with pytest.raises(MemoryRejected, match="both clocks"):
        store.get("KM" + "A" * 30, actor=actor, as_of=approved)
    assert store.list_visible(actor=actor, as_of=NOW) == ()
    assert store.list_visible(actor=actor, as_of=approved) == (shared,)
    store.invalidate("MEMORY_01", reason_digest=SOURCE, at=revoked, event_id="INVALIDATE_01")
    assert store.get("MEMORY_01", actor=actor, as_of=approved) == shared
    assert store.list_visible(actor=actor, as_of=revoked) == ()
