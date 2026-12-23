"""One approved LAB host, real graph deliveries and two synthetic delivery windows."""

import sqlite3
from contextlib import closing, contextmanager
from dataclasses import replace
from hashlib import sha256

import pytest

from poc.research.mission_service import MissionService
from poc.scheduler.mission_graph import mission_graph


@contextmanager
def case(path, scenario="roll"):
    from scripts.futures_e2e_fixture import prepare_futures_case

    service, spec, scope = prepare_futures_case(path, scenario)
    try:
        yield service, spec, scope
    finally:
        scope.journal.engine.dispose()


def snapshot(path):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in path.glob("*.db")}


def test_v33_t39_two_rounds_and_custody(tmp_path):
    with case(tmp_path) as (service, spec, scope):
        assert service.plan(spec)["state"] == "PLANNED"
        result = service.run(spec)
        assert result["market"] == "FUTURES" and result["state"] == "COMPLETED"
        first, second = result["rounds"]
        assert first["reason"] == "ROLL_COST_EROSION" and first["status"] == "FAILED"
        assert (
            first["risk"]["net_cents"]
            < 0
            < first["risk"]["net_cents"] + first["risk"]["roll_cents"]
        )
        assert (
            first["decision"] == "CHANGE_HYPOTHESIS"
            and first["memory"]["archive"] == first["archive_digest"]
        )
        assert first["audit"] is first["replay"] is None
        assert second["status"] == "COMPLETED" and second["reason"] is None
        assert second["previous_archive"] == first["archive_digest"]
        assert first["evaluation"]["version"] != second["evaluation"]["version"]
        assert second["hypothesis"]["memory_ref"] == first["memory"]["ref"]
        assert second["hypothesis"]["question"] != first["hypothesis"]["question"]
        assert second["audit"]["decision"] == "INCONCLUSIVE"
        assert second["replay"]["events"] == 5 and second["replay"]["status"] == "RECONCILED"
        assert result["gate_states"]["G6"] == "NOT_RUN" and result["admitted_count"] == 0
        assert result["usage"]["statistical_trials"] == 4 and result["usage"]["compute_runs"] == 10
        assert first["window"]["outer"][-1] < second["window"]["train"][0]
        for node in mission_graph("CANDIDATE"):
            assert second["nodes"][node.name]["owner"] == node.owner.value
            assert second["nodes"][node.name]["attempt"] == 1
        for name in ("audit", "replay", "decide"):
            assert first["nodes"][name]["state"] == "cancelled"
        assert [a["digest"] for a in result["archives"]] == [
            x["archive_digest"] for x in (first, second)
        ]
        before = snapshot(tmp_path)
        again = MissionService((scope,), service._authorizer, service._credential)
        assert (
            again.run_futures(spec)
            == again.futures_report(spec.mission_id)
            == service.archive(spec.mission_id)
            == result
        )
        assert before == snapshot(tmp_path)


def test_v33_t39_cost_control_changes_selection(tmp_path):
    with case(tmp_path / "cost") as (svc, spec, _):
        high = svc.run(spec)["rounds"]
    with case(tmp_path / "control", "control") as (svc, spec, _):
        low = svc.run(spec)["rounds"]
    assert low[0]["risk"]["net_cents"] > 0 and low[0]["memory"] is None
    assert low[1]["hypothesis"]["memory_ref"] is None
    assert high[1]["window"] == low[1]["window"]
    assert high[1]["hypothesis"]["search_bps"] != low[1]["hypothesis"]["search_bps"]
    assert high[1]["evaluation"]["version"] != low[1]["evaluation"]["version"]
    assert high[1]["evaluation"]["signals"] != low[1]["evaluation"]["signals"]


def test_v33_t39_no_data_stops_without_trials(tmp_path):
    with case(tmp_path, "empty") as (svc, spec, _):
        report = svc.run(spec)
        assert report["state"] == "STOPPED" and report["reason"] == "NO_DATA"
        (only,) = report["rounds"]
        assert only["decision"] == "STOP" and only["evaluation"] is None
        assert only["nodes"]["archive"]["attempt"] == 1 and only["nodes"]["build"]["attempt"] == 0
        assert not (tmp_path / "futures-trials.db").exists()
        assert report == svc.run(spec) and report["usage"]["compute_runs"] == 0


