"""T30 F01: a withdrawal and its non-deferred memory effects commit together."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta

import pytest

from poc.assets.synthetic_admission_pipeline import SyntheticAdmissionPipeline
from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.memory.synthetic_store import (
    MemoryRejected,
    MemoryType,
    MemoryVisibility,
    SyntheticMemoryStore,
)
from poc.research.synthetic_invalidation_bridge import SyntheticInvalidationBridge
from poc.research.synthetic_r_admission import SyntheticRAdmissionAuthority
from scripts.stock_admission_fixture import CHECK, EXPIRES, bundle


def _snapshot(db):
    with closing(sqlite3.connect(db)) as conn:
        return tuple(conn.iterdump())


def _sql(db, sql):
    with closing(sqlite3.connect(db)) as conn, conn:
        return conn.execute(sql).fetchall()


def _seed(tmp_path, *, deferred=False):
    db = tmp_path / "stock.db"
    package = bundle()
    SyntheticRAdmissionAuthority.provision_stock(db, package)
    pipe = SyntheticAdmissionPipeline.open_stock(db)
    pipe.publish_stock(package, admission_id="RADM-STOCK", now=CHECK)
    memories = SyntheticMemoryStore(db)
    bridge = SyntheticInvalidationBridge(db, pipe._assets, memories)
    for i, key in enumerate(("MEM_ONE", "MEM_TWO", "MEM_OTHER", "MEM_PRIOR"), 1):
        memories.add(
            key,
            MemoryType.STRATEGY,
            "A02",
            MemoryVisibility.SHARED,
            "verified synthetic strategy",
            str(i) * 64,
            experiment_digest=package.manifest.digest if key == "MEM_TWO" else "d" * 64,
            created_at=CHECK,
            confidence=0.8,
            event_id="CREATE_" + key,
        )
        memories.verify(
            key, reviewer_agent="A06", verified_at=CHECK, accepted=True, event_id="VERIFY_" + key
        )
        if key == "MEM_ONE" or (not deferred and key != "MEM_OTHER"):
            bridge.link(package.manifest.asset_id, key, as_of=CHECK)
    memories.invalidate("MEM_PRIOR", reason_digest="b" * 64, at=CHECK, event_id="EARLIER")
    return db, package, bridge


def _withdraw(db, package, cause, at):
    pipe = SyntheticAdmissionPipeline.open_stock(db)
    if cause == "expire":
        assert pipe._reviews.pass_for_review(package.review_id, now=at) is None
    elif cause == "veto":
        audit = SyntheticReviewLedger(db)
        audit.append(
            replace(
                audit.get(package.review_id),
                review_id="SYNTH-REJECT",
                decision=ReviewDecision.REJECT,
                hard_failures=("LOOKAHEAD",),
                created_at=at,
            )
        )
    else:
        pipe.revoke_stock(package.receipts[0].revoke_id, now=at)


FAULTS = {
    "lost-status": """BEFORE UPDATE ON synthetic_memories
        WHEN NEW.memory_id='MEM_TWO' AND NEW.status='INVALID'
        BEGIN SELECT RAISE(IGNORE); END""",
    "lost-event": """BEFORE INSERT ON synthetic_memory_events
        WHEN NEW.memory_id='MEM_TWO' AND NEW.event_type='INVALIDATED'
        BEGIN SELECT RAISE(IGNORE); END""",
    "wrong-time": """AFTER UPDATE ON synthetic_memories
        WHEN NEW.memory_id='MEM_TWO' AND NEW.status='INVALID'
        BEGIN UPDATE synthetic_memories SET invalidated_at=created_at WHERE memory_id=NEW.memory_id; END""",
    "wrong-event": """AFTER INSERT ON synthetic_memory_events
        WHEN NEW.memory_id='MEM_TWO' AND NEW.event_type='INVALIDATED'
        BEGIN UPDATE synthetic_memory_events SET payload_digest=lower(hex(zeroblob(32)))
        WHERE event_id=NEW.event_id; END""",
    "changed-earlier-row": """AFTER INSERT ON synthetic_memory_events
        WHEN NEW.event_type='INVALIDATED' AND
        (SELECT COUNT(*) FROM synthetic_memory_events WHERE event_type='INVALIDATED')=3
        BEGIN UPDATE synthetic_memories SET revision=revision-1
        WHERE memory_id IN ('MEM_ONE','MEM_TWO') AND memory_id!=NEW.memory_id; END""",
}


@pytest.mark.parametrize("cause", ["revoke", "expire", "veto"])
@pytest.mark.parametrize("fault", list(FAULTS))
def test_v33_t30_memory_batch_rolls_back_and_retries(tmp_path, cause, fault):
    db, package, _ = _seed(tmp_path)
    at = EXPIRES if cause == "expire" else CHECK + timedelta(minutes=1)
    before = _snapshot(db)
    _sql(db, "CREATE TRIGGER fault " + FAULTS[fault])
    with pytest.raises(sqlite3.IntegrityError, match="memory invalidation"):
        _withdraw(db, package, cause, at)
    _sql(db, "DROP TRIGGER fault")
    # Includes asset state, R and audit journals, both revocation projections,
    # all memories, events, output intents and sequence counters.
    assert _snapshot(db) == before
    assert not SyntheticReviewLedger(db).has_veto(SyntheticReviewLedger(db).get(package.review_id))
    _withdraw(db, package, cause, at)
    after = _snapshot(db)
    _withdraw(db, package, cause, at)
    later = at + timedelta(seconds=1)
    reopened = SyntheticAdmissionPipeline.open_stock(db)
    assert reopened._reviews.pass_for_review(package.review_id, now=later) is None
    assert json.loads(reopened.stock_dossier(now=later).payload)["status"] == "INVALIDATED"
    assert _sql(db, "SELECT COUNT(*) FROM synthetic_reviews") == [(2 if cause == "veto" else 1,)]
    store = SyntheticMemoryStore(db)
    assert store.get("MEM_OTHER", actor="A02", as_of=later)
    for key in ("MEM_ONE", "MEM_TWO"):
        assert store.get(key, actor="A02", as_of=CHECK)
        with pytest.raises(MemoryRejected):
            store.get(key, actor="A02", as_of=at)
    stamp = at.isoformat(timespec="microseconds")
    assert _sql(
        db,
        "SELECT memory_id,invalidated_at,revision FROM synthetic_memories "
        "WHERE status='INVALID' ORDER BY memory_id",
    ) == [
        ("MEM_ONE", stamp, 3),
        ("MEM_PRIOR", CHECK.isoformat(timespec="microseconds"), 3),
        ("MEM_TWO", stamp, 3),
    ]
    assert _sql(
        db,
        "SELECT memory_id,created_at FROM synthetic_memory_events "
        "WHERE event_type='INVALIDATED' ORDER BY memory_id",
    ) == [
        ("MEM_ONE", stamp),
        ("MEM_PRIOR", CHECK.isoformat(timespec="microseconds")),
        ("MEM_TWO", stamp),
    ]
    assert _snapshot(db) == after


def test_v33_t30_matching_outbox_owns_only_its_direct_links(tmp_path):
    db, package, bridge = _seed(tmp_path, deferred=True)
    at = CHECK + timedelta(minutes=2)
    key = "SYNTH-WITHDRAW"
    asset = package.manifest.asset_id
    bridge.enqueue_invalidation(asset, "DATA_REVOKED", event_id=key, at=at)
    pipe = SyntheticAdmissionPipeline.open_stock(db)
    pipe._assets.invalidate(asset, "DATA_REVOKED", event_id=key, now=at)
    assert bridge.pending() == 1
    assert _sql(db, "SELECT memory_id,status FROM synthetic_memories ORDER BY memory_id") == [
        ("MEM_ONE", "VALID"),
        ("MEM_OTHER", "VALID"),
        ("MEM_PRIOR", "INVALID"),
        ("MEM_TWO", "INVALID"),
    ]
    assert bridge.drain() == 1 and bridge.drain() == 0
    assert _sql(
        db,
        "SELECT memory_id,substr(event_id,1,2) FROM synthetic_memory_events "
        "WHERE event_type='INVALIDATED' ORDER BY memory_id",
    ) == [("MEM_ONE", "IN"), ("MEM_PRIOR", "EA"), ("MEM_TWO", "AV")]
    with pytest.raises(MemoryRejected):
        SyntheticMemoryStore(db).get("MEM_ONE", actor="A02", as_of=at)
