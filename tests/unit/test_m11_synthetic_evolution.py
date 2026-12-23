import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Barrier

import pytest

from poc.research.synthetic_evolution import (
    CapabilityManifest,
    EvolutionLevel,
    EvolutionRejected,
    ReleaseState,
    SyntheticEvolutionJournal,
    SyntheticReleaseEvidence,
    classify_change,
)

BASE = CapabilityManifest("a" * 64, "b" * 64, "c" * 64, "d" * 64)


def evidence(candidate, revision=0, *, test=None):
    return SyntheticReleaseEvidence(revision, candidate.digest, "e" * 64, test)


def test_change_level_uses_actual_manifest_with_highest_impact_winning():
    assert classify_change(BASE, replace(BASE, knowledge="f" * 64)) is EvolutionLevel.L1
    assert classify_change(BASE, replace(BASE, capability="f" * 64)) is EvolutionLevel.L2
    assert (
        classify_change(BASE, replace(BASE, capability="f" * 64, permissions="f" * 64))
        is EvolutionLevel.L3
    )


@pytest.mark.parametrize("field", ["permissions", "core"])
def test_l3_cannot_activate_even_with_local_review_and_test(tmp_path, field):
    journal = SyntheticEvolutionJournal(tmp_path / "evolution.sqlite", BASE)
    candidate = replace(BASE, **{field: "f" * 64})
    with pytest.raises(EvolutionRejected, match="protected manual"):
        journal.transition(candidate, evidence(candidate, test="1" * 64))
    assert journal.current() == ReleaseState(0, BASE)


def test_l2_requires_exact_review_and_independent_test_before_rollback(tmp_path):
    path = tmp_path / "evolution.sqlite"
    journal = SyntheticEvolutionJournal(path, BASE)
    candidate = replace(BASE, capability="f" * 64)
    with pytest.raises(EvolutionRejected, match="independent test"):
        journal.transition(candidate, evidence(candidate))
    with pytest.raises(EvolutionRejected, match="does not match"):
        journal.transition(candidate, evidence(BASE, test="1" * 64))
    assert journal.transition(candidate, evidence(candidate, test="1" * 64)) == ReleaseState(
        1, candidate
    )
    unknown = replace(BASE, capability="3" * 64)
    with pytest.raises(EvolutionRejected, match="never active"):
        journal.transition(unknown, evidence(unknown, 1, test="2" * 64), rollback=True)
    reopened = SyntheticEvolutionJournal(path, BASE)
    assert reopened.transition(
        BASE, evidence(BASE, 1, test="2" * 64), rollback=True
    ) == ReleaseState(2, BASE)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute(
            "SELECT action FROM synthetic_evolution_releases ORDER BY revision"
        ).fetchall() == [("baseline",), ("activate",), ("rollback",)]
    with pytest.raises(EvolutionRejected, match="frozen baseline"):
        SyntheticEvolutionJournal(path, candidate)


def test_competing_l1_changes_cannot_reuse_the_same_active_revision(tmp_path):
    journal = SyntheticEvolutionJournal(tmp_path / "evolution.sqlite", BASE)
    barrier = Barrier(2, timeout=5)
    candidates = (replace(BASE, knowledge="1" * 64), replace(BASE, knowledge="2" * 64))

    def activate(candidate):
        barrier.wait()
        try:
            return journal.transition(candidate, evidence(candidate))
        except EvolutionRejected as exc:
            assert "active revision" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = [state for state in pool.map(activate, candidates) if state is not None]
    assert accepted == [journal.current()]
    assert accepted[0].revision == 1


# T33: use the same reviewed store, audit ledger and frozen benchmark as the worker.
def _authority():
    from poc.security.authz import Principal, Role, ServerAuthorizer

    people = {
        key: Principal(key, Role.HUMAN_ADMIN, key) for key in ("author", "test", "audit", "release")
    }
    people["alias"] = Principal("author", Role.HUMAN_ADMIN, "second")
    people["shared"] = Principal("other", Role.HUMAN_ADMIN, "test")
    people["model"] = Principal("model", Role.SPECIALIST, "model")
    return ServerAuthorizer(people.get)


