"""T14: typed, restricted StrategySpec.v2 and the operator whitelist."""

from __future__ import annotations

import hashlib
import json

import pytest

from poc.research import strategy_spec_v2 as ss
from poc.research.feature_ops import (
    DEFAULT_REGISTRY,
    MARKET_FIELDS,
    OperatorRegistrationError,
    OperatorRegistry,
    OperatorSpec,
)

REQUIRED_OPERATORS = {
    "field",
    "int",
    "lag",
    "mean",
    "max",
    "min",
    "std",
    "return_n",
    "sub",
    "div_safe",
    "gt",
    "ge",
    "lt",
    "le",
    "and",
    "or",
    "not",
    "held_sessions",
}


def _example() -> dict:
    return json.loads(json.dumps(ss.EXAMPLE_SPEC))


def _entry_spec(node: object, **extra: object) -> dict:
    spec = _example()
    spec["entry"] = node
    spec.update(extra)
    return spec


def _bars(
    count: int = 40,
    *,
    base: int = 100,
    trend: int = 2,
    gap_after: int | None = None,
) -> list[dict]:
    bars: list[dict] = []
    session = 0
    for index in range(count):
        if gap_after is not None and index == gap_after + 1:
            session += 1
        close = base + trend * index
        bars.append(
            {
                "session": session,
                "open": close - 1,
                "high": close + 1,
                "low": close - 2,
                "close": close,
                "volume_lots": 1000 + 10 * index,
                "settle": close,
            }
        )
        session += 1
    return bars


def _gt_zero_field(name: str = "close") -> list:
    return ["gt", ["field", name], ["int", 0]]


def _no_exit() -> list:
    return ["gt", ["int", 0], ["int", 1]]


def _deep_not(levels: int) -> list:
    node: list = _gt_zero_field()
    for _ in range(levels):
        node = ["not", node]
    return node


# --------------------------------------------------------------------------
# Minimal example and concrete execution
# --------------------------------------------------------------------------


def test_v33_t14_example_validates_compiles_and_executes() -> None:
    validated = ss.validate_strategy_spec(_example())
    assert validated["schema"] == ss.SCHEMA == "StrategySpec.v2"
    assert validated["period"] == "1d"
    assert validated["market"] == "STOCK"

    compiled = ss.compile_strategy_spec(_example())
    assert compiled.compiler == ss.COMPILER == "aqs-strategy-spec-v2"
    assert compiled.requires_bars == 21
    assert compiled.warmup == 20
    assert compiled.digest == ss.strategy_digest(_example())
    assert len(compiled.digest) == 64
    assert isinstance(compiled.instructions, tuple)
    assert compiled.instructions[0][0] == "entry"
    assert compiled.instructions[1][0] == "exit"

    def _assert_no_callable(value: object) -> None:
        assert not callable(value)
        if isinstance(value, tuple):
            for item in value:
                _assert_no_callable(item)

    _assert_no_callable(compiled.instructions)
    assert compiled.spec == validated

    rising = ss.evaluate_strategy(compiled, _bars(40))
    assert rising.available is True
    assert rising.entry_hit is True
    assert rising.exit_hit is False
    assert rising.held_sessions == 0
    assert rising.target_weight_bps == 1000
    assert rising.reason_codes == ()
    assert rising.digest == compiled.digest

    # held_sessions >= 5 independently flips the exit branch.
    held = ss.evaluate_strategy(compiled, _bars(40), held_sessions=5)
    assert held.available is True
    assert held.entry_hit is True
    assert held.exit_hit is True
    assert held.held_sessions == 5

    falling = ss.evaluate_strategy(compiled, _bars(40, base=500, trend=-2))
    assert falling.available is True
    assert falling.entry_hit is False
    assert falling.exit_hit is True

    # Evaluating the raw spec is equivalent to evaluating its compiled form.
    assert ss.evaluate_strategy(_example(), _bars(40)) == rising


