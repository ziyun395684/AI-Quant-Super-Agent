"""T26 candidate evidence from actual frozen LAB missions and synthetic observations."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.lab_strategy import encode
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)
from poc.scheduler.task_requests import load_task_request

from . import test_r1_lab_mission as mission

lab = mission.lab


def _run(lab, tmp_path, monkeypatch, last):
    # Momentum buys at 1040 on day nine and exits on day ten. Both fills cost 7.
    prices = [1100, 1090, 1080, 1070, 1060, 1050, 1040, 1050, 1040, last]
    monkeypatch.setattr(mission, "_F1_OOS_TICKS", prices)
    env = mission._f1_setup(lab, tmp_path)
    result = mission._f1_runner(lab, env, "candidate", mission._f1_mock({})).run()
    return lab[0], FrozenOHLCVStore(tmp_path / "bars.db"), result["archives"][0]


@pytest.mark.parametrize("last,net", [(1070, 16), (1050, -4), (1054, 0), (1030, -24)])
def test_v33_t26_sealed_account_drives_a07(lab, tmp_path, monkeypatch, last, net):
    journal, store, item = _run(lab, tmp_path, monkeypatch, last)
    archive = item["archive"]
    assert archive["evaluation"]["oos"]["final_equity"] == 10000 + net
    assert archive["evaluation"]["stock_evaluation"]["sample_sufficiency"]["status"] == "SUFFICIENT"
    from poc.backtest.stock_candidate import assess_candidate

    paths = (tmp_path / "tasks.db", store.path)
    before = [p.read_bytes() for p in paths]
    actual = assess_candidate(journal, store, item)
    assert actual == json.loads(json.dumps(actual, allow_nan=False))
    assert actual == assess_candidate(journal, store, item)
    assert before == [p.read_bytes() for p in paths]
    assert actual["fee_erosion"] is (-14 < net <= 0)
    assert actual["risk"]["status"] == ("PASS" if net > 0 else "REJECT")
    assert ("CASH_BASELINE_NOT_EXCEEDED" in actual["risk"]["reason_codes"]) == (net <= 0)
    assert actual["evaluable"] is (net > 0)
    assert actual["metrics"]["net_profit"]["value"] == net
    assert actual["metrics"]["gross_return"]["value"] == (net + 14) / 10000
    assert actual["metrics"]["fees"]["value"] == 14
    assert actual["metrics"]["completed_trades"]["value"] == 1
    assert actual["metrics"]["dsr"]["status"] == "NOT_EVALUATED"
    assert len(actual["dimensions"]) == 8
    assert set(actual["stress"]) == {"DOUBLE_FEES", "THRESHOLD_PLUS_ONE"}
    assert actual["statistical_trials"] == 1
    assert actual["compute_runs"] == len(actual["attempts"]) == 6
    assert actual["task_id"] == archive["task_id"]
    assert actual["protocol_id"] == archive["protocol_id"]
    (attempt,) = archive["attempts"]
    assert actual["attempt_id"] == attempt["attempt_id"]
    assert actual["backtest_digest"] == attempt["evidence_digest"]
    strategy = load_task_request(journal, archive["task_id"]).payload["strategy"]
    assert actual["strategy_digest"] == sha256(encode(strategy)).hexdigest()
    for key in ("code_digest", "version", "parameters_ref"):
        assert actual[key] == strategy[key]
    register = SyntheticExperimentRegister(tmp_path / "tasks.db")
    params = json.loads(register.evidence(strategy["parameters_ref"]))
    assert actual["cost"] == params["draft"]["cost"]
    assert actual["train"] == params["draft"]["train"]
    assert actual["oos"] == params["oos"]
    assert actual["promotion_allowed"] is False


def test_v33_t26_caller_cannot_supply_other_metrics_or_strategy(lab, tmp_path, monkeypatch):
    from poc.backtest.stock_candidate import assess_candidate

    journal, store, item = _run(lab, tmp_path, monkeypatch, 1070)
    for field, value in (("method", "REVERSION"), ("evaluation", {}), ("round_no", 2)):
        other = deepcopy(item)
        other["archive"][field] = value
        other["digest"] = sha256(encode(other["archive"])).hexdigest()
        with pytest.raises(ValueError):
            assess_candidate(journal, store, other)
    with pytest.raises(ValueError):
        assess_candidate(journal, FrozenOHLCVStore(tmp_path / "empty.db"), item)


def test_v33_t26_no_round_trip_is_not_evaluable(lab, tmp_path, monkeypatch):
    from poc.backtest.stock_candidate import assess_candidate

    monkeypatch.setattr(mission, "_F1_OOS_TICKS", list(range(1100, 1090, -1)))
    env = mission._f1_setup(lab, tmp_path)
    item = mission._f1_runner(lab, env, "empty", mission._f1_mock({})).run()["archives"][0]
    result = assess_candidate(lab[0], FrozenOHLCVStore(tmp_path / "bars.db"), item)
    assert result["metrics"]["completed_trades"]["value"] == 0
    assert result["evaluable"] is False
    assert result["fee_erosion"] is False


def test_v33_t26_cross_round_strategy_substitution_fails(lab, tmp_path, monkeypatch):
    from poc.backtest.stock_candidate import assess_candidate

    journal, store, first = _run(lab, tmp_path, monkeypatch, 1050)
    with journal.engine.begin() as conn:
        digest, payload = conn.exec_driver_sql(
            "SELECT digest, payload FROM aqs_lab_archives WHERE mission='r2:candidate'"
        ).one()
    second = {"digest": digest, "archive": json.loads(payload)}
    a, b = [assess_candidate(journal, store, item) for item in (first, second)]
    assert a["strategy_digest"] != b["strategy_digest"]
    assert a["code_digest"] != b["code_digest"]
    substituted = load_task_request(journal, a["task_id"]).payload
    substituted["strategy"] = load_task_request(journal, b["task_id"]).payload["strategy"]
    with journal.engine.begin() as conn:
        conn.exec_driver_sql(
            "UPDATE aqs_task_requests SET payload_json=? WHERE task_id=?",
            (json.dumps(substituted), a["task_id"]),
        )
    with pytest.raises(ValueError, match="lineage"):
        assess_candidate(journal, store, first)
    assert assess_candidate(journal, store, second) == b


def test_v33_t26_unlisted_child_remains_visible_to_a06(lab, tmp_path, monkeypatch):
    from poc.backtest.stock_candidate import assess_candidate

    journal, store, item = _run(lab, tmp_path, monkeypatch, 1070)
    register = SyntheticExperimentRegister(tmp_path / "tasks.db")
    parent = register.protocol(item["archive"]["protocol_id"])
    raw = encode({"parent": parent.protocol_id, "kind": "OMITTED"})
    child = replace(parent, protocol_id="SYNTH-OMITTED", parameters_ref=sha256(raw).hexdigest())
    with journal.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        register.freeze_ohlcv(
            child, parameters=raw, store=store, connection=conn.connection.driver_connection
        )
    now = datetime.now(UTC)
    register.start("SYNTH-FAILED-CHILD", child.protocol_id, started_at=now)
    register.finish(
        "SYNTH-FAILED-CHILD", AttemptOutcome(now, OutcomeKind.FAILED, StopReason.INVALID_INPUT)
    )
    result = assess_candidate(journal, store, item)
    assert result["risk"]["status"] == "PASS" and result["evaluable"]
    assert not result["promotion_allowed"]
    assert result["compute_runs"] == 7
    (failed,) = [a for a in result["attempts"] if a["status"] == "FAILED"]
    assert failed["id"] == "SYNTH-FAILED-CHILD" and failed["kind"] == "OMITTED"