def _lab(database, clock):
    from poc.research.stock_evolution import StockEvolutionLab

    return StockEvolutionLab(database, _authority(), clock=lambda: clock[0])


def _seed(tmp_path, *, approve=True, **updates):
    from poc.memory.synthetic_store import ReviewedMemory

    from .test_m11_synthetic_store import NOW, publish

    path = tmp_path / "research.db"
    mem = ReviewedMemory(path)
    key = publish(mem, **({"cause": "SUCCESS"} | updates))
    if approve:
        mem.approve(key, now=NOW)
    clock = [NOW]
    return _lab(path, clock), key, clock


def _freeze(lab, key, **kwargs):
    args = {
        "scope": "STOCK",
        "hypothesis": "Train-only ranking avoids repeating a stale signal",
        "method": "C",
    }
    return lab.freeze("author", key, **(args | kwargs))


def _qualified(lab, key):
    pid = _freeze(lab, key)
    lab.shadow("test", pid)
    verdict = lab.judge("audit", pid)
    assert verdict["eligible"] and verdict["n"] == 3 and verdict["promotion"] is False
    return pid


def test_v33_t33_old_journal_must_not_accept_copied_approval(tmp_path):
    # A digest reused as both "review" and "test" is not independent evidence.
    journal = SyntheticEvolutionJournal(tmp_path / "old.sqlite", BASE)
    change = replace(BASE, capability="f" * 64)
    with pytest.raises(EvolutionRejected):
        journal.transition(change, evidence(change, test="e" * 64))
    assert journal.current() == ReleaseState(0, BASE)


def test_v33_t33_worker_to_shadow_release_and_behavioral_rollback(tmp_path):
    from datetime import UTC, datetime

    from poc.memory.local_research_memory import record_round_memory
    from poc.memory.synthetic_store import ReviewedMemory

    from .test_m04_worker_loop import _mission_fixture

    worker, service, _, _ = _mission_fixture(tmp_path / "worker")
    worker.signal("alpha", 1)
    assert worker.tick()["executed"]
    row = service.archive("alpha")["archives"][0]
    db = tmp_path / "lessons.db"
    mem = ReviewedMemory(db)
    key = record_round_memory(mem, row["archive"], row["digest"])
    with closing(sqlite3.connect(db)) as conn:
        data = mem._record(conn, key)[0]
    print("worker source", row["digest"], data["cause"], key)
    assert data["cause"] == "SUCCESS"
    mem.approve(key, now=datetime.now(UTC))
    clock = [datetime.now(UTC)]
    lab = _lab(db, clock)
    from poc.research.research_benchmark import Benchmark
    from poc.research.stock_evolution import stock_plan

    reference = Benchmark(lab.reference, stock_plan())
    reference.freeze()
    report = reference.run()
    kwargs = {"scope": data["scope"], "block": 1}
    original = lab.recommend("model", **kwargs)
    pid = _freeze(lab, key, scope=data["scope"])
    assert lab.status("model", pid) == "PENDING"
    lab.shadow("test", pid)
    assert lab.recommend("model", **kwargs) == original
    with pytest.raises(EvolutionRejected):
        lab.publish("release", pid)
    review = lab.judge("audit", pid)
    assert review["eligible"] and not review["promotion"]
    assert lab.recommend("model", **kwargs) == original
    state = lab.publish("release", pid)
    assert state.revision == 1
    reopened = _lab(db, clock)
    assert reopened.status("model", pid) == "RELEASED"
    actual = reopened.recommend("model", **kwargs)
    assert original["proposals"] == report["blocks"][1]["arms"]["D"]["proposals"]
    assert actual["proposals"] == report["blocks"][1]["arms"]["C"]["proposals"]
    assert actual["thresholds"] != original["thresholds"]
    print("release", pid, review, original["thresholds"], actual["thresholds"])
    with pytest.raises(EvolutionRejected):
        reopened.recommend("model", scope="UNRELATED", block=1)
    with pytest.raises(EvolutionRejected):
        reopened.rollback("release", revision=0)
    assert reopened.rollback("release", revision=1).revision == 2
    assert _lab(db, clock).recommend("model", **kwargs) == original
    assert lab.status("model", pid) == "ROLLED_BACK"
    with pytest.raises(EvolutionRejected):
        lab.publish("release", pid)
    assert service.archive("alpha")["archives"][0] == row


