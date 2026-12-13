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
