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