@pytest.mark.parametrize(
    "cause", ["INFRASTRUCTURE", "BUDGET", "CANCELLED", "SIGNAL", "NO_FILL", "SAMPLE"]
)
def test_v33_t33_failed_memory_stays_recorded_not_a_verified_success(tmp_path, cause):
    lab, key, _ = _seed(tmp_path, approve=cause in ("SIGNAL", "NO_FILL", "SAMPLE"), cause=cause)
    with pytest.raises(ValueError):
        _freeze(lab, key)
    with closing(sqlite3.connect(lab.database)) as conn:
        assert lab.memory._record(conn, key)[0]["cause"] == cause
    assert lab.journal.current().revision == 0


def test_v33_t33_permission_and_provenance_checks_before_shadow(tmp_path):
    from .test_m11_synthetic_store import NOW

    lab, key, _ = _seed(tmp_path, approve=False)
    with pytest.raises(ValueError):
        _freeze(lab, key)
    lab.memory.approve(key, now=NOW)
    for options in (
        {"scope": "FUTURES"},
        {"method": "EDIT_CORE"},
        {"method": "EDIT_AUTHZ"},
        {"hypothesis": ""},
    ):
        with pytest.raises(ValueError):
            _freeze(lab, key, **options)
    pid = _freeze(lab, key)
    for token in ("author", "alias", "model", None):
        with pytest.raises((ValueError, PermissionError)):
            lab.shadow(token, pid)
    assert lab.status("audit", pid) == "PENDING"
    lab.shadow("test", pid)
    for token in ("author", "alias", "test", "shared", "model", None):
        with pytest.raises((ValueError, PermissionError)):
            lab.judge(token, pid)
    assert lab.status("audit", pid) == "TESTED"
    lab.judge("audit", pid)
    with pytest.raises(PermissionError):
        lab.publish("model", pid)
    with pytest.raises(EvolutionRejected):
        lab.publish("author", pid)
    baseline = lab.journal.current().manifest
    raw = SyntheticEvolutionJournal(lab.database, baseline)
    forged = replace(baseline, capability="a" * 64)
    with pytest.raises(EvolutionRejected):
        raw.transition(forged, evidence(forged, test="7" * 64))
    assert lab.journal.current().revision == 0


@pytest.mark.parametrize("case", ["future", "expired", "poisoned", "wrong_reader"])
def test_v33_t33_two_clocks_and_integrity(tmp_path, case):
    from datetime import timedelta

    from .test_m11_synthetic_store import NOW

    options = {"readers": ("A02",)} if case == "wrong_reader" else {}
    if case == "future":
        options["visible_at"] = NOW + timedelta(days=900)
    lab, key, clock = _seed(tmp_path, **options)
    if case == "expired":
        clock[0] += timedelta(days=1)
    if case == "poisoned":
        with closing(sqlite3.connect(lab.database)) as conn, conn:
            conn.execute("UPDATE synthetic_memories SET content=content||' '")
    with pytest.raises(ValueError):
        _freeze(lab, key)
    assert lab.journal.current().revision == 0


