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


def test_v33_t35_registered_periods_are_not_reusable():
    from datetime import date, timedelta

    from poc.research import t35_history as hist

    cal = [(date(2021, 1, 15) + timedelta(days=i)).isoformat() for i in range(240)]
    windows = hist.split(cal)
    assert windows[0]["test_end"] < windows[1]["train_start"]
    for bad in [cal[:-1], cal[::-1], cal[1:] + ["2022-03-02"], [cal[0]] + cal[:-1]]:
        with pytest.raises(ValueError):
            hist.split(bad)


def test_v33_t35_replay_and_risk_bind_cents():
    from datetime import date, timedelta

    from poc.research.t18_history import _digest
    from poc.research.t35_audit import reconcile

    days = [(date(2021, 1, 15) + timedelta(days=i)).isoformat() for i in range(60)]
    equity = [
        {
            "date": d,
            "close_fen": 1000,
            "shares": 100 if i == 1 else 0,
            "cash_fen": 10000000 if i == 0 else (9899900 if i == 1 else 9999700),
            "equity_fen": 10000000 if i == 0 else (9999900 if i == 1 else 9999700),
        }
        for i, d in enumerate(days)
    ]
    trades = [
        {
            "date": days[i],
            "signal_date": days[i - 1],
            "side": side,
            "shares": 100,
            "price_fen": 1000,
            "cash_fen": equity[i]["cash_fen"],
            "position": equity[i]["shares"],
            "cost_fen": 100 * i,
        }
        for i, side in [(1, "BUY"), (2, "SELL")]
    ]
    out = {
        "trades": trades,
        "equity": equity,
        "cost_fen": 300,
        "return_bps": 0,
        "drawdown_bps": 0,
        "benchmark_bps": 0,
    }
    report = reconcile({**out, "digest": _digest(out)})
    assert report["risk"] == "REJECT" and "CASH_BASELINE_NOT_EXCEEDED" in report["reasons"]
    for bad in (
        {"cost_fen": 0},
        {"signal_date": days[1]},
        {"price_fen": 999},
        {"position": 0},
        {"side": "SELL"},
    ):
        other = {**out, "trades": [{**trades[0], **bad}, trades[1]]}
        with pytest.raises(ValueError):
            reconcile({**other, "digest": _digest(other)})


def test_v33_t35_schedule_requires_both_pause_and_fresh_lease():
    from poc.research.t35_mission import ID, mission

    spec = mission(31)
    assert spec.mission_id == ID and spec.allow_real_transport
    assert not spec.allow_live_orders and not spec.allow_blind
    assert spec.limits.rounds == 2 and spec.limits.model_calls_per_round == 6


