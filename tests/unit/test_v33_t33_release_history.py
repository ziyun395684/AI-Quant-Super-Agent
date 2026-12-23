"""The active release and its rollback must be justified by the same durable events."""

import sqlite3
from contextlib import closing

import pytest

from poc.research.synthetic_evolution import EvolutionRejected

from .test_m11_synthetic_evolution import _lab, _qualified, _seed


def test_v33_t33_release_history_cannot_drop_or_relabel_evidence(tmp_path):
    lab, key, clock = _seed(tmp_path)
    pid = _qualified(lab, key)
    lab.publish("release", pid)
    with closing(sqlite3.connect(lab.database)) as db, db:
        original = db.execute(
            "SELECT test_ref FROM synthetic_evolution_releases WHERE revision=1"
        ).fetchone()
        db.execute("UPDATE synthetic_evolution_releases SET test_ref=review_ref WHERE revision=1")
    with pytest.raises(EvolutionRejected):
        _lab(lab.database, clock)
    with pytest.raises(EvolutionRejected):
        lab.status("audit", pid)
    with closing(sqlite3.connect(lab.database)) as db, db:
        db.execute("UPDATE synthetic_evolution_releases SET test_ref=? WHERE revision=1", original)
    lab.rollback("release", revision=1)
    with closing(sqlite3.connect(lab.database)) as db, db:
        db.execute("DELETE FROM stock_steps WHERE stage='ROLLED_BACK'")
    with pytest.raises(EvolutionRejected):
        _lab(lab.database, clock)


def test_v33_t33_lost_invalidation_rolls_back_whole_correction(tmp_path):
    lab, key, clock = _seed(tmp_path)
    from .test_m11_synthetic_evolution import _freeze

    pid = _freeze(lab, key)
    with closing(sqlite3.connect(lab.database)) as db, db:
        db.execute("""CREATE TRIGGER omit BEFORE UPDATE OF invalidated_at ON stock_packages
                      BEGIN SELECT RAISE(IGNORE); END""")
    with pytest.raises(ValueError):
        lab.memory.invalidate(key, reason="COUNTEREXAMPLE", now=clock[0])
    assert _lab(lab.database, clock).status("audit", pid) == "PENDING"
    with closing(sqlite3.connect(lab.database)) as db, db:
        db.execute("DROP TRIGGER omit")
    lab.memory.invalidate(key, reason="COUNTEREXAMPLE", now=clock[0])
    assert lab.status("audit", pid) == "RECHECK"
