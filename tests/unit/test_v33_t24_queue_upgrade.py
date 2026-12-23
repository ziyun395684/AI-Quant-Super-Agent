"""T24. A split queue cannot trust pre-upgrade withdrawal state until backfill commits."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import ReviewRejected, SyntheticReviewLedger
from poc.memory.synthetic_store import ReviewedMemory
from poc.research.synthetic_invalidation_bridge import PropagationRejected, ResearchQueue

from .test_m08_synthetic_review_ledger import record
from .test_v33_t20_invalidation import LATER, NOW, enqueue, setup_queue
from .test_v33_t24_veto import veto


def old_split(tmp_path):
    queue, key, _ = setup_queue(tmp_path)
    queue.claim("task-2", now=NOW)
    audit, db = tmp_path / "audit.db", queue.database
    ledger = SyntheticReviewLedger(audit)
    rejection = veto(replace(record(), submission_digest="a" * 64))
    ledger.append(rejection)
    # Only the two historical scope rows and the original research table
    # exist at this boundary. The queue has not received this withdrawal.
    identity = sha256(repr((str(audit.resolve()), str(db.resolve()))).encode()).hexdigest()
    with closing(sqlite3.connect(audit)) as conn, conn:
        conn.execute("INSERT INTO synthetic_review_scope VALUES (1,?)", (identity,))
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE synthetic_veto_scope (id INTEGER PRIMARY KEY CHECK(id=1), "
            "identity TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO synthetic_veto_scope VALUES (1,?)", (identity,))
        conn.execute(
            "CREATE TABLE synthetic_veto_subjects (subject TEXT PRIMARY KEY, review_id TEXT NOT NULL)"
        )
    return audit, queue, key, rejection


@pytest.mark.parametrize("first", ["queue", "audit", "wrong", "rollback"])
def test_v33_t24_old_split_needs_successful_binding(tmp_path, first):
    audit, original, key, rejection = old_split(tmp_path)
    db = original.database
    if first == "audit":
        assert SyntheticReviewLedger(audit).get(rejection.review_id) == rejection
    elif first == "wrong":
        with pytest.raises(ReviewRejected):
            SyntheticReviewLedger(audit, research_database=tmp_path / "other.db")
    elif first == "rollback":
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("""
                CREATE TRIGGER fail_sync BEFORE UPDATE ON research_queue
                WHEN new.status='BLOCKED' BEGIN SELECT RAISE(ABORT, 'interrupted'); END
            """)
        with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
            SyntheticReviewLedger(audit, research_database=db)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("DROP TRIGGER fail_sync")
    queue = ResearchQueue(db, ReviewedMemory(db))
    hits = []
    for q in (original, queue):
        with pytest.raises(PropagationRejected, match="rebind"):
            q.execute("task-2", now=LATER, action=lambda: hits.append(2))
        with pytest.raises(PropagationRejected, match="rebind"):
            q.claim("task-1", now=LATER)
        with pytest.raises(PropagationRejected, match="rebind"):
            enqueue(q, "again", key, now=LATER)
        assert q.state("task-2") == "CLAIMED" and q.state("task-1") == "PENDING"
        assert q.state("task-3") == "PENDING" and hits == []
    for _ in range(2):
        ledger = SyntheticReviewLedger(audit, research_database=db)
        assert ledger.get(rejection.review_id) == rejection and ledger.verify() == 1
        assert queue.state("task-2") == queue.state("task-1") == "BLOCKED"
        with pytest.raises(PropagationRejected):
            original.execute("task-2", now=LATER, action=lambda: hits.append(2))
    original.claim("task-3", now=LATER)
    queue.execute("task-3", now=LATER, action=lambda: hits.append(3))
    assert hits == [3] and original.state("task-3") == "DONE"


def test_v33_t24_rechecks_scope_in_commit_gap(tmp_path, monkeypatch):
    queue, _, _ = setup_queue(tmp_path)
    db = queue.database
    SyntheticReviewLedger(tmp_path / "reviews.db", research_database=db)
    queue.claim("task-1", now=NOW)
    advance = queue._advance

    def change_scope(conn, task, now, expected, status):
        if expected == "EXECUTING":
            with closing(sqlite3.connect(db)) as other, other:
                other.execute("UPDATE synthetic_veto_scope SET identity=?", ("0" * 64,))
        advance(conn, task, now, expected, status)

    monkeypatch.setattr(queue, "_advance", change_scope)
    with pytest.raises(PropagationRejected, match="rebind"):
        queue.execute("task-1", now=LATER, action=lambda: pytest.fail("ran after scope change"))
    assert queue.state("task-1") == "EXECUTING"


def test_v33_t24_backfill_older_research_snapshot_with_current_auditor(tmp_path):
    audit, queue, _, rejection = old_split(tmp_path)
    db = queue.database
    # Simulate recovery of only the research side from its pre-upgrade backup.
    with closing(sqlite3.connect(":memory:")) as backup:
        with closing(sqlite3.connect(db)) as source:
            source.backup(backup)
        ledger = SyntheticReviewLedger(audit, research_database=db)
        assert queue.state("task-2") == "BLOCKED"
        with closing(sqlite3.connect(db)) as target:
            backup.backup(target)
    assert queue.state("task-2") == "CLAIMED"
    with pytest.raises(PropagationRejected, match="rebind"):
        queue.claim("task-1", now=LATER)
    ledger.bind_research(db)
    assert ledger.get(rejection.review_id) == rejection
    assert queue.state("task-1") == queue.state("task-2") == "BLOCKED"
    assert queue.state("task-3") == "PENDING"


@pytest.mark.parametrize("before_bind", [True, False])
def test_v33_t24_new_format_backup_is_not_live_authority(tmp_path, before_bind):
    queue, _, _ = setup_queue(tmp_path)
    db, audit = queue.database, tmp_path / "audit.db"
    queue.claim("task-2", now=NOW)
    ledger = SyntheticReviewLedger(audit, research_database=db)
    first = replace(record(), submission_digest="a" * 64)
    ledger.append(first)
    with closing(sqlite3.connect(":memory:")) as backup:
        with closing(sqlite3.connect(db)) as source:
            source.backup(backup)
        ledger.append(veto(first))
        assert queue.state("task-2") == "BLOCKED"
        with closing(sqlite3.connect(db)) as target:
            backup.backup(target)
    assert queue.state("task-2") == "CLAIMED" and ledger.has_veto(first)
    hits = []
    if before_bind:
        with pytest.raises(PropagationRejected):
            queue.execute("task-2", now=LATER, action=lambda: hits.append(2))
        with pytest.raises(PropagationRejected):
            queue.claim("task-1", now=LATER)
    for _ in range(2):
        ledger.bind_research(db)
        assert queue.state("task-1") == queue.state("task-2") == "BLOCKED"
        assert ledger.get(first.review_id) == first and ledger.verify() == 2
    with pytest.raises(PropagationRejected):
        queue.execute("task-2", now=LATER, action=lambda: hits.append(2))
    queue.claim("task-3", now=LATER)
    queue.execute("task-3", now=LATER, action=lambda: hits.append(3))
    assert hits == [3]


def test_v33_t24_split_dispatch_requires_live_audit(tmp_path):
    queue, _, _ = setup_queue(tmp_path)
    db, audit = queue.database, tmp_path / "audit.db"
    SyntheticReviewLedger(audit, research_database=db)
    queue.claim("task-1", now=NOW)
    offline = audit.rename(tmp_path / "unavailable.db")
    hits = []
    with pytest.raises(PropagationRejected):
        queue.execute("task-1", now=LATER, action=lambda: hits.append(1))
    assert not audit.exists() and not hits and queue.state("task-1") == "CLAIMED"
    offline.rename(audit)
    SyntheticReviewLedger(audit, research_database=db)
    queue.execute("task-1", now=LATER, action=lambda: hits.append(1))
    assert hits == [1]
