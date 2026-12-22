"""Check scientific identity and experiment ownership at the public Mission boundary."""

from copy import deepcopy
from dataclasses import replace

import pytest

from poc.research import autonomous_mission as mission
from poc.research.hypothesis_contract import LineageRejected, load_lineage
from poc.research.mission_service import MissionService

from . import test_v33_mission_e2e as e2e


def _run(service, spec):
    result = service.run(spec)
    (saved,) = result["archives"]
    archive = saved["archive"]
    assert mission.replay_frozen_round(archive)["terminal_status"] == archive["terminal_status"]
    return archive


def _host_with_memory(env, memory):
    host = replace(env["host"], memory_database=memory)
    return MissionService((host,), env["authorizer"], "local-fixture", pipeline="AUTONOMOUS_V2")


def _reject(archive):
    archive["replay"]["digest"] = e2e._replay_digest(archive)
    with pytest.raises(ValueError):
        mission.replay_frozen_round(archive)


def test_v33_t17_retest_is_owned_by_the_current_execution():
    env = e2e._env("reuse_identity", mission_id="scientific-a")
    service, spec = env["service"], env["spec"]
    first = _run(service, spec)
    before = deepcopy(first)
    prior = tuple(load_lineage(env["work"] / "memory.db", first["hypothesis_key"]))
    other = replace(spec, mission_id="scientific-b")
    assert service.plan(other)["state"] == "PLANNED"
    second = _run(service, other)
    assert first["terminal_status"] == second["terminal_status"] == "BACKTESTED"
    assert first["window"]["oos"][-1] < second["window"]["train"][0]
    assert first["hypothesis_key"] == second["hypothesis_key"]
    db = env["work"] / "memory.db"
    assert first["lineage"] != second["lineage"]
    first_id = first["lineage_binding"]["execution_id"]
    second_id = second["lineage_binding"]["execution_id"]
    assert first_id != second_id
    assert second["lineage_binding"]["parent_execution_id"] == first_id
    assert second["lineage_binding"]["change_reason"] == "NEW_TRAINING_EVIDENCE"
    assert (
        second["lineage_binding"]["evidence_digest"] != first["lineage_binding"]["evidence_digest"]
    )
    for a in first, second:
        execution = a["lineage_binding"]["execution_id"]
        chain = load_lineage(db, a["hypothesis_key"], execution_id=execution)
        assert len(chain) == len(a["lineage"]) == 5
        assert all(r["execution_id"] == execution for r in a["lineage"])
        assert [r.payload_digest for r in chain] == [r["payload_digest"] for r in a["lineage"]]
        assert chain[-1].payload["attempt_id"] == a["evaluation"]["attempt_id"]
        assert chain[-1].payload["ledger_digest"] == a["evaluation"]["ledger_digest"]
    assert prior == load_lineage(db, first["hypothesis_key"], execution_id=first_id)
    with pytest.raises(LineageRejected):
        load_lineage(db, first["hypothesis_key"])
    count = len(env["seen"])
    assert _run(service, spec) == before
    assert _run(service, other) == second
    assert len(env["seen"]) == count
    for key in ("lineage", "lineage_binding"):
        mixed = deepcopy(second)
        mixed[key] = first[key]
        _reject(mixed)
    for key in ("parent_execution_id", "execution_id", "evidence_digest", "change_reason"):
        mixed = deepcopy(second)
        mixed["lineage_binding"][key] = "0" * 64
        _reject(mixed)
    unbound = deepcopy(second)
    del unbound["lineage_binding"]
    _reject(unbound)


def test_v33_t17_same_evidence_in_another_mission_is_not_a_new_trial():
    env = e2e._env("same_identity_a", mission_id="owner")
    old = _run(env["service"], env["spec"])
    new = e2e._env("same_identity_b", mission_id="renamed")
    service = _host_with_memory(new, env["work"] / "memory.db")
    stopped = _run(service, new["spec"])
    assert stopped["terminal_status"] == "NO_OP"
    assert stopped["reason"] == "NO_NEW_EVIDENCE"
    assert stopped["lineage"] == []
    assert stopped["hypothesis_key"] == old["hypothesis_key"]
    assert (
        stopped["lineage_binding"]["parent_execution_id"] == old["lineage_binding"]["execution_id"]
    )
    assert stopped["lineage_binding"]["execution_id"] != old["lineage_binding"]["execution_id"]
    assert stopped["protocol"] is stopped["evaluation"] is None
    assert [c["role"] for c in stopped["role_calls"]] == ["A01", "A00", "A02"]
    assert _run(service, new["spec"]) == stopped
    assert len(new["seen"]) == 3
    assert _run(env["service"], env["spec"]) == old
    forged = deepcopy(stopped)
    forged["lineage"] = old["lineage"]
    _reject(forged)