@pytest.mark.parametrize(
    "fault", ["market", "contract", "short", "repeat", "budget", "stock", "blind", "transport"]
)
def test_v33_t39_invalid_host_inputs(tmp_path, fault):
    with case(tmp_path) as (svc, spec, scope):
        host = scope.futures
        a, b = host.panels
        if fault == "market":
            spec = replace(spec, market="STOCK")
        if fault == "contract":
            host = replace(host, panels=(replace(a, rolls=(a.calendar[12].day,)), b))
        if fault == "short":
            host = replace(host, panels=(replace(a, calendar=a.calendar[:12]), b))
        if fault == "repeat":
            host = replace(host, panels=(a, a))
        if fault == "budget":
            spec = replace(spec, limits=replace(spec.limits, max_compute_runs=9))
        if fault == "stock":
            from poc.research.trial_ledger import TrialLedger

            TrialLedger(tmp_path / "futures-trials.db")
        if fault == "blind":
            spec = replace(spec, allow_blind=True)
        if fault == "transport":
            spec = replace(spec, model_source="TEST_TRANSPORT")
        other = MissionService((replace(scope, futures=host),), svc._authorizer, svc._credential)
        before = snapshot(tmp_path)
        with pytest.raises(ValueError):
            other.run(spec)
        assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "key,bad",
    [
        ("market", "STOCK"),
        ("license", "DENIED"),
        ("product", "SYN_Z"),
        ("regime", "incomparable"),
        ("mission", "other"),
    ],
)
def test_v33_t39_memory_access_before_read(tmp_path, key, bad):
    from poc.research.futures_mission import read_lesson

    with case(tmp_path) as (svc, spec, scope):
        first = svc.run(spec)["rounds"][0]
        index = {**first["memory"], key: bad}
        with pytest.raises(ValueError):
            read_lesson(
                index, spec, scope, 2, lambda: pytest.fail("unauthorized experience was read")
            )


@pytest.mark.parametrize("node", ["evaluate", "replay"])
def test_v33_t39_restart_after_durable_delivery(tmp_path, monkeypatch, node):
    from poc.scheduler.graph_journal import GraphJournal

    with case(tmp_path) as (svc, spec, scope):
        original = GraphJournal.execute
        seen = []

        def crash(self, *args, **kwargs):
            state = original(self, *args, **kwargs)
            if node in state["outputs"] and not seen:
                seen.append(state["outputs"][node]["digest"])
                raise RuntimeError("restart after commit")
            return state

        with monkeypatch.context() as patch:
            patch.setattr(GraphJournal, "execute", crash)
            with pytest.raises(RuntimeError, match="restart after commit"):
                svc.run(spec)
        assert len(seen) == 1
        other = MissionService((scope,), svc._authorizer, svc._credential)
        result = other.run(spec)
        assert result["state"] == "COMPLETED" and result["usage"]["compute_runs"] == 10
        with closing(sqlite3.connect(tmp_path / "futures-trials.db")) as conn:
            assert conn.execute("SELECT COUNT(*) FROM trial_attempts").fetchone() == (12,)
        with closing(sqlite3.connect(tmp_path / "futures-history-2.db")) as conn:
            assert conn.execute("SELECT COUNT(*) FROM delivery_ticks").fetchone() == (5,)


