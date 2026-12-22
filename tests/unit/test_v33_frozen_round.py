"""Re-sign the outer envelope and exercise the independent business checks."""

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from poc.research import autonomous_mission as mission
from poc.research import strategy_runtime

from .test_v33_mission_e2e import _LOSS_PRICES, _env, _replay_digest


def _run(name, **kwargs):
    env = _env(f"frozen_{name}", **kwargs)
    return [item["archive"] for item in env["service"].run(env["spec"])["archives"]]


def _resign(archive):
    archive["replay"]["digest"] = _replay_digest(archive)
    return archive


@pytest.fixture(scope="module")
def loss_rounds():
    return _run("loss", rounds=2, prices=_LOSS_PRICES)


@pytest.mark.parametrize(
    "field",
    [
        "cash",
        "units",
        "equity",
        "fill",
        "oos",
        "cutoff",
        "oos_refs",
        "snapshot_ids",
        "attempt_id",
        "result_digest",
        "lineage",
        "feedback_reason",
        "gate",
        "role_context",
    ],
)
def test_v33_t17_reject_inconsistent_rehashed_evidence(loss_rounds, field):
    archive = deepcopy(loss_rounds[0])
    evaluation = archive["evaluation"]
    if field in ("cash", "units", "equity"):
        evaluation["rows"][0][field] += 1
    elif field == "fill":
        evaluation["rows"][1]["fill"] = None
    elif field == "oos":
        archive["window"]["oos"] = archive["window"]["train"]
    elif field == "cutoff":
        archive["window"]["cutoff"] = archive["window"]["oos"][0]
    elif field == "oos_refs":
        evaluation["oos_refs"][0] = "a" * 64
    elif field == "snapshot_ids":
        archive["protocol"]["snapshot_ids"][0] = "b" * 64
    elif field == "attempt_id":
        evaluation["attempt_id"] += "-OTHER"
    elif field == "result_digest":
        archive["nodes"][6]["result_digest"] = "0" * 64
    elif field == "lineage":
        archive["lineage"][-1]["payload_digest"] = "f" * 64
    elif field == "feedback_reason":
        archive["reason"] = ""
    elif field == "gate":
        archive["gates"]["G6"] = "PASS"
    elif field == "role_context":
        archive["role_calls"][-1]["context"]["fills"] += 1
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive))


def test_v33_t17_chain_replay_checks_parent_and_feedback(loss_rounds):
    first, second = loss_rounds
    assert mission.replay_frozen_round(second)["parent_check"] == "NOT_RUN"
    assert mission.replay_frozen_round(second, parent=first)["parent_check"] == "VERIFIED"
    bad = deepcopy(first)
    bad["limits"]["tokens_per_round"] += 1
    with pytest.raises(ValueError):
        mission.replay_frozen_round(second, parent=_resign(bad))
    bad = deepcopy(second)
    a00 = next(call for call in bad["role_calls"] if call["role"] == "A00")
    a00["context"]["parent_feedback"]["fills"] += 1
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(bad), parent=first)
    bad = deepcopy(second)
    bad["previous_archive_digest"] = "0" * 64
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(bad))


def test_v33_t17_replay_unaccepted_settled_hypothesis():
    (archive,) = _run("short", variant="short_hypothesis")
    assert archive["hypothesis"] is None and archive["evaluation"] is None
    assert archive["role_calls"][-1]["status"] == "SETTLED"
    assert mission.replay_frozen_round(archive)["terminal_status"] == "FAILED"
    archive["schema"] = "AutonomousRoundArchive.v2"
    assert mission.replay_frozen_round(_resign(archive))["limitations"]
    archive["failure_codes"] = ["OTHER"]
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive))


def test_v33_t17_no_evaluation_cannot_claim_feedback():
    (archive,) = _run("noeval", variant="no_op")
    assert archive["evaluation"] is None
    archive["feedback"] = {"reason": "BACKTEST_LOSS"}
    with pytest.raises(ValueError, match="without an evaluation cannot carry feedback"):
        mission.replay_frozen_round(_resign(archive))


def test_v33_t17_replay_after_downstream_rejection():
    (archive,) = _run("rejected", variant="archive_reject")
    assert archive["evaluation"] and archive["reason"] == "A09_REJECTED"
    assert mission.replay_frozen_round(archive)["terminal_status"] == "FAILED"


def test_v33_t17_reject_holding_above_scope_at_normal_entry():
    (archive,) = _run("above", variant="above_scope")
    assert archive["hypothesis"]["holding"] > archive["search_scope"]["max_holding_sessions"]
    assert archive["terminal_status"] == "FAILED"
    assert "HOLDING_EXCEEDS_SCOPE" in archive["failure_codes"]
    assert archive["candidate"] is archive["evaluation"] is None
    assert mission.replay_frozen_round(archive)["terminal_status"] == "FAILED"