def test_v33_t14_combination_outside_template_library_and_feature_change() -> None:
    combination = _entry_spec(
        [
            "and",
            ["gt", ["return_n", ["field", "close"], 3], ["int", 0]],
            [
                "lt",
                ["std", ["field", "close"], 5],
                ["sub", ["field", "high"], ["field", "low"]],
            ],
        ],
        exit=[
            "or",
            ["lt", ["return_n", ["field", "close"], 2], ["int", 0]],
            ["ge", ["held_sessions"], ["int", 3]],
        ],
    )
    compiled = ss.compile_strategy_spec(combination)
    assert compiled.requires_bars == 5
    result = ss.evaluate_strategy(compiled, _bars(40))
    assert result.available is True
    assert result.entry_hit is True
    assert result.exit_hit is False

    # A hand-built fixed tape: close jumps up in the last 4 sessions after a
    # flat then lower block, while volume_lots steadily falls.
    bars = []
    for index in range(40):
        if index < 28:
            close = 200
        elif index < 36:
            close = 100
        else:
            close = 100 + 2 * (index - 35)
        bars.append(
            {
                "session": index,
                "open": close - 1,
                "high": close + 1,
                "low": close - 2,
                "close": close,
                "volume_lots": 1000 - 10 * index,
            }
        )

    short_return = _entry_spec(
        ["gt", ["return_n", ["field", "close"], 3], ["int", 0]], exit=_no_exit()
    )
    long_return = _entry_spec(
        ["gt", ["return_n", ["field", "close"], 12], ["int", 0]], exit=_no_exit()
    )
    volume_return = _entry_spec(
        ["gt", ["return_n", ["field", "volume_lots"], 3], ["int", 0]], exit=_no_exit()
    )
    assert ss.evaluate_strategy(short_return, bars).entry_hit is True
    assert ss.evaluate_strategy(long_return, bars).entry_hit is False
    assert ss.evaluate_strategy(volume_return, bars).entry_hit is False


# --------------------------------------------------------------------------
# Invalid structures
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "code"),
    [
        pytest.param(_entry_spec(["gt", ["lag", ["field", "close"], 0], ["int", 0]]), "INVALID_LAG", id="lag-zero"),
        pytest.param(_entry_spec(["gt", ["lag", ["field", "close"], -1], ["int", 0]]), "INVALID_LAG", id="lag-negative"),
        pytest.param(_entry_spec(["gt", ["lag", ["field", "close"], 121], ["int", 0]]), "WINDOW_LIMIT", id="lag-over-window"),
        pytest.param(_entry_spec(["gt", ["mean", ["field", "close"], 121], ["int", 0]]), "WINDOW_LIMIT", id="mean-over-window"),
        pytest.param(_entry_spec(["gt", ["mean", ["field", "close"], 0], ["int", 0]]), "INVALID_WINDOW", id="mean-zero"),
        pytest.param(_entry_spec(["gt", ["mean", ["field", "close"], 5.0], ["int", 0]]), "INVALID_WINDOW", id="mean-float"),
        pytest.param(_entry_spec(["gt", ["mean", ["field", "close"], True], ["int", 0]]), "BOOLEAN_AS_NUMBER", id="window-bool"),
        pytest.param(_entry_spec(["gt", ["field", "close", 1], ["int", 0]]), "INVALID_ARITY", id="future-index-extra-arg"),
        pytest.param(_entry_spec(_deep_not(7)), "DEPTH_LIMIT", id="depth-9"),
        pytest.param(
            _entry_spec(["and", *[_gt_zero_field() for _ in range(33)]]),
            "NODE_LIMIT",
            id="nodes-over-64",
        ),
        pytest.param(
            _entry_spec(["gt", ["lag", ["lag", ["field", "close"], 60], 61], ["int", 0]]),
            "WARMUP_LIMIT",
            id="warmup-over-120",
        ),
        pytest.param(_entry_spec(["gt", ["field", "settle"], ["int", 0]]), "CROSS_MARKET_FIELD", id="stock-settle"),
        pytest.param(_entry_spec(["gt", ["field", "twap"], ["int", 0]]), "UNKNOWN_FIELD", id="unknown-field"),
        pytest.param(_entry_spec(["mystery", ["field", "close"]]), "UNKNOWN_OPERATOR", id="unknown-operator"),
        pytest.param(_entry_spec(["gt", ["int", True], ["int", 0]]), "BOOLEAN_AS_NUMBER", id="int-bool"),
        pytest.param(_entry_spec(["gt", ["int", 1.5], ["int", 0]]), "INVALID_LITERAL", id="int-float"),
        pytest.param(_entry_spec(["gt", ["int", float("nan")], ["int", 0]]), "NON_FINITE_LITERAL", id="int-nan"),
        pytest.param(_entry_spec(["gt", ["int", float("inf")], ["int", 0]]), "NON_FINITE_LITERAL", id="int-inf"),
        pytest.param(
            _entry_spec(["gt", ["int", 1_000_000_001], ["int", 0]]),
            "NUMERIC_RANGE",
            id="int-range",
        ),
        pytest.param(
            _entry_spec(["gt", ["field", "close"], ["field", "volume_lots"]]),
            "UNIT_MISMATCH",
            id="compare-units",
        ),
        pytest.param(
            _entry_spec(["gt", ["sub", ["field", "close"], ["field", "volume_lots"]], ["int", 0]]),
            "UNIT_MISMATCH",
            id="sub-units",
        ),
        pytest.param(
            _entry_spec(["and", ["field", "close"], _gt_zero_field()]),
            "TYPE_MISMATCH",
            id="and-number",
        ),
        pytest.param(
            _entry_spec(["not", ["field", "close"]]),
            "TYPE_MISMATCH",
            id="not-number",
        ),
        pytest.param(
            _entry_spec(["gt", ["field", "close"]]),
            "INVALID_ARITY",
            id="missing-argument",
        ),
        pytest.param(
            _entry_spec(["gt", ["field", "close"], "x"]),
            "INVALID_NODE",
            id="scalar-string-node",
        ),
        pytest.param(_entry_spec(["field", "close"]), "ENTRY_NOT_BOOL", id="entry-not-bool"),
    ],
)
def test_v33_t14_invalid_specs_are_rejected(spec: object, code: str) -> None:
    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec(spec)
    assert exc.value.code == code
    with pytest.raises(ss.InvalidStrategySpec):
        ss.compile_strategy_spec(spec)