def test_v33_t17_failed_research_prefix_does_not_pollute_the_next_window():
    env = e2e._env("failed_prefix", mission_id="reject-strategy", variant="invalid_strategy_round1")
    failed = _run(env["service"], env["spec"])
    assert failed["reason"] == "STRATEGY_REJECTED"
    assert [r["stage"] for r in failed["lineage"]] == ["TOPIC_SELECTION", "HYPOTHESIS", "PROTOCOL"]
    again = _run(env["service"], replace(env["spec"], mission_id="new-window"))
    assert again["reason"] == failed["reason"]
    assert failed["hypothesis_key"] == again["hypothesis_key"]
    assert failed["lineage"] != again["lineage"]
    assert len(again["lineage"]) == 3
    assert _run(env["service"], env["spec"]) == failed


def test_v33_t17_same_hypothesis_two_rounds_single_mission(monkeypatch):
    role = e2e._role_body

    def same(variant, name, refs, context):
        if name == "A02":
            return role(variant, name, refs, dict(context, round_no=1))
        return role(variant, name, refs, context)

    monkeypatch.setattr(e2e, "_role_body", same)
    env = e2e._env("same_hypothesis", rounds=2)
    result = env["service"].run(env["spec"])
    one, two = [item["archive"] for item in result["archives"]]
    assert one["reason"] == ""
    assert one["hypothesis_key"] == two["hypothesis_key"]
    assert two["terminal_status"] == "BACKTESTED"
    assert two["lineage_binding"]["parent_execution_id"] == one["lineage_binding"]["execution_id"]
    assert mission.replay_frozen_round(two, parent=one)["parent_check"] == "VERIFIED"


def test_v33_t17_legacy_stage_uniqueness_does_not_claim_ownership():
    env = e2e._env("legacy_src", mission_id="original")
    old = _run(env["service"], env["spec"])
    memory = env["work"] / "legacy.db"
    for record in load_lineage(env["work"] / "memory.db", old["hypothesis_key"]):
        mission.record_lineage(
            memory,
            hypothesis_id=record.hypothesis_id,
            decision_id=record.decision_id,
            opportunity_id=record.opportunity_id,
            stage=record.stage,
            payload=record.payload,
            payload_digest=record.payload_digest,
        )
    before = load_lineage(memory, old["hypothesis_key"])
    new = e2e._env("legacy_ingress", mission_id="legacy-ingress")
    stopped = _run(_host_with_memory(new, memory), new["spec"])
    assert stopped["terminal_status"] == "NO_OP" and stopped["reason"] == "LEGACY_EVIDENCE_UNKNOWN"
    assert not stopped["lineage"] and not stopped["evaluation"]
    assert load_lineage(memory, old["hypothesis_key"]) == before


@pytest.mark.parametrize("failure", ["admission", "split", "strategy", "result"])
def test_v33_t17_record_failure_publishes_only_the_committed_prefix(monkeypatch, failure):
    from poc.research.hypothesis_contract import LineageConflict

    original = mission.record_lineage

    def refuse(*args, **kw):
        stage = str(kw.get("stage"))
        if (
            failure == "admission"
            or stage
            == {
                "split": "PROTOCOL",
                "strategy": "STRATEGY_PARAMS",
                "result": "RESULT",
            }[failure]
        ):
            raise LineageConflict("immutable stage", code="DUPLICATE_STAGE")
        return original(*args, **kw)

    if failure == "admission" and hasattr(mission, "begin_lineage"):
        monkeypatch.setattr(mission, "begin_lineage", refuse)
    monkeypatch.setattr(mission, "record_lineage", refuse)
    env = e2e._env("write_" + failure)
    archive = _run(env["service"], env["spec"])
    assert archive["terminal_status"] == "FAILED"
    assert archive["reason"] == "UNKNOWN_FAULT"
    assert archive["failure_codes"] == ["DUPLICATE_STAGE"]
    assert (
        len(archive["lineage"]) == {"admission": 0, "split": 2, "strategy": 3, "result": 4}[failure]
    )
    assert archive["evaluation"] is None
    mutated = deepcopy(archive)
    mutated["failure_codes"] = ["NO_NEW_EVIDENCE"]
    _reject(mutated)