def test_v33_t17_completion_clock_follows_execution(monkeypatch):
    observed = []
    replay = strategy_runtime.replay_strategy

    def timed(*args, **kwargs):
        result = replay(*args, **kwargs)
        observed.append(datetime.now(UTC))
        return result

    monkeypatch.setattr(strategy_runtime, "replay_strategy", timed)
    (archive,) = _run("clock")
    evaluation = archive["evaluation"]
    assert len(observed) == 1
    assert datetime.fromisoformat(evaluation["started_at"]) <= observed[0]
    assert observed[0] <= datetime.fromisoformat(evaluation["finished_at"])


def test_v33_t17_probe_is_recomputed_from_training_snapshots(loss_rounds):
    first, second = loss_rounds
    assert second["revision_probe"]["changed"]
    for field in ("revision", "parent", "changed", "train_bars_digest"):
        archive = deepcopy(second)
        probe = archive["revision_probe"]
        if field in ("parent", "revision"):
            probe[field][-1]["target"] = -999
        else:
            probe[field] = False
        with pytest.raises(ValueError, match="revision probe"):
            mission.replay_frozen_round(_resign(archive), parent=first)
    archive = deepcopy(second)
    archive["snapshot_manifests"]["train"].reverse()
    with pytest.raises(ValueError, match="snapshot"):
        mission.replay_frozen_round(_resign(archive), parent=first)


def test_v33_t17_rehashed_parent_cannot_drive_next_tick():
    import json
    from hashlib import sha256

    from sqlalchemy import text

    env = _env("frozen_tampered_parent", prices=_LOSS_PRICES, rounds=2)
    service, spec = env["service"], env["spec"]
    service.start(spec)
    service.tick(spec.mission_id)
    previous = service.archive(spec.mission_id)["archives"][0]["archive"]
    previous["evaluation"]["rows"][0]["cash"] += 1
    raw = json.dumps(_resign(previous), sort_keys=True, separators=(",", ":")).encode()
    with env["host"].journal.engine.begin() as conn:
        conn.execute(
            text("UPDATE aqs_lab_archives SET payload=:payload,digest=:digest WHERE mission=:id"),
            {"payload": raw, "digest": sha256(raw).hexdigest(), "id": spec.mission_id},
        )
    sent = list(env["seen"])
    assert service.status(spec.mission_id)["reason"] == "ARCHIVE_EVIDENCE_MISMATCH"
    with pytest.raises(ValueError, match="archive evidence mismatch"):
        service.tick(spec.mission_id)
    assert env["seen"] == sent


def test_v33_t17_no_op_after_diagnosed_loss(monkeypatch):
    from . import test_v33_mission_e2e as e2e

    base = e2e._role_body

    def abstain(variant, role, refs, context):
        if role == "A00" and context.get("parent_reason"):
            return base("no_op", role, refs, {**context, "required_actions": []})
        return base(variant, role, refs, context)

    monkeypatch.setattr(e2e, "_role_body", abstain)
    first, second = _run("no_revision", rounds=2, prices=_LOSS_PRICES)
    assert first["reason"] == "BACKTEST_LOSS"
    assert second["reason"] == "A00_NO_OP" and second["evaluation"] is None
    assert second["decision"]["rejected_reasons"]
    assert mission.replay_frozen_round(second, parent=first)["parent_check"] == "VERIFIED"


@pytest.mark.parametrize(
    ("status", "reason", "code"),
    [
        ("NO_OP", "A00_NO_OP", "NO_OP"),
        ("CANCELLED", "A00_STOP", "STOP"),
        ("FAILED", "STRATEGY_REJECTED", "INVALID_FIELD"),
    ],
)
def test_review_completed_execution_cannot_change_terminal(loss_rounds, status, reason, code):
    first, second = loss_rounds
    archive = deepcopy(second)
    archive.update(terminal_status=status, reason=reason, failure_codes=[code])
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive), parent=first)


@pytest.mark.parametrize("field", ["cost", "compute", "tokens", "node", "session"])
def test_review_reject_contradictory_node_or_budget(loss_rounds, field):
    archive = deepcopy(loss_rounds[0])
    if field == "cost":
        archive["role_calls"][0]["cost_minor"] = 4500
    elif field == "tokens":
        archive["role_calls"][0]["input_tokens"] = archive["limits"]["tokens_per_round"]
    elif field == "compute":
        archive["limits"]["max_compute_runs"] = 0
    elif field == "session":
        archive["nodes"][0]["role_output"]["window"]["as_of"] = archive["window"]["oos"][0]
    else:
        archive["nodes"][3]["result_digest"] = "a" * 64
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive))