@pytest.mark.parametrize("case", ["veto", "expiry", "counterexample", "source"])
def test_v33_t33_revoke_active_pending_and_claimed_work(tmp_path, case):
    from datetime import timedelta

    from poc.audit.synthetic_review import SyntheticReviewLedger
    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    from .test_m08_synthetic_review_ledger import record
    from .test_v33_t20_invalidation import enqueue
    from .test_v33_t24_veto import veto

    lab, key, clock = _seed(tmp_path, source="a" * 64)
    q = ResearchQueue(lab.database, lab.memory)
    enqueue(q, "affected", key)
    q.claim("task-affected", now=clock[0])
    pid = _qualified(lab, key)
    pending = _freeze(lab, key, hypothesis="retest with independent regression")
    lab.publish("release", pid)
    clock[0] += timedelta(hours=1)
    if case == "veto":
        SyntheticReviewLedger(lab.database).append(
            veto(replace(record(), submission_digest="a" * 64))
        )
    elif case == "expiry":
        clock[0] += timedelta(days=1)
    elif case == "source":
        q.invalidate_source("a" * 64, reason="CONTAMINATION", now=clock[0])
    else:
        q.invalidate(key, reason="COUNTEREXAMPLE", now=clock[0])
    reopened = _lab(lab.database, clock)
    assert reopened.status("model", pid) == "INVALIDATED"
    assert reopened.status("model", pending) == "RECHECK"
    assert q.state("task-affected") == "BLOCKED"
    with pytest.raises(ValueError):
        reopened.shadow("test", pending)
    with pytest.raises(ValueError):
        reopened.recommend("model", scope="STOCK", block=1)
    assert reopened.rollback("release", revision=1).revision == 2
    assert reopened.journal.current().revision == 2


def test_v33_t33_admission_withdrawal_blocks_upgrade(tmp_path):
    from datetime import timedelta

    from scripts.stock_admission_fixture import CHECK

    from .test_m11_synthetic_store import publish
    from .test_v33_t30_memory_invalidation import _seed as seed_asset
    from .test_v33_t30_memory_invalidation import _withdraw

    db, package, _ = seed_asset(tmp_path)
    clock = [CHECK]
    lab = _lab(db, clock)
    key = publish(
        lab.memory,
        source=package.manifest.digest,
        cause="SUCCESS",
        now=CHECK,
        expires_at=CHECK + timedelta(days=1),
    )
    lab.memory.approve(key, now=CHECK)
    pid = _freeze(lab, key)
    clock[0] += timedelta(minutes=5)
    _withdraw(db, package, "withdraw", clock[0])
    assert _lab(db, clock).status("model", pid) == "RECHECK"
    with pytest.raises(ValueError):
        lab.shadow("test", pid)


def test_v33_t33_negative_effect_and_torn_release(tmp_path):
    lab, key, clock = _seed(tmp_path)
    pid = _qualified(lab, key)
    with closing(sqlite3.connect(lab.database)) as conn, conn:
        conn.execute("""CREATE TRIGGER missing BEFORE INSERT ON synthetic_evolution_releases
        WHEN NEW.revision=1 BEGIN SELECT RAISE(IGNORE); END""")
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        lab.publish("release", pid)
    assert lab.journal.current().revision == 0
    assert lab.status("model", pid) == "APPROVED"
    with closing(sqlite3.connect(lab.database)) as conn, conn:
        conn.execute("DROP TRIGGER missing")
    assert lab.publish("release", pid).revision == 1
    worse = _freeze(lab, key, method="D", hypothesis="Restore ranking by past experience")
    lab.shadow("test", worse)
    result = lab.judge("audit", worse)
    assert not result["eligible"] and not result["promotion"]
    assert _lab(lab.database, clock).status("model", worse) == "REJECTED"
    with pytest.raises(EvolutionRejected):
        lab.publish("release", worse)
    assert lab.journal.current().revision == 1


def test_v33_t33_frozen_regression_rechecked_after_audit(tmp_path):
    lab, key, _ = _seed(tmp_path)
    pid = _qualified(lab, key)
    seal = lab.benchmark(pid).root / "main" / "1" / "C" / "selection.json"
    seal.write_bytes(b"{}")
    with pytest.raises(ValueError):
        lab.publish("release", pid)
    assert lab.journal.current().revision == 0


