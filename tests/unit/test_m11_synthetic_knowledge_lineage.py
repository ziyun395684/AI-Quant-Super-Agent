from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest

from poc.research.synthetic_knowledge_lineage import LineageConflict, SyntheticKnowledgeLineage

T0 = datetime(2026, 1, 2, tzinfo=UTC)
T1 = T0 + timedelta(days=1)
T2 = T1 + timedelta(days=1)
SOURCE = "SYNTH-KNOWLEDGE-V1"


def test_transitive_invalidation_survives_reopen_without_erasing_past(tmp_path):
    database = tmp_path / "lineage.sqlite"
    graph = SyntheticKnowledgeLineage(database)
    graph.register(SOURCE, (), available_at=T0)
    graph.register("SYNTH-INDEPENDENT", (), available_at=T0)
    graph.register("SYNTH-BACKTEST", (SOURCE,), available_at=T0)
    graph.register("SYNTH-REPORT", ("SYNTH-BACKTEST", SOURCE), available_at=T1)
    graph.invalidate(SOURCE, "SYNTH-FEE-CORRECTION", at=T2)
    reopened = SyntheticKnowledgeLineage(database)

    assert reopened.affected(SOURCE, as_of=T1) == ()
    assert reopened.reusable("SYNTH-REPORT", as_of=T1)
    assert reopened.affected(SOURCE, as_of=T2) == ("SYNTH-BACKTEST", "SYNTH-REPORT")
    assert not reopened.reusable(SOURCE, as_of=T2)
    assert not reopened.reusable("SYNTH-BACKTEST", as_of=T2)
    assert not reopened.reusable("SYNTH-REPORT", as_of=T2)
    assert reopened.reusable("SYNTH-INDEPENDENT", as_of=T2)


def test_exact_redelivery_preserves_immutable_dependencies(tmp_path):
    graph = SyntheticKnowledgeLineage(tmp_path / "lineage.sqlite")
    for node in (SOURCE, "SYNTH-SECOND"):
        graph.register(node, (), available_at=T0)
    graph.register("SYNTH-RESULT", (SOURCE, "SYNTH-SECOND"), available_at=T0)
    graph.register("SYNTH-RESULT", ("SYNTH-SECOND", SOURCE), available_at=T0)
    with pytest.raises(LineageConflict, match="existing synthetic lineage differs"):
        graph.register("SYNTH-RESULT", ("SYNTH-SECOND",), available_at=T0)
    graph.invalidate(SOURCE, "SYNTH-REASON", at=T1)
    graph.invalidate(SOURCE, "SYNTH-REASON", at=T1)
    with pytest.raises(LineageConflict, match="existing invalidation differs"):
        graph.invalidate(SOURCE, "SYNTH-OTHER-REASON", at=T2)
    assert graph.affected(SOURCE, as_of=T1) == ("SYNTH-RESULT",)


def test_missing_or_future_dependencies_never_create_visible_node(tmp_path):
    graph = SyntheticKnowledgeLineage(tmp_path / "lineage.sqlite")
    graph.register(SOURCE, (), available_at=T1)
    assert not graph.reusable(SOURCE, as_of=T0)
    with pytest.raises(LineageConflict, match="unavailable"):
        graph.register("SYNTH-FUTURE", (SOURCE,), available_at=T0)
    with pytest.raises(LineageConflict, match="unknown"):
        graph.register("SYNTH-RESULT", ("SYNTH-MISSING",), available_at=T2)
    with pytest.raises(LineageConflict, match="self-reference"):
        graph.register("SYNTH-RESULT", ("SYNTH-RESULT",), available_at=T2)
    assert not graph.reusable("SYNTH-FUTURE", as_of=T2)
    assert not graph.reusable("SYNTH-RESULT", as_of=T2)


def test_concurrent_rebinding_to_distinct_sources_has_one_winner(tmp_path):
    graph = SyntheticKnowledgeLineage(tmp_path / "lineage.sqlite")
    sources = (SOURCE, "SYNTH-SECOND")
    for source in sources:
        graph.register(source, (), available_at=T0)
    barrier = Barrier(2, timeout=5)

    def register(source):
        barrier.wait()
        try:
            graph.register("SYNTH-RESULT", (source,), available_at=T0)
        except LineageConflict:
            return None
        return source

    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = [source for source in pool.map(register, sources) if source is not None]
    assert len(accepted) == 1
    for source in sources:
        graph.invalidate(source, "SYNTH-REASON", at=T1)
        assert bool(graph.affected(source, as_of=T1)) == (source in accepted)