def test_v33_t14_exit_must_be_bool_and_futures_settle_is_allowed() -> None:
    bad_exit = _example()
    bad_exit["exit"] = ["field", "close"]
    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec(bad_exit)
    assert exc.value.code == "EXIT_NOT_BOOL"

    futures = _entry_spec(
        ["gt", ["field", "settle"], ["int", 0]],
        market="FUTURES",
        exit=_no_exit(),
    )
    compiled = ss.compile_strategy_spec(futures)
    result = ss.evaluate_strategy(compiled, _bars(5))
    assert result.available is True
    assert result.entry_hit is True


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        pytest.param(lambda s: s.update(extra=1), "UNKNOWN_TOP_LEVEL_FIELD", id="unknown-top-field"),
        pytest.param(lambda s: s.pop("sizing"), "MISSING_KEY", id="missing-key"),
        pytest.param(lambda s: s.update(schema="StrategySpec.v1"), "INVALID_SCHEMA", id="bad-schema"),
        pytest.param(lambda s: s.update(market="CRYPTO"), "INVALID_MARKET", id="bad-market"),
        pytest.param(lambda s: s.update(period="1m"), "INVALID_PERIOD", id="bad-period"),
        pytest.param(lambda s: s.update(execution_ref="  "), "INVALID_REF", id="bad-execution-ref"),
        pytest.param(lambda s: s.update(risk_ref=""), "INVALID_REF", id="bad-risk-ref"),
        pytest.param(lambda s: s.update(sizing={"kind": "target_weight_bps", "value": 0}), "INVALID_SIZING", id="sizing-zero"),
        pytest.param(lambda s: s.update(sizing={"kind": "target_weight_bps", "value": 10001}), "INVALID_SIZING", id="sizing-high"),
        pytest.param(lambda s: s.update(sizing={"kind": "target_weight_bps", "value": True}), "INVALID_SIZING", id="sizing-bool"),
        pytest.param(lambda s: s.update(sizing={"kind": "target_weight_bps", "value": "1000"}), "INVALID_SIZING", id="sizing-str"),
        pytest.param(lambda s: s.update(sizing={"kind": "shares", "value": 100}), "INVALID_SIZING", id="sizing-kind"),
        pytest.param(lambda s: s.update(sizing={"kind": "target_weight_bps", "value": 100, "x": 1}), "INVALID_SIZING", id="sizing-extra"),
        pytest.param(lambda s: s.update(sizing={"kind": "target_weight_bps", "value": float("nan")}), "NON_FINITE_LITERAL", id="sizing-nan"),
        pytest.param(lambda s: s.update(max_holding_sessions=0), "INVALID_MAX_HOLDING", id="hold-zero"),
        pytest.param(lambda s: s.update(max_holding_sessions=251), "INVALID_MAX_HOLDING", id="hold-high"),
        pytest.param(lambda s: s.update(max_holding_sessions=True), "BOOLEAN_AS_NUMBER", id="hold-bool"),
        pytest.param(lambda s: s.update(max_holding_sessions=5.0), "INVALID_MAX_HOLDING", id="hold-float"),
    ],
)
def test_v33_t14_invalid_top_level_fields_are_rejected(mutate, code: str) -> None:
    spec = _example()
    mutate(spec)
    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec(spec)
    assert exc.value.code == code


