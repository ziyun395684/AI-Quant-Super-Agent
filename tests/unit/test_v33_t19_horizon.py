"""T19-02: training identity follows the holding limit used by the host."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from poc.research import opportunity_probe as probe
from poc.research import opportunity_search as search
from poc.research import strategy_runtime as runtime

from . import test_v33_opportunities as mission
from .test_v33_opportunity_probe import _PAIR, _sample
from .test_v33_strategy_runtime import _hypothesis, _scope, _spec

_NEVER_EXIT = ["lt", ["field", "close"], ["int", 1]]


def _arm(limit=None):
    return _spec(entry=_PAIR, exit=_NEVER_EXIT, max_holding_sessions=limit)


def _pair(holding, *, declared=None, control=None, **options):
    return probe.compare_training(
        _arm(declared),
        _arm(control),
        asdict(_hypothesis(holding=holding)),
        _sample(),
        _scope(),
        **options,
    )


def test_v33_t19_horizon_changes_identity_and_positions_only_when_binding():
    one, three = _pair(1), _pair(3)
    assert one["spec_digest"] == three["spec_digest"]
    assert one["structure_key"] == three["structure_key"]
    assert one["candidate"][8]["units"] == 0 < three["candidate"][8]["units"]
    assert one["logic_key"] != three["logic_key"]
    for holding, result in [(1, one), (3, three)]:
        assert result["logic_key"] == probe.logic_key(
            _arm(), hypothesis=asdict(_hypothesis(holding=holding)), scope=_scope()
        )
        assert result["effective_holding"] == result["control_effective_holding"] == holding


@pytest.mark.parametrize("declared,control", [(None, 2), (2, 3)])
def test_v33_t19_equivalent_caps_cannot_create_a_new_trial(declared, control):
    result = _pair(1, declared=declared, control=control)
    assert result["spec_digest"] != result["control_digest"]
    assert result["candidate"] == result["baseline"]
    assert result["logic_key"] == result["control_logic_key"]
    assert result["reason"] == "EXACT_DUPLICATE"
    assert not result["novel_logic"]


@pytest.mark.parametrize("declared,control", [(1, 3), (2, 1)])
def test_v33_t19_preserve_raw_strategy_exit_even_when_host_forces_the_same_fill(declared, control):
    result = _pair(1, declared=declared, control=control)
    # Only the arm declaring one session emits its own exit signal on day eight.
    assert result["candidate"][7]["exit"] is (declared == 1)
    assert result["baseline"][7]["exit"] is (control == 1)
    for a, b in zip(result["candidate"], result["baseline"], strict=True):
        assert {**a, "exit": b["exit"]} == b
    assert result["logic_key"] == result["control_logic_key"]
    assert not result["changed"] and result["reason"] == "EXACT_DUPLICATE"


def test_v33_t19_tighter_strategy_limit_applies_independently_to_each_arm():
    result = _pair(3, declared=1)
    assert result["logic_key"] == _pair(1)["logic_key"]
    assert result["control_logic_key"] == _pair(3)["logic_key"]
    assert (result["effective_holding"], result["control_effective_holding"]) == (1, 3)
    assert result["changed"] and result["reason"] == "PARAMETER_ONLY"
    assert not result["novel_logic"]


def test_v33_t19_host_override_limits_identity_and_actual_fills(monkeypatch):
    reference = _pair(1)
    config = replace(probe.training_config(), max_holding_sessions=1)
    monkeypatch.setattr(probe, "training_config", lambda: config)
    result = _pair(3, declared=2)
    assert result["candidate"] == reference["candidate"]
    assert result["logic_key"] == reference["logic_key"]
    assert result["effective_holding"] == result["control_effective_holding"] == 1


def test_v33_t19_identity_cannot_mask_out_of_scope_limits():
    with pytest.raises(runtime.StrategyRuntimeRejected, match="HOLDING_EXCEEDS_SCOPE"):
        probe.logic_key(
            _arm(1), hypothesis=asdict(_hypothesis(holding=3)), scope=_scope(max_holding_sessions=2)
        )


def test_v33_t19_training_holding_revalidates_the_execution_context():
    proposal = asdict(_hypothesis(holding=3))
    for declared, limit in [(None, 3), (1, 1), (3, 3), (4, 3)]:
        assert probe.training_holding(_arm(declared), proposal, _scope()) == limit
    with pytest.raises(runtime.StrategyRuntimeRejected, match="HOLDING_EXCEEDS_SCOPE"):
        probe.training_holding(_arm(4), proposal, _scope(max_holding_sessions=3))
    with pytest.raises(ValueError):
        probe.logic_key(_arm(), hypothesis=proposal)
    with pytest.raises(ValueError):
        probe.logic_key(_arm(), scope=_scope())


def test_v33_t19_v1_replays_declared_limits_without_reinterpreting_v2():
    old = _pair(1, control=2, legacy=True)
    new = _pair(1, control=2)
    assert old["schema"] == "TrainingComparison.v1"
    assert "effective_holding" not in old and "control_effective_holding" not in old
    assert old["logic_key"] == probe.logic_key(_arm())
    assert old["control_logic_key"] == probe.logic_key(_arm(2))
    assert old["reason"] == "PARAMETER_ONLY"
    assert new["schema"] == "TrainingComparison.v2" and new["reason"] == "EXACT_DUPLICATE"
    assert old["candidate"] == new["candidate"] and old["baseline"] == new["baseline"]


def test_v33_t19_old_receipt_cannot_preempt_a_new_trial_with_colliding_key(tmp_path):
    context = ("pool", "execution", "evaluation")
    old_scope = search.digest(["STOCK", "1d", *context, "LAB_OFFLINE", "training-v1"])
    new_scope = search.scope_key(*context)
    assert new_scope != old_scope
    assert search.scope_key(*context, legacy=True) == old_scope
    db = tmp_path / "legacy.db"
    bars, spec = _sample(), _arm(3)
    candidate = SimpleNamespace(
        symbol="000001", as_of=datetime(2025, 1, 1, tzinfo=UTC), data_digest=search.digest(bars)
    )
    old = probe.compare_training(
        spec, search.ablation(spec), asdict(_hypothesis(holding=1)), bars, _scope(), legacy=True
    )
    old.update(peer=None, structure_source=None)
    receipt = search._training_receipt(
        old_scope,
        candidate.symbol,
        candidate.as_of.isoformat(),
        candidate.data_digest,
        search.digest("old"),
        search.observations(bars)["pattern"],
        old,
    )
    assert "effective_holding" not in receipt
    row = (
        old_scope,
        candidate.symbol,
        receipt["cutoff"],
        old["logic_key"],
        candidate.data_digest,
        json.dumps(receipt),
        search.digest(receipt),
    )
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(search._TRAINING)
        conn.execute("INSERT INTO aqs_training_trials VALUES(?,?,?,?,?,?,?)", row)
    new = search.run_comparison(
        db,
        progress={},
        scope_id=new_scope,
        pool=(candidate.symbol,),
        candidate=candidate,
        execution=search.digest("new"),
        spec=spec,
        hypothesis=asdict(_hypothesis(holding=3)),
        bars=bars,
        scope=_scope(),
    )
    assert new["logic_key"] == old["logic_key"]
    assert new["effective_holding"] == 3 and new["candidate"] != old["candidate"]
    assert new["peer"] is None and new["structure_source"] is None
    with closing(sqlite3.connect(db)) as conn:
        assert (
            conn.execute("SELECT * FROM aqs_training_trials WHERE scope=?", (old_scope,)).fetchone()
            == row
        )
        assert conn.execute("SELECT count(*) FROM aqs_training_trials").fetchone() == (2,)


def _proposal(holding, declared=None):
    def mock(request, messages):
        response = mission._v2_mock(request, messages)
        body = json.loads(response.summary)
        if request.role.value == "A02":
            body["holding"] = holding
            if declared is not None:
                body["mechanism"] += " Explicit horizon."
        if request.role.value == "A04":
            body["exit"] = _NEVER_EXIT
            if declared is not None:
                body["max_holding_sessions"] = declared
        return replace(response, summary=mission.e2e._raw(body))

    return mock


def test_v33_t19_shared_horizon_contrast_keeps_both_trials_and_rejects_tampering(tmp_path):
    db = tmp_path / "shared.db"
    first = mission.execute(tmp_path, "one", shared=db, mock=_proposal(1))
    second = mission.execute(tmp_path, "three", shared=db, mock=_proposal(3))
    assert first["hypothesis_key"] != second["hypothesis_key"]
    assert second["terminal_status"] == "BACKTESTED"
    a, b = (x["exploration"]["comparison"] for x in (first, second))
    assert a["spec"] == b["spec"] and a["train_bars_digest"] == b["train_bars_digest"]
    assert a["logic_key"] != b["logic_key"] and a["structure_key"] == b["structure_key"]
    assert [r["units"] for r in a["candidate"][8:10]] == [0, 0]
    assert [r["units"] for r in b["candidate"][8:10]] == [4166, 4166]
    assert b["reason"] == "PARAMETER_ONLY" and not b["novel_logic"]
    assert b["structure_source"]["logic_key"] == a["logic_key"]
    assert b["structure_source"]["effective_holding"] == 1
    stats = second["exploration"]["stats"]
    assert stats["new_logic"] == stats["retests"] == 0 and stats["compute_runs"] == 3
    with closing(sqlite3.connect(db)) as conn:
        records = conn.execute("SELECT logic, receipt FROM aqs_training_trials ORDER BY rowid")
        assert [(k, json.loads(r)["effective_holding"]) for k, r in records] == [
            (a["logic_key"], 1),
            (b["logic_key"], 3),
        ]
    for field in (
        "logic_key",
        "control_logic_key",
        "effective_holding",
        "control_effective_holding",
    ):
        altered = deepcopy(second)
        comparison = altered["exploration"]["comparison"]
        comparison[field] = a[field]
        node = altered["nodes"][5]
        node["summary"] = search.strategy_summary(
            "STRATEGY_SPEC_V2:" + node["result_digest"][:12], comparison
        )
        mission.reject(altered)


@pytest.mark.parametrize("holding,declared", [(1, 2), (3, 1)])
def test_v33_t19_same_live_cap_reuses_original_across_missions(tmp_path, holding, declared):
    db = tmp_path / "shared.db"
    first = mission.execute(tmp_path, "one", shared=db, mock=_proposal(1))
    duplicate = mission.execute(tmp_path, "alias", shared=db, mock=_proposal(holding, declared))
    assert first["hypothesis_key"] != duplicate["hypothesis_key"]
    assert duplicate["reason"] == "DUPLICATE_LOGIC"
    assert duplicate["exploration"]["stats"]["compute_runs"] == 0 and not duplicate["evaluation"]
    proof = duplicate["exploration"]["comparison"]
    assert proof["logic_key"] == first["exploration"]["comparison"]["logic_key"]
    assert proof["source"]["execution_id"] == first["lineage_binding"]["execution_id"]
    assert proof["source"]["effective_holding"] == 1
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM aqs_training_trials").fetchone() == (1,)
