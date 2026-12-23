"""T20 — a consumed source cannot keep a derived candidate or task alive."""

from datetime import UTC, datetime, timedelta

import pytest

from poc.research.synthetic_knowledge_lineage import LineageConflict, SyntheticKnowledgeLineage

NOW = datetime(2026, 12, 13, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)


def test_v33_t20_correction_prevents_new_derivation_even_via_intermediate(tmp_path):
    db = tmp_path / "lineage.sqlite"
    graph = SyntheticKnowledgeLineage(db)
    graph.register("SYNTH-RAW", (), available_at=NOW)
    graph.register("SYNTH-LESSON", ("SYNTH-RAW",), available_at=NOW)
    graph.invalidate("SYNTH-RAW", "SYNTH-CORRECTION", at=LATER)
    reopened = SyntheticKnowledgeLineage(db)
    assert reopened.reusable("SYNTH-LESSON", as_of=NOW)
    with pytest.raises(LineageConflict):
        reopened.register("SYNTH-CANDIDATE", ("SYNTH-LESSON",), available_at=LATER)
    assert reopened.affected("SYNTH-RAW", as_of=LATER) == ("SYNTH-LESSON",)


def setup_queue(tmp_path):
    from poc.memory.synthetic_store import ReviewedMemory
    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    from .test_m11_synthetic_store import publish

    db = tmp_path / "queue.db"
    store = ReviewedMemory(db)
    queue = ResearchQueue(db, store)
    keys = []
    for source in ("a" * 64, "b" * 64):
        key = publish(store, source=source, now=NOW, expires_at=NOW + timedelta(days=1))
        store.approve(key, now=NOW)
        keys.append(key)
    enqueue(queue, "1", *keys)
    enqueue(queue, "2", keys[0])
    enqueue(queue, "3", keys[1])
    return queue, keys[0], keys[1]


def enqueue(queue, name, *keys, **overrides):
    args = {
        "task_id": f"task-{name}",
        "candidate_id": f"candidate-{name}",
        "memory_ids": keys,
        "scope": "STOCK",
        "research_at": NOW - timedelta(days=1),
        "now": NOW,
    }
    queue.enqueue(**(args | overrides))


@pytest.mark.parametrize(
    "reason", ["CORRECTION", "AUDIT_VETO", "COUNTEREXAMPLE", "REVOKED", "EXPIRED"]
)
def test_v33_t20_invalidation_blocks_queued_and_claimed_across_restart(tmp_path, reason):
    from poc.memory.synthetic_store import ReviewedMemory
    from poc.research.synthetic_invalidation_bridge import PropagationRejected, ResearchQueue

    queue, key, _ = setup_queue(tmp_path)
    queue.claim("task-1", now=NOW)
    db = queue.database
    store = ReviewedMemory(db)
    if reason == "CORRECTION":
        queue.invalidate_source("a" * 64, reason=reason, now=LATER)
    elif reason == "AUDIT_VETO":
        store.invalidate(key, reason=reason, now=LATER)
    elif reason == "EXPIRED":
        with pytest.raises(PropagationRejected):
            queue.execute(
                "task-1", now=NOW + timedelta(days=1), action=lambda: pytest.fail("expired")
            )
    else:
        queue.invalidate(key, reason=reason, now=LATER)
    reopened = ResearchQueue(db, store)
    for number in (1, 2):
        assert reopened.state(f"task-{number}") == "BLOCKED"
        assert reopened.candidate_state(f"candidate-{number}") == "BLOCKED"
    with pytest.raises(PropagationRejected):
        reopened.claim("task-2", now=LATER)
    with pytest.raises(PropagationRejected):
        reopened.execute("task-1", now=LATER, action=lambda: pytest.fail("revoked"))
    with pytest.raises(ValueError):
        enqueue(queue, "new", key, now=NOW + timedelta(days=1) if reason == "EXPIRED" else LATER)
    if reason != "EXPIRED":
        reopened.claim("task-3", now=LATER)
        assert reopened.execute("task-3", now=LATER, action=lambda: 7) == 7


def test_v33_t20_restart_binding_and_consumption(tmp_path):
    from poc.memory.synthetic_store import ReviewedMemory
    from poc.research.synthetic_invalidation_bridge import PropagationRejected, ResearchQueue

    queue, key, other = setup_queue(tmp_path)
    with pytest.raises(PropagationRejected):
        ResearchQueue(tmp_path / "other.db", queue.memory)
    for change in (
        {"actor": "A02"},
        {"scope": "FUTURES"},
        {"research_at": NOW.replace(year=2000)},
    ):
        with pytest.raises(PropagationRejected):
            enqueue(queue, "bad", key, **change)
    with pytest.raises(PropagationRejected):
        enqueue(queue, "1", other)
    with pytest.raises(PropagationRejected):
        enqueue(queue, "2", key, task_id="task-1")
    queue.claim("task-1", now=LATER)
    reopened = ResearchQueue(queue.database, ReviewedMemory(queue.database))
    with pytest.raises(PropagationRejected):
        reopened.execute("task-1", now=NOW, action=lambda: pytest.fail("clock rollback"))
    assert reopened.execute("task-1", now=LATER, action=lambda: 42) == 42
    enqueue(queue, "1", other, key, now=LATER)
    queue.invalidate(key, reason="AUDIT_VETO", now=LATER)
    assert queue.state("task-1") == "DONE"
    assert queue.candidate_state("candidate-1") == "BLOCKED"
    with pytest.raises(PropagationRejected):
        reopened.execute("task-1", now=LATER, action=lambda: pytest.fail("repeated"))