def test_v33_t33_exact_denominator_budget_and_failure_checks(tmp_path):
    from copy import deepcopy

    from poc.audit.capability_review import assess
    from poc.research.research_benchmark import Benchmark
    from poc.research.stock_evolution import stock_plan

    trial = Benchmark(tmp_path / "control", stock_plan())
    trial.freeze()
    clean = trial.run()
    assert assess(clean, stock_plan(), "D", "C")["eligible"]
    for failure in ("budget", "failed", "missing", "repeat", "control", "wrong_source", "timing"):
        report = deepcopy(clean)
        row = report["blocks"][0]["arms"]["C"]
        if failure == "budget":
            row["usage"]["compute_runs"] += 1
        if failure == "failed":
            row["usage"]["failures"] = 1
        if failure == "missing":
            report["blocks"].pop()
        if failure == "repeat":
            report["blocks"][2] = report["blocks"][1]
        if failure == "control":
            report["controls"]["time_shift"] = False
        if failure == "wrong_source":
            report["experiment"] = "0" * 64
        if failure == "timing":
            row["usage"]["wall_ns"] = 60 * 10**9 + 1
        with pytest.raises(ValueError):
            assess(report, stock_plan(), "D", "C")


def _other_lesson(lab, *, parents=()):
    from .test_m11_synthetic_store import DAY, HISTORY, NOW, publish

    key = publish(
        lab.memory,
        cause="SUCCESS",
        source="b" * 64,
        parents=parents,
        start=HISTORY + DAY,
        end=HISTORY + 2 * DAY,
        visible_at=HISTORY + 2 * DAY,
    )
    lab.memory.approve(key, now=NOW)
    return key


@pytest.mark.parametrize("withdrawal", ["expiry", "correction"])
def test_v33_t33_fix1_disjoint_basis(tmp_path, withdrawal):
    from datetime import timedelta

    from poc.research.synthetic_invalidation_bridge import ResearchQueue
    from poc.research.synthetic_knowledge_lineage import research_node

    from .test_m11_synthetic_store import NOW

    cutoff = NOW + timedelta(minutes=10)
    lab, original, clock = _seed(tmp_path, expires_at=cutoff, source="a" * 64)
    other = _other_lesson(lab)
    prior = _qualified(lab, original)
    assert lab.publish("release", prior).revision == 1
    child = _freeze(lab, other, method="D")
    assert lab.status("model", child) == "PENDING"
    root = lab.benchmark(child).root
    if withdrawal == "correction":
        clock[0] += timedelta(minutes=1)
        ResearchQueue(lab.database, lab.memory).invalidate_source(
            "a" * 64, reason="CORRECTION", now=clock[0]
        )
        with closing(sqlite3.connect(lab.database)) as db:
            assert db.execute(
                "SELECT reason FROM stock_packages WHERE package_id=?", (child,)
            ).fetchone() == ("CORRECTION",)
    else:
        clock[0] = cutoff
    reopened = _lab(lab.database, clock)
    # No read of the predecessor should be needed to discover its expiry.
    with pytest.raises(EvolutionRejected):
        reopened.shadow("test", child)
    assert {p.name for p in root.iterdir()} == {"plan.json", "frozen.json"}
    assert reopened.status("model", child) == "RECHECK"
    assert reopened.status("model", prior) == "INVALIDATED"
    with closing(sqlite3.connect(lab.database)) as db:
        assert set(
            db.execute(
                "SELECT source FROM synthetic_knowledge_edges WHERE node=?",
                (research_node("S", child),),
            )
        ) == {(research_node("S", prior),), (research_node("M", other),)}
        assert not db.execute("SELECT 1 FROM stock_steps WHERE package_id=?", (child,)).fetchall()
    assert reopened.rollback("release", revision=1).revision == 2
    fresh = _freeze(reopened, other)
    assert _lab(lab.database, clock).status("model", fresh) == "PENDING"