def test_v33_t14_duplicate_keys_and_json_nan_are_rejected() -> None:
    duplicate = '{"schema":"StrategySpec.v2","schema":"StrategySpec.v2"}'
    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec(duplicate)
    assert exc.value.code == "DUPLICATE_KEY"

    nan_text = (
        '{"schema":"StrategySpec.v2","market":"STOCK","period":"1d",'
        '"entry":["gt",["int",NaN],["int",0]],'
        '"exit":["gt",["int",0],["int",1]],'
        '"sizing":{"kind":"target_weight_bps","value":1000},'
        '"execution_ref":"next-close-v2","risk_ref":"host-policy-fixture-v2"}'
    )
    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec(nan_text)
    assert exc.value.code == "NON_FINITE_LITERAL"

    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec("{not json")
    assert exc.value.code == "INVALID_JSON"


# --------------------------------------------------------------------------
# Resources, warmup and session continuity
# --------------------------------------------------------------------------


def test_v33_t14_resource_limits_accept_boundaries_and_bound_steps(monkeypatch) -> None:
    # Depth exactly 8 (base comparison depth 2 + six not wrappers).
    depth_eight = _entry_spec(_deep_not(6), exit=_no_exit())
    compiled = ss.compile_strategy_spec(depth_eight)
    result = ss.evaluate_strategy(compiled, _bars(5))
    assert result.available is True
    assert result.entry_hit is True  # six negations cancel out

    # Node count exactly 64 across entry and exit:
    # entry = 1 and-node + 20 three-node comparisons = 61, exit = 3.
    at_limit = _entry_spec(
        ["and", *[_gt_zero_field() for _ in range(20)]], exit=_no_exit()
    )
    compiled_limit = ss.compile_strategy_spec(at_limit)
    result_limit = ss.evaluate_strategy(compiled_limit, _bars(5))
    assert result_limit.available is True
    assert result_limit.entry_hit is True

    # Warmup exactly 120 prior bars -> 121 bars required.
    max_warmup = _entry_spec(
        ["gt", ["lag", ["field", "close"], 120], ["int", 0]], exit=_no_exit()
    )
    compiled_max = ss.compile_strategy_spec(max_warmup)
    assert compiled_max.requires_bars == 121
    assert ss.evaluate_strategy(compiled_max, _bars(121)).available is True

    # Evaluation steps are hard-bounded: exhausting the budget is unavailable.
    compiled_example = ss.compile_strategy_spec(_example())
    monkeypatch.setattr(ss, "_MAX_EVAL_STEPS", 2)
    starved = ss.evaluate_strategy(compiled_example, _bars(40))
    assert starved.available is False
    assert starved.entry_hit is False
    assert starved.exit_hit is False
    assert starved.target_weight_bps == 0
    assert "STEP_LIMIT" in starved.reason_codes


def test_v33_t14_short_history_and_session_gap_are_unavailable() -> None:
    compiled = ss.compile_strategy_spec(_example())
    short = ss.evaluate_strategy(compiled, _bars(20))
    assert short.available is False
    assert short.entry_hit is False
    assert short.exit_hit is False
    assert short.target_weight_bps == 0
    assert "INSUFFICIENT_HISTORY" in short.reason_codes

    # A gap inside the 21-bar window blocks evaluation; held_sessions/exit can
    # never be reported as a true exit on unavailable data.
    gapped = ss.evaluate_strategy(compiled, _bars(40, gap_after=25), held_sessions=10)
    assert gapped.available is False
    assert gapped.entry_hit is False
    assert gapped.exit_hit is False
    assert gapped.target_weight_bps == 0
    assert "SESSION_GAP" in gapped.reason_codes

    falling_gapped = ss.evaluate_strategy(
        compiled, _bars(40, base=500, trend=-2, gap_after=25)
    )
    assert falling_gapped.available is False
    assert falling_gapped.exit_hit is False

    # A gap strictly before the required window does not block it.
    early_gap = ss.evaluate_strategy(compiled, _bars(40, gap_after=5))
    assert early_gap.available is True
    assert early_gap.entry_hit is True
    assert early_gap.exit_hit is False