def test_v33_t20_racing_execution_and_action_failure(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from poc.research.synthetic_invalidation_bridge import PropagationRejected

    queue, _, _ = setup_queue(tmp_path)
    queue.claim("task-1", now=NOW)
    started = []
    barrier = Barrier(2, timeout=5)

    def run(index):
        barrier.wait()
        try:
            queue.execute("task-1", now=NOW, action=lambda: started.append(index))
            return True
        except PropagationRejected:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(run, range(2))) == len(started) == 1
    assert queue.state("task-1") == "DONE"
    queue.claim("task-2", now=NOW)

    def interrupted():
        raise TimeoutError

    with pytest.raises(TimeoutError):
        queue.execute("task-2", now=NOW, action=interrupted)
    assert queue.state("task-2") == "FAILED"
    with pytest.raises(PropagationRejected):
        queue.execute("task-2", now=LATER, action=lambda: pytest.fail("replayed"))


def test_v33_t20_expiry_at_claim_blocks_all_dependents(tmp_path):
    from poc.research.synthetic_invalidation_bridge import PropagationRejected

    queue, _, _ = setup_queue(tmp_path)
    with pytest.raises(PropagationRejected):
        queue.claim("task-2", now=NOW + timedelta(days=1))
    assert queue.state("task-1") == queue.state("task-2") == "BLOCKED"


def test_v33_t20_correction_cannot_be_bypassed_by_rolling_back_execution_clock(tmp_path):
    queue, key, _ = setup_queue(tmp_path)
    queue.invalidate_source("a" * 64, reason="CORRECTION", now=LATER)
    with pytest.raises(ValueError):
        enqueue(queue, "backdated", key, now=NOW)


def test_v33_t20_detached_task_cannot_reconstruct_its_own_authorization(tmp_path):
    import sqlite3
    from contextlib import closing

    from poc.research.synthetic_knowledge_lineage import research_node

    queue, _, _ = setup_queue(tmp_path)
    queue.claim("task-1", now=NOW)
    with closing(sqlite3.connect(queue.database)) as conn, conn:
        task = research_node("T", "task-1")
        conn.execute("DELETE FROM synthetic_knowledge_edges WHERE node=?", (task,))
        conn.execute("DELETE FROM synthetic_knowledge_nodes WHERE id=?", (task,))
    with pytest.raises(ValueError):
        queue.execute("task-1", now=LATER, action=lambda: pytest.fail("lineage lost"))
    assert queue.state("task-1") == "BLOCKED"


def test_v33_t20_extra_origin_edge_cycle_rejected_even_when_every_node_exists(tmp_path):
    import sqlite3
    from contextlib import closing

    from poc.research.synthetic_knowledge_lineage import research_node

    queue, key, _ = setup_queue(tmp_path)
    queue.claim("task-2", now=NOW)
    with closing(sqlite3.connect(queue.database)) as conn, conn:
        conn.execute(
            "INSERT INTO synthetic_knowledge_edges VALUES (?, ?)",
            (research_node("S", "a" * 64), research_node("M", key)),
        )
    with pytest.raises(ValueError):
        queue.execute("task-2", now=LATER, action=lambda: pytest.fail("loop accepted"))
    assert queue.state("task-2") == "BLOCKED"


@pytest.mark.parametrize("change", ["SOURCE", "REVOKED", "MISSING_EDGE", "EXPIRED", "NONE"])
def test_v33_t20_three_generations_revalidate_ancestors(tmp_path, change):
    import sqlite3
    from contextlib import closing

    from poc.research.synthetic_knowledge_lineage import research_node

    from .test_m11_synthetic_store import HISTORY, publish

    queue, parent, unrelated = setup_queue(tmp_path)
    store = queue.memory
    day = timedelta(days=1)
    child = parent
    for step, char in enumerate("cd", start=1):
        end = HISTORY + 10 * step * day
        child = publish(
            store,
            source=char * 64,
            now=NOW,
            expires_at=NOW + 3 * day,
            start=end - day,
            end=end,
            visible_at=end,
            parents=(child,),
        )
        store.approve(child, now=NOW)
    enqueue(queue, "derived", child)
    queue.claim("task-derived", now=NOW)
    at = LATER
    if change == "SOURCE":
        queue.invalidate_source("a" * 64, reason="CORRECTION", now=LATER)
        at = NOW
    elif change == "REVOKED":
        store.invalidate(parent, reason="AUDIT_VETO", now=LATER)
    elif change == "MISSING_EDGE":
        with closing(sqlite3.connect(queue.database)) as conn, conn:
            conn.execute(
                "DELETE FROM synthetic_knowledge_edges WHERE node=? AND source=?",
                (research_node("S", "c" * 64), research_node("M", parent)),
            )
    elif change == "EXPIRED":
        at = NOW + day
    else:
        assert queue.execute("task-derived", now=at, action=lambda: 3) == 3
        return
    if change in ("SOURCE", "REVOKED"):
        assert queue.state("task-derived") == "BLOCKED"
    with pytest.raises(ValueError):
        queue.execute("task-derived", now=at, action=lambda: pytest.fail("ancestor unavailable"))
    assert queue.candidate_state("candidate-derived") == "BLOCKED"
    with pytest.raises(ValueError):
        store.require(child, actor="A00", scope="STOCK", research_at=NOW - day, now=at)
    if change != "EXPIRED":
        enqueue(queue, "independent", unrelated, now=at)


