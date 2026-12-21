"""T07 §5.3 pure schema contract, independent of the Mission service."""

import json
from pathlib import Path

import pytest

from poc.research.mission_spec import MissionSpecError, load_mission_spec, parse_mission_spec


def _spec():
    return {
        "schema": "MissionSpec.v33",
        "mission_id": "v33-lab-001",
        "mode": "AUTONOMOUS",
        "market": "STOCK",
        "periods": ["1d"],
        "model_source": "MOCK",
        "data_kind": "SYNTHETIC",
        "pool_ref": "fixture-stock-v33",
        "calendar_ref": "fixture-calendar-v33",
        "clock_policy_ref": "rolling-split-v2",
        "execution_ref": "next-close-fixture-v2",
        "evaluation_ref": "provisional-v33",
        "memory_mode": "VALIDATED_PLUS_OWN_PREVIOUS",
        "limits": {
            "rounds": 3,
            "candidate_count": 3,
            "strategy_trials_per_round": 3,
            "max_compute_runs": 120,
            "model_calls_per_round": 12,
            "tokens_per_round": 30000,
            "repair_per_artifact": 1,
            "concurrency": 1,
            "wall_seconds": 1800,
            "cost_minor": 0,
        },
        "allow_real_transport": False,
        "allow_blind": False,
        "allow_live_orders": False,
    }


def test_v33_t07_example_and_canonical_digest():
    body = _spec()
    spec = parse_mission_spec(json.dumps(body))
    example = load_mission_spec(Path(__file__).parents[2] / "config/examples/v33_lab.json")
    assert spec == example
    assert spec.to_dict() == body
    assert spec.limits.rounds == 3
    assert spec.periods == ("1d",)
    assert spec.digest == parse_mission_spec(json.dumps(body, sort_keys=True)).digest
    assert spec.digest.startswith("sha256:") and len(spec.digest) == 71
    changed = spec.to_dict()
    changed["limits"]["rounds"] = 4
    assert parse_mission_spec(json.dumps(changed)).digest != spec.digest
    assert spec.to_dict() == body


@pytest.mark.parametrize("field", list(_spec()))
def test_v33_t07_required_fields(field):
    body = _spec()
    del body[field]
    with pytest.raises(MissionSpecError):
        parse_mission_spec(json.dumps(body))


@pytest.mark.parametrize("field", list(_spec()["limits"]))
def test_v33_t07_required_limits(field):
    body = _spec()
    del body["limits"][field]
    with pytest.raises(MissionSpecError):
        parse_mission_spec(json.dumps(body))


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema", "MissionSpec.v32"),
        ("market", "stock"),
        ("mode", "MANUAL"),
        ("model_source", "REPLAY"),
        ("data_kind", "MOCK"),
        ("periods", "1d"),
        ("periods", []),
        ("periods", ["1d", "1d"]),
        ("periods", [1]),
        ("memory_mode", "ANY"),
        ("mission_id", ""),
        ("mission_id", "../abc"),
        ("pool_ref", "D:\\prices"),
        ("pool_ref", "../fixture"),
        ("calendar_ref", "file:///prices"),
        ("clock_policy_ref", "a/b"),
        ("execution_ref", "a\\b"),
        ("evaluation_ref", "a b"),
        ("allow_real_transport", 0),
        ("allow_blind", "false"),
        ("allow_live_orders", True),
        ("allow_real_transport", True),
        ("unknown_field", "denied"),
        ("limits", []),
    ],
)
def test_v33_t07_invalid_field(field, value):
    body = _spec()
    body[field] = value
    with pytest.raises(MissionSpecError):
        parse_mission_spec(json.dumps(body))


@pytest.mark.parametrize(
    "field,value",
    [
        ("cost_minor", -1),
        ("rounds", 0),
        ("candidate_count", -1),
        ("strategy_trials_per_round", True),
        ("max_compute_runs", 1.5),
        ("model_calls_per_round", "12"),
        ("tokens_per_round", None),
        ("repair_per_artifact", 0),
        ("concurrency", False),
        ("wall_seconds", 0),
        ("unknown", 1),
        ("cost_minor", False),
    ],
)
def test_v33_t07_invalid_limit(field, value):
    body = _spec()
    body["limits"][field] = value
    with pytest.raises(MissionSpecError):
        parse_mission_spec(json.dumps(body))


@pytest.mark.parametrize(
    "raw",
    [
        '{"schema":"MissionSpec.v33",' + json.dumps(_spec())[1:],
        json.dumps(_spec()).replace('"rounds": 3', '"rounds": 3, "rounds": 3'),
        json.dumps(_spec()).replace('"rounds": 3', '"rounds": NaN'),
        json.dumps(_spec()).replace('"rounds": 3', '"rounds": Infinity'),
        "null",
        "[]",
        "{",
        b"\xff",
    ],
)
def test_v33_t07_invalid_json(raw):
    with pytest.raises(MissionSpecError):
        parse_mission_spec(raw)


@pytest.mark.parametrize("mode", ["AUTONOMOUS", "GUIDED", "APPROVAL"])
@pytest.mark.parametrize(
    "source", ["NONE", "MOCK", "TEST_TRANSPORT", "LOCAL_REAL", "EXTERNAL_AUTHORIZED"]
)
@pytest.mark.parametrize("data", ["SYNTHETIC", "LOCAL_HISTORY", "RESTRICTED_BLIND"])
def test_v33_t07_independent_classifications(mode, source, data):
    body = _spec()
    body.update(mode=mode, model_source=source, data_kind=data)
    spec = parse_mission_spec(json.dumps(body))
    assert (spec.mode, spec.model_source, spec.data_kind) == (mode, source, data)
    # Classification is not authorization; a real category does not enable transport.
    assert not spec.allow_real_transport
    assert not spec.allow_blind
    assert not spec.allow_live_orders


def test_v33_t07_real_request_is_not_runtime_authorization():
    body = _spec()
    body.update(model_source="EXTERNAL_AUTHORIZED", allow_real_transport=True, allow_blind=True)
    body["limits"]["cost_minor"] = 25
    spec = parse_mission_spec(json.dumps(body))
    assert spec.allow_real_transport and spec.allow_blind
    assert spec.limits.cost_minor == 25
    assert spec.data_kind == "SYNTHETIC"
    assert not spec.allow_live_orders


def test_v33_t07_missing_spec_file(tmp_path):
    with pytest.raises(MissionSpecError):
        load_mission_spec(tmp_path / "missing.json")
