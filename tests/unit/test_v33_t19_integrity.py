"""T19 review: parent history, completed computations and inert capability proposals."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import replace

import pytest

from poc.research import autonomous_mission as mission
from poc.research import opportunity_probe as probe
from poc.research import opportunity_search as op
from poc.research.strategy_spec_v2 import DEFAULT_REGISTRY

from . import test_v33_opportunities as lab


def _reject_copy(a, parent=None):
    a["replay"]["digest"] = mission._frozen_replay_digest(a)
    with pytest.raises(ValueError):
        mission.replay_frozen_round(a, parent=parent)


@pytest.mark.parametrize("cap", [1, 2])
def test_v33_t19_parent_source_required_even_outside_nomination(tmp_path, cap):
    service, spec, host = lab.build(tmp_path, "rotate", count=2, rounds=2, cap=cap)
    reference = (host.root / "000001.csv").read_text(encoding="utf8")
    for code, index in [("000001", 25), ("000002", 1)]:
        rows = reference.replace("000001", code).splitlines()
        date = rows[index].split(",")[0]
        rows[index] = f"{date},{code},11,11,11,11,100"
        (host.root / (code + ".csv")).write_text("\n".join(rows) + "\n", encoding="utf8")
    a, b = [v["archive"] for v in service.run(spec)["archives"]]
    x = b["exploration"]
    assert ("000001" in x["history"]) == (cap == 2)
    assert a["decision"]["selected_ref"] == "TOPIC-000001"
    assert b["decision"]["selected_ref"] == "TOPIC-000002"
    assert x["comparison"]["peer"] is None
    assert x["stats"]["retests"] == 1 and not x["stats"]["new_logic"]
    mission.replay_frozen_round(b, parent=a)
    for mutation in ("omit", "logic", "holding"):
        changed = deepcopy(b)
        search = changed["exploration"]
        c = search["comparison"]
        if mutation == "omit":
            c.update(structure_source=None, reason="NEW_LOGIC", novel_logic=True)
        else:
            prior = c["structure_source"]
            if mutation == "holding":
                prior["effective_holding"] = 1 if prior["effective_holding"] != 1 else 2
            else:
                prior["logic_key"] = "0" * 64
                c["reason"] = "PARAMETER_ONLY"
            prior.pop("digest")
            prior["digest"] = op.digest(prior)
        # Recompute the local receipt too, so only independent parent/history
        # evidence can disprove the deliberately self-consistent copy.
        claim = next(call for call in b["role_calls"] if call["role"] == "A02")
        owner = b["lineage_binding"]
        scope = op.scope_key(b["pool_ref"], b["execution_ref"], b["evaluation_scope_ref"])
        row = op._training_receipt(
            scope,
            claim["context"]["symbol"],
            b["window"]["cutoff"],
            owner["evidence_digest"],
            owner["execution_id"],
            claim["context"]["search"]["pattern"],
            c,
        )
        search["training_receipt"]["digest"] = op.digest(row)
        search["stats"] = op.stats(changed, search)
        n = changed["nodes"][5]
        n["summary"] = op.strategy_summary("STRATEGY_SPEC_V2:" + n["result_digest"][:12], c)
        # An identical logic key also proves the same bound without loading
        # its parent. Without a parent, cap=1 exposes no history of that symbol.
        _reject_copy(changed, parent=None if mutation == "holding" else a)


@pytest.mark.parametrize("event", ["ABORT", "IGNORE"])
def test_v33_t19_completed_training_survives_receipt_failure(tmp_path, monkeypatch, event):
    svc, spec, host = lab.build(tmp_path, "failed", compute=3, rounds=2)
    with closing(sqlite3.connect(host.memory_database)) as db, db:
        db.execute(op._TRAINING)
        rule = "raise(abort,'fixture write failed')" if event == "ABORT" else "raise(ignore)"
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON aqs_training_trials BEGIN SELECT "
            + rule
            + "; END"
        )
    actual = []
    run = probe.runtime.replay_strategy

    def observed(*args, **kwargs):
        result = run(*args, **kwargs)
        actual.append(result.summary)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(probe.runtime, "replay_strategy", observed)
        out = svc.run(spec)
        assert svc.run(spec)["archives"] == out["archives"]
    (row,) = out["archives"]
    a = row["archive"]
    assert a["terminal_status"] == "FAILED" and a["reason"] == "UNKNOWN_FAULT"
    assert a["failure_codes"] == ["TRAINING_STORAGE_ERROR"]
    x = a["exploration"]
    assert actual == [x["comparison"]["candidate_summary"], x["comparison"]["baseline_summary"]]
    assert x["stats"]["paired_runs"] == x["stats"]["compute_runs"] == 2
    assert x["stats"]["oos_trials"] == 0 and a["evaluation"] is None
    assert x["training_receipt"]["state"] == "WRITE_FAILED"
    assert a["nodes"][5]["failed_write"]["stage"] == "TRAINING_RECEIPT"
    with closing(sqlite3.connect(host.memory_database)) as db:
        assert db.execute("SELECT COUNT(*) FROM aqs_training_trials").fetchone()[0] == 0
    assert not any(n["stage"] in ("STRATEGY_PARAMS", "RESULT") for n in a["lineage"])
    mission.replay_frozen_round(a)
    for kind in ("count", "summary", "stage", "receipt", "missing", "budget"):
        b = deepcopy(a)
        search = b["exploration"]
        if kind == "count":
            search["stats"]["paired_runs"] = 0
        if kind == "summary":
            search["comparison"]["candidate_summary"]["fills"] += 1
        if kind == "stage":
            b["nodes"][5]["failed_write"]["stage"] = "STRATEGY_PARAMS"
        if kind == "receipt":
            search["training_receipt"]["state"] = "COMMITTED"
        if kind == "missing":
            del b["nodes"][5]["failed_write"]
        if kind == "budget":
            b["limits"]["max_compute_runs"] = 1
        _reject_copy(b)


@pytest.mark.parametrize("loss", [False, True])
def test_v33_t19_receipt_failure_second_round(tmp_path, loss):
    svc, spec, host = lab.build(tmp_path, "second", rounds=2, compute=8 if loss else 6)
    if loss:
        path = host.root / "000001.csv"
        lines = path.read_text(encoding="utf8").splitlines()
        for i, price in enumerate([20, 21, 24, 22, 18, 15, 12, 11, 10, 9], 14):
            date, symbol, *_, vol = lines[i].split(",")
            lines[i] = f"{date},{symbol},{price},{price},{price},{price},{vol}"
        path.write_text("\n".join(lines) + "\n", encoding="utf8")
    with closing(sqlite3.connect(host.memory_database)) as db, db:
        db.execute(op._TRAINING)
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON aqs_training_trials "
            "WHEN EXISTS (SELECT 1 FROM aqs_training_trials) "
            "BEGIN SELECT raise(abort,'fixture second insert'); END"
        )
    out = svc.run(spec)
    a, b = [row["archive"] for row in out["archives"]]
    assert (a["reason"] == "BACKTEST_LOSS") is loss
    assert b["failure_codes"] == ["TRAINING_STORAGE_ERROR"]
    x = b["exploration"]
    assert x["spent_before"] == 3
    assert x["stats"]["paired_runs"] == 2 and not x["stats"]["oos_trials"]
    assert x["stats"]["revision_runs"] == (2 if loss else 0)
    assert x["spent_before"] + x["stats"]["compute_runs"] == (7 if loss else 5)
    assert x["training_receipt"]["state"] == "WRITE_FAILED"
    assert svc.run(spec)["archives"] == out["archives"]
    with closing(sqlite3.connect(host.memory_database)) as db:
        assert db.execute("SELECT digest FROM aqs_training_trials").fetchall() == [
            (a["exploration"]["training_receipt"]["digest"],)
        ]
    mission.replay_frozen_round(b, parent=a)
    x["spent_before"] = 0
    _reject_copy(b, parent=a)


def test_v33_t19_pending_round_never_reports_reservations_as_sends(tmp_path):
    snapshots = []

    def observe(request, messages):
        if request.round_no == 2 and request.role.value == "A02":
            snapshots.append(svc.status(spec.mission_id))
        return lab._v2_mock(request, messages)

    svc, spec, _ = lab.build(tmp_path, "pending", rounds=2, mock=observe)
    result = svc.run(spec)
    (pending,) = snapshots
    assert pending["reason"] == "INTERRUPTED_OR_ACTIVE_TICK"
    assert pending["usage"]["transport_evidence"] == "PARTIAL"
    assert pending["usage"]["reservations"] == 8
    assert pending["usage"]["model_calls"] is None
    assert result["usage"]["model_calls"] == result["usage"]["settled"] == 10
    assert result["usage"]["tokens"] == 160


def test_v33_t19_before_training_storage_failure_costs_zero(tmp_path, monkeypatch):
    svc, spec, _ = lab.build(tmp_path, "early")
    with monkeypatch.context() as patch:
        patch.setattr(op, "_TRAINING", "SELECT * FROM absent_fixture_table")
        a = svc.run(spec)["archives"][0]["archive"]
    assert a["reason"] == "UNKNOWN_FAULT" and not a["evaluation"]
    assert a["exploration"]["stats"]["compute_runs"] == 0
    assert a["exploration"]["comparison"] is None
    assert a["exploration"]["training_receipt"] is None
    mission.replay_frozen_round(a)


@pytest.mark.parametrize(
    "op_tree,answer",
    [
        (["median", ["field", "close"], 3], 11),
        (["abs", ["sub", ["field", "close"], ["int", 11]]], 2),
        (["unexplained", ["field", "close"]], None),
    ],
)
def test_v33_t19_operator_examples_are_specific_and_declarative(tmp_path, op_tree, answer):
    def request(req, messages):
        reply = lab._v2_mock(req, messages)
        if req.role.value == "A04":
            body = json.loads(reply.summary)
            body["entry"] = [
                "and",
                ["gt", op_tree, ["int", 1]],
                ["gt", ["field", "volume_lots"], ["int", 50]],
            ]
            return replace(reply, summary=lab.e2e._raw(body))
        return reply

    original = DEFAULT_REGISTRY.names()
    a = lab.execute(tmp_path, "capability", mock=request, rounds=2)
    assert a["failure_codes"] == ["UNKNOWN_OPERATOR"]
    x = a["exploration"]
    q = x["capability_request"]
    assert q["inputs"] == ["close"] and q["strategy_inputs"] == ["close", "volume_lots"]
    assert q["formula"] == op_tree and q["status"] == "REQUEST_ONLY"
    assert not x["stats"]["compute_runs"] and original == DEFAULT_REGISTRY.names()
    pos, neg = q["positive_test"], q["negative_test"]
    if answer is None:
        assert q["examples_status"] == "NEEDS_SPECIFICATION" and pos is neg is None
    else:
        assert q["examples_status"] == "DEFINED"
        assert pos["expected"] == answer and neg["reject_reason"]
        if op_tree[0] == "median":
            assert len(pos["inputs"]["close"]) == 3 and sorted(pos["inputs"]["close"])[1] == answer
            assert len(neg["inputs"]["close"]) < 3
        else:
            assert abs(pos["inputs"]["close"] - 11) == answer and neg["inputs"]["close"] is None
    q["positive_test"] = {"expected": 42}
    _reject_copy(a)