def test_v33_t39_pause_stop_and_authority(tmp_path):
    with case(tmp_path) as (svc, spec, scope):
        with pytest.raises(PermissionError):
            MissionService((scope,)).run(spec)
        svc.start(spec)
        svc.tick(spec.mission_id)
        assert svc.pause(spec.mission_id)["state"] == "PAUSED"
        assert svc.run(spec)["state"] == "PAUSED"
        svc.resume(spec.mission_id)
        svc.stop(spec.mission_id)
        before = snapshot(tmp_path)
        assert svc.status(spec.mission_id)["state"] == "BLOCKED"
        with pytest.raises((ValueError, RuntimeError, PermissionError)):
            svc.tick(spec.mission_id)
        assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "storage,sql",
    [
        ("futures-trials.db", "DELETE FROM trial_outcomes"),
        ("futures-history-2.db", "DELETE FROM delivery_ticks WHERE seq=1"),
        ("futures-audit.db", "DELETE FROM synthetic_review_reports"),
        ("futures-graph-1.db", "DELETE FROM graph_outbox"),
    ],
)
def test_v33_t39_evidence_rechecked(tmp_path, storage, sql):
    with case(tmp_path) as (svc, spec, _):
        svc.run(spec)
        with closing(sqlite3.connect(tmp_path / storage)) as c, c:
            assert c.execute(sql).rowcount > 0
        before = snapshot(tmp_path)
        with pytest.raises((ValueError, RuntimeError)):
            svc.run(spec)
        assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "node,number",
    [("build", 1), ("evaluate", 1), ("audit", 2), ("replay", 2), ("archive", 1), ("decide", 1)],
)
def test_v33_t39_restart_during_delivery(tmp_path, monkeypatch, node, number):
    from poc.research.futures_round import DeliveryRound

    class PowerLoss(BaseException):
        pass

    with case(tmp_path, "control" if node == "decide" else "roll") as (svc, spec, scope):
        original = DeliveryRound.payload
        calls = []

        def crash(self, name, reason, *, write=False):
            result = original(self, name, reason, write=write)
            if write and name == node and self.number == number:
                calls.append(name)
                raise PowerLoss
            return result

        with monkeypatch.context() as patch:
            patch.setattr(DeliveryRound, "payload", crash)
            with pytest.raises(PowerLoss):
                svc.run(spec)
        assert calls == [node]
        before = snapshot(tmp_path)
        other = MissionService((scope,), svc._authorizer, svc._credential)
        report = other.run(spec)
        last = report["rounds"][-1]
        assert len(report["rounds"]) == number
        assert last["status"] == report["state"] == "FAILED"
        assert last["decision"] == "STOP" and last["memory"] is None
        assert last["nodes"][node]["terminal_reason"] == "DISPATCH_INTERRUPTED"
        n = 0 if node == "build" else number
        assert report["usage"]["statistical_trials"] == 2 * n
        assert report["usage"]["compute_runs"] == 5 * n
        incident = last["interruption"]
        assert incident["node"] == node and incident["protocol_id"]
        assert len(incident["attempts"]) == (0 if node == "build" else 6)
        if node == "replay":
            assert incident["replay"]["events"] == 5 and last["replay"] is None
        if node == "audit":
            assert incident["audit"]["decision"] == "INCONCLUSIVE" and last["audit"] is None
        for p, h in before.items():
            if p != "tasks.db" and "-graph-" not in p:
                assert snapshot(tmp_path)[p] == h
        after = snapshot(tmp_path)
        assert report == other.run(spec) == svc.archive(spec.mission_id)
        assert snapshot(tmp_path) == after


@pytest.mark.parametrize("fault", ["short", "overlap"])
def test_v33_t39_signed_invalid_window(tmp_path, fault):
    with case(tmp_path) as (svc, spec, scope):
        first, second = scope.futures.panels
        if fault == "short":
            end = second.calendar[-2].day
            second = replace(
                second,
                calendar=second.calendar[:-1],
                bars=tuple(x for x in second.bars if x.daily.trading_day <= end),
            )
        else:
            second = first
        host = scope.futures.freeze(scope.futures.product, (first, second))
        other = MissionService((replace(scope, futures=host),), svc._authorizer, svc._credential)
        before = snapshot(tmp_path)
        with pytest.raises(ValueError):
            other.run(spec)
        assert snapshot(tmp_path) == before


def test_v33_t39_foreign_delivery_records_before_read(tmp_path):
    from poc.research.futures_mission import read_lesson

    with case(tmp_path / "origin") as (svc, spec, _):
        first = svc.run(spec)["rounds"][0]
    with case(tmp_path / "other") as (_, other, scope):
        assert spec == other
        with pytest.raises(ValueError):
            read_lesson(
                first["memory"], other, scope, 2, lambda: pytest.fail("unbound record read")
            )


def test_v33_t39_foreign_ledger_same_spec(tmp_path):
    from poc.backtest.futures_experiment import FuturesPlan, register_futures

    with case(tmp_path) as (svc, spec, scope):
        path = tmp_path / "futures-trials.db"
        register_futures(
            path,
            spec.mission_id,
            scope.futures.panels[0],
            FuturesPlan(5, 5, 5, 2, 0, (3, 6), 4, 10, 100000),
        )
        before = snapshot(tmp_path)
        with pytest.raises(ValueError):
            svc.start(spec)
        assert before == snapshot(tmp_path)