@pytest.mark.parametrize("role", ["A00", "A02", "A04"])
def test_review_reject_rehashed_context_contradictions(loss_rounds, role):
    first, second = loss_rounds
    archive = deepcopy(second)
    call = next(c for c in archive["role_calls"] if c["role"] == role)
    node = next(n for n in archive["nodes"] if n["task_id"] == call["task_id"])
    if role == "A00":
        call["context"]["opportunities"][0]["close_change"] = "9000"
    else:
        call["context"]["parent_reason"] = "UNKNOWN_FAULT"
    node["context"] = deepcopy(call["context"])
    call["request_digest"] = mission.RoleRequestV2(
        archive["mission_id"],
        2,
        node["task_id"],
        call["call_id"],
        mission.AgentId(role),
        tuple(call["refs"]),
        call["context"],
    ).digest
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive), parent=first)


def test_review_outside_hypothesis_never_runs_on_training_probe(monkeypatch):
    from . import test_v33_mission_e2e as e2e

    original = e2e._role_body
    actual = mission.replay_strategy
    observed = []

    def disallowed(variant, role, refs, context):
        body = original(variant, role, refs, context)
        if role == "A04" and context.get("action") == "CHANGE_METHOD":
            body["entry"] = ["gt", ["field", "high"], ["int", 0]]
        return body

    def record(compiled, *args, **kwargs):
        observed.append(compiled.spec["entry"])
        return actual(compiled, *args, **kwargs)

    monkeypatch.setattr(e2e, "_role_body", disallowed)
    monkeypatch.setattr(mission, "replay_strategy", record)
    first, second = _run("probe_scope", rounds=2, prices=_LOSS_PRICES)
    assert second["failure_codes"] == ["FEATURE_NOT_PERMITTED"]
    assert second["evaluation"] is None
    assert mission.replay_frozen_round(second, parent=first)["parent_check"] == "VERIFIED"
    assert ["gt", ["field", "high"], ["int", 0]] not in observed


@pytest.mark.parametrize("field", ["pool_digest", "order", "double_reject", "price"])
def test_review_pool_and_call_integrity(loss_rounds, field):
    archive = deepcopy(loss_rounds[0])
    calls = archive["role_calls"]
    if field == "pool_digest":
        archive["nodes"][0]["result_digest"] = "1" * 64
    elif field == "order":
        calls.reverse()
    elif field == "double_reject":
        calls.insert(0, dict(calls[0], status="REJECTED"))
    else:
        for call, name in zip(calls[:2], ["candidates", "opportunities"], strict=True):
            call["context"][name][0]["close_change"] = "9000"
            node = next(n for n in archive["nodes"] if n["task_id"] == call["task_id"])
            node["context"] = deepcopy(call["context"])
            call["request_digest"] = mission.RoleRequestV2(
                archive["mission_id"],
                1,
                node["task_id"],
                call["call_id"],
                mission.AgentId(call["role"]),
                tuple(call["refs"]),
                call["context"],
            ).digest
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive))


@pytest.mark.parametrize("index", [6, 7])
@pytest.mark.parametrize("field", ["refs", "context"])
def test_review_host_request_evidence(loss_rounds, index, field):
    archive = deepcopy(loss_rounds[0])
    node = archive["nodes"][index]
    if field == "refs":
        node["refs"] = ["OTHER"]
    else:
        node["context"]["candidate_id" if index == 6 else "risk_status"] = "OTHER"
    with pytest.raises(ValueError):
        mission.replay_frozen_round(_resign(archive))


def test_review_stopped_revision_retains_verified_prefix(monkeypatch):
    from . import test_v33_mission_e2e as e2e

    original = e2e._role_body

    def unchanged(variant, role, refs, context):
        if role == "A04":
            return original("normal", role, refs, {})
        return original(variant, role, refs, context)

    monkeypatch.setattr(e2e, "_role_body", unchanged)
    first, second = _run("stopped_revision", rounds=2, prices=_LOSS_PRICES)
    assert second["reason"] == "INEFFECTIVE_REVISION" and second["evaluation"] is None
    assert mission.replay_frozen_round(second, parent=first)["parent_check"] == "VERIFIED"
    accepted = []
    for field in ("parent", "protocol", "lineage", "digest", "risk", "parent_version"):
        archive = deepcopy(second)
        if field == "parent":
            archive["parent_artifact_digest"] = "1" * 64
        if field == "protocol":
            archive["protocol"]["hypothesis_ref"] = "2" * 64
        if field == "lineage":
            archive["lineage"] = []
        if field == "digest":
            archive["lineage"][0]["payload_digest"] = "4" * 64
        if field == "risk":
            archive["risk"] = first["risk"]
        if field == "parent_version":
            archive["parent_artifact_digest"] = None
        try:
            mission.replay_frozen_round(_resign(archive), parent=first)
        except ValueError:
            continue
        accepted.append(field)
    assert not accepted
