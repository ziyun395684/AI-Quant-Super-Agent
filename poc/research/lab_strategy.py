"""LAB-only strategy compilation and verified loading; never execute model-supplied code."""

import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from poc.backtest.local_daily_close import close_ticks
from poc.replay.synthetic_matching import SyntheticBar
from poc.research.lab_spec import FEATURE_SEMANTICS, LAB_SPEC, validation_bounds
from poc.research.local_strategy_forge import (
    ForgedStrategy,
    evaluate_strategy_function,
    forge_strategy,
)
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

COMPILER = "lab-forge-ast-v1"
OPEN_COMPILER = "lab-forge-ast-v2"
# The accepted sets are derived from the one LAB spec, never restated here.
STOCK_FEATURES = tuple(LAB_SPEC["features"])
_IN_MODES = {"MOMENTUM": "breakout", "REVERSION": "reversion"}


def strategy_compiler(spec: dict) -> str:
    return OPEN_COMPILER if spec.get("feature") == "OPEN_DELTA" else COMPILER


def feature_semantics(feature: str) -> str:
    """Human meaning of a feature; OPEN_DELTA compares the close with the prior open."""
    if feature not in FEATURE_SEMANTICS:
        raise ValueError("unknown LAB feature")
    return FEATURE_SEMANTICS[feature]


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def target_units(
    code: str,
    bars: tuple[SyntheticBar, SyntheticBar],
    *,
    decision_time: datetime,
    units: int,
    drawdown_pct: int,
    feature: str = "CLOSE_DELTA",
) -> int:
    previous, current = bars
    if (
        feature not in STOCK_FEATURES
        or decision_time.utcoffset() is None
        or previous.instrument != current.instrument
        or not previous.event_time < current.event_time <= decision_time
        or max(previous.available_at, current.available_at) > decision_time
        or type(units) is not int
        or units not in (0, 1)
        or type(drawdown_pct) is not int
        or not 0 <= drawdown_pct <= 100
    ):
        raise ValueError("invalid LAB strategy context or future bar")
    if evaluate_strategy_function(code, "check_risk", {"drawdown_pct": drawdown_pct}) is not True:
        return 0
    signal = evaluate_strategy_function(
        code,
        "generate_signal",
        {
            "close_ticks": close_ticks(current.close),
            "reference_ticks": close_ticks(previous.close),
            **({"prior_open_ticks": close_ticks(previous.open)} if feature == "OPEN_DELTA" else {}),
        },
    )
    action = evaluate_strategy_function(code, "manage_position", signal, {"units": units})
    return {"OPEN_LONG": 1, "CLOSE_LONG": 0, "HOLD": units}[action]


@dataclass(frozen=True, slots=True)
class LabStrategyInput:
    protocol_id: str
    parameters_ref: str
    hypothesis_ref: str
    draft: dict


def read_strategy_input(
    register: SyntheticExperimentRegister, protocol_id: str, digest: str
) -> LabStrategyInput:
    protocol = register.protocol(protocol_id)
    if protocol.parameters_ref != digest or protocol_id != "SYNTH-LAB-" + digest[:40].upper():
        raise ValueError("LAB protocol binding mismatch")
    params = json.loads(register.evidence(digest))
    draft = params["draft"]
    if (
        params["format"] != "LAB_PROTOCOL_V1"
        or params["g6"] != "NOT_RUN"
        or params["admission"] != "INELIGIBLE"
        or protocol.hypothesis_ref != sha256(encode(draft)).hexdigest()
        or tuple(sorted(draft["train"] + params["oos"])) != protocol.snapshot_ids
        or datetime.fromisoformat(params["oos_cutoff"]) != protocol.frozen_at
        or protocol.evaluation_ref != sha256(b"lab-nonblind-oos-v1").hexdigest()
        or protocol.strategy_ref != sha256(b"lab-strategy-pending-v1").hexdigest()
    ):
        raise ValueError("LAB frozen protocol manifest mismatch")
    return LabStrategyInput(protocol_id, digest, protocol.hypothesis_ref, draft)


def compile_strategy(source: LabStrategyInput, spec: dict) -> ForgedStrategy:
    draft = source.draft
    bounds = validation_bounds()
    window = spec.get("window")
    feature = spec.get("feature", bounds["default_feature"])
    low, high = bounds["window_min"], bounds["window_max"]
    if (
        not isinstance(spec, dict)
        or not {"operator", "window"} <= spec.keys() <= {"operator", "window", "feature"}
        or feature not in STOCK_FEATURES
        or feature not in draft.get("allowed_features", ["CLOSE_DELTA"])
        or spec["operator"] != draft["method"]
        or spec["operator"] not in bounds["methods"]
        or type(window) is not int
        or not low <= window <= high
        or draft["lookback"] != [low, high]
        or draft["direction"] not in ("LONG_OR_FLAT", "LONG")
        or draft["max_position_units"] != 1
        or draft["max_trials"] != 1
    ):
        raise ValueError("LAB strategy violates preregistered bounds")
    config = draft["strategy_config"]
    forged = forge_strategy(
        mode=_IN_MODES[spec["operator"]],
        threshold_ticks=config["threshold_ticks"],
        fee_per_change=draft["cost"]["fee_ticks_per_unit_change"],
        initial_cash=config["initial_cash"],
        max_drawdown_pct=config["max_drawdown_pct"],
        reference_field="prior_open_ticks" if feature == "OPEN_DELTA" else "reference_ticks",
    )
    if not forged.passed or forged.repairs:
        raise ValueError("LAB strategy self-test failed")
    return forged


def load_lab_strategy(
    registry: LocalStrategyRegistry,
    register: SyntheticExperimentRegister,
    payload: dict,
    *,
    expected_digest: str,
) -> str:
    """Read back the recorded version, bound to the prior task result and protocol."""
    if sha256(encode(payload)).hexdigest() != expected_digest or payload[
        "compiler"
    ] != strategy_compiler(payload["spec"]):
        raise ValueError("LAB strategy evidence mismatch")
    source = read_strategy_input(register, payload["protocol_id"], payload["parameters_ref"])
    expected = compile_strategy(source, payload["spec"])
    version = registry.get_version(payload["strategy_id"], payload["version"])
    if (
        version.message != expected_digest
        or version.code != expected.code
        or version.code_digest != expected.code_digest
        or payload["code_digest"] != expected.code_digest
        or payload["tests"] != [item.name for item in expected.tests]
    ):
        raise ValueError("LAB strategy version, code or self-test evidence mismatch")
    return version.code
