"""T17 replay must infer required evidence from execution, including stopped rounds."""

from copy import deepcopy
from dataclasses import replace

import pytest

from poc.research import autonomous_mission as mission

from . import test_v33_mission_e2e as e2e


def _run(tmp_path_factory, name, *, missing_oos=False, unchanged=False, compute=None, **options):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(e2e, "_TMP", tmp_path_factory.mktemp("stage"))
        env = e2e._env(name, **options)
        spec = env["spec"]
        if compute is not None:
            spec = replace(spec, limits=replace(spec.limits, max_compute_runs=compute))
        if missing_oos:
            scan = mission.scan_lab_stocks
            scans = []

            def without_last_window(*args, **kwargs):
                scans.append(kwargs["sessions"])
                if len(scans) == spec.limits.rounds * 2:
                    raise OSError("synthetic OOS unavailable")
                return scan(*args, **kwargs)

            patch.setattr(mission, "scan_lab_stocks", without_last_window)
        if unchanged:
            original = e2e._role_body

            def same_strategy(variant, role, refs, context):
                return original(variant, role, refs, {} if role == "A04" else context)

            patch.setattr(e2e, "_role_body", same_strategy)
        result = env["service"].run(spec)
        assert not env["sent"]
        rounds = [entry["archive"] for entry in result["archives"]]
        assert len(rounds) == spec.limits.rounds
        return rounds


@pytest.fixture(scope="module")
def revisions(tmp_path_factory):
    return _run(tmp_path_factory, "complete", rounds=2, prices=e2e._LOSS_PRICES)


@pytest.fixture(scope="module")
def missing(tmp_path_factory):
    return _run(tmp_path_factory, "missing", rounds=2, prices=e2e._LOSS_PRICES, missing_oos=True)


def _replay(archive, parent=None):
    archive["replay"]["digest"] = e2e._replay_digest(archive)
    return mission.replay_frozen_round(archive, parent=parent)


@pytest.mark.parametrize(
    "remove",
    [
        ("revision_probe",),
        ("revision_probe", "train_data", "snapshot_manifests"),
        ("train_data",),
        ("snapshot_manifests",),
        ("parent_artifact_digest",),
        ("protocol",),
    ],
)
@pytest.mark.parametrize("with_parent", [False, True])
def test_v33_t17_probe_survives_missing_oos(missing, remove, with_parent):
    parent, child = missing
    assert child["reason"] == "DATA_UNAVAILABLE"
    assert child["revision_probe"]["changed"] and child["evaluation"] is None
    assert child["snapshot_manifests"]["oos"] == []
    assert child["lineage"][-1]["stage"] == "STRATEGY_PARAMS"
    archive = deepcopy(child)
    for key in remove:
        del archive[key]
    with pytest.raises(ValueError):
        _replay(archive, parent if with_parent else None)


@pytest.mark.parametrize("mutation", ["parent_version", "parent_spec", "hypothesis", "symbol"])
def test_v33_t17_rehashed_request_cannot_downgrade_probe(missing, mutation):
    parent, child = missing
    archive = deepcopy(child)
    call = archive["role_calls"][-1]
    assert call["role"] == "A04"
    del call["context"][mutation]
    archive["nodes"][5]["context"] = deepcopy(call["context"])
    call["request_digest"] = mission.RoleRequestV2(
        archive["mission_id"],
        2,
        call["task_id"],
        call["call_id"],
        mission.AgentId.A04,
        tuple(call["refs"]),
        call["context"],
    ).digest
    for key in ("revision_probe", "train_data", "snapshot_manifests"):
        archive[key] = None
    with pytest.raises(ValueError):
        _replay(archive, parent)