@pytest.mark.parametrize(
    "case", ["normal", "no_op", "inert", "stop_replay", "stop_round", "stop_result"]
)
def test_v33_t35_measured_graph_offline(case, tmp_path, monkeypatch):
    import json
    import sqlite3
    from contextlib import contextmanager
    from datetime import timedelta
    from types import SimpleNamespace

    import pytest

    from poc.model_gateway import t18_gateway as base
    from poc.model_gateway.flash_billing import FlashRates
    from poc.model_gateway.x02_execution_review import ReviewWindow
    from scripts import t18_stock as host
    from scripts import t35_stock as live
    from unit import test_t18_history as sample
    from unit.test_v33_t18 import CLOSE, COMPARISON, IDEA, PICK, RULE

    count = (sample.date.fromisoformat(live.data.BEFORE) - sample.START).days + 361
    for code in ("000001", "600002"):
        sample._export(
            tmp_path, code, count=count, jumps={i: 1000 + (i % 7) * 8 for i in range(count)}
        )
    sample._pin(tmp_path, monkeypatch)
    meta = live.data.freeze(tmp_path)[0]
    owner = "d" * 32
    now = host.now()
    rates = FlashRates("test", 2, 100, 400)
    window = ReviewWindow(
        now, now + timedelta(minutes=5), now + timedelta(hours=1), 500, rates, True
    )
    manifest = {
        "owner": base.p.digest(owner),
        "history": meta,
        "host": "test",
        "origin": "bound",
        "prior": "test",
        "account_version": 1,
        "review": "test",
        "max_fen": 25,
        "peer": "example",
        "start": now.isoformat(),
    }
    files = {"plan": manifest}

    def save(self, name, obj):
        if name in files:
            raise FileExistsError
        files[name] = json.loads(json.dumps(obj, allow_nan=False))

    @contextmanager
    def reader(path, tables):
        db = sqlite3.connect(path)
        try:
            yield db
        finally:
            db.close()

    lib = host.Library(tmp_path / "library.sqlite3")
    with lib.transaction() as db:
        db.execute(
            "INSERT INTO personal_model_access VALUES(?,1,500,'bound','INSTALLED','pin',NULL,0)",
            (owner,),
        )
    cls = live.EnhancedHost
    target = SimpleNamespace(endpoint="test", model=base.p.MODEL, verify_config=lambda *_: None)
    monkeypatch.setattr(cls, "_prepare", lambda *_: (manifest, None, target, window, {}))
    monkeypatch.setattr(cls, "_review", lambda *_: "test")
    monkeypatch.setattr(cls, "_sources", lambda *_: "test")
    monkeypatch.setattr(cls, "data_root", tmp_path)
    monkeypatch.setattr(cls, "save", save)
    monkeypatch.setattr(cls, "read", lambda _, k: files[k])
    monkeypatch.setattr(host, "prior", lambda: "test")
    monkeypatch.setattr(host, "installed", lambda *_: True)
    monkeypatch.setattr(host.t18_access, "can_inspect", lambda *_: True)
    monkeypatch.setattr(host.access, "_origin", lambda *_: "bound")
    monkeypatch.setattr(host.op, "_memory", lambda: 3000000)
    monkeypatch.setattr(host.op, "tariff", lambda *_: window)
    monkeypatch.setattr(host.op.ws, "_reader", reader)
    monkeypatch.setattr(base, "open_channel", lambda *_: pytest.fail("offline"))
    calls = []

    def exchange(self, req, raw):
        self._permission(req, raw)
        calls.append(req.intent_key)
        signal = "lt" if req.round_id == "r2" and case != "inert" else "gt"
        decisions = {
            "A00": PICK if case != "no_op" else {"stop": "NO_OP", "reason": "没有可比较的候选"},
            "A02": {**IDEA, **COMPARISON, "signal": [signal, CLOSE, ["mean", CLOSE, 4]]},
            "A04": {**RULE, "confirmation": ["ge", CLOSE, ["field", "open"]]},
        }
        msg = {"role": "assistant", "content": json.dumps(decisions[req.role])}
        usage = {
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 300,
            "prompt_tokens": 300,
            "completion_tokens": 20,
            "total_tokens": 320,
        }
        self.reply = {
            "id": req.intent_key,
            "object": "chat.completion",
            "model": base.p.MODEL,
            "choices": [{"finish_reason": "stop", "message": msg}],
            "usage": usage,
        }
        self.facts = rates.estimate(usage)
        data = base.p.canon(self.reply)
        self.save(req.intent_key + "-reply", {"raw": data.hex()})
        return base.EstimatedReceipt(1, 300, 20, base.p.digest(data))

    monkeypatch.setattr(cls.gateway_type, "_exchange", exchange)
    op = cls(tmp_path, owner, tmp_path, base.p.digest(manifest))

    if case.startswith("stop_"):
        from poc.research import t35_mission as m

        def interrupt(self, name, obj):
            save(self, name, obj)
            if (name, case) in {("round-2", "stop_round"), ("result", "stop_result")}:
                (tmp_path / "STOP").touch()

        orig = m.replay

        def trip(g, prefix, context):
            proof = orig(g, prefix, context)
            if prefix == "r2" and case == "stop_replay":
                assert context["risk"] == "REJECT"
                (tmp_path / "STOP").touch()
            return proof

        monkeypatch.setattr(m, "replay", trip)
        monkeypatch.setattr(cls, "save", interrupt)
        with pytest.raises(ValueError):
            op.run()
        assert (tmp_path / "STOP").exists() and len(calls) == 6
        assert files["terminal"]["control"] == "STOPPED" and not files["terminal"]["complete"]
        assert all(row["used_cents"] == 6 for row in files["terminal"]["budgets"])
        if case == "stop_replay":
            assert "r2-failure-check" not in files and "round-2" not in files
        if case != "stop_result":
            assert "result" not in files
        return
    assert op.run() is (case == "normal")
    count = 1 if case == "no_op" else 6
    assert len(calls) == len(set(calls)) == count
    assert files["terminal"]["control"] == "STOPPED"
    assert all(row["used_cents"] == count for row in files["terminal"]["budgets"])
    with lib.transaction() as db:
        assert (
            db.execute("SELECT COUNT(*) FROM model_usage WHERE task='T35'").fetchone()[0] == count
        )
    with pytest.raises(FileExistsError):
        op.run()
    cards = files["result"]["cards"]
    if case == "no_op":
        assert len(cards) == 1 and cards[0]["state"] == "NO_OP" and "paused" not in files
        return
    assert files["paused"]["status"] == "PAUSED" and files["resumed"]["requests"] == 2
    assert cards[1]["received"] == cards[0]["feedback"]
    if case == "inert":
        assert cards[1]["state"] == "INERT_REVISION" and "r2-A05" not in files
        return
    for i, c in enumerate(cards, 1):
        assert (
            c["days"] >= 60
            and c["fills"] > 0
            and c["replay"] == "MATCHED"
            and c["qualification"] == "NOT_RUN"
        )
        assert c["audit"] == "PASS" and c["state"] == "EVALUATED"
        assert (c["risk"] == "REJECT") == (f"r{i}-failure-check" in files)