def test_v33_t39_recover_undispatched_claim(tmp_path, monkeypatch):
    from poc.scheduler.graph_journal import GraphJournal

    with case(tmp_path) as (svc, spec, scope):
        original = GraphJournal.execute

        def stop(self, mission, *args, **kwargs):
            if self.read(mission)["current"] == "evaluate":
                raise RuntimeError("claim interrupted")
            return original(self, mission, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(GraphJournal, "execute", stop)
            with pytest.raises(RuntimeError, match="claim interrupted"):
                svc.run(spec)
        other = MissionService((scope,), svc._authorizer, svc._credential)
        result = other.run(spec)
        assert result["state"] == "COMPLETED" and result["usage"]["statistical_trials"] == 4
        assert result["rounds"][0]["nodes"]["evaluate"]["attempt"] == 2
        assert len(result["rounds"][0]["evaluation"]["attempts"]) == 6


def test_v33_t39_partial_charge_is_durable(tmp_path, monkeypatch):
    from poc.backtest import futures_experiment

    with case(tmp_path) as (svc, spec, _):

        def failure(*args):
            raise ArithmeticError("synthetic accounting halted")

        with monkeypatch.context() as patch:
            patch.setattr(futures_experiment, "_run", failure)
            report = svc.run(spec)
        assert report["state"] == "FAILED" and report["reason"] == "HANDLER_ArithmeticError"
        assert report["usage"]["compute_runs"] == report["usage"]["statistical_trials"] == 1
        assert report["archives"][0]["archive"]["interruption"]["attempts"][0][-1] == "FAILED"
        before = snapshot(tmp_path)
        assert report == svc.run(spec)
        assert before == snapshot(tmp_path)


def _reopen(svc, scope):
    return MissionService((scope,), svc._authorizer, svc._credential)


def _advance_to(svc, spec, ticks):
    svc.start(spec)
    for _ in range(ticks):
        svc.tick(spec.mission_id)


@pytest.mark.parametrize(
    "ticks,archived,computes", [(7, 0, 5), (9, 1, 5), (16, 1, 10), (20, 2, 10)]
)
def test_v33_t39_pause_preserves_confirmed_work(tmp_path, ticks, archived, computes):
    with case(tmp_path) as (svc, spec, scope):
        mid = spec.mission_id
        _advance_to(svc, spec, ticks)
        ready = svc.futures_report(mid)
        paused = svc.pause(mid)
        before = snapshot(tmp_path)
        again = _reopen(svc, scope)
        assert paused["state"] == "PAUSED" and paused["reason"] == "OPERATOR_PAUSE"
        assert paused["usage"] == ready["usage"] and paused["usage"]["compute_runs"] == computes
        assert paused["usage"]["statistical_trials"] == computes * 2 // 5
        assert paused["usage"]["dispatch_ticks"] == ticks
        report = again.archive(mid)
        assert report == again.futures_report(mid) == again.run(spec)
        assert len(report["archives"]) == archived and report["archives"] == ready["archives"]
        assert {k: v for k, v in report.items() if k != "archives"} == paused == again.status(mid)
        with pytest.raises((ValueError, RuntimeError, PermissionError)):
            again.tick(mid)
        assert snapshot(tmp_path) == before
        again.resume(mid)
        done = again.run(spec)
        assert done["state"] == "COMPLETED" and done["usage"]["compute_runs"] == 10
        assert done["archives"][:archived] == report["archives"]
        with closing(sqlite3.connect(tmp_path / "futures-trials.db")) as db:
            assert db.execute("SELECT COUNT(*) FROM trial_attempts").fetchone() == (12,)


@pytest.mark.parametrize("gate", ["pause", "stop", "deadline", "pause_then_stop"])
def test_v33_t39_controlled_read_without_dispatch_or_repairs(tmp_path, monkeypatch, gate):
    from poc.audit.futures_frozen import FrozenDelivery
    from poc.research import futures_mission, futures_round, mission_service
    from poc.scheduler.graph_journal import GraphJournal

    def forbidden(*args, **kwargs):
        pytest.fail("query tried to run an executor or initialize evidence")

    with case(tmp_path) as (svc, spec, scope):
        mid = spec.mission_id
        prior = svc.run(spec)
        if "pause" in gate:
            svc.pause(mid)
        if "stop" in gate:
            svc.stop(mid)
        if gate == "deadline":
            later = mission_service.time() + spec.limits.wall_seconds + 2
            monkeypatch.setattr(mission_service, "time", lambda: later)
            monkeypatch.setattr(futures_mission, "clock", lambda: later)
        expected = {"deadline": "MISSION_DEADLINE", "pause": "OPERATOR_PAUSE"}.get(
            gate, "INDEPENDENT_CONTROL_CHANGED"
        )
        before = snapshot(tmp_path)
        op = _reopen(svc, scope)
        with pytest.raises(PermissionError):
            MissionService((scope,)).futures_report(mid)
        with monkeypatch.context() as patch:
            for obj, name in (
                (GraphJournal, "step"),
                (GraphJournal, "__init__"),
                (futures_round.SyntheticReviewLedger, "__init__"),
                (futures_round, "review_deliveries"),
                (futures_round, "replay_deliveries"),
                (FrozenDelivery, "verify"),
                (futures_round.experiment, "evaluate_futures"),
            ):
                patch.setattr(obj, name, forbidden)
            result = op.futures_report(mid)
            assert result == op.archive(mid) == svc.futures_report(mid)
            assert result["state"] == ("PAUSED" if gate == "pause" else "BLOCKED")
            assert result["reason"] == expected
            assert result == {**prior, "state": result["state"], "reason": expected}
        with pytest.raises((ValueError, PermissionError, RuntimeError)):
            op.tick(mid)
        assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    "file,statement",
    [
        ("futures-graph-1.db", "DROP TABLE graph_outbox"),
        ("futures-audit.db", "DROP TABLE synthetic_review_reports"),
        ("futures-history-2.db", "DELETE FROM delivery_ticks WHERE seq=2"),
        ("futures-trials.db", "DELETE FROM trial_outcomes"),
    ],
)
def test_v33_t39_stop_first_then_reject_broken_archive(tmp_path, file, statement):
    with case(tmp_path) as (svc, spec, scope):
        svc.run(spec)
        with closing(sqlite3.connect(tmp_path / file)) as c, c:
            c.execute(statement)
        mid = spec.mission_id
        assert svc.stop(mid)["state"] == "BLOCKED"
        assert scope.control.snapshot().status != "RUNNING"
        before = snapshot(tmp_path)
        with pytest.raises((ValueError, RuntimeError)):
            _reopen(svc, scope).archive(mid)
        assert before == snapshot(tmp_path)