@pytest.mark.parametrize("upstream", [False, True])
@pytest.mark.parametrize("fault", [None, "package", "candidate", "queue", "node", "clock"])
def test_v33_t33_fix1_expiry_transaction(tmp_path, upstream, fault):
    from datetime import timedelta

    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    from .test_m11_synthetic_store import NOW
    from .test_v33_t20_invalidation import enqueue

    expiry = NOW + timedelta(minutes=10)
    lab, key, clock = _seed(tmp_path, expires_at=expiry)
    selected = _other_lesson(lab, parents=(key,)) if upstream else key
    pid = _freeze(lab, selected)
    queue = ResearchQueue(lab.database, lab.memory)
    enqueue(queue, "leased", selected)
    queue.claim("task-leased", now=NOW)
    enqueue(queue, "pending", key)
    root = lab.benchmark(pid).root.parent

    def snapshot():
        with closing(sqlite3.connect(lab.database)) as db:
            return (
                db.execute("SELECT observed FROM stock_clock").fetchall(),
                db.execute("SELECT reason,invalidated_at FROM stock_packages").fetchall(),
                db.execute("SELECT count(*) FROM synthetic_knowledge_invalidations").fetchone(),
                db.execute("SELECT reason FROM research_candidates").fetchall(),
                db.execute("SELECT status FROM research_queue ORDER BY task_id").fetchall(),
            )

    before = snapshot()
    clock[0] = expiry
    if fault:
        event = {
            "package": "UPDATE OF invalidated_at ON stock_packages",
            "candidate": "UPDATE OF blocked_at ON research_candidates",
            "queue": "UPDATE OF status ON research_queue",
            "node": "INSERT ON synthetic_knowledge_invalidations",
            "clock": "INSERT ON stock_clock",
        }[fault]
        with closing(sqlite3.connect(lab.database)) as db, db:
            db.execute(f"CREATE TRIGGER omit BEFORE {event} BEGIN SELECT RAISE(IGNORE); END")
        with pytest.raises(ValueError):
            _freeze(lab, selected, hypothesis="First contact with an expired source")
        assert snapshot() == before
        assert list(root.iterdir()) == [lab.benchmark(pid).root]
        with closing(sqlite3.connect(lab.database)) as db, db:
            db.execute("DROP TRIGGER omit")

    with pytest.raises(ValueError):
        _freeze(_lab(lab.database, clock), selected, hypothesis="Check source at expiry")
    stamp = expiry.isoformat(timespec="microseconds")
    assert snapshot() == (
        [(stamp,)],
        [("EXPIRED", stamp)],
        (1,),
        [("EXPIRED",), ("EXPIRED",)],
        [("BLOCKED",), ("BLOCKED",)],
    )
    clock[0] -= timedelta(microseconds=1)
    with pytest.raises(EvolutionRejected, match="clock regressed"):
        _freeze(_lab(lab.database, clock), selected, hypothesis="Try with a stale host clock")
    assert list(root.iterdir()) == [lab.benchmark(pid).root]
    clock[0] = expiry
    assert lab.status("model", pid) == "RECHECK"


def _clock_snapshot(lab):
    import json

    with closing(sqlite3.connect(lab.database)) as db:
        return {
            "clock": db.execute("SELECT observed FROM stock_clock WHERE id=1").fetchone()[0],
            "steps": [
                (stage, json.loads(raw)["at"])
                for stage, raw in db.execute(
                    "SELECT stage,document FROM stock_steps ORDER BY rowid"
                )
            ],
            "versions": db.execute(
                "SELECT revision,digest FROM synthetic_evolution_releases ORDER BY revision"
            ).fetchall(),
            "packages": db.execute("SELECT invalidated_at,reason FROM stock_packages").fetchall(),
            "queue": db.execute("SELECT status FROM research_queue").fetchall(),
            "invalid": db.execute("SELECT * FROM synthetic_knowledge_invalidations").fetchall(),
            "decisions": db.execute("SELECT * FROM reviewed_memory_decisions").fetchall(),
        }


