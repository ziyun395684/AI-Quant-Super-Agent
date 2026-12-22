"""T15: strategy artifact versions, candidate sealing and the host position controller."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from poc.data.synthetic_pit import (
    CloseRevision,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research import strategy_spec_v2 as ss
from poc.research.feature_ops import DEFAULT_REGISTRY
from poc.research.hypothesis_contract import Hypothesis, hypothesis_key
from poc.research.local_strategy_registry import LocalStrategyRegistry, register_artifact_v2
from poc.research.strategy_runtime import (
    ENGINE_REF,
    CostModel,
    PositionLimits,
    ReplayConfig,
    SearchScope,
    StrategyRuntimeRejected,
    apply_position_limits,
    compile_strategy_artifact,
    evaluate_candidate_oos,
    legacy_replay_result,
    replay_strategy,
    seal_candidate,
)
from poc.research.synthetic_experiment_register import (
    CandidateManifest,
    FrozenProtocol,
    OutcomeKind,
    SyntheticExperimentRegister,
)

EVENT = datetime(2024, 1, 2, 7, tzinfo=UTC)
FROZEN_AT = EVENT + timedelta(minutes=1)
SEALED_AT = FROZEN_AT + timedelta(minutes=1)
START = SEALED_AT + timedelta(minutes=1)
END = START + timedelta(minutes=1)
PROTOCOL = "SYNTH-T15-PROTOCOL"
CANDIDATE = "CAND-T15-1"

_TMP_BASE = (
    Path(__file__).resolve().parents[2]
    / "artifacts"
    / "v33"
    / "W02FIX"
    / "T15"
    / "_pytest_tmp"
)


@pytest.fixture
def workdir(request):
    path = _TMP_BASE / request.node.name
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _digest(label: str) -> str:
    return sha256(label.encode()).hexdigest()


def _hypothesis(**overrides) -> Hypothesis:
    raw = {
        "mechanism": "Volume expansion predicts continuation.",
        "alternative": "Volume expansion is noise and reverses.",
        "domain": "STOCK",
        "signal_time": "next-close",
        "direction": "LONG",
        "holding": 4,
        "benchmark": "SYNTH-T15-BENCHMARK",
        "prediction": "Positive net return over the holding window.",
        "falsifier": "Negative mean net return after costs.",
        "permitted_features": ("close", "volume_lots"),
        "parameter_space": {"threshold": [500, 3000]},
        "negative_control": "Shuffled session order.",
        "title": "T15 test hypothesis",
    }
    raw.update(overrides)
    return Hypothesis(**raw)


def _scope(**overrides) -> SearchScope:
    raw = {
        "allowed_operators": tuple(DEFAULT_REGISTRY.names()),
        "max_depth": ss.MAX_DEPTH,
        "max_nodes": ss.MAX_NODES,
        "max_window": ss.MAX_WINDOW,
        "max_warmup": ss.MAX_WARMUP,
        "max_holding_sessions": ss.MAX_HELD_SESSIONS,
        "markets": ("STOCK",),
        "periods": ("1d",),
        "sizing_min_bps": ss.MIN_WEIGHT_BPS,
        "sizing_max_bps": ss.MAX_WEIGHT_BPS,
        "allowed_features": ("close", "volume_lots"),
    }
    raw.update(overrides)
    return SearchScope(**raw)


def _spec(
    *,
    entry: object = None,
    exit: object = None,
    sizing_bps: int = 5000,
    execution_ref: str = "next-close-v2",
    risk_ref: str = "host-policy-fixture-v2",
    max_holding_sessions: int | None = None,
) -> dict:
    spec = {
        "schema": "StrategySpec.v2",
        "market": "STOCK",
        "period": "1d",
        "entry": entry
        if entry is not None
        else ["gt", ["field", "volume_lots"], ["int", 1000]],
        "exit": exit
        if exit is not None
        else ["or", ["ge", ["held_sessions"], ["int", 4]], ["lt", ["field", "close"], ["int", 0]]],
        "sizing": {"kind": "target_weight_bps", "value": sizing_bps},
        "execution_ref": execution_ref,
        "risk_ref": risk_ref,
    }
    if max_holding_sessions is not None:
        spec["max_holding_sessions"] = max_holding_sessions
    return spec


def _bars(close: list[int], volume: list[int]) -> list[dict]:
    return [
        {
            "session": index,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume_lots": vol,
        }
        for index, (price, vol) in enumerate(zip(close, volume, strict=True))
    ]


def _hand_bars() -> list[dict]:
    return _bars(
        [100, 100, 200, 200, 200, 200, 200, 200],
        [2000, 2000, 2000, 2000, 2000, 2000, 2000, 500],
    )


def _freeze_protocol(
    db: Path,
    *,
    hypothesis: Hypothesis,
    scope: SearchScope,
    protocol_id: str = PROTOCOL,
    evaluation_ref: str | None = None,
    strategy_ref: str | None = None,
    frozen_at: datetime = FROZEN_AT,
) -> tuple[SyntheticExperimentRegister, FrozenProtocol]:
    key = PointKey("SYNTH-BAR", EVENT)
    row = CloseRevision(key, frozen_at, frozen_at, 123)
    dataset = SyntheticCloseVersion(dataset_version=1, batches=[SyntheticBatch((row,))])
    snapshot_id = SyntheticSnapshotStore(db).save(dataset.freeze([key], as_of=frozen_at))
    protocol = FrozenProtocol(
        protocol_id,
        frozen_at,
        hypothesis_key(hypothesis),
        evaluation_ref or _digest("evaluation"),
        strategy_ref or _digest("strategy"),
        scope.digest,
        (snapshot_id,),
    )
    register = SyntheticExperimentRegister(db)
    register.freeze(protocol)
    return register, protocol


def _config(**overrides) -> ReplayConfig:
    raw = {
        "initial_cash": 100_000,
        "initial_units": 0,
        "lot_size": 100,
        "max_portfolio_units": 1000,
        "max_single_units": 1000,
        "sellable_overrides": (),
        "price_field": "close",
    }
    raw.update(overrides)
    return ReplayConfig(**raw)


def _setup_artifact(db: Path, *, spec: dict | None = None):
    hypothesis = _hypothesis()
    scope = _scope()
    register, protocol = _freeze_protocol(db, hypothesis=hypothesis, scope=scope)
    registry = LocalStrategyRegistry(db)
    artifact = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=protocol.protocol_id,
        hypothesis=hypothesis,
        scope=scope,
        spec=spec or _spec(),
        strategy_id="T15-RUNTIME",
        model_call_ref="model-call-1",
        message="initial",
        created_at=SEALED_AT,
    )
    return register, registry, hypothesis, scope, protocol, artifact


def _seal(db: Path, *, parameters: object = None, train_data: object = None):
    register, registry, hypothesis, scope, protocol, artifact = _setup_artifact(db)
    params = {"threshold": 1000} if parameters is None else parameters
    data = {"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]} if train_data is None else train_data
    candidate = seal_candidate(
        register=register,
        registry=registry,
        candidate_id=CANDIDATE,
        protocol_id=protocol.protocol_id,
        artifact=artifact,
        hypothesis=hypothesis,
        scope=scope,
        parameters=params,
        costs_ref="COSTS-T15",
        costs=CostModel(buy_fee_ticks_per_unit=0, sell_fee_ticks_per_unit=0),
        train_data=data,
        benchmark_ref="BENCH-T15",
        engine_ref=ENGINE_REF,
        sealed_at=SEALED_AT,
    )
    return register, registry, hypothesis, scope, protocol, artifact, candidate


def test_v33_t15_position_controller_limits_short_and_priority() -> None:
    base = {
        "cash": 1_000_000,
        "sellable_units": 1000,
        "lot_size": 100,
        "max_portfolio_units": 900,
        "max_single_units": 400,
        "price_ticks": 100,
    }
    step = apply_position_limits(
        PositionLimits(**base),
        target_units=1000,
        current_units=0,
        risk_exit=False,
        exit_signal=False,
    )
    assert step.bounded_target_units == 400
    assert step.order_intent == "BUY"
    assert step.fill_units == 400
    assert "SINGLE_NAME_CAP" in step.difference_reason

    portfolio = apply_position_limits(
        PositionLimits(**{**base, "max_single_units": 1000}),
        target_units=1000,
        current_units=0,
        risk_exit=False,
        exit_signal=False,
    )
    assert portfolio.bounded_target_units == 900
    assert "PORTFOLIO_CAP" in portfolio.difference_reason

    cash = apply_position_limits(
        PositionLimits(**{**base, "cash": 25_000, "max_single_units": 1000}),
        target_units=1000,
        current_units=0,
        risk_exit=False,
        exit_signal=False,
    )
    assert cash.bounded_target_units == 200
    assert cash.fill_units == 200
    assert "CASH_LIMIT" in cash.difference_reason
    assert "LOT_SIZE" in cash.difference_reason

    lot = apply_position_limits(
        PositionLimits(**{**base, "max_single_units": 1000}),
        target_units=250,
        current_units=0,
        risk_exit=False,
        exit_signal=False,
    )
    assert lot.bounded_target_units == 200
    assert "LOT_SIZE" in lot.difference_reason

    restricted = apply_position_limits(
        PositionLimits(**{**base, "sellable_units": 200}),
        target_units=0,
        current_units=500,
        risk_exit=False,
        exit_signal=False,
    )
    assert restricted.bounded_target_units == 300
    assert restricted.order_intent == "SELL"
    assert restricted.fill_units == -200
    assert "SELLABLE_LIMIT" in restricted.difference_reason

    risk = apply_position_limits(
        PositionLimits(**base),
        target_units=500,
        current_units=300,
        risk_exit=True,
        exit_signal=True,
    )
    assert risk.bounded_target_units == 0
    assert risk.order_intent == "SELL"
    assert risk.fill_units == -300
    assert "RISK_EXIT" in risk.difference_reason
    assert "EXIT_SIGNAL" not in risk.difference_reason

    exit_step = apply_position_limits(
        PositionLimits(**base),
        target_units=300,
        current_units=300,
        risk_exit=False,
        exit_signal=True,
    )
    assert exit_step.bounded_target_units == 0
    assert "EXIT_SIGNAL" in exit_step.difference_reason

    with pytest.raises(StrategyRuntimeRejected) as exc:
        apply_position_limits(
            PositionLimits(**base),
            target_units=-1,
            current_units=0,
            risk_exit=False,
            exit_signal=False,
        )
    assert exc.value.code == "SHORT_NOT_ALLOWED"

    for bad in (
        {**base, "max_single_units": None},
        {**base, "max_single_units": 0},
        {**base, "max_portfolio_units": None},
        {**base, "max_portfolio_units": -5},
        {**base, "lot_size": 0},
        {**base, "price_ticks": 0},
        {**base, "cash": -1},
    ):
        with pytest.raises(StrategyRuntimeRejected) as exc:
            PositionLimits(**bad)  # type: ignore[arg-type]
        assert exc.value.code == "INVALID_LIMIT"


def test_v33_t15_hand_calculated_ledger_and_roundtrip(workdir) -> None:
    db = workdir / "research.sqlite"
    _register, registry, _, _, _protocol, artifact = _setup_artifact(db)
    bars = _hand_bars()
    config = _config(sellable_overrides=((6, 100),))
    compiled = ss.compile_strategy_spec(json.loads(artifact.spec_json))
    result = replay_strategy(compiled, bars, config)
    rows = result.rows
    assert [row["fill"]["fill_units"] if row["fill"] else 0 for row in rows] == [
        0,
        500,
        0,
        -125,
        0,
        0,
        -100,
        -275,
    ]
    assert rows[0]["pending_target_units"] == 500
    assert rows[1]["cash"] == 50_000 and rows[1]["units"] == 500
    assert rows[2]["equity"] == 150_000 and rows[2]["pending_target_units"] == 375
    assert rows[3]["units"] == 375 and rows[3]["cash"] == 75_000
    assert rows[5]["fill"] is None and rows[5]["pending_target_units"] == 0
    assert "SELLABLE_LIMIT" in rows[6]["fill"]["difference_reason"]
    assert rows[6]["units"] == 275 and rows[6]["cash"] == 95_000
    assert rows[7]["units"] == 0 and rows[7]["cash"] == 150_000
    assert result.summary["final_cash"] == 150_000
    assert result.summary["final_units"] == 0
    assert result.summary["net_return"] == "1/2"

    reloaded = json.loads(artifact.spec_json)
    recompiled = ss.compile_strategy_spec(reloaded)
    rerun = replay_strategy(recompiled, bars, config)
    assert rerun.ledger_digest == result.ledger_digest
    assert rerun.summary == result.summary
    assert registry.get_artifact_v2(artifact.strategy_id, artifact.version) == artifact


def test_v33_t15_compile_requires_frozen_scope_and_versioning(workdir) -> None:
    db = workdir / "research.sqlite"
    hypothesis = _hypothesis()
    scope = _scope()
    registry = LocalStrategyRegistry(db)

    # No protocol yet: compilation is refused.
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=SyntheticExperimentRegister(db),
            registry=registry,
            protocol_id=PROTOCOL,
            hypothesis=hypothesis,
            scope=scope,
            spec=_spec(),
            strategy_id="T15-RUNTIME",
            model_call_ref="call-1",
        )
    assert exc.value.code == "PROTOCOL_NOT_FROZEN"

    register, _protocol = _freeze_protocol(db, hypothesis=hypothesis, scope=scope)
    artifact = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=PROTOCOL,
        hypothesis=hypothesis,
        scope=scope,
        spec=_spec(),
        strategy_id="T15-RUNTIME",
        model_call_ref="call-1",
        message="initial",
        created_at=SEALED_AT,
    )
    assert artifact.version == 1 and artifact.parent_version is None
    again = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=PROTOCOL,
        hypothesis=hypothesis,
        scope=scope,
        spec=_spec(),
        strategy_id="T15-RUNTIME",
        model_call_ref="call-1",
        message="initial",
        created_at=SEALED_AT + timedelta(minutes=5),
    )
    assert again == artifact
    repair = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=PROTOCOL,
        hypothesis=hypothesis,
        scope=scope,
        spec=_spec(exit=["ge", ["held_sessions"], ["int", 3]]),
        strategy_id="T15-RUNTIME",
        model_call_ref="call-2",
        parent_version=1,
        message="exit repair",
        created_at=SEALED_AT + timedelta(minutes=6),
    )
    assert repair.version == 2 and repair.parent_version == 1
    assert repair.message == "exit repair"
    assert registry.get_artifact_v2("T15-RUNTIME", 1) == artifact
    assert registry.list_versions("T15-RUNTIME") == ()

    # Artifact earlier than the frozen protocol is a future/chronology violation.
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=register,
            registry=registry,
            protocol_id=PROTOCOL,
            hypothesis=hypothesis,
            scope=scope,
            spec=_spec(),
            strategy_id="OTHER",
            model_call_ref="call-3",
            created_at=FROZEN_AT - timedelta(seconds=1),
        )
    assert exc.value.code == "ARTIFACT_PRECEDES_PROTOCOL"

    # Hypothesis binding.
    other = _hypothesis(holding=5)
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=register,
            registry=registry,
            protocol_id=PROTOCOL,
            hypothesis=other,
            scope=scope,
            spec=_spec(),
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "HYPOTHESIS_NOT_FROZEN"

    # Search-scope binding.
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=register,
            registry=registry,
            protocol_id=PROTOCOL,
            hypothesis=hypothesis,
            scope=_scope(max_nodes=2),
            spec=_spec(),
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "SEARCH_SCOPE_NOT_FROZEN"

    # Every restriction is checked after a matching protocol freeze.
    narrow_scope = _scope(max_nodes=2)
    narrow_register, _ = _freeze_protocol(
        db,
        hypothesis=hypothesis,
        scope=narrow_scope,
        protocol_id="SYNTH-T15-NODES",
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=narrow_register,
            registry=registry,
            protocol_id="SYNTH-T15-NODES",
            hypothesis=hypothesis,
            scope=narrow_scope,
            spec=_spec(),
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "NODES_EXCEED_SCOPE"

    op_scope = _scope(allowed_operators=("field", "int", "held_sessions"))
    op_register, _ = _freeze_protocol(
        db, hypothesis=hypothesis, scope=op_scope, protocol_id="SYNTH-T15-OPS"
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=op_register,
            registry=registry,
            protocol_id="SYNTH-T15-OPS",
            hypothesis=hypothesis,
            scope=op_scope,
            spec=_spec(),
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "OPERATOR_NOT_IN_SCOPE"

    window_scope = _scope(max_window=3)
    window_register, _ = _freeze_protocol(
        db, hypothesis=hypothesis, scope=window_scope, protocol_id="SYNTH-T15-WINDOW"
    )
    window_spec = _spec(
        entry=["gt", ["field", "close"], ["mean", ["field", "close"], 5]],
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=window_register,
            registry=registry,
            protocol_id="SYNTH-T15-WINDOW",
            hypothesis=hypothesis,
            scope=window_scope,
            spec=window_spec,
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "WINDOW_EXCEEDS_SCOPE"

    holding_scope = _scope(max_holding_sessions=2)
    holding_register, _ = _freeze_protocol(
        db, hypothesis=hypothesis, scope=holding_scope, protocol_id="SYNTH-T15-HOLDING"
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=holding_register,
            registry=registry,
            protocol_id="SYNTH-T15-HOLDING",
            hypothesis=hypothesis,
            scope=holding_scope,
            spec=_spec(max_holding_sessions=4),
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "HOLDING_EXCEEDS_SCOPE"

    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=register,
            registry=registry,
            protocol_id=PROTOCOL,
            hypothesis=hypothesis,
            scope=scope,
            spec=_spec(execution_ref="same-close-v1"),
            strategy_id="OTHER",
            model_call_ref="call-3",
        )
    assert exc.value.code == "EXECUTION_REF_NOT_APPROVED"


def test_v33_t15_exit_spec_and_holding_change_actual_fills(workdir) -> None:
    db = workdir / "research.sqlite"
    hypothesis = _hypothesis()
    scope = _scope()
    register, protocol = _freeze_protocol(db, hypothesis=hypothesis, scope=scope)
    registry = LocalStrategyRegistry(db)
    bars = _hand_bars()
    config = _config()

    def compile_exit(exit_expr: object, message: str):
        return compile_strategy_artifact(
            register=register,
            registry=registry,
            protocol_id=protocol.protocol_id,
            hypothesis=hypothesis,
            scope=scope,
            spec=_spec(exit=exit_expr),
            strategy_id="T15-EXIT",
            model_call_ref="call-exit",
            message=message,
            created_at=SEALED_AT,
        )

    fast = replay_strategy(
        ss.compile_strategy_spec(
            compile_exit(["ge", ["held_sessions"], ["int", 2]], "fast exit").spec
        ),
        bars,
        config,
    )
    slow = replay_strategy(
        ss.compile_strategy_spec(
            compile_exit(["ge", ["held_sessions"], ["int", 4]], "slow exit").spec
        ),
        bars,
        config,
    )
    fast_sells = [row["session"] for row in fast.rows if row["fill"] and row["fill"]["fill_units"] < 0]
    slow_sells = [row["session"] for row in slow.rows if row["fill"] and row["fill"]["fill_units"] < 0]
    assert fast_sells != slow_sells
    fast_exits = [row["session"] for row in fast.rows if row["fill"] and row["fill"]["fill_units"] < 0 and row["units"] == 0]
    slow_exits = [row["session"] for row in slow.rows if row["fill"] and row["fill"]["fill_units"] < 0 and row["units"] == 0]
    assert fast_exits == [4] and slow_exits == [6]
    assert fast.ledger_digest != slow.ledger_digest

    never = ["lt", ["field", "close"], ["int", 0]]
    held2 = replay_strategy(
        ss.compile_strategy_spec(
            compile_strategy_artifact(
                register=register,
                registry=registry,
                protocol_id=protocol.protocol_id,
                hypothesis=hypothesis,
                scope=scope,
                spec=_spec(exit=never, max_holding_sessions=2),
                strategy_id="T15-HOLDING",
                model_call_ref="call-holding",
                message="holding 2",
                created_at=SEALED_AT,
            ).spec
        ),
        bars,
        config,
    )
    held4 = replay_strategy(
        ss.compile_strategy_spec(
            compile_strategy_artifact(
                register=register,
                registry=registry,
                protocol_id=protocol.protocol_id,
                hypothesis=hypothesis,
                scope=scope,
                spec=_spec(exit=never, max_holding_sessions=4),
                strategy_id="T15-HOLDING",
                model_call_ref="call-holding",
                message="holding 4",
                created_at=SEALED_AT,
            ).spec
        ),
        bars,
        config,
    )
    held2_sells = [row["session"] for row in held2.rows if row["fill"] and row["fill"]["fill_units"] < 0 and row["units"] == 0]
    held4_sells = [row["session"] for row in held4.rows if row["fill"] and row["fill"]["fill_units"] < 0 and row["units"] == 0]
    assert held2_sells == [4] and held4_sells == [6]
    assert held2.ledger_digest != held4.ledger_digest


def test_v33_t15_candidate_seal_before_oos_and_evidence_reuse(workdir) -> None:
    db = workdir / "research.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, candidate = _seal(db)
    loaded = SyntheticExperimentRegister(db).load_candidate(CANDIDATE)
    assert loaded == candidate
    assert candidate.protocol_id == protocol.protocol_id
    assert candidate.compiler_version == artifact.compiler_version
    assert candidate.tests_digest == artifact.tests_digest

    bars = _hand_bars()
    config = _config(sellable_overrides=((6, 100),))
    costs = CostModel(buy_fee_ticks_per_unit=0, sell_fee_ticks_per_unit=0)
    train_data = {"symbol": "SYNTH-T15", "bars": bars[:4]}
    unbound = replay_strategy(
        ss.compile_strategy_spec(json.loads(artifact.spec_json)), bars, config, costs=costs
    )
    # Compare executions under the same frozen holding policy. A simultaneous
    # ordinary and risk exit has the same accounting but a different cause.
    expected = replay_strategy(
        ss.compile_strategy_spec(json.loads(artifact.spec_json)), bars, config, costs=costs,
        hypothesis=hypothesis,
        scope=scope,
    )
    assert legacy_replay_result(expected) == legacy_replay_result(unbound)
    assert "RISK_EXIT" in expected.rows[6]["fill"]["difference_reason"]

    kwargs = {
        "register": register,
        "registry": registry,
        "candidate_id": CANDIDATE,
        "hypothesis": hypothesis,
        "scope": scope,
        "artifact": artifact,
        "parameters": {"threshold": 1000},
        "costs_ref": "COSTS-T15",
        "costs": costs,
        "train_data": train_data,
        "benchmark_ref": "BENCH-T15",
        "engine_ref": ENGINE_REF,
        "bars": bars,
        "replay_config": config,
        "attempt_id": "SYNTH-T15-ATTEMPT",
        "started_at": START,
        "finished_at": END,
    }
    result = evaluate_candidate_oos(**kwargs)
    assert result["ledger_digest"] == expected.ledger_digest
    assert result["summary"] == expected.summary
    attempts = register.attempts(protocol.protocol_id)
    assert len(attempts) == 1 and attempts[0].outcome is not None
    assert attempts[0].outcome.detail == result["evidence_digest"]
    payload = register.evidence(result["evidence_digest"])
    stored = json.loads(payload)
    assert stored["candidate_id"] == CANDIDATE
    assert stored["ledger_digest"] == expected.ledger_digest

    again = evaluate_candidate_oos(**kwargs)
    assert again["evidence_digest"] == result["evidence_digest"]
    assert len(register.attempts(protocol.protocol_id)) == 1

    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(**{**kwargs, "candidate_id": "CAND-T15-MISSING"})
    assert exc.value.code == "CANDIDATE_NOT_SEALED"

    # OOS before the seal is refused.
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(
            **{
                **kwargs,
                "attempt_id": "SYNTH-T15-EARLY",
                "started_at": SEALED_AT - timedelta(seconds=1),
                "finished_at": SEALED_AT,
            }
        )
    assert exc.value.code == "OOS_BEFORE_SEAL"


def test_v33_t15_oos_rejects_changed_bindings(workdir, monkeypatch) -> None:
    db = workdir / "research.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, _candidate = _seal(db)
    bars = _hand_bars()
    config = _config()
    costs = CostModel(buy_fee_ticks_per_unit=0, sell_fee_ticks_per_unit=0)
    train_data = {"symbol": "SYNTH-T15", "bars": bars[:4]}
    base = {
        "register": register,
        "registry": registry,
        "candidate_id": CANDIDATE,
        "hypothesis": hypothesis,
        "scope": scope,
        "artifact": artifact,
        "parameters": {"threshold": 1000},
        "costs_ref": "COSTS-T15",
        "costs": costs,
        "train_data": train_data,
        "benchmark_ref": "BENCH-T15",
        "engine_ref": ENGINE_REF,
        "bars": bars,
        "replay_config": config,
        "attempt_id": "SYNTH-T15-ATTEMPT",
        "started_at": START,
        "finished_at": END,
    }

    def rejected(code: str, **changes):
        with pytest.raises(StrategyRuntimeRejected) as exc:
            evaluate_candidate_oos(**{**base, **changes})
        assert exc.value.code == code

    rejected("PARAMETERS_CHANGED", parameters={"threshold": 2000})
    rejected("DATA_CHANGED", train_data={"symbol": "OTHER", "bars": bars[:4]})
    rejected("COSTS_CHANGED", costs=CostModel(buy_fee_ticks_per_unit=1, sell_fee_ticks_per_unit=0))
    rejected("BENCHMARK_CHANGED", benchmark_ref="BENCH-OTHER")
    rejected("ENGINE_CHANGED", engine_ref="other-engine-v9")

    # Swapping in a new source/spec version of the artifact cannot reuse the candidate.
    repaired = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=protocol.protocol_id,
        hypothesis=hypothesis,
        scope=scope,
        spec=_spec(exit=["ge", ["held_sessions"], ["int", 3]]),
        strategy_id=artifact.strategy_id,
        model_call_ref="call-2",
        parent_version=1,
        message="exit repair",
        created_at=SEALED_AT,
    )
    rejected("ARTIFACT_CHANGED", artifact=repaired)
    rejected("ARTIFACT_CHANGED", artifact=replace(artifact, message="tampered"))

    # Compiler drift and a missing self-test digest are both refused.
    monkeypatch.setattr(ss, "COMPILER", "aqs-strategy-spec-v2-drifted")
    rejected("COMPILER_CHANGED", attempt_id="SYNTH-T15-COMPILER")
    monkeypatch.undo()

    compiled = ss.compile_strategy_spec(_spec())
    bad, inserted = register_artifact_v2(
        registry,
        "T15-NO-SELFTEST",
        compiled.spec,
        compiler_version=compiled.compiler,
        tests_digest="0" * 64,
        model_call_ref="call-bad",
        message="no self test",
        created_at=SEALED_AT,
    )
    assert inserted is True
    with pytest.raises(StrategyRuntimeRejected) as exc:
        seal_candidate(
            register=register,
            registry=registry,
            candidate_id="CAND-T15-BADT",
            protocol_id=protocol.protocol_id,
            artifact=bad,
            hypothesis=hypothesis,
            scope=scope,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=costs,
            train_data=train_data,
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            sealed_at=SEALED_AT,
        )
    assert exc.value.code == "SELF_TEST_MISMATCH"


def test_v33_t15_bad_data_rejected(workdir) -> None:
    db = workdir / "research.sqlite"
    _register, _registry, _, _, _protocol, artifact = _setup_artifact(db)
    compiled = ss.compile_strategy_spec(json.loads(artifact.spec_json))
    config = _config()

    with pytest.raises(StrategyRuntimeRejected) as exc:
        replay_strategy(compiled, [], config)
    assert exc.value.code == "NO_DATA"

    gap = _hand_bars()
    gap[3]["session"] = 5
    with pytest.raises(StrategyRuntimeRejected) as exc:
        replay_strategy(compiled, gap, config)
    assert exc.value.code == "SESSION_GAP"

    nan = _hand_bars()
    nan[1]["close"] = float("nan")
    with pytest.raises(StrategyRuntimeRejected) as exc:
        replay_strategy(compiled, nan, config)
    assert exc.value.code == "NON_FINITE_DATA"

    with pytest.raises(StrategyRuntimeRejected) as exc:
        replay_strategy(compiled, _hand_bars(), _config(max_single_units=0))
    assert exc.value.code == "INVALID_LIMIT"

    with pytest.raises(StrategyRuntimeRejected) as exc:
        replay_strategy(compiled, _hand_bars(), _config(initial_cash=-1))
    assert exc.value.code == "INVALID_CONFIG"


def test_v33_t15_lab_backtest_adapter_uses_runtime(workdir) -> None:
    from poc.backtest.lab_stock_backtest import ENGINE as LAB_ENGINE
    from poc.backtest.lab_stock_backtest import evaluate_sealed_candidate_oos

    db = workdir / "research.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, _candidate = _seal(db)
    bars = _hand_bars()
    costs = CostModel(buy_fee_ticks_per_unit=0, sell_fee_ticks_per_unit=0)
    encoded = evaluate_sealed_candidate_oos(
        register=register,
        registry=registry,
        candidate_id=CANDIDATE,
        hypothesis=hypothesis,
        scope=scope,
        artifact=artifact,
        parameters={"threshold": 1000},
        costs_ref="COSTS-T15",
        costs=costs,
        train_data={"symbol": "SYNTH-T15", "bars": bars[:4]},
        benchmark_ref="BENCH-T15",
        engine_ref=ENGINE_REF,
        bars=bars,
        replay_config=_config(sellable_overrides=((6, 100),)),
        attempt_id="SYNTH-T15-ATTEMPT",
        started_at=START,
        finished_at=END,
    )
    payload = json.loads(encoded)
    unbound = replay_strategy(
        ss.compile_strategy_spec(json.loads(artifact.spec_json)),
        bars,
        _config(sellable_overrides=((6, 100),)),
        costs=costs,
    )
    # Compare executions under the same frozen holding policy. A simultaneous
    # ordinary and risk exit has the same accounting but a different cause.
    expected = replay_strategy(
        ss.compile_strategy_spec(json.loads(artifact.spec_json)),
        bars,
        _config(sellable_overrides=((6, 100),)),
        costs=costs,
        hypothesis=hypothesis,
        scope=scope,
    )
    assert legacy_replay_result(expected) == legacy_replay_result(unbound)
    assert "RISK_EXIT" in expected.rows[6]["fill"]["difference_reason"]
    assert payload["engine"] == LAB_ENGINE
    assert payload["scope"] == "LAB_OFFLINE"
    assert payload["candidate_id"] == CANDIDATE
    assert payload["protocol_id"] == protocol.protocol_id
    assert payload["ledger_digest"] == expected.ledger_digest
    assert register.attempts(protocol.protocol_id)[0].outcome is not None


def test_v33_t15_scope_allowed_features_validated_and_digested() -> None:
    first = _scope(allowed_features=("volume_lots", "close"))
    assert first.allowed_features == ("close", "volume_lots")
    assert first.digest != _scope(allowed_features=("close",)).digest
    with pytest.raises(StrategyRuntimeRejected) as exc:
        _scope(allowed_features=())
    assert exc.value.code == "INVALID_SCOPE"
    with pytest.raises(StrategyRuntimeRejected) as exc:
        _scope(allowed_features=("close", "FAKE_FEATURE"))
    assert exc.value.code == "INVALID_SCOPE"


def test_v33_t15_fake_hypothesis_feature_rejected_everywhere(workdir) -> None:
    fake = _hypothesis(permitted_features=("FAKE_FEATURE",))
    scope = _scope()
    compile_db = workdir / "compile.sqlite"
    register, protocol = _freeze_protocol(compile_db, hypothesis=fake, scope=scope)
    registry = LocalStrategyRegistry(compile_db)
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=register,
            registry=registry,
            protocol_id=protocol.protocol_id,
            hypothesis=fake,
            scope=scope,
            spec=_spec(),
            strategy_id="T15-FAKE",
            model_call_ref="call-fake",
            message="fake feature",
            created_at=SEALED_AT,
        )
    assert exc.value.code == "HYPOTHESIS_NOT_ALLOWED"

    # A specification field cannot evade the same allowed feature set.
    narrow_hypothesis = _hypothesis(permitted_features=("volume_lots",))
    narrow_scope = _scope(allowed_features=("volume_lots",))
    narrow_register, narrow_protocol = _freeze_protocol(
        compile_db, hypothesis=narrow_hypothesis, scope=narrow_scope, protocol_id="SYNTH-T15-FEATURE"
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        compile_strategy_artifact(
            register=narrow_register,
            registry=registry,
            protocol_id=narrow_protocol.protocol_id,
            hypothesis=narrow_hypothesis,
            scope=narrow_scope,
            spec=_spec(),
            strategy_id="T15-FEATURE",
            model_call_ref="call-feature",
            message="close is not in scope",
            created_at=SEALED_AT,
        )
    assert exc.value.code == "FEATURE_NOT_PERMITTED"

    compiled = ss.compile_strategy_spec(_spec())
    tests_digest = sha256(
        json.dumps(
            list(ss.self_test_vectors(compiled)),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
    ).hexdigest()
    artifact, _inserted = register_artifact_v2(
        registry,
        "T15-FAKE",
        compiled.spec,
        compiler_version=compiled.compiler,
        tests_digest=tests_digest,
        model_call_ref="call-fake",
        message="fake feature",
        created_at=SEALED_AT,
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        seal_candidate(
            register=register,
            registry=registry,
            candidate_id="CAND-T15-FAKE",
            protocol_id=protocol.protocol_id,
            artifact=artifact,
            hypothesis=fake,
            scope=scope,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=CostModel(0, 0),
            train_data={"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]},
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            sealed_at=SEALED_AT,
        )
    assert exc.value.code == "HYPOTHESIS_NOT_ALLOWED"

    oos_db = workdir / "oos.sqlite"
    register, registry, _, scope, protocol, artifact, _candidate = _seal(oos_db)
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(
            register=register,
            registry=registry,
            candidate_id=CANDIDATE,
            hypothesis=fake,
            scope=scope,
            artifact=artifact,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=CostModel(0, 0),
            train_data={"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]},
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            bars=_hand_bars(),
            replay_config=_config(),
            attempt_id="SYNTH-T15-FAKE",
            started_at=START,
            finished_at=END,
        )
    assert exc.value.code == "HYPOTHESIS_NOT_ALLOWED"


def test_v33_t15_seal_and_oos_temporal_binding(workdir) -> None:
    db = workdir / "seal.sqlite"
    register, registry, hypothesis, scope, protocol, _artifact = _setup_artifact(db)
    late = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=protocol.protocol_id,
        hypothesis=hypothesis,
        scope=scope,
        spec=_spec(),
        strategy_id="T15-LATE",
        model_call_ref="call-late",
        message="late artifact",
        created_at=SEALED_AT + timedelta(seconds=1),
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        seal_candidate(
            register=register,
            registry=registry,
            candidate_id="CAND-T15-LATE",
            protocol_id=protocol.protocol_id,
            artifact=late,
            hypothesis=hypothesis,
            scope=scope,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=CostModel(0, 0),
            train_data={"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]},
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            sealed_at=SEALED_AT,
        )
    assert exc.value.code == "ARTIFACT_AFTER_SEAL"

    oos_db = workdir / "oos.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, candidate = _seal(oos_db)
    early = replace(candidate, candidate_id="CAND-T15-EARLY", sealed_at=FROZEN_AT)
    assert register.seal_candidate(early) is True
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(
            register=register,
            registry=registry,
            candidate_id="CAND-T15-EARLY",
            hypothesis=hypothesis,
            scope=scope,
            artifact=artifact,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=CostModel(0, 0),
            train_data={"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]},
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            bars=_hand_bars(),
            replay_config=_config(),
            attempt_id="SYNTH-T15-EARLY",
            started_at=FROZEN_AT + timedelta(seconds=1),
            finished_at=END,
        )
    assert exc.value.code == "OOS_BEFORE_ARTIFACT"


def test_v33_t15_legacy_engine_rejected_and_runtime_engine_sealed(workdir) -> None:
    db = workdir / "research.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, _candidate = _seal(db)
    with pytest.raises(StrategyRuntimeRejected) as exc:
        seal_candidate(
            register=register,
            registry=registry,
            candidate_id="CAND-T15-LEGACY",
            protocol_id=protocol.protocol_id,
            artifact=artifact,
            hypothesis=hypothesis,
            scope=scope,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=CostModel(0, 0),
            train_data={"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]},
            benchmark_ref="BENCH-T15",
            engine_ref="lab-stock-next-close-v1",
            sealed_at=SEALED_AT,
        )
    assert exc.value.code == "ENGINE_NOT_APPROVED"

    bars = _hand_bars()
    result = evaluate_candidate_oos(
        register=register,
        registry=registry,
        candidate_id=CANDIDATE,
        hypothesis=hypothesis,
        scope=scope,
        artifact=artifact,
        parameters={"threshold": 1000},
        costs_ref="COSTS-T15",
        costs=CostModel(0, 0),
        train_data={"symbol": "SYNTH-T15", "bars": bars[:4]},
        benchmark_ref="BENCH-T15",
        engine_ref=ENGINE_REF,
        bars=bars,
        replay_config=_config(),
        attempt_id="SYNTH-T15-ENGINE",
        started_at=START,
        finished_at=END,
    )
    payload = json.loads(register.evidence(result["evidence_digest"]))
    assert payload["engine_ref"] == ENGINE_REF
    assert payload["engine_ref"] != "lab-stock-next-close-v1"


def test_v33_t15_oos_evidence_binds_replay_config_and_bars(workdir) -> None:
    bars = _hand_bars()
    base_config = _config(sellable_overrides=((6, 100),))
    costs = CostModel(0, 0)
    train_data = {"symbol": "SYNTH-T15", "bars": bars[:4]}

    def canonical_digest(value: object) -> str:
        return sha256(
            json.dumps(
                value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("utf-8")
        ).hexdigest()

    def run(name: str, *, config: ReplayConfig | None = None, bars_value=None):
        db = workdir / f"{name}.sqlite"
        register, registry, hypothesis, scope, _protocol, artifact, _candidate = _seal(db)
        result = evaluate_candidate_oos(
            register=register,
            registry=registry,
            candidate_id=CANDIDATE,
            hypothesis=hypothesis,
            scope=scope,
            artifact=artifact,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=costs,
            train_data=train_data,
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            bars=bars if bars_value is None else bars_value,
            replay_config=base_config if config is None else config,
            attempt_id="SYNTH-T15-ATTEMPT",
            started_at=START,
            finished_at=END,
        )
        payload = json.loads(register.evidence(result["evidence_digest"]))
        return result, payload

    base_result, base_payload = run("base")
    assert base_payload["replay_config"] == {
        "initial_cash": 100_000,
        "initial_units": 0,
        "lot_size": 100,
        "max_portfolio_units": 1000,
        "max_single_units": 1000,
        "sellable_overrides": [[6, 100]],
        "price_field": "close",
        "max_holding_sessions": None,
    }
    assert base_payload["replay_config_digest"] == canonical_digest(base_payload["replay_config"])
    assert base_payload["bars_digest"] == canonical_digest(bars)

    changed_bars = _hand_bars()
    changed_bars[2]["close"] = 300
    changed_bars[2]["high"] = 300

    variations = {
        "cash": (
            {"config": _config(initial_cash=1_000_000, sellable_overrides=((6, 100),))},
            "replay_config",
            "initial_cash",
            1_000_000,
        ),
        "single": (
            {"config": _config(max_single_units=400, sellable_overrides=((6, 100),))},
            "replay_config",
            "max_single_units",
            400,
        ),
        "portfolio": (
            {"config": _config(max_portfolio_units=400, sellable_overrides=((6, 100),))},
            "replay_config",
            "max_portfolio_units",
            400,
        ),
        "lot": (
            {"config": _config(lot_size=200, sellable_overrides=((6, 100),))},
            "replay_config",
            "lot_size",
            200,
        ),
        "sellable": (
            {"config": _config(sellable_overrides=((6, 50),))},
            "replay_config",
            "sellable_overrides",
            [[6, 50]],
        ),
        "bars": ({"bars_value": changed_bars}, "bars", None, changed_bars),
    }
    for name, (kwargs, section, field, expected) in variations.items():
        result, payload = run(name, **kwargs)
        assert result["evidence_digest"] != base_result["evidence_digest"]
        assert result["ledger_digest"] != base_result["ledger_digest"]
        if section == "replay_config":
            assert payload["replay_config"][field] == expected
            assert payload["replay_config_digest"] != base_payload["replay_config_digest"]
        else:
            assert payload["bars_digest"] != base_payload["bars_digest"]
            assert payload["bars_digest"] == canonical_digest(expected)


def test_v33_t15_negative_sell_proceeds_rejected(workdir) -> None:
    limits = PositionLimits(
        cash=0,
        sellable_units=100,
        lot_size=100,
        max_portfolio_units=1000,
        max_single_units=1000,
        price_ticks=100,
        sell_fee_ticks_per_unit=101,
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        apply_position_limits(
            limits,
            target_units=0,
            current_units=100,
            risk_exit=False,
            exit_signal=True,
        )
    assert exc.value.code == "NEGATIVE_SELL_PROCEEDS"

    zero_net = apply_position_limits(
        replace(limits, sell_fee_ticks_per_unit=100),
        target_units=0,
        current_units=100,
        risk_exit=False,
        exit_signal=True,
    )
    assert zero_net.cash_after == 0

    db = workdir / "research.sqlite"
    _register, _registry, _, _, _protocol, artifact = _setup_artifact(db)
    compiled = ss.compile_strategy_spec(json.loads(artifact.spec_json))
    with pytest.raises(StrategyRuntimeRejected) as exc:
        replay_strategy(
            compiled,
            _hand_bars(),
            _config(sellable_overrides=((6, 100),)),
            costs=CostModel(sell_fee_ticks_per_unit=300),
        )
    assert exc.value.code == "NEGATIVE_SELL_PROCEEDS"


def test_v33_t15_caps_reduce_existing_position_and_keep_exit_priority() -> None:
    base = {
        "cash": 1_000_000,
        "sellable_units": 200,
        "lot_size": 100,
        "max_portfolio_units": 500,
        "max_single_units": 100,
        "price_ticks": 100,
    }
    single = apply_position_limits(
        PositionLimits(**base),
        target_units=200,
        current_units=200,
        risk_exit=False,
        exit_signal=False,
    )
    assert single.bounded_target_units == 100
    assert single.order_intent == "SELL"
    assert single.fill_units == -100
    assert single.units_after == 100
    assert single.cash_after == 1_010_000
    assert "SINGLE_NAME_CAP" in single.difference_reason

    portfolio = apply_position_limits(
        PositionLimits(**{**base, "max_single_units": 500, "max_portfolio_units": 100}),
        target_units=200,
        current_units=200,
        risk_exit=False,
        exit_signal=False,
    )
    assert portfolio.bounded_target_units == 100
    assert portfolio.fill_units == -100
    assert "PORTFOLIO_CAP" in portfolio.difference_reason

    both = apply_position_limits(
        PositionLimits(**{**base, "max_single_units": 100, "max_portfolio_units": 80}),
        target_units=200,
        current_units=200,
        risk_exit=False,
        exit_signal=False,
    )
    assert both.bounded_target_units == 80
    assert both.fill_units == -120
    assert {"SINGLE_NAME_CAP", "PORTFOLIO_CAP"} <= set(both.difference_reason)

    risk = apply_position_limits(
        PositionLimits(**base),
        target_units=200,
        current_units=200,
        risk_exit=True,
        exit_signal=True,
    )
    assert risk.bounded_target_units == 0
    assert risk.fill_units == -200
    assert "RISK_EXIT" in risk.difference_reason
    assert "EXIT_SIGNAL" not in risk.difference_reason

    exit_signal = apply_position_limits(
        PositionLimits(**base),
        target_units=200,
        current_units=200,
        risk_exit=False,
        exit_signal=True,
    )
    assert exit_signal.bounded_target_units == 0
    assert exit_signal.fill_units == -200
    assert "EXIT_SIGNAL" in exit_signal.difference_reason

    limited = apply_position_limits(
        PositionLimits(**{**base, "sellable_units": 50}),
        target_units=200,
        current_units=200,
        risk_exit=False,
        exit_signal=False,
    )
    assert limited.bounded_target_units == 150
    assert limited.fill_units == -50
    assert "SELLABLE_LIMIT" in limited.difference_reason
    assert "SINGLE_NAME_CAP" in limited.difference_reason
    assert limited.cash_after == 1_005_000

    with pytest.raises(StrategyRuntimeRejected) as exc:
        apply_position_limits(
            PositionLimits(**{**base, "sell_fee_ticks_per_unit": 101}),
            target_units=200,
            current_units=200,
            risk_exit=False,
            exit_signal=False,
        )
    assert exc.value.code == "NEGATIVE_SELL_PROCEEDS"


def _canonical_digest(value: object) -> str:
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
    ).hexdigest()


def test_v33_t15_seal_and_oos_revalidate_artifact_against_scope(workdir) -> None:
    db = workdir / "research.sqlite"
    hypothesis = _hypothesis()
    scope = _scope()
    register, protocol = _freeze_protocol(db, hypothesis=hypothesis, scope=scope)
    registry = LocalStrategyRegistry(db)
    bad_spec = _spec(execution_ref="same-close-v1")
    compiled = ss.compile_strategy_spec(bad_spec)
    tests_digest = _canonical_digest(list(ss.self_test_vectors(compiled)))
    artifact, created = register_artifact_v2(
        registry,
        "T15-BAD-SCOPE",
        bad_spec,
        compiler_version=compiled.compiler,
        tests_digest=tests_digest,
        model_call_ref="model-call-bad",
        message="bad execution reference",
        created_at=SEALED_AT,
    )
    assert created is True

    parameters = {"threshold": 1000}
    train_data = {"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]}
    costs = CostModel(0, 0)
    with pytest.raises(StrategyRuntimeRejected) as exc:
        seal_candidate(
            register=register,
            registry=registry,
            candidate_id="CAND-T15-BAD-SCOPE-SEAL",
            protocol_id=protocol.protocol_id,
            artifact=artifact,
            hypothesis=hypothesis,
            scope=scope,
            parameters=parameters,
            costs_ref="COSTS-T15",
            costs=costs,
            train_data=train_data,
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            sealed_at=SEALED_AT,
        )
    assert exc.value.code == "EXECUTION_REF_NOT_APPROVED"

    manifests = register
    candidate_id = "CAND-T15-BAD-SCOPE-OOS"
    manifests.seal_candidate(
        CandidateManifest(
            candidate_id=candidate_id,
            protocol_id=protocol.protocol_id,
            strategy_id=artifact.strategy_id,
            artifact_version=artifact.version,
            hypothesis_ref=hypothesis_key(hypothesis),
            search_scope_digest=scope.digest,
            artifact_digest=artifact.artifact_digest,
            parameters_digest=_canonical_digest(parameters),
            costs_ref="COSTS-T15",
            costs_digest=costs.digest,
            train_data_digest=_canonical_digest(train_data),
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            compiler_version=artifact.compiler_version,
            tests_digest=artifact.tests_digest,
            sealed_at=SEALED_AT,
        )
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(
            register=register,
            registry=registry,
            candidate_id=candidate_id,
            hypothesis=hypothesis,
            scope=scope,
            artifact=artifact,
            parameters=parameters,
            costs_ref="COSTS-T15",
            costs=costs,
            train_data=train_data,
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            bars=_hand_bars(),
            replay_config=_config(),
            attempt_id="SYNTH-T15-BAD-SCOPE",
            started_at=START,
            finished_at=END,
        )
    assert exc.value.code == "EXECUTION_REF_NOT_APPROVED"
    assert register.attempts(protocol.protocol_id) == ()


def test_v33_t15_oos_claims_frozen_inputs_and_reuses_or_records_failure(
    workdir, monkeypatch
) -> None:
    import poc.research.strategy_runtime as runtime

    db = workdir / "research.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, _candidate = _seal(db)
    bars = _hand_bars()
    config = _config(sellable_overrides=((6, 100),))
    costs = CostModel(0, 0)
    train_data = {"symbol": "SYNTH-T15", "bars": bars[:4]}
    kwargs = {
        "register": register,
        "registry": registry,
        "candidate_id": CANDIDATE,
        "hypothesis": hypothesis,
        "scope": scope,
        "artifact": artifact,
        "parameters": {"threshold": 1000},
        "costs_ref": "COSTS-T15",
        "costs": costs,
        "train_data": train_data,
        "benchmark_ref": "BENCH-T15",
        "engine_ref": ENGINE_REF,
        "bars": bars,
        "replay_config": config,
        "attempt_id": "SYNTH-T15-ATTEMPT",
        "started_at": START,
        "finished_at": END,
    }
    calls: list[str] = []
    original = runtime.replay_strategy

    def counted(*args, **inner):
        calls.append("replay")
        return original(*args, **inner)

    monkeypatch.setattr(runtime, "replay_strategy", counted)
    first = evaluate_candidate_oos(**kwargs)
    assert calls == ["replay"]
    frozen = json.loads(register.attempt_input("SYNTH-T15-ATTEMPT"))
    assert frozen["bars_digest"] == _canonical_digest(bars)
    assert frozen["replay_config"] == config.document
    assert frozen["replay_config_digest"] == config.digest

    second = evaluate_candidate_oos(**kwargs)
    assert second == first
    assert second["rows"] == first["rows"]
    assert calls == ["replay"]
    assert len(register.attempts(protocol.protocol_id)) == 1

    changed_bars = [dict(bar) for bar in bars]
    changed_bars[2]["close"] = 201
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(**{**kwargs, "bars": changed_bars})
    assert exc.value.code == "ATTEMPT_CONFLICT"
    assert calls == ["replay"]

    failure_db = workdir / "failure.sqlite"
    (
        failure_register,
        failure_registry,
        failure_hypothesis,
        failure_scope,
        failure_protocol,
        failure_artifact,
        _failure_candidate,
    ) = _seal(failure_db)
    failure_kwargs = {
        **kwargs,
        "register": failure_register,
        "registry": failure_registry,
        "hypothesis": failure_hypothesis,
        "scope": failure_scope,
        "artifact": failure_artifact,
    }

    def fail(*args, **inner):
        calls.append("failed")
        raise RuntimeError("simulated replay failure")

    monkeypatch.setattr(runtime, "replay_strategy", fail)
    with pytest.raises(RuntimeError, match="simulated replay failure"):
        evaluate_candidate_oos(**failure_kwargs)
    attempts = failure_register.attempts(failure_protocol.protocol_id)
    assert len(attempts) == 1 and attempts[0].outcome is not None
    assert attempts[0].outcome.kind is OutcomeKind.FAILED
    diagnostic = json.loads(failure_register.failure_diagnostic("SYNTH-T15-ATTEMPT"))
    assert diagnostic["message"] == "simulated replay failure"
    assert diagnostic["error_type"] == "RuntimeError"
    assert attempts[0].outcome.kind is OutcomeKind.FAILED

    failed_calls = list(calls)
    monkeypatch.setattr(
        runtime, "replay_strategy", lambda *a, **k: pytest.fail("must not replay")
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(**failure_kwargs)
    assert exc.value.code == "ATTEMPT_FAILED"
    assert calls == failed_calls


def test_v33_t15_holding_limit_uses_strictest_frozen_source(workdir) -> None:
    bars = _hand_bars()
    never = ["lt", ["field", "close"], ["int", 0]]

    def liquidation_session(rows) -> int | None:
        for row in rows:
            fill = row["fill"]
            if fill is not None and fill["fill_units"] < 0 and row["units"] == 0:
                return row["session"]
        return None

    compiled_four = ss.compile_strategy_spec(_spec(exit=never, max_holding_sessions=4))
    scope_four = _scope(max_holding_sessions=4)
    assert (
        liquidation_session(
            replay_strategy(
                compiled_four,
                bars,
                _config(max_holding_sessions=4),
                hypothesis=_hypothesis(holding=2),
                scope=scope_four,
            ).rows
        )
        == 4
    )
    assert (
        liquidation_session(
            replay_strategy(
                compiled_four,
                bars,
                _config(max_holding_sessions=4),
                hypothesis=_hypothesis(holding=4),
                scope=_scope(max_holding_sessions=2),
            ).rows
        )
        == 4
    )
    assert (
        liquidation_session(
            replay_strategy(
                compiled_four,
                bars,
                _config(max_holding_sessions=2),
                hypothesis=_hypothesis(holding=4),
                scope=scope_four,
            ).rows
        )
        == 4
    )
    compiled_two = ss.compile_strategy_spec(_spec(exit=never, max_holding_sessions=2))
    assert (
        liquidation_session(
            replay_strategy(
                compiled_two,
                bars,
                _config(max_holding_sessions=4),
                hypothesis=_hypothesis(holding=4),
                scope=scope_four,
            ).rows
        )
        == 4
    )

    db = workdir / "hypothesis.sqlite"
    hypothesis = _hypothesis(holding=2)
    scope = _scope(max_holding_sessions=4)
    register, protocol = _freeze_protocol(db, hypothesis=hypothesis, scope=scope)
    registry = LocalStrategyRegistry(db)
    artifact = compile_strategy_artifact(
        register=register,
        registry=registry,
        protocol_id=protocol.protocol_id,
        hypothesis=hypothesis,
        scope=scope,
        spec=_spec(exit=never, max_holding_sessions=4),
        strategy_id="T15-HOLD",
        model_call_ref="call-hold",
        message="lenient spec and config",
        created_at=SEALED_AT,
    )
    seal_candidate(
        register=register,
        registry=registry,
        candidate_id="CAND-T15-HOLD",
        protocol_id=protocol.protocol_id,
        artifact=artifact,
        hypothesis=hypothesis,
        scope=scope,
        parameters={"threshold": 1000},
        costs_ref="COSTS-T15",
        costs=CostModel(0, 0),
        train_data={"symbol": "SYNTH-T15", "bars": bars[:4]},
        benchmark_ref="BENCH-T15",
        engine_ref=ENGINE_REF,
        sealed_at=SEALED_AT,
    )
    result = evaluate_candidate_oos(
        register=register,
        registry=registry,
        candidate_id="CAND-T15-HOLD",
        hypothesis=hypothesis,
        scope=scope,
        artifact=artifact,
        parameters={"threshold": 1000},
        costs_ref="COSTS-T15",
        costs=CostModel(0, 0),
        train_data={"symbol": "SYNTH-T15", "bars": bars[:4]},
        benchmark_ref="BENCH-T15",
        engine_ref=ENGINE_REF,
        bars=bars,
        replay_config=_config(max_holding_sessions=4),
        attempt_id="SYNTH-T15-HOLD",
        started_at=START,
        finished_at=END,
    )
    assert liquidation_session(result["rows"]) == 4


def test_v33_t15_oos_rejects_in_progress_attempt_without_replaying(
    workdir, monkeypatch
) -> None:
    import poc.research.strategy_runtime as runtime

    db = workdir / "research.sqlite"
    register, registry, hypothesis, scope, protocol, artifact, candidate = _seal(db)
    bars = _hand_bars()
    config = _config(sellable_overrides=((6, 100),))
    costs = CostModel(0, 0)
    train_data = {"symbol": "SYNTH-T15", "bars": bars[:4]}
    attempt_id = "SYNTH-T15-IN-PROGRESS"
    inputs = {
        "candidate_id": candidate.candidate_id,
        "protocol_id": candidate.protocol_id,
        "strategy_id": candidate.strategy_id,
        "artifact_version": candidate.artifact_version,
        "hypothesis_ref": candidate.hypothesis_ref,
        "search_scope_digest": candidate.search_scope_digest,
        "artifact_digest": candidate.artifact_digest,
        "parameters_digest": candidate.parameters_digest,
        "costs_ref": candidate.costs_ref,
        "costs_digest": candidate.costs_digest,
        "train_data_digest": candidate.train_data_digest,
        "benchmark_ref": candidate.benchmark_ref,
        "engine_ref": candidate.engine_ref,
        "compiler_version": candidate.compiler_version,
        "tests_digest": candidate.tests_digest,
        "sealed_at": candidate.sealed_at.isoformat(timespec="microseconds"),
        "attempt_id": attempt_id,
        "started_at": START.isoformat(timespec="microseconds"),
        "finished_at": END.isoformat(timespec="microseconds"),
        "replay_config": config.document,
        "replay_config_digest": config.digest,
        "bars_digest": _canonical_digest(bars),
    }
    assert register.claim_start(
        attempt_id,
        protocol.protocol_id,
        started_at=START,
        inputs=json.dumps(
            inputs, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8"),
    )

    monkeypatch.setattr(
        runtime, "replay_strategy", lambda *a, **k: pytest.fail("must not replay")
    )
    with pytest.raises(StrategyRuntimeRejected) as exc:
        evaluate_candidate_oos(
            register=register,
            registry=registry,
            candidate_id=CANDIDATE,
            hypothesis=hypothesis,
            scope=scope,
            artifact=artifact,
            parameters={"threshold": 1000},
            costs_ref="COSTS-T15",
            costs=costs,
            train_data=train_data,
            benchmark_ref="BENCH-T15",
            engine_ref=ENGINE_REF,
            bars=bars,
            replay_config=config,
            attempt_id=attempt_id,
            started_at=START,
            finished_at=END,
        )
    assert exc.value.code == "ATTEMPT_IN_PROGRESS"
    attempts = register.attempts(protocol.protocol_id)
    assert len(attempts) == 1 and attempts[0].outcome is None
    with pytest.raises(KeyError):
        register.attempt_result(attempt_id)


def _oos_input(db: Path) -> dict:
    register, registry, hypothesis, scope, _protocol, artifact, _candidate = _seal(db)
    return {
        "register": register,
        "registry": registry,
        "candidate_id": CANDIDATE,
        "hypothesis": hypothesis,
        "scope": scope,
        "artifact": artifact,
        "parameters": {"threshold": 1000},
        "costs_ref": "COSTS-T15",
        "costs": CostModel(0, 0),
        "train_data": {"symbol": "SYNTH-T15", "bars": _hand_bars()[:4]},
        "benchmark_ref": "BENCH-T15",
        "engine_ref": ENGINE_REF,
        "bars": _hand_bars(),
        "replay_config": _config(sellable_overrides=((6, 100),)),
        "attempt_id": "SYNTH-T15-FROZEN",
        "started_at": START,
        "finished_at": END,
    }


@pytest.mark.parametrize("change", ["second_read", "list", "row"])
def test_v33_t15_frozen_oos_is_the_executed_data(workdir, monkeypatch, change):
    kwargs = _oos_input(workdir / "frozen.sqlite")
    register = kwargs["register"]
    claim = register.claim_start
    changed = _hand_bars()
    changed[2].update(close=201, high=201)

    class ChangingBars(list):
        reads = 0

        def __iter__(self):
            self.reads += 1
            return super().__iter__() if self.reads == 1 else iter(changed)

    bars = ChangingBars(kwargs["bars"]) if change == "second_read" else kwargs["bars"]

    def mutate_after_claim(*args, **inner):
        claimed = claim(*args, **inner)
        if change == "list":
            bars[2] = changed[2]
        elif change == "row":
            bars[2].update(changed[2])
        return claimed

    monkeypatch.setattr(register, "claim_start", mutate_after_claim)
    result = evaluate_candidate_oos(**{**kwargs, "bars": bars})
    frozen = json.loads(register.attempt_input(kwargs["attempt_id"]))
    evidence = json.loads(register.evidence(result["evidence_digest"]))
    assert frozen["bars_digest"] == evidence["bars_digest"] == _canonical_digest(_hand_bars())
    assert list(result["rows"]) == list(replay_strategy(
        ss.compile_strategy_spec(json.loads(kwargs["artifact"].spec_json)), _hand_bars(),
        kwargs["replay_config"], hypothesis=kwargs["hypothesis"], scope=kwargs["scope"],
    ).rows)
    assert result["rows"][2]["price"] == 200
    if change == "second_read":
        assert bars.reads == 1
    assert frozen["bars"] == _hand_bars()
    compiled = ss.compile_strategy_spec(json.loads(kwargs["artifact"].spec_json))
    recomputed = replay_strategy(
        compiled, frozen["bars"], kwargs["replay_config"],
        hypothesis=kwargs["hypothesis"], scope=kwargs["scope"],
    )
    assert recomputed.ledger_digest == result["ledger_digest"]
    assert list(recomputed.rows) == list(result["rows"])
    assert evaluate_candidate_oos(**{**kwargs, "bars": _hand_bars()}) == result
    with pytest.raises(StrategyRuntimeRejected, match="ATTEMPT_CONFLICT"):
        evaluate_candidate_oos(**{**kwargs, "bars": changed})


@pytest.mark.parametrize(
    ("overrides", "units"),
    [
        ((), [300, 300, 0, 0, 0, 0]),
        (((2, 0), (3, 0), (4, 100)), [300, 300, 300, 300, 200, 0]),
    ],
)
def test_v33_t15_host_liquidates_during_signal_warmup(overrides, units):
    spec = _spec(
        entry=["gt", ["mean", ["field", "volume_lots"], 6], ["int", 1000]],
        exit=["gt", ["field", "close"], ["int", 0]],
    )
    config = _config(initial_units=300, max_holding_sessions=1, sellable_overrides=overrides)
    result = replay_strategy(ss.compile_strategy_spec(spec), _hand_bars(), config)
    rows = result.rows
    assert rows[0]["pending_target_units"] is None
    assert rows[1]["pending_target_units"] == 0
    assert rows[1]["pending_control"] == "RISK_EXIT"
    assert rows[1]["risk_unresolved"] and not rows[5]["risk_unresolved"]
    assert [row["units"] for row in rows[:6]] == units
    assert rows[5]["cash"] == 160_000
    assert all(row["units"] == 0 for row in rows[5:])
    if overrides:
        assert rows[2]["fill"] is None
        assert "SELLABLE_LIMIT" in rows[2]["order"]["difference_reason"]
        assert rows[3]["pending_target_units"] == rows[4]["pending_target_units"] == 0
        assert rows[4]["fill"]["fill_units"] == -100
        assert rows[5]["fill"]["fill_units"] == -200


def test_v33_t15_zero_fill_records_order_and_reason():
    compiled = ss.compile_strategy_spec(_spec())
    result = replay_strategy(compiled, _hand_bars(), _config(initial_cash=1000))
    assert result.rows[0]["pending_target_units"] == 5
    assert all(row["fill"] is None for row in result.rows)
    order = result.rows[1]["order"]
    assert order["target_units"] == 5
    assert order["bounded_target_units"] == 0
    assert order["strategy_target_units"] == 5
    assert order["order_units"] == 5 and order["order_intent"] == "BUY"
    assert order["fees"] == result.summary["fees"] == result.summary["fills"] == 0
    assert order["fill_units"] == 0
    assert "LOT_SIZE" in order["difference_reason"]
    assert result.summary["final_cash"] == 1000


@pytest.mark.parametrize("fail", [False, True])
def test_v33_t15_finish_is_sampled_after_execution(workdir, monkeypatch, fail):
    import poc.research.strategy_runtime as runtime

    kwargs = _oos_input(workdir / "completion.sqlite")
    kwargs.pop("finished_at")
    register = kwargs["register"]
    original = runtime.replay_strategy
    observed = []

    def execute(*args, **inner):
        observed.append(datetime.now(UTC))
        if fail:
            raise RuntimeError("broken replay")
        return original(*args, **inner)

    monkeypatch.setattr(runtime, "replay_strategy", execute)
    if fail:
        with pytest.raises(RuntimeError, match="broken replay"):
            evaluate_candidate_oos(**kwargs)
        with pytest.raises(StrategyRuntimeRejected):
            evaluate_candidate_oos(**kwargs)
    else:
        result = evaluate_candidate_oos(**kwargs)
        assert result == evaluate_candidate_oos(**kwargs)
    assert len(observed) == 1
    (attempt,) = register.attempts(PROTOCOL)
    assert attempt.outcome is not None
    assert observed[0] <= attempt.outcome.finished_at <= datetime.now(UTC)
    if not fail:
        evidence = json.loads(register.evidence(result["evidence_digest"]))
        assert datetime.fromisoformat(evidence["finished_at"]) == attempt.outcome.finished_at


def test_v33_t15_warmup_unit_caps_sellable_and_cash():
    spec = _spec(entry=["gt", ["mean", ["field", "volume_lots"], 6], ["int", 1000]])
    config = _config(initial_units=300, max_single_units=100, sellable_overrides=((1, 0),))
    result = replay_strategy(spec, _hand_bars(), config, costs=CostModel(0, 2))
    rows = result.rows
    assert rows[0]["pending_control"] == "POSITION_CAP"
    assert rows[1]["risk_unresolved"] and rows[1]["fill"] is None
    order = rows[1]["order"]
    assert order["order_intent"] == "SELL" and order["order_units"] == 200
    assert order["difference_reason"] == ["SINGLE_NAME_CAP", "SELLABLE_LIMIT"]
    assert rows[2]["units"] == 100 and rows[2]["cash"] == 139_600
    assert rows[2]["order"]["fees"] == 400 and not rows[2]["risk_unresolved"]
    assert rows[2]["equity"] == 159_600


def test_v33_t15_cash_zero_fill_and_priority():
    bars = _bars([100, 20_000, 100], [2000, 2000, 2000])
    result = replay_strategy(_spec(), bars, _config(initial_cash=10_000))
    assert result.rows[1]["fill"] is None
    assert result.rows[1]["order"]["difference_reason"] == ["CASH_LIMIT"]
    spec = _spec(exit=["ge", ["held_sessions"], ["int", 1]])
    result = replay_strategy(spec, _hand_bars(), _config(initial_units=500, max_holding_sessions=1))
    assert result.rows[1]["evaluation"]["exit_hit"]
    assert result.rows[1]["pending_control"] == "RISK_EXIT"
    assert result.rows[2]["fill"]["difference_reason"] == ["RISK_EXIT"]
    assert result.rows[2]["units"] == 0


def test_v33_t15_legacy_ledger_projection():
    prior = replay_strategy(_spec(), _hand_bars(), _config())
    old = legacy_replay_result(prior)
    assert old.ledger_digest == _canonical_digest(old.rows) == old.summary["ledger_digest"]
    assert old.ledger_digest != prior.ledger_digest
    assert all("order" not in row and "pending_control" not in row for row in old.rows)
    assert old.rows[6]["fill"]["difference_reason"] == ["EXIT_SIGNAL"]
    assert old.rows[6]["cash"] == prior.rows[6]["cash"]

def test_v33_t15_registered_inflight_excludes_another_worker(workdir, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    import poc.research.strategy_runtime as runtime

    db = workdir / "concurrent.sqlite"
    kwargs = _oos_input(db)
    entered = Event()
    release = Event()
    replay = runtime.replay_strategy
    calls = []

    def pause(*args, **inner):
        calls.append("replay")
        entered.set()
        assert release.wait(15)
        return replay(*args, **inner)

    monkeypatch.setattr(runtime, "replay_strategy", pause)
    other = {**kwargs, "register": SyntheticExperimentRegister(db), "registry": LocalStrategyRegistry(db)}
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(evaluate_candidate_oos, **kwargs)
        try:
            assert entered.wait(15)
            with pytest.raises(StrategyRuntimeRejected, match="ATTEMPT_IN_PROGRESS"):
                evaluate_candidate_oos(**other)
        finally:
            release.set()
        first = worker.result(timeout=15)
    assert evaluate_candidate_oos(**other) == first
    assert calls == ["replay"]


def test_v33_t15_nested_market_metadata_and_execution_settings(workdir, monkeypatch):
    kwargs = _oos_input(workdir / "nested.sqlite")
    register = kwargs["register"]
    claim = register.claim_start
    meta = {"quality": ["synthetic"]}
    kwargs["bars"][0]["meta"] = meta
    overrides = [[6, 100]]
    kwargs["replay_config"] = _config(sellable_overrides=overrides)

    def mutate(*args, **inner):
        granted = claim(*args, **inner)
        meta["quality"].clear()
        overrides[0][1] = 0
        return granted

    monkeypatch.setattr(register, "claim_start", mutate)
    result = evaluate_candidate_oos(**kwargs)
    frozen = json.loads(register.attempt_input(kwargs["attempt_id"]))
    assert frozen["bars"][0]["meta"]["quality"] == ["synthetic"]
    assert frozen["bars_digest"] == _canonical_digest(frozen["bars"])
    assert frozen["replay_config"]["sellable_overrides"] == [[6, 100]]
    assert result["rows"][6]["fill"]["fill_units"] == -100


def test_v33_t15_unavailable_ratio_cannot_delay_risk_exit():
    spec = _spec(
        entry=["gt", ["div_safe", ["field", "volume_lots"], ["field", "volume_lots"]], ["int", 0]],
    )
    bars = _bars([100] * 5, [0] * 5)
    result = replay_strategy(spec, bars, _config(initial_units=100, max_holding_sessions=1))
    assert "DIV_ZERO" in result.rows[1]["evaluation"]["reason_codes"]
    assert result.rows[1]["pending_control"] == "RISK_EXIT"
    assert result.rows[2]["fill"]["fill_units"] == -100
    assert result.summary["fills"] == 1 and result.summary["final_units"] == 0


def test_v33_t15_nested_json_key_normalization(workdir):
    kwargs = _oos_input(workdir / "numeric-meta.sqlite")
    kwargs["bars"][0]["meta"] = {2: "two", 10: "ten"}
    evaluate_candidate_oos(**kwargs)
    frozen = json.loads(kwargs["register"].attempt_input(kwargs["attempt_id"]))
    assert frozen["bars_digest"] == _canonical_digest(frozen["bars"])


def test_v33_t15_one_lot_exit_precedes_six_day_signal():
    spec = _spec(entry=["gt", ["mean", ["field", "volume_lots"], 6], ["int", 1000]])
    rows = replay_strategy(spec, _hand_bars(), _config(initial_units=100, max_holding_sessions=1)).rows
    assert [row["units"] for row in rows[:3]] == [100, 100, 0]
    assert rows[1]["pending_control"] == "RISK_EXIT" and rows[2]["fill"]["fill_units"] == -100
    assert not any(row["evaluation"]["available"] for row in rows[:5])
