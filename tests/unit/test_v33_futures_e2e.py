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
