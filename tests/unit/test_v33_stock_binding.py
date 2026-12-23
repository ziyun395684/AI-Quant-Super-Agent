"""T26 must reconcile the returned assessment with this sealed account before A07."""

from copy import deepcopy

import pytest

from poc.backtest import stock_candidate
from poc.scheduler.graph_journal import GraphJournal

from .test_v33_stock_e2e import example, read


def test_v33_t26_assessments_do_not_transfer_in_either_direction(tmp_path, monkeypatch):
    with example(tmp_path, "fees") as (service, spec, scope):
        actual = stock_candidate._fold
        results = {}

        def remember(fold, policy, **options):
            value = actual(fold, policy, **options)
            results[fold["fold"]] = deepcopy(value)
            return value

        monkeypatch.setattr(stock_candidate, "_fold", remember)
        report = service.run_stock(spec)
        assert [results[i]["risk"]["status"] for i in (1, 2)] == ["REJECT", "PASS"]
        entries = service.archive(spec.mission_id)["archives"]
        for index, other in [(1, 2), (2, 1)]:
            entry = entries[index - 1]
            for field in ("all", "version", "fold", "outer_id", "metrics", "risk", "stress"):
                changed = deepcopy(results[index])
                if field == "all":
                    changed = results[other]
                else:
                    changed[field] = results[other][field]
                assert changed != results[index]
                with monkeypatch.context() as patch:
                    patch.setattr(
                        stock_candidate, "_fold", lambda *a, value=changed, **kw: deepcopy(value)
                    )
                    with pytest.raises(ValueError, match="assessment"):
                        stock_candidate.assess_candidate(scope.journal, scope.store, entry)
        assert service.stock_report(spec.mission_id) == report


def test_v33_t26_corrupt_metric_fails_before_risk_and_archives_once(tmp_path, monkeypatch):
    actual = stock_candidate._fold

    def incorrect(*args, **kwargs):
        result = actual(*args, **kwargs)
        result["metrics"]["fees"]["value"] += 1
        return result

    monkeypatch.setattr(stock_candidate, "_fold", incorrect)
    with example(tmp_path, "candidate") as (service, spec, _scope):
        with pytest.raises(ValueError, match="assessment"):
            service.run_stock(spec)
        with pytest.raises(ValueError):
            service.run_stock(spec)
        graph = GraphJournal(tmp_path / "stock-graph-1.db")
        nodes = graph.read(spec.mission_id)["nodes"]
        assert nodes["evaluate"]["state"] == "failed"
        assert nodes["archive"]["attempt"] == 1
        assert nodes["archive"]["state"] == "succeeded"
        assert len(service.archive(spec.mission_id)["archives"]) == 1
        assert read(tmp_path / "tasks.db", "SELECT count(*) FROM aqs_stock_projections") == [(0,)]
        assert not (tmp_path / "stock-audit.db").exists()
        assert not (tmp_path / "stock-replay.db").exists()