def test_v33_t20_shared_ancestor_is_not_a_cycle(tmp_path):
    from .test_m11_synthetic_store import HISTORY, publish

    queue, root, _ = setup_queue(tmp_path)
    store = queue.memory
    day = timedelta(days=1)

    def derive(char, parents, offset):
        end = HISTORY + day * offset
        key = publish(
            store,
            source=char * 64,
            now=NOW,
            expires_at=NOW + day,
            start=end - day,
            end=end,
            visible_at=end,
            parents=parents,
        )
        store.approve(key, now=NOW)
        return key

    left = derive("c", (root,), 3)
    right = derive("d", (root,), 4)
    joined = derive("e", (left, right), 8)
    enqueue(queue, "joined", joined)
    queue.claim("task-joined", now=NOW)
    assert queue.execute("task-joined", now=LATER, action=lambda: "ok") == "ok"


@pytest.mark.parametrize("lookup", ["search", "require"])
def test_v33_t20_live_expiry_blocks_dependents_at_first_observation(tmp_path, lookup):
    import sqlite3
    from contextlib import closing

    from poc.memory.synthetic_store import MemoryRejected, ReviewedMemory
    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    from .test_m11_synthetic_store import HISTORY, publish

    queue, parent, _ = setup_queue(tmp_path)
    store = queue.memory
    day = timedelta(days=1)
    expiry = NOW + day
    other = publish(store, source="e" * 64, now=NOW, expires_at=NOW + 3 * day)
    store.approve(other, now=NOW)
    enqueue(queue, "other", other)
    child = parent
    for step, char in enumerate("cd", start=1):
        end = HISTORY + 10 * step * day
        child = publish(
            store,
            source=char * 64,
            now=NOW,
            expires_at=NOW + 3 * day,
            start=end - day,
            end=end,
            visible_at=end,
            parents=(child,),
            readers=("A02",) if step == 2 else ("A00",),
        )
        store.approve(child, now=NOW)
    enqueue(queue, "derived", child, actor="A02")
    enqueue(queue, "done", parent)
    queue.claim("task-done", now=NOW)
    assert queue.execute("task-done", now=NOW, action=lambda: 1) == 1
    queue.claim("task-1", now=NOW)
    kwargs = {"actor": "A00", "scope": "STOCK", "research_at": HISTORY + day}
    assert store.require(parent, **kwargs, now=expiry - timedelta(microseconds=1))
    assert queue.state("task-1") == "CLAIMED"
    for observed in (expiry, expiry + timedelta(seconds=5)):
        if lookup == "search":
            found = store.search(**kwargs, topic="PRICE", now=observed)
            assert [item["memory_id"] for item in found] == [other]
        else:
            with pytest.raises(MemoryRejected):
                store.require(parent, **kwargs, now=observed)
        reopened = ResearchQueue(queue.database, ReviewedMemory(queue.database))
        for name in ("1", "2", "derived"):
            assert reopened.candidate_state(f"candidate-{name}") == "BLOCKED"
            assert reopened.state(f"task-{name}") == "BLOCKED"
        assert reopened.state("task-done") == "DONE"
        assert reopened.state("task-other") == "PENDING"
        assert reopened.candidate_state("candidate-other") == "ACTIVE"
        with closing(sqlite3.connect(queue.database)) as conn:
            assert conn.execute(
                "SELECT blocked_at,reason FROM research_candidates WHERE candidate_id='candidate-2'"
            ).fetchone() == (expiry.isoformat(timespec="microseconds"), "EXPIRED")
    # A later scan can also reach the expired parent via a still-current descendant.
    store.search(actor="A00", scope="STOCK", research_at=NOW, now=expiry, topic="PRICE")
    with pytest.raises(ValueError):
        enqueue(reopened, "backdated", parent, now=NOW)
    assert store.require(parent, **kwargs, now=NOW)["memory_id"] == parent
    assert reopened.state("task-1") == "BLOCKED"