def test_v33_t14_division_by_zero_and_bad_inputs_never_emit_false_signals() -> None:
    zero_div = _entry_spec(
        ["gt", ["div_safe", ["int", 1], ["sub", ["field", "close"], ["field", "close"]]], ["int", 0]],
        exit=_no_exit(),
    )
    result = ss.evaluate_strategy(zero_div, _bars(40))
    assert result.available is False
    assert result.entry_hit is False
    assert result.exit_hit is False
    assert result.target_weight_bps == 0
    assert "DIV_ZERO" in result.reason_codes

    zero_return = _entry_spec(
        [
            "gt",
            ["return_n", ["sub", ["field", "close"], ["field", "close"]], 2],
            ["int", 0],
        ],
        exit=_no_exit(),
    )
    result_return = ss.evaluate_strategy(zero_return, _bars(40))
    assert result_return.available is False
    assert result_return.entry_hit is False
    assert "DIV_ZERO" in result_return.reason_codes

    nan_bars = _bars(40)
    nan_bars[-1]["volume_lots"] = float("nan")
    result_nan = ss.evaluate_strategy(_example(), nan_bars)
    assert result_nan.available is False
    assert result_nan.entry_hit is False
    assert result_nan.exit_hit is False
    assert "NON_FINITE_INPUT" in result_nan.reason_codes

    missing_bars = _bars(40)
    del missing_bars[-1]["session"]
    result_session = ss.evaluate_strategy(_example(), missing_bars)
    assert result_session.available is False
    assert "MISSING_FIELD" in result_session.reason_codes

    # Entry succeeds, the exit branch is missing a field and would be true if
    # it were available: the result must be unavailable and exit_hit False.
    no_volume = _bars(40)
    for bar in no_volume:
        bar.pop("volume_lots")
    exit_missing = _entry_spec(
        _gt_zero_field(), exit=["gt", ["field", "volume_lots"], ["int", 0]]
    )
    result_exit = ss.evaluate_strategy(exit_missing, no_volume, held_sessions=9)
    assert result_exit.available is False
    assert result_exit.entry_hit is False
    assert result_exit.exit_hit is False
    assert "MISSING_FIELD" in result_exit.reason_codes

    bad_held = ss.evaluate_strategy(_example(), _bars(40), held_sessions=-1)
    assert bad_held.available is False
    assert "INVALID_HELD_SESSIONS" in bad_held.reason_codes


# --------------------------------------------------------------------------
# Canonical serialization and digest
# --------------------------------------------------------------------------


def test_v33_t14_canonical_digest_is_stable_and_commutative_only_where_valid() -> None:
    first = _example()
    second = _example()
    assert ss.canonical_json(first) == ss.canonical_json(second)
    assert ss.strategy_digest(first) == ss.strategy_digest(second)

    swapped = _example()
    entry = swapped["entry"]
    swapped["entry"] = ["and", entry[2], entry[1]]
    exit_node = swapped["exit"]
    swapped["exit"] = ["or", exit_node[2], exit_node[1]]
    assert ss.canonical_json(swapped) == ss.canonical_json(first)
    assert ss.strategy_digest(swapped) == ss.strategy_digest(first)
    assert ss.compile_strategy_spec(swapped).digest == ss.compile_strategy_spec(first).digest

    # Non-commutative operands keep their order and therefore their digest.
    left = _entry_spec(
        ["gt", ["sub", ["field", "close"], ["field", "open"]], ["int", 0]], exit=_no_exit()
    )
    right = _entry_spec(
        ["gt", ["sub", ["field", "open"], ["field", "close"]], ["int", 0]], exit=_no_exit()
    )
    assert ss.strategy_digest(left) != ss.strategy_digest(right)

    # sub repeats are meaningful and are not deduplicated.
    repeated = _entry_spec(
        ["gt", ["sub", ["field", "close"], ["field", "close"]], ["int", 0]], exit=_no_exit()
    )
    validated = ss.validate_strategy_spec(repeated)
    assert len(validated["entry"][1]) == 3

    # and/or sort and deduplicate repeated children, keeping arity valid.
    a = _gt_zero_field("close")
    b = ["gt", ["field", "close"], ["int", 1]]
    deduped = _entry_spec(["and", b, a, a], exit=_no_exit())
    assert len(ss.validate_strategy_spec(deduped)["entry"]) == 3  # and, a, b

    duplicate_only = _entry_spec(["and", a, a], exit=_no_exit())
    normalized = ss.validate_strategy_spec(duplicate_only)
    assert len(normalized["entry"]) == 3  # and + two identical children remain valid
    assert ss.evaluate_strategy(duplicate_only, _bars(5)).available is True