@pytest.mark.parametrize("stage", ["STRATEGY_PARAMS", "RESULT"])
def test_v33_t17_write_fault_after_training_probe_retains_comparison(monkeypatch, stage):
    import sqlite3

    original = mission.record_lineage
    hits = []

    def refuse(*args, **kw):
        if str(kw["stage"]) == stage:
            hits.append(kw["execution_id"] if "execution_id" in kw else kw["hypothesis_id"])
            if len(hits) == 2:
                raise sqlite3.OperationalError("synthetic SQLite write failure")
        return original(*args, **kw)

    monkeypatch.setattr(mission, "record_lineage", refuse)
    env = e2e._env("fault_" + stage, rounds=2, prices=e2e._LOSS_PRICES)
    result = env["service"].run(env["spec"])
    parent, failed = [entry["archive"] for entry in result["archives"]]
    assert len(hits) == 2
    assert mission.replay_frozen_round(failed, parent=parent)["terminal_status"] == "FAILED"
    assert failed["failure_codes"] == ["LINEAGE_STORAGE_ERROR"]
    assert failed["revision_probe"]["changed"]
    assert failed["snapshot_manifests"]["oos"] == []
    assert failed["evaluation"] is None
    assert failed["lineage"][-1]["stage"] == (
        "PROTOCOL" if stage == "STRATEGY_PARAMS" else "STRATEGY_PARAMS"
    )
    node = next(n for n in failed["nodes"] if n["state"] == "FAILED")
    assert node["failed_write"]["stage"] == stage
    if stage == "RESULT":
        assert node["failed_write"]["attempt_id"].endswith("-2")
        assert len(node["failed_write"]["evidence_digest"]) == 64
    for field in ("revision_probe", "train_data", "snapshot_manifests", "parent_artifact_digest"):
        modified = deepcopy(failed)
        modified[field] = None
        _reject(modified)
    del node["failed_write"]
    _reject(failed)


def test_v33_t17_new_journal_cannot_resume_a_finished_execution():
    original = e2e._env("owner_normal", mission_id="retained-ledger")
    first = _run(original["service"], original["spec"])
    memory = original["work"] / "memory.db"
    before = load_lineage(memory, first["hypothesis_key"])
    fresh = e2e._env("empty_journal", mission_id="retained-ledger")
    stopped = _run(_host_with_memory(fresh, memory), fresh["spec"])
    assert stopped["terminal_status"] == "FAILED"
    assert stopped["failure_codes"] == ["EXECUTION_CONFLICT"]
    assert stopped["lineage"] == []
    assert stopped["evaluation"] is stopped["protocol"] is None
    assert [call["role"] for call in stopped["role_calls"]] == ["A01", "A00", "A02"]
    assert load_lineage(memory, first["hypothesis_key"]) == before
    assert _run(original["service"], original["spec"]) == first


def test_v33_t17_stopped_proposal_binds_its_actual_duplicate_reference():
    host = e2e._env("dup_source", mission_id="observed-window")
    original = _run(host["service"], host["spec"])
    later = _run(host["service"], replace(host["spec"], mission_id="different-window"))
    assert later["hypothesis_key"] == original["hypothesis_key"]
    assert (
        later["lineage_binding"]["evidence_digest"]
        != original["lineage_binding"]["evidence_digest"]
    )
    fresh = e2e._env("dup_shared", mission_id="same-window")
    stopped = _run(_host_with_memory(fresh, host["work"] / "memory.db"), fresh["spec"])
    assert stopped["reason"] == "NO_NEW_EVIDENCE"
    assert (
        stopped["lineage_binding"]["parent_execution_id"]
        == original["lineage_binding"]["execution_id"]
    )
    swapped = deepcopy(stopped)
    swapped["lineage_binding"]["parent_execution_id"] = later["lineage_binding"]["execution_id"]
    _reject(swapped)
    assert "DUPLICATE_SOURCE_NOT_SUPPLIED" in mission.replay_frozen_round(stopped)["limitations"]
