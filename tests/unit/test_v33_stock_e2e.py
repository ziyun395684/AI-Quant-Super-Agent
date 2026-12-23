"""T26 — live LAB_V1 candidate custody and independent post-decision checks."""

import json
import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256

import pytest

from poc.research.mission_service import MissionService
from poc.scheduler.mission_graph import mission_graph
from poc.security.control import OperationBlocked


@contextmanager
def example(path, case):
    from scripts.stock_e2e_fixture import prepare_stock_case

    service, spec, scope = prepare_stock_case(path, case)
    try:
        yield service, spec, scope
    finally:
        scope.journal.engine.dispose()


def read(db, sql):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(sql).fetchall()


def snapshot(root):
    return {p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob("*.db")}


def verify_round(data):
    nodes = data["nodes"]
    assert set(nodes) == {node.name for node in mission_graph("CANDIDATE")}
    for node in mission_graph("CANDIDATE"):
        row = nodes[node.name]
        assert row["owner"] == node.owner.value
        assert row["state"] in ("succeeded", "cancelled", "failed")
        assert row["attempt"] <= 1
    assert nodes["archive"]["state"] == "succeeded"
    assert data["g6"] == "NOT_RUN" and data["admission"] == "INELIGIBLE"
    assert data["candidate"]["task_id"] and data["candidate"]["attempt_id"]
    assert data["candidate"]["compute_runs"] == len(data["candidate"]["attempts"])


def test_v33_t26_single_entry_required():
    assert callable(getattr(MissionService, "run_stock", None))
    assert callable(getattr(MissionService, "stock_report", None))


def test_v33_t26_candidate_evidence_and_reopen(tmp_path):
    with example(tmp_path, "candidate") as (svc, spec, _scope):
        result = svc.run_stock(spec)
        assert result["assets_admitted"] == 0 and result["schema"] == "StockClosure.v1"
        (one,) = result["rounds"]
        verify_round(one)
        assert one["status"] == "COMPLETED", one["reason"]
        assert one["audit"]["decision"] == "INCONCLUSIVE"
        assert one["audit"]["event_digest"] == one["replay"]["digest"]
        assert one["replay"]["status"] == "RECONCILED"
        assert one["decision"]["reason"] == "G6_NOT_RUN"
        assert one["candidate"]["risk"]["status"] == "PASS"
        assert one["candidate"]["evaluable"] is True
        original = svc.archive(spec.mission_id)["archives"][0]
        assert original["digest"] == one["archive_digest"]
        assert original["archive"]["audit"] == original["archive"]["replay"] == "NOT_RUN"
        before = snapshot(tmp_path)
        assert svc.stock_report(spec.mission_id) == svc.run_stock(spec) == result
        assert before == snapshot(tmp_path)
        assert svc.archive(spec.mission_id)["archives"] == [original]
        with closing(sqlite3.connect(tmp_path / "stock-replay.db")) as c, c:
            assert c.execute("UPDATE synthetic_accounts SET cash='1'").rowcount == 1
        with pytest.raises(ValueError):
            svc.stock_report(spec.mission_id)


def test_v33_t26_fees_change_actual_method_on_new_data(tmp_path):
    with example(tmp_path, "fees") as (svc, spec, _scope):
        result = svc.run_stock(spec)
        first, second = result["rounds"]
        verify_round(first)
        verify_round(second)
        assert first["candidate"]["fee_erosion"] is True
        assert first["candidate"]["risk"]["status"] == "REJECT"
        assert first["decision"]["action"] == "CHANGE_METHOD"
        assert first["status"] == "FAILED" and first["audit"] is first["replay"] is None
        assert first["window"]["oos"][-1] < second["window"]["train"][0]
        assert second["previous_archive_digest"] == first["archive_digest"]
        a, b = [x["archive"] for x in svc.archive(spec.mission_id)["archives"]]
        assert a["method"] == "MOMENTUM" and b["method"] == "REVERSION"
        assert a["protocol_id"] != b["protocol_id"]
        assert second["candidate"]["code_digest"] != first["candidate"]["code_digest"]
        assert svc.stock_report(spec.mission_id) == result


def test_v33_t26_veto_propagates_before_replay(tmp_path):
    from scripts.stock_veto_fixture import seed_veto

    with example(tmp_path, "veto") as (svc, spec, scope):
        seed_veto(svc, spec, scope)
        raw = svc.archive(spec.mission_id)["archives"]
        result = svc.run_stock(spec)
        (one,) = result["rounds"]
        verify_round(one)
        assert one["audit"]["decision"] == "REJECT"
        assert one["replay"] is None and one["nodes"]["replay"]["attempt"] == 0
        assert one["decision"]["action"] == "STOP"
        assert not (tmp_path / "stock-replay.db").exists()
        memory = scope.memory_database
        assert read(memory, "SELECT state FROM synthetic_assets") == [("INVALIDATED",)]
        assert read(memory, "SELECT status FROM synthetic_memories") == [("INVALID",)]
        assert read(memory, "SELECT status FROM research_queue ORDER BY task_id") == [
            ("BLOCKED",),
            ("BLOCKED",),
        ]
        assert svc.archive(spec.mission_id)["archives"] == raw
        assert svc.run_stock(spec) == result
        assert read(tmp_path / "tasks.db", "SELECT count(*) FROM aqs_stock_projections") == [(1,)]