# --------------------------------------------------------------------------
# Registry extension and prompt/validator parity
# --------------------------------------------------------------------------


def _abs_gap(a, b):
    return abs(a - b)


def test_v33_t14_registered_custom_operator_is_visible_and_executable() -> None:
    registry = OperatorRegistry(DEFAULT_REGISTRY.specs())
    custom_spec = OperatorSpec(
        name="abs_gap",
        signature="abs_gap(a: NUMBER, b: NUMBER) -> NUMBER[SCALAR]",
        description=(
            "Input: two NUMBER values a and b (PRICE or SCALAR); Output: NUMBER in unit SCALAR, "
            "abs(a-b); not stateful; requires no extra history beyond its inputs; reads only the "
            "current visible bar; missing or non-finite inputs are unavailable; precision Decimal "
            "fixed point 28, compiler/version aqs-strategy-spec-v2."
        ),
        result_type="NUMBER",
        kind="binary",
        arity=2,
        implementation=_abs_gap,
    )
    registry.register(custom_spec)
    with pytest.raises(OperatorRegistrationError):
        registry.register(custom_spec)

    described = registry.describe("abs_gap")
    for token in (
        "Input",
        "Output",
        "stateful",
        "requires_history",
        "visibility",
        "missing",
        "precision",
    ):
        assert token in described
    assert "abs_gap" in registry.prompt_text()

    schema = ss.strategy_prompt_schema(registry=registry)
    assert schema["operators"]["abs_gap"] == described
    assert described in schema["prompt"]
    assert "abs_gap" in schema["operators"]
    assert "abs_gap" not in ss.strategy_prompt_schema()["prompt"]

    custom = _entry_spec(
        [
            "and",
            ["gt", ["abs_gap", ["field", "close"], ["mean", ["field", "close"], 3]], ["int", 1]],
            ["gt", ["field", "volume_lots"], ["int", 0]],
        ],
        exit=_no_exit(),
    )
    validated = ss.validate_strategy_spec(custom, registry=registry)
    assert validated["entry"][0] == "and"
    compiled = ss.compile_strategy_spec(custom, registry=registry)
    result = ss.evaluate_strategy(compiled, _bars(30), registry=registry)
    assert result.available is True
    assert result.entry_hit is True
    assert result.exit_hit is False
    assert ss.self_test_vectors(compiled, registry=registry)[0]["available"] is True

    # The default whitelist still rejects the unregistered operator.
    with pytest.raises(ss.InvalidStrategySpec) as exc:
        ss.validate_strategy_spec(custom)
    assert exc.value.code == "UNKNOWN_OPERATOR"


def test_v33_t14_prompt_schema_uses_registry_descriptions_and_example() -> None:
    schema = ss.strategy_prompt_schema()
    assert schema["schema"] == ss.SCHEMA
    assert schema["compiler"] == ss.COMPILER
    assert set(schema["operators"]) == set(DEFAULT_REGISTRY.names())
    assert REQUIRED_OPERATORS <= set(DEFAULT_REGISTRY.names())
    assert schema["fields"] == {k: list(v) for k, v in MARKET_FIELDS.items()}
    assert "settle" in schema["fields"]["FUTURES"]
    assert "settle" not in schema["fields"]["STOCK"]
    assert schema["example"] == ss.EXAMPLE_SPEC

    for name in DEFAULT_REGISTRY.names():
        described = DEFAULT_REGISTRY.describe(name)
        assert schema["operators"][name] == described
        assert described in schema["prompt"]
        spec = DEFAULT_REGISTRY.get(name)
        assert spec.signature in described
        for token in (
            "Input",
            "Output",
            "stateful:",
            "requires_history:",
            "visibility:",
            "missing:",
            "precision/version:",
        ):
            assert token in described

    prompt = schema["prompt"]
    for token in (
        "StrategySpec.v2",
        "target_weight_bps",
        "held_sessions",
        "max_holding_sessions",
        "open",
        "high",
        "low",
        "close",
        "volume_lots",
        "settle",
        "eval/exec",
        "Example",
    ):
        assert token in prompt
    assert json.dumps(ss.EXAMPLE_SPEC, indent=2) in prompt

    with pytest.raises(OperatorRegistrationError):
        registry = OperatorRegistry(DEFAULT_REGISTRY.specs())
        registry.register(DEFAULT_REGISTRY.get("lag"))
    assert len(DEFAULT_REGISTRY.specs()) == len(DEFAULT_REGISTRY.names())