@pytest.mark.parametrize(
    "case,reason,options",
    [
        ("complete", "", {}),
        ("revised", None, {}),
        ("missing", "DATA_UNAVAILABLE", {}),
        ("first_missing", "DATA_UNAVAILABLE", {"missing_oos": True}),
        ("unchanged", "INEFFECTIVE_REVISION", {"rounds": 2, "unchanged": True}),
        ("budget", "BUDGET_EXHAUSTED", {"calls": 1}),
        ("strategy_budget", "BUDGET_EXHAUSTED", {"calls": 3}),
        ("probe_budget", "BUDGET_EXHAUSTED", {"rounds": 2, "compute": 2}),
        ("pool", "NO_OPPORTUNITY", {"volume": 0}),
        ("no_op", "A00_NO_OP", {"variant": "no_op"}),
        ("host_rejection", "ROLE_REJECTED", {"variant": "short_hypothesis"}),
        ("invalid", "STRATEGY_REJECTED", {"variant": "invalid_strategy_round1"}),
        ("repaired", None, {"variant": "invalid_strategy_round1", "rounds": 2}),
        ("archive_budget", "BUDGET_EXHAUSTED", {"calls": 4}),
        ("archive_rejected", "A09_REJECTED", {"variant": "archive_reject"}),
    ],
)
def test_v33_t17_replay_exact_stage_evidence(
    tmp_path_factory, revisions, missing, case, reason, options
):
    if case == "revised":
        rounds = revisions
    elif case == "missing":
        rounds = missing
    else:
        if options.get("rounds") == 2:
            options = {**options, "prices": e2e._LOSS_PRICES}
        rounds = _run(tmp_path_factory, case, **options)
    parent = rounds[0] if len(rounds) == 2 else None
    original = rounds[-1]
    if reason is None:
        assert original["terminal_status"] == "BACKTESTED"
    else:
        assert original["reason"] == reason
    result = mission.replay_frozen_round(original, parent=parent)
    assert result["digest"] == original["replay"]["digest"]
    assert result["parent_check"] == ("VERIFIED" if parent else "NOT_RUN")
    if case == "host_rejection":
        assert "HOST_REJECTED_PROPOSAL_ONLY" in result["limitations"]
    donor = revisions[1]
    accepted = []

    def reject(label, mutated):
        try:
            _replay(mutated, parent)
        except ValueError:
            return
        accepted.append(label)

    for key in (
        "opportunity",
        "decision",
        "selected_opportunity_id",
        "hypothesis",
        "hypothesis_key",
        "protocol",
        "search_scope",
        "parent_artifact_digest",
        "revision_probe",
        "train_data",
        "snapshot_manifests",
        "strategy",
        "candidate",
        "candidate_id",
        "parameters",
        "parameters_digest",
        "costs",
        "evaluation",
        "feedback",
        "risk",
        "disposition",
    ):
        archive = deepcopy(original)
        if original[key] is not None:
            archive[key] = None
            reject("cleared " + key, archive)
        else:
            assert donor[key] is not None
            archive[key] = donor[key]
            reject("injected " + key, archive)
        archive = deepcopy(original)
        del archive[key]
        reject("deleted " + key, archive)
    if original["snapshot_manifests"] and not original["evaluation"]:
        archive = deepcopy(original)
        archive["snapshot_manifests"]["oos"] = donor["snapshot_manifests"]["oos"]
        reject("unconsumed OOS", archive)
    if original["role_calls"]:
        archive = deepcopy(original)
        archive["role_calls"].pop()
        reject("removed final role receipt", archive)
    if original["lineage"]:
        archive = deepcopy(original)
        archive["lineage"].pop()
        reject("removed last stage", archive)
    if original["nodes"][-1]["state"] == "CANCELLED":
        archive = deepcopy(original)
        archive["nodes"][-1]["role_output"] = donor["disposition"]
        reject("cancelled role output", archive)
    assert not accepted, accepted


def test_v33_t17_probe_is_bound_to_current_training_only(missing, revisions):
    parent, child = missing
    for key in ("changed", "train_bars_digest"):
        archive = deepcopy(child)
        archive["revision_probe"][key] = False
        with pytest.raises(ValueError):
            _replay(archive, parent)
    archive = deepcopy(child)
    archive["snapshot_manifests"]["train"] = revisions[0]["snapshot_manifests"]["train"]
    with pytest.raises(ValueError):
        _replay(archive, parent)


def test_v33_t17_historical_scope_is_explicit(revisions):
    first, _ = revisions
    legacy = e2e._legacy_archive(first)
    checked = mission.replay_frozen_round(legacy)
    assert {"HISTORICAL_SCHEMA", "FEEDBACK_NOT_ATTESTED"} <= set(checked["limitations"])


@pytest.mark.parametrize("variant", ["short_hypothesis", "invalid_strategy_round1"])
def test_v33_t17_rejected_roles_cannot_publish_stage_results(tmp_path_factory, variant):
    (original,) = _run(tmp_path_factory, variant, variant=variant)
    for field, value in (
        ("role_output", original["opportunity"]),
        ("result_digest", "0" * 64),
        ("context", original["role_calls"][-1]["context"]),
    ):
        archive = deepcopy(original)
        (failure,) = [n for n in archive["nodes"] if n["state"] == "FAILED"]
        failure[field] = value
        with pytest.raises(ValueError):
            _replay(archive)


def test_v33_t17_legacy_stop_cannot_acquire_training_snapshots(tmp_path_factory, revisions):
    (original,) = _run(tmp_path_factory, "legacy_no_op", variant="no_op")
    legacy = e2e._legacy_archive(original)
    assert "HISTORICAL_SCHEMA" in mission.replay_frozen_round(legacy)["limitations"]
    legacy["snapshot_manifests"] = revisions[0]["snapshot_manifests"]
    with pytest.raises(ValueError):
        _replay(legacy)


@pytest.mark.parametrize("field", ["role_output", "refs", "context", "result_digest", "summary"])
def test_v33_t17_failed_backtest_rejects_successful_node_evidence(missing, field):
    parent, child = missing
    archive = deepcopy(child)
    assert archive["nodes"][6]["terminal_reason"] == "DATA_UNAVAILABLE"
    archive["nodes"][6][field] = parent["nodes"][6][field]
    with pytest.raises(ValueError):
        _replay(archive, parent)


@pytest.mark.parametrize("case", ["no_op", "unchanged", "empty_pool"])
def test_v33_t17_stopped_node_rejects_foreign_references(tmp_path_factory, revisions, case):
    options = {
        "no_op": {"variant": "no_op"},
        "unchanged": {"rounds": 2, "unchanged": True, "prices": e2e._LOSS_PRICES},
        "empty_pool": {"volume": 0},
    }
    rounds = _run(tmp_path_factory, case, **options[case])
    archive = deepcopy(rounds[-1])
    (stop,) = [n for n in archive["nodes"] if n["state"] == "SUCCEEDED" and n["terminal_reason"]]
    stop["refs"] = revisions[0]["evaluation"]["oos_refs"]
    with pytest.raises(ValueError):
        _replay(archive, rounds[0] if len(rounds) > 1 else None)