@pytest.mark.parametrize("action", ["shadow", "judge", "publish", "recommend"])
@pytest.mark.parametrize("case", ["forward", "rewind", "expiry", "lost"])
def test_v33_t33_fix2_finish_time(tmp_path, action, case):
    from datetime import timedelta

    from poc.research.research_benchmark import Benchmark
    from poc.research.stock_evolution import StockEvolutionLab, stock_plan
    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    from .test_m11_synthetic_store import NOW
    from .test_v33_t20_invalidation import enqueue

    start = NOW + timedelta(minutes=1)
    expiry = NOW + timedelta(minutes=10)
    lab, key, _ = _seed(tmp_path, expires_at=expiry)
    other = _other_lesson(lab)
    queue = ResearchQueue(lab.database, lab.memory)
    enqueue(queue, "active", key)
    queue.claim("task-active", now=NOW)
    pid = _freeze(lab, key)
    # Prepare each phase through the public API, including equal-time reads.
    if action != "shadow":
        lab.shadow("test", pid)
    if action in ("publish", "recommend"):
        assert lab.judge("audit", pid)["eligible"]
    if action == "recommend":
        assert lab.publish("release", pid).revision == 1
        panel = Benchmark(lab.reference, stock_plan())
        panel.freeze()
        panel.run()
    finish = {"rewind": NOW, "expiry": expiry, "lost": expiry}.get(
        case, start + timedelta(minutes=1)
    )
    stamp = finish.isoformat(timespec="microseconds")
    before = _clock_snapshot(lab)
    assert before["clock"] == NOW.isoformat(timespec="microseconds")
    samples = []

    def clock():
        moment = finish if samples else start
        samples.append(moment)
        return moment

    if case == "lost":
        with closing(sqlite3.connect(lab.database)) as db, db:
            db.execute(f"""CREATE TRIGGER lose_finish BEFORE INSERT ON stock_clock
                WHEN NEW.observed='{stamp}' BEGIN SELECT RAISE(IGNORE); END""")

    live = StockEvolutionLab(lab.database, _authority(), clock=clock)
    invoke = {
        "shadow": lambda: live.shadow("test", pid),
        "judge": lambda: live.judge("audit", pid),
        "publish": lambda: live.publish("release", pid),
        "recommend": lambda: live.recommend("model", scope="STOCK", block=1),
    }[action]
    if case == "forward":
        assert invoke()
    else:
        with pytest.raises(EvolutionRejected):
            invoke()
    assert samples[0] == start and samples[-1] == finish
    after = _clock_snapshot(lab)
    if case in ("rewind", "lost"):
        assert after == before
        return
    assert after["clock"] == stamp
    if case == "expiry":
        assert after["packages"] == [(stamp, "EXPIRED")]
        assert after["queue"] == [("BLOCKED",)]
        assert after["steps"] == before["steps"] and after["versions"] == before["versions"]
    else:
        stages = {"shadow": "TESTED", "judge": "JUDGED", "publish": "RELEASED"}
        expected = [(stages[action], stamp)] if action in stages else []
        assert after["steps"] == before["steps"] + expected
        assert len(after["versions"]) == len(before["versions"]) + int(action == "publish")
        assert after["queue"] == [("CLAIMED",)]
    stale = _lab(lab.database, [finish - timedelta(microseconds=1)])
    with pytest.raises(EvolutionRejected, match="clock regressed"):
        stale.status("model", pid)
    fresh = _lab(lab.database, [finish])
    if fresh.journal.current().revision:
        assert fresh.rollback("release", revision=1).revision == 2
    assert fresh.status("model", _freeze(fresh, other)) == "PENDING"