# --------------------------------------------------------------------------
# Separation of entry, exit, holding period and sizing
# --------------------------------------------------------------------------


def test_v33_t14_holding_period_exit_and_sizing_change_results() -> None:
    bars = _bars(40)
    spec = _entry_spec(_gt_zero_field(), exit=_no_exit())
    no_holding_exit = ss.evaluate_strategy(spec, bars, held_sessions=10)
    assert no_holding_exit.available is True
    assert no_holding_exit.entry_hit is True
    assert no_holding_exit.exit_hit is False
    assert no_holding_exit.held_sessions == 10

    limited = dict(spec)
    limited["max_holding_sessions"] = 5
    assert ss.evaluate_strategy(limited, bars, held_sessions=0).exit_hit is False
    assert ss.evaluate_strategy(limited, bars, held_sessions=4).exit_hit is False
    held_to_limit = ss.evaluate_strategy(limited, bars, held_sessions=5)
    assert held_to_limit.exit_hit is True
    assert held_to_limit.entry_hit is True

    # A different exit tree changes exit_hit on the same fixed tape.
    exit_true = _entry_spec(_gt_zero_field(), exit=_gt_zero_field())
    assert ss.evaluate_strategy(exit_true, bars).exit_hit is True

    # Sizing changes target_weight_bps but not the entry/exit signal.
    sized = _entry_spec(_gt_zero_field(), exit=_no_exit())
    sized["sizing"] = {"kind": "target_weight_bps", "value": 250}
    small = ss.evaluate_strategy(sized, bars)
    large = ss.evaluate_strategy(spec, bars)
    assert small.target_weight_bps == 250
    assert large.target_weight_bps == 1000
    assert small.entry_hit == large.entry_hit is True
    assert small.exit_hit == large.exit_hit is False

    # Entry and exit are evaluated independently: entry uses close, exit uses
    # volume_lots which is absent -> unavailable, never a fabricated signal.
    no_volume = _bars(40)
    for bar in no_volume:
        bar.pop("volume_lots")
    independent = _entry_spec(
        _gt_zero_field(), exit=["gt", ["field", "volume_lots"], ["int", 0]]
    )
    result = ss.evaluate_strategy(independent, no_volume, held_sessions=3)
    assert result.available is False
    assert result.entry_hit is False
    assert result.exit_hit is False
    assert result.target_weight_bps == 0


def test_v33_t14_self_test_vectors_are_fixed_and_sealed() -> None:
    compiled = ss.compile_strategy_spec(_example())
    first = ss.self_test_vectors(compiled)
    second = ss.self_test_vectors(ss.compile_strategy_spec(_example()))
    assert isinstance(first, tuple)
    assert first == second
    assert len(first) == 4
    assert all(vector["digest"] == compiled.digest for vector in first)
    assert all(vector["bars_digest"] and len(vector["bars_digest"]) == 64 for vector in first)

    by_name = {vector["name"]: vector for vector in first}
    rising_zero = by_name["rising_held_0"]
    assert rising_zero["available"] is True
    assert rising_zero["entry_hit"] is True
    assert rising_zero["exit_hit"] is False
    assert by_name["rising_held_10"]["exit_hit"] is True
    assert by_name["falling_held_0"]["entry_hit"] is False
    assert by_name["falling_held_0"]["exit_hit"] is True

    encoded = json.dumps(first, sort_keys=True, separators=(",", ":"))
    rehash = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    assert rehash == hashlib.sha256(
        json.dumps(second, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