def test_v33_t26_stop_before_dispatch_has_no_effect(tmp_path):
    with example(tmp_path, "candidate") as (svc, spec, _scope):
        svc.start(spec)
        svc.stop(spec.mission_id)
        before = snapshot(tmp_path)
        with pytest.raises((OperationBlocked, ValueError)):
            svc.run_stock(spec)
        assert snapshot(tmp_path) == before


def test_v33_t26_stop_during_review_prevents_commit(tmp_path, monkeypatch):
    from poc.audit.synthetic_review_service import StockReviewService

    publish = StockReviewService._publish
    with example(tmp_path, "candidate") as (svc, spec, _scope):

        def stop_before_publish(self, *args, **kwargs):
            svc.stop(spec.mission_id)
            return publish(self, *args, **kwargs)

        monkeypatch.setattr(StockReviewService, "_publish", stop_before_publish)
        with pytest.raises((OperationBlocked, ValueError)):
            svc.run_stock(spec)
        assert not (tmp_path / "stock-replay.db").exists()
        assert not read(tmp_path / "tasks.db", "SELECT * FROM aqs_stock_projections")
        assert not read(tmp_path / "stock-audit.db", "SELECT * FROM synthetic_reviews")
        graph = json.loads(
            read(tmp_path / "stock-graph-1.db", "SELECT snapshot FROM graph_runs")[0][0]
        )
        assert graph["status"] == "STOPPED"
        assert graph["nodes"]["archive"]["attempt"] == 0


def test_v33_t26_resealed_projection_cannot_replace_risk_or_reactivate(tmp_path):
    from poc.research.lab_strategy import encode
    from poc.research.stock_gate_evidence import digest

    with example(tmp_path, "candidate") as (svc, spec, _scope):
        (one,) = svc.run_stock(spec)["rounds"]
        one["candidate"]["risk"]["status"] = "REJECT"
        db = tmp_path / "tasks.db"
        with closing(sqlite3.connect(db)) as c, c:
            c.execute(
                "UPDATE aqs_stock_projections SET payload=?,digest=?", (encode(one), digest(one))
            )
            c.execute("UPDATE aqs_stock_runs SET receipt=?", (digest([digest(one)]),))
        before = snapshot(tmp_path)
        with pytest.raises(ValueError):
            svc.stock_report(spec.mission_id)
        with pytest.raises(ValueError):
            svc.run_stock(spec)
        with pytest.raises(ValueError):
            svc.tick(spec.mission_id)
        assert snapshot(tmp_path) == before


def test_v33_t26_publication_checks_veto_within_replay(tmp_path, monkeypatch):
    from dataclasses import replace
    from datetime import UTC, datetime

    from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
    from poc.replay.lab_stock_replay import StockReplay

    finish = StockReplay.finish
    with example(tmp_path, "candidate") as (svc, spec, scope):

        def revoke(self, lease):
            if self.db == tmp_path / "stock-replay.db":
                audit = tmp_path / "stock-audit.db"
                reviews = SyntheticReviewLedger(audit, research_database=scope.memory_database)
                (ident,) = read(audit, "SELECT review_id FROM synthetic_reviews")[0]
                previous = reviews.get(ident)
                report = b"synthetic audit withdrawn"
                veto = replace(
                    previous,
                    review_id="SYNTH-REVOKE-ON-FINISH",
                    decision=ReviewDecision.REJECT,
                    hard_failures=("AUDIT_FAILED",),
                    reason_code="AUDIT_FAILED",
                    created_at=datetime.now(UTC),
                    evidence_digest=sha256(report).hexdigest(),
                )
                reviews.append(veto, report=report)
                assert reviews.has_veto(previous)
            return finish(self, lease)

        monkeypatch.setattr(StockReplay, "finish", revoke)
        with pytest.raises(ValueError, match="revoked"):
            svc.run_stock(spec)
        assert not read(tmp_path / "stock-replay.db", "SELECT * FROM lab_stock_replays")
        assert not read(tmp_path / "tasks.db", "SELECT * FROM aqs_stock_projections")


def test_v33_t26_report_requires_effective_memory_veto(tmp_path):
    from scripts.stock_veto_fixture import seed_veto

    with example(tmp_path, "veto") as (svc, spec, scope):
        seed_veto(svc, spec, scope)
        memory = scope.memory_database
        with (
            closing(sqlite3.connect(memory)) as db,
            closing(sqlite3.connect(tmp_path / "prior.db")) as prior,
        ):
            db.backup(prior)
            svc.run_stock(spec)
            assert db.execute("SELECT state FROM synthetic_assets").fetchone() == ("INVALIDATED",)
            with db:
                db.execute("UPDATE research_queue SET status='PENDING' WHERE task_id='pending'")
            with pytest.raises(ValueError):
                svc.stock_report(spec.mission_id)
            prior.backup(db)
        before = snapshot(tmp_path)
        with pytest.raises(ValueError):
            svc.run_stock(spec)
        assert before == snapshot(tmp_path)