@pytest.mark.parametrize(
    "multiplier,fee,expected", [(8, 400, "STOPPED"), (5, 400, "COMPLETED"), (8, 10, "FAILED")]
)
def test_v33_t39_new_delivery_terms_do_not_hide_first_window(
    tmp_path, monkeypatch, multiplier, fee, expected
):
    from datetime import date

    from poc.research import futures_mission

    with case(tmp_path, "control" if fee == 10 else "roll") as (svc, spec, scope):
        one, two = scope.futures.panels
        (contract,) = two.deliveries
        new = replace(
            contract,
            spec=replace(contract.spec, contract="SYN_T2605", multiplier=multiplier),
            expiry=date(2026, 5, 29),
        )
        two = replace(
            two,
            deliveries=(new,),
            bars=tuple(replace(bar, contract=new.spec.contract) for bar in two.bars),
        )
        scope = replace(scope, futures=scope.futures.freeze("SYN_T", (one, two)))
        op = _reopen(svc, scope)
        if multiplier != 5:
            monkeypatch.setattr(
                futures_mission,
                "read_lesson",
                lambda *a, **kw: pytest.fail("incomparable experience requested"),
            )
        assert op.plan(spec)["state"] == "PLANNED"
        result = op.run(spec)
        assert result["state"] == expected
        if expected == "STOPPED":
            assert result["reason"] == "INCOMPARABLE_DELIVERY_TERMS"
            assert (
                result["usage"]["compute_runs"] == 5 and result["usage"]["statistical_trials"] == 2
            )
            assert (
                len(result["archives"]) == 1
                and result["memory_index"][0]["archive"] == result["round_refs"][0]
            )
            assert not (tmp_path / "futures-graph-2.db").exists()
        else:
            assert len(result["rounds"]) == 2 and result["usage"]["compute_runs"] == 10
            assert bool(result["rounds"][1]["hypothesis"]["memory_ref"]) == (fee == 400)
        before = snapshot(tmp_path)
        again = _reopen(svc, scope)
        assert again.futures_report(spec.mission_id) == again.run(spec) == result
        assert before == snapshot(tmp_path)
