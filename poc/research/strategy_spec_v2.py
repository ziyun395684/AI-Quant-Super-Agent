"""StrategySpec.v2: typed, point-in-time restricted strategy expressions (T14).

The model proposes a JSON tree; the host validates it, compiles it into a
restricted tuple instruction set and evaluates it with a fixed interpreter.
Nothing here calls ``eval``/``exec``, imports model text, or reads files.
Signals, exits, holding period and sizing are kept separate.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, DecimalException, localcontext
from hashlib import sha256

from poc.research.feature_ops import (
    DEFAULT_REGISTRY,
    FIELD_UNITS,
    MARKET_FIELDS,
    OperatorRegistry,
)

SCHEMA = "StrategySpec.v2"
COMPILER = "aqs-strategy-spec-v2"

MAX_DEPTH = 8
MAX_NODES = 64
MAX_WINDOW = 120
MAX_WARMUP = 120
MAX_INT = 1_000_000_000
MAX_HELD_SESSIONS = 250
MIN_WEIGHT_BPS = 1
MAX_WEIGHT_BPS = 10_000
MAX_ABS_VALUE = Decimal("1e18")
DECIMAL_PRECISION = 28

_BUILTIN_OPERATORS = frozenset(
    {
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
)
_TOP_LEVEL_REQUIRED = frozenset(
    {"schema", "market", "period", "entry", "exit", "sizing", "execution_ref", "risk_ref"}
)
_TOP_LEVEL_ALLOWED = _TOP_LEVEL_REQUIRED | {"max_holding_sessions"}
_MAX_EVAL_STEPS = 50_000


class InvalidStrategySpec(ValueError):
    """The strategy tree is structurally invalid; ``code`` identifies the rule."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}" if message else code)


@dataclass(frozen=True, slots=True)
class _Info:
    result_type: str
    unit: str | None
    warmup: int

    @property
    def computed_unit(self) -> str | None:
        # Only the int node itself is a contextual comparison threshold.
        return "SCALAR" if self.unit == "LITERAL" else self.unit


@dataclass(frozen=True, slots=True)
class CompiledStrategy:
    spec: dict
    digest: str
    compiler: str
    requires_bars: int
    instructions: tuple
    extension_contracts: tuple[tuple[str, str], ...] = ()

    @property
    def warmup(self) -> int:
        """Number of prior bars required before the decision bar."""
        return self.requires_bars - 1


@dataclass(frozen=True, slots=True)
class StrategyEvaluation:
    available: bool
    entry_hit: bool
    exit_hit: bool
    held_sessions: int
    target_weight_bps: int
    reason_codes: tuple[str, ...]
    digest: str


EXAMPLE_SPEC = {
    "schema": "StrategySpec.v2",
    "market": "STOCK",
    "period": "1d",
    "entry": [
        "and",
        ["gt", ["field", "close"], ["max", ["lag", ["field", "high"], 1], 20]],
        ["gt", ["field", "volume_lots"], ["mean", ["lag", ["field", "volume_lots"], 1], 10]],
    ],
    "exit": [
        "or",
        ["ge", ["held_sessions"], ["int", 5]],
        ["lt", ["field", "close"], ["mean", ["field", "close"], 5]],
    ],
    "sizing": {"kind": "target_weight_bps", "value": 1000},
    "execution_ref": "next-close-v2",
    "risk_ref": "host-policy-fixture-v2",
}


def _canonical_dumps(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _duplicate_free_object(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise InvalidStrategySpec("DUPLICATE_KEY", f"duplicate object key: {key}")
        result[key] = value
    return result


def _reject_json_constant(token: str) -> object:
    raise InvalidStrategySpec("NON_FINITE_LITERAL", f"non-finite JSON constant: {token}")


def _parse_raw(raw: object) -> Mapping:
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
            parsed = json.loads(
                text,
                object_pairs_hook=_duplicate_free_object,
                parse_constant=_reject_json_constant,
            )
        except InvalidStrategySpec:
            raise
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidStrategySpec("INVALID_JSON", str(exc)[:200]) from exc
        if not isinstance(parsed, Mapping):
            raise InvalidStrategySpec("INVALID_ROOT", "strategy spec must be a JSON object")
        return parsed
    if isinstance(raw, Mapping):
        return raw
    raise InvalidStrategySpec("INVALID_ROOT", "strategy spec must be an object")


def _integer(
    value: object,
    *,
    code: str,
    low: int | None = None,
    high: int | None = None,
    high_code: str | None = None,
    low_code: str | None = None,
) -> int:
    if isinstance(value, bool):
        raise InvalidStrategySpec("BOOLEAN_AS_NUMBER", "booleans are not numbers")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidStrategySpec("NON_FINITE_LITERAL", "non-finite literal")
        raise InvalidStrategySpec(code, "only integer literals are allowed")
    if not isinstance(value, int):
        raise InvalidStrategySpec(code, f"expected int, got {type(value).__name__}")
    if low is not None and value < low:
        raise InvalidStrategySpec(low_code or code, f"{value} < {low}")
    if high is not None and value > high:
        raise InvalidStrategySpec(high_code or code, f"{value} > {high}")
    return value


def _window_value(value: object, *, nonpositive_code: str) -> int:
    number = _integer(value, code="INVALID_WINDOW")
    if number <= 0:
        raise InvalidStrategySpec(nonpositive_code, f"window must be positive, got {number}")
    if number > MAX_WINDOW:
        raise InvalidStrategySpec("WINDOW_LIMIT", f"window {number} exceeds {MAX_WINDOW}")
    return number


def _validate_ref(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise InvalidStrategySpec("INVALID_REF", f"{label} must be a non-empty string")
    return value


def _validate_sizing(raw: object) -> dict:
    if not isinstance(raw, Mapping) or set(raw) != {"kind", "value"}:
        raise InvalidStrategySpec("INVALID_SIZING", "sizing must be {kind, value}")
    if raw["kind"] != "target_weight_bps":
        raise InvalidStrategySpec("INVALID_SIZING", "sizing.kind must be target_weight_bps")
    value = raw["value"]
    if isinstance(value, bool):
        raise InvalidStrategySpec("INVALID_SIZING", "sizing.value must be an integer")
    if isinstance(value, float) and not math.isfinite(value):
        raise InvalidStrategySpec("NON_FINITE_LITERAL", "non-finite sizing value")
    if type(value) is not int or not MIN_WEIGHT_BPS <= value <= MAX_WEIGHT_BPS:
        raise InvalidStrategySpec(
            "INVALID_SIZING", f"sizing.value must be int {MIN_WEIGHT_BPS}..{MAX_WEIGHT_BPS}"
        )
    return {"kind": "target_weight_bps", "value": value}


def _check_arity(registry: OperatorRegistry, name: str, count: int) -> None:
    arity = registry.get(name).arity
    if isinstance(arity, int):
        if count != arity:
            raise InvalidStrategySpec("INVALID_ARITY", f"{name} expects {arity} argument(s)")
    else:
        minimum = int(arity[:-1])
        if count < minimum:
            raise InvalidStrategySpec("INVALID_ARITY", f"{name} expects at least {minimum} arguments")


def _validate_node(
    node: object,
    *,
    market: str,
    registry: OperatorRegistry,
    depth: int,
    stats: list[int],
) -> tuple[list, _Info]:
    if not isinstance(node, list):
        raise InvalidStrategySpec("INVALID_NODE", "expression node must be a list")
    if not node or not isinstance(node[0], str):
        raise InvalidStrategySpec("INVALID_NODE", "expression node needs an operator name")

    op = node[0]
    stats[0] += 1
    if stats[0] > MAX_NODES:
        raise InvalidStrategySpec("NODE_LIMIT", f"more than {MAX_NODES} nodes")
    if depth > MAX_DEPTH:
        raise InvalidStrategySpec("DEPTH_LIMIT", f"tree depth exceeds {MAX_DEPTH}")
    stats[1] = max(stats[1], depth)

    try:
        operator = registry.get(op)
    except KeyError:
        raise InvalidStrategySpec("UNKNOWN_OPERATOR", f"operator not whitelisted: {op}") from None
    _check_arity(registry, op, len(node) - 1)

    if op == "field":
        name = node[1]
        if not isinstance(name, str):
            raise InvalidStrategySpec("INVALID_FIELD", "field name must be a string")
        if name not in MARKET_FIELDS[market]:
            if any(name in fields for other, fields in MARKET_FIELDS.items() if other != market):
                raise InvalidStrategySpec("CROSS_MARKET_FIELD", f"{name} is not a {market} field")
            raise InvalidStrategySpec("UNKNOWN_FIELD", f"unknown field: {name}")
        return ["field", name], _Info("NUMBER", FIELD_UNITS[name], 0)

    if op == "int":
        value = _integer(node[1], code="INVALID_LITERAL")
        if abs(value) > MAX_INT:
            raise InvalidStrategySpec("NUMERIC_RANGE", f"integer literal exceeds +/-{MAX_INT}")
        return ["int", value], _Info("NUMBER", "LITERAL", 0)

    if op == "held_sessions":
        return ["held_sessions"], _Info("NUMBER", "SESSIONS", 0)

    if op in ("lag", "mean", "max", "min", "std", "return_n"):
        child, info = _validate_node(
            node[1], market=market, registry=registry, depth=depth + 1, stats=stats
        )
        if info.result_type != "NUMBER":
            raise InvalidStrategySpec("TYPE_MISMATCH", f"{op} requires a NUMBER input")
        if op == "lag":
            k = _window_value(node[2], nonpositive_code="INVALID_LAG")
            return ["lag", child, k], _Info("NUMBER", info.computed_unit, info.warmup + k)
        n = _window_value(node[2], nonpositive_code="INVALID_WINDOW")
        if op == "return_n":
            return ["return_n", child, n], _Info("NUMBER", "RETURN", info.warmup + n)
        return [op, child, n], _Info("NUMBER", info.computed_unit, info.warmup + n - 1)

    if op in ("sub", "div_safe", "gt", "ge", "lt", "le"):
        left, left_info = _validate_node(
            node[1], market=market, registry=registry, depth=depth + 1, stats=stats
        )
        right, right_info = _validate_node(
            node[2], market=market, registry=registry, depth=depth + 1, stats=stats
        )
        for side in (left_info, right_info):
            if side.result_type != "NUMBER":
                raise InvalidStrategySpec("TYPE_MISMATCH", f"{op} requires NUMBER inputs")
        a, b = left_info.computed_unit, right_info.computed_unit
        warmup = max(left_info.warmup, right_info.warmup)
        if op == "sub":
            if a != b:
                raise InvalidStrategySpec("UNIT_MISMATCH", f"sub requires equal units, got {a}/{b}")
            return [op, left, right], _Info("NUMBER", a, warmup)
        if op == "div_safe":
            # Equal units cancel. A scalar denominator only scales its numerator.
            # Keep other quotients distinct rather than silently discarding units.
            unit = "SCALAR" if a == b else a if b == "SCALAR" else f"({a}/{b})"
            return [op, left, right], _Info("NUMBER", unit, warmup)
        if a != b and "LITERAL" not in (left_info.unit, right_info.unit):
            raise InvalidStrategySpec("UNIT_MISMATCH", f"{op} compares incompatible units {a}/{b}")
        return [op, left, right], _Info("BOOL", None, warmup)

    if op in ("and", "or"):
        children: list[list] = []
        warmups: list[int] = []
        for arg in node[1:]:
            child, info = _validate_node(
                arg, market=market, registry=registry, depth=depth + 1, stats=stats
            )
            if info.result_type != "BOOL":
                raise InvalidStrategySpec("TYPE_MISMATCH", f"{op} requires BOOL arguments")
            children.append(child)
            warmups.append(info.warmup)
        children.sort(key=_canonical_dumps)
        unique: list[list] = []
        seen: set[str] = set()
        for child in children:
            key = _canonical_dumps(child)
            if key in seen:
                continue
            seen.add(key)
            unique.append(child)
        if len(unique) < 2:
            # Keep the representation valid (and/or need >= 2 children).
            unique = children
        return [op, *unique], _Info("BOOL", None, max(warmups))

    if op == "not":
        child, info = _validate_node(
            node[1], market=market, registry=registry, depth=depth + 1, stats=stats
        )
        if info.result_type != "BOOL":
            raise InvalidStrategySpec("TYPE_MISMATCH", "not requires a BOOL argument")
        return ["not", child], _Info("BOOL", None, info.warmup)

    # Whitelisted custom operator: element-wise over child expressions, with
    # integer parameters. Neither extension calls nor their outputs are literals.
    if operator.kind == "window" or operator.kind == "stateful":
        raise InvalidStrategySpec(
            "UNSUPPORTED_OPERATOR", f"custom operator kind {operator.kind!r} is not executable"
        )
    args: list[object] = []
    child_warmups: list[int] = []
    units: list[str] = []
    for arg in node[1:]:
        if isinstance(arg, list):
            child, info = _validate_node(
                arg, market=market, registry=registry, depth=depth + 1, stats=stats
            )
            args.append(child)
            child_warmups.append(info.warmup)
            units.append(info.computed_unit or "BOOL")
        else:
            value = _integer(arg, code="INVALID_LITERAL")
            if abs(value) > MAX_INT:
                raise InvalidStrategySpec("NUMERIC_RANGE", f"integer literal exceeds +/-{MAX_INT}")
            args.append(value)
            units.append("SCALAR")
    if operator.input_units is not None:
        if tuple(units) != operator.input_units:
            raise InvalidStrategySpec("UNIT_MISMATCH", f"{op} expects {operator.input_units}, got {units}")
    elif "BOOL" in units or len(set(units)) > 1:
        raise InvalidStrategySpec("UNIT_MISMATCH", f"{op} requires one common numeric unit")
    warmup = max(child_warmups, default=0)
    if operator.result_type == "BOOL":
        return [op, *args], _Info("BOOL", None, warmup)
    return [op, *args], _Info("NUMBER", operator.result_unit or "SCALAR", warmup)


def _validate_spec(
    raw: object, registry: OperatorRegistry
) -> tuple[dict, _Info, _Info]:
    source = _parse_raw(raw)
    unknown = [key for key in source if key not in _TOP_LEVEL_ALLOWED]
    if unknown:
        raise InvalidStrategySpec("UNKNOWN_TOP_LEVEL_FIELD", f"unknown field: {unknown[0]!r}")
    missing = [key for key in _TOP_LEVEL_REQUIRED if key not in source]
    if missing:
        raise InvalidStrategySpec("MISSING_KEY", f"missing field: {missing[0]}")

    if source["schema"] != SCHEMA:
        raise InvalidStrategySpec("INVALID_SCHEMA", f"schema must be {SCHEMA}")
    market = source["market"]
    if market not in MARKET_FIELDS:
        raise InvalidStrategySpec("INVALID_MARKET", f"unknown market: {market!r}")
    if source["period"] != "1d":
        raise InvalidStrategySpec("INVALID_PERIOD", "period must be 1d")

    sizing = _validate_sizing(source["sizing"])
    execution_ref = _validate_ref(source["execution_ref"], "execution_ref")
    risk_ref = _validate_ref(source["risk_ref"], "risk_ref")

    max_holding: int | None = None
    if "max_holding_sessions" in source:
        max_holding = _integer(
            source["max_holding_sessions"],
            code="INVALID_MAX_HOLDING",
            low=1,
            high=MAX_HELD_SESSIONS,
            low_code="INVALID_MAX_HOLDING",
            high_code="INVALID_MAX_HOLDING",
        )

    stats = [0, 0]
    entry, entry_info = _validate_node(
        source["entry"], market=market, registry=registry, depth=1, stats=stats
    )
    if entry_info.result_type != "BOOL":
        raise InvalidStrategySpec("ENTRY_NOT_BOOL", "entry must be a BOOL expression")
    exit_node, exit_info = _validate_node(
        source["exit"], market=market, registry=registry, depth=1, stats=stats
    )
    if exit_info.result_type != "BOOL":
        raise InvalidStrategySpec("EXIT_NOT_BOOL", "exit must be a BOOL expression")
    if entry_info.warmup > MAX_WARMUP:
        raise InvalidStrategySpec("WARMUP_LIMIT", f"entry warmup {entry_info.warmup} exceeds {MAX_WARMUP}")
    if exit_info.warmup > MAX_WARMUP:
        raise InvalidStrategySpec("WARMUP_LIMIT", f"exit warmup {exit_info.warmup} exceeds {MAX_WARMUP}")

    spec: dict = {
        "schema": SCHEMA,
        "market": market,
        "period": "1d",
        "entry": entry,
        "exit": exit_node,
        "sizing": sizing,
        "execution_ref": execution_ref,
        "risk_ref": risk_ref,
    }
    if max_holding is not None:
        spec["max_holding_sessions"] = max_holding
    return spec, entry_info, exit_info


def validate_strategy_spec(raw: object, *, registry: OperatorRegistry = DEFAULT_REGISTRY) -> dict:
    """Validate and return the canonical (normalized) StrategySpec.v2 dict."""
    return _validate_spec(raw, registry)[0]


def canonical_json(raw: object, *, registry: OperatorRegistry = DEFAULT_REGISTRY) -> str:
    """Canonical JSON: sorted keys, compact separators, and/or children sorted."""
    return _canonical_dumps(validate_strategy_spec(raw, registry=registry))


def strategy_digest(raw: object, *, registry: OperatorRegistry = DEFAULT_REGISTRY) -> str:
    return sha256(canonical_json(raw, registry=registry).encode("utf-8")).hexdigest()


def _instruction_node(node: list) -> tuple:
    op = node[0]
    if op in ("field", "int"):
        return (op, node[1])
    if op == "held_sessions":
        return ("held_sessions",)
    if op in ("lag", "mean", "max", "min", "std", "return_n"):
        return (op, _instruction_node(node[1]), node[2])
    if op in ("sub", "div_safe", "gt", "ge", "lt", "le"):
        return (op, _instruction_node(node[1]), _instruction_node(node[2]))
    if op in ("and", "or"):
        return (op, *(_instruction_node(child) for child in node[1:]))
    if op == "not":
        return ("not", _instruction_node(node[1]))
    return (op, *(_instruction_node(arg) if isinstance(arg, list) else arg for arg in node[1:]))


def _extension_names(node: tuple) -> set[str]:
    names = set() if node[0] in _BUILTIN_OPERATORS else {node[0]}
    for arg in node[1:]:
        if isinstance(arg, tuple):
            names.update(_extension_names(arg))
    return names


def compile_strategy_spec(
    raw: object, *, registry: OperatorRegistry = DEFAULT_REGISTRY
) -> CompiledStrategy:
    spec, entry_info, exit_info = _validate_spec(raw, registry)
    warmup = max(entry_info.warmup, exit_info.warmup)
    instructions = (
        ("entry", _instruction_node(spec["entry"])),
        ("exit", _instruction_node(spec["exit"])),
    )
    extensions = _extension_names(instructions[0][1]) | _extension_names(instructions[1][1])
    return CompiledStrategy(
        spec=spec,
        digest=sha256(_canonical_dumps(spec).encode("utf-8")).hexdigest(),
        compiler=COMPILER,
        requires_bars=warmup + 1,
        instructions=instructions,
        extension_contracts=tuple((name, registry.describe(name)) for name in sorted(extensions)),
    )


class _NumberError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _to_decimal(value: object, *, non_finite_code: str, invalid_code: str) -> Decimal:
    if isinstance(value, bool):
        raise _NumberError(invalid_code)
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise _NumberError(non_finite_code)
        number = Decimal(str(value))
    else:
        raise _NumberError(invalid_code)
    if not number.is_finite():
        raise _NumberError(non_finite_code)
    if abs(number) > MAX_ABS_VALUE:
        raise _NumberError("NUMERIC_RANGE")
    return number


_DECIMAL_CONTEXT = Context(prec=DECIMAL_PRECISION, rounding=ROUND_HALF_EVEN)


def evaluate_strategy(
    compiled_or_spec: object,
    bars: object,
    *,
    held_sessions: int = 0,
    registry: OperatorRegistry = DEFAULT_REGISTRY,
) -> StrategyEvaluation:
    """Evaluate at the last bar; any missing/unusable input yields available=False."""
    if isinstance(compiled_or_spec, CompiledStrategy):
        compiled = compiled_or_spec
        for name, description in compiled.extension_contracts:
            if name not in registry or registry.describe(name) != description:
                raise InvalidStrategySpec("OPERATOR_CONTRACT_MISMATCH", name)
    else:
        compiled = compile_strategy_spec(compiled_or_spec, registry=registry)
    digest = compiled.digest

    def unavailable(*codes: str) -> StrategyEvaluation:
        return StrategyEvaluation(
            available=False,
            entry_hit=False,
            exit_hit=False,
            held_sessions=held_sessions,
            target_weight_bps=0,
            reason_codes=tuple(sorted(set(codes))) or ("UNAVAILABLE",),
            digest=digest,
        )

    if type(held_sessions) is not int or held_sessions < 0:
        return unavailable("INVALID_HELD_SESSIONS")
    if isinstance(bars, (str, bytes, bytearray)) or not isinstance(bars, Sequence):
        return unavailable("INVALID_BARS")
    bar_list = list(bars)
    if not bar_list:
        return unavailable("NO_BARS")
    required = compiled.requires_bars
    if len(bar_list) < required:
        return unavailable("INSUFFICIENT_HISTORY")
    window = bar_list[-required:]

    sessions: list[int] = []
    for bar in window:
        if not isinstance(bar, Mapping):
            return unavailable("INVALID_BAR")
        if "session" not in bar:
            return unavailable("MISSING_FIELD")
        session = bar["session"]
        if type(session) is not int:
            return unavailable("INVALID_BAR")
        sessions.append(session)
    if any(sessions[i + 1] != sessions[i] + 1 for i in range(len(sessions) - 1)):
        return unavailable("SESSION_GAP")

    entry_root = compiled.instructions[0][1]
    exit_root = compiled.instructions[1][1]
    warmups: dict[int, int] = {}

    def map_warmups(node: tuple) -> int:
        key = id(node)
        if key in warmups:
            return warmups[key]
        op = node[0]
        if op not in registry:
            raise InvalidStrategySpec("UNKNOWN_OPERATOR", f"operator not whitelisted: {op}")
        if op in ("field", "int", "held_sessions"):
            value = 0
        elif op == "lag":
            value = map_warmups(node[1]) + node[2]
        elif op in ("mean", "max", "min", "std"):
            value = map_warmups(node[1]) + node[2] - 1
        elif op == "return_n":
            value = map_warmups(node[1]) + node[2]
        elif op in ("sub", "div_safe", "gt", "ge", "lt", "le"):
            value = max(map_warmups(node[1]), map_warmups(node[2]))
        elif op in ("and", "or"):
            value = max(map_warmups(child) for child in node[1:])
        elif op == "not":
            value = map_warmups(node[1])
        else:
            value = max(
                (map_warmups(arg) for arg in node[1:] if isinstance(arg, tuple)), default=0
            )
        warmups[key] = value
        return value

    map_warmups(entry_root)
    map_warmups(exit_root)

    memo: dict[tuple[int, int], tuple[bool, object, tuple[str, ...]]] = {}
    steps = [0]

    def fail(*codes: str) -> tuple[bool, object, tuple[str, ...]]:
        return (False, None, tuple(sorted(set(codes))))

    def numeric_result(value: Decimal) -> tuple[bool, object, tuple[str, ...]]:
        if not value.is_finite():
            return fail("NON_FINITE_RESULT")
        if abs(value) > MAX_ABS_VALUE:
            return fail("NUMERIC_RANGE")
        return (True, value, ())

    def ev(node: tuple, index: int) -> tuple[bool, object, tuple[str, ...]]:
        key = (id(node), index)
        if key in memo:
            return memo[key]
        steps[0] += 1
        if steps[0] > _MAX_EVAL_STEPS:
            result = fail("STEP_LIMIT")
            memo[key] = result
            return result
        if index < warmups.get(id(node), 0):
            result = fail("INSUFFICIENT_HISTORY")
            memo[key] = result
            return result
        op = node[0]

        if op == "field":
            bar = window[index]
            name = node[1]
            if name not in bar:
                result = fail("MISSING_FIELD")
            else:
                try:
                    value = _to_decimal(
                        bar[name], non_finite_code="NON_FINITE_INPUT", invalid_code="INVALID_BAR"
                    )
                except _NumberError as exc:
                    result = fail(exc.code)
                else:
                    result = (True, value, ())
        elif op == "int":
            result = (True, Decimal(node[1]), ())
        elif op == "held_sessions":
            result = (True, Decimal(held_sessions), ())
        elif op == "lag":
            result = ev(node[1], index - node[2])
        elif op in ("mean", "max", "min", "std"):
            child, count = node[1], node[2]
            values: list[Decimal] = []
            reasons: list[str] = []
            ok = True
            for position in range(index - count + 1, index + 1):
                child_ok, child_value, child_codes = ev(child, position)
                if not child_ok:
                    ok = False
                    reasons.extend(child_codes)
                else:
                    values.append(child_value)  # type: ignore[arg-type]
            if not ok:
                result = fail(*reasons)
            elif op == "mean":
                result = numeric_result(sum(values, Decimal(0)) / Decimal(count))
            elif op == "max":
                result = numeric_result(max(values))
            elif op == "min":
                result = numeric_result(min(values))
            else:
                mean = sum(values, Decimal(0)) / Decimal(count)
                variance = sum(((v - mean) * (v - mean) for v in values), Decimal(0)) / Decimal(
                    count
                )
                if variance < 0:
                    variance = Decimal(0)
                result = numeric_result(variance.sqrt())
        elif op == "return_n":
            child, count = node[1], node[2]
            base = ev(child, index - count)
            current = ev(child, index)
            if not base[0] or not current[0]:
                result = fail(*(base[2] + current[2]))
            elif base[1] == 0:
                result = fail("DIV_ZERO")
            else:
                result = numeric_result((current[1] - base[1]) / base[1])  # type: ignore[operator]
        elif op == "sub":
            left = ev(node[1], index)
            right = ev(node[2], index)
            if not left[0] or not right[0]:
                result = fail(*(left[2] + right[2]))
            else:
                result = numeric_result(left[1] - right[1])  # type: ignore[operator]
        elif op == "div_safe":
            left = ev(node[1], index)
            right = ev(node[2], index)
            if not left[0] or not right[0]:
                result = fail(*(left[2] + right[2]))
            elif right[1] == 0:
                result = fail("DIV_ZERO")
            else:
                result = numeric_result(left[1] / right[1])  # type: ignore[operator]
        elif op in ("gt", "ge", "lt", "le"):
            left = ev(node[1], index)
            right = ev(node[2], index)
            if not left[0] or not right[0]:
                result = fail(*(left[2] + right[2]))
            else:
                a, b = left[1], right[1]
                if op == "gt":
                    hit = a > b  # type: ignore[operator]
                elif op == "ge":
                    hit = a >= b  # type: ignore[operator]
                elif op == "lt":
                    hit = a < b  # type: ignore[operator]
                else:
                    hit = a <= b  # type: ignore[operator]
                result = (True, bool(hit), ())
        elif op in ("and", "or"):
            values_bool: list[bool] = []
            reasons = []
            ok = True
            for child in node[1:]:
                child_ok, child_value, child_codes = ev(child, index)
                if not child_ok:
                    ok = False
                    reasons.extend(child_codes)
                else:
                    values_bool.append(bool(child_value))
            if not ok:
                result = fail(*reasons)
            elif op == "and":
                result = (True, all(values_bool), ())
            else:
                result = (True, any(values_bool), ())
        elif op == "not":
            child = ev(node[1], index)
            if not child[0]:
                result = child
            else:
                result = (True, not bool(child[1]), ())
        else:
            operator = registry.get(op)
            implementation = operator.implementation
            if implementation is None:
                result = fail("OPERATOR_NOT_IMPLEMENTED")
            else:
                args: list[object] = []
                reasons = []
                ok = True
                for arg in node[1:]:
                    if isinstance(arg, tuple):
                        child_ok, child_value, child_codes = ev(arg, index)
                        if not child_ok:
                            ok = False
                            reasons.extend(child_codes)
                        else:
                            args.append(child_value)
                    else:
                        args.append(arg)
                if not ok:
                    result = fail(*reasons)
                else:
                    try:
                        output = implementation(*args)
                    except ZeroDivisionError:
                        result = fail("DIV_ZERO")
                    except Exception:  # noqa: BLE001 - operator failures become a result code
                        result = fail("OPERATOR_RESULT_INVALID")
                    else:
                        if operator.result_type == "BOOL":
                            if type(output) is bool:
                                result = (True, output, ())
                            else:
                                result = fail("OPERATOR_RESULT_INVALID")
                        else:
                            try:
                                number = _to_decimal(
                                    output,
                                    non_finite_code="OPERATOR_RESULT_INVALID",
                                    invalid_code="OPERATOR_RESULT_INVALID",
                                )
                            except _NumberError as exc:
                                result = fail(exc.code)
                            else:
                                result = numeric_result(number)
        memo[key] = result
        return result

    last = len(window) - 1
    try:
        with localcontext(_DECIMAL_CONTEXT):
            entry_ok, entry_value, entry_reasons = ev(entry_root, last)
            exit_ok, exit_value, exit_reasons = ev(exit_root, last)
    except DecimalException:
        return unavailable("NUMERIC_RANGE")

    if not entry_ok or not exit_ok:
        return unavailable(*(entry_reasons + exit_reasons))
    if type(entry_value) is not bool or type(exit_value) is not bool:
        return unavailable("OPERATOR_RESULT_INVALID")

    entry_hit = entry_value
    exit_hit = exit_value
    max_holding = compiled.spec.get("max_holding_sessions")
    if max_holding is not None and held_sessions >= max_holding:
        exit_hit = True
    return StrategyEvaluation(
        available=True,
        entry_hit=entry_hit,
        exit_hit=exit_hit,
        held_sessions=held_sessions,
        target_weight_bps=compiled.spec["sizing"]["value"],
        reason_codes=(),
        digest=digest,
    )



def _self_test_bars() -> tuple[tuple[str, list[dict]], ...]:
    rising: list[dict] = []
    falling: list[dict] = []
    for index in range(130):
        close = 100 + 2 * index
        rising.append(
            {
                "session": index,
                "open": close - 1,
                "high": close + 1,
                "low": close - 2,
                "close": close,
                "volume_lots": 1000 + 10 * index,
                "settle": close,
            }
        )
        close = 500 - 2 * index
        falling.append(
            {
                "session": index,
                "open": close + 1,
                "high": close + 2,
                "low": close - 1,
                "close": close,
                "volume_lots": 1000 + 10 * index,
                "settle": close,
            }
        )
    return (("rising", rising), ("falling", falling))


def self_test_vectors(
    compiled: object, *, registry: OperatorRegistry = DEFAULT_REGISTRY
) -> tuple[dict, ...]:
    """Deterministic entry/exit summaries on fixed bars, for artifact sealing."""
    if not isinstance(compiled, CompiledStrategy):
        compiled = compile_strategy_spec(compiled, registry=registry)
    vectors: list[dict] = []
    for name, bars in _self_test_bars():
        bars_digest = sha256(_canonical_dumps(bars).encode("utf-8")).hexdigest()
        for held in (0, 10):
            evaluation = evaluate_strategy(
                compiled, bars, held_sessions=held, registry=registry
            )
            vectors.append(
                {
                    "name": f"{name}_held_{held}",
                    "bars_digest": bars_digest,
                    "bar_count": len(bars),
                    "held_sessions": held,
                    "available": evaluation.available,
                    "entry_hit": evaluation.entry_hit,
                    "exit_hit": evaluation.exit_hit,
                    "target_weight_bps": evaluation.target_weight_bps,
                    "reason_codes": list(evaluation.reason_codes),
                    "digest": compiled.digest,
                }
            )
    return tuple(vectors)


def strategy_prompt_schema(*, registry: OperatorRegistry = DEFAULT_REGISTRY) -> dict:
    """Prompt, constraints and operator descriptions from the same registry."""
    operators = {name: registry.describe(name) for name in registry.names()}
    fields = {market: list(names) for market, names in MARKET_FIELDS.items()}
    field_lines = "; ".join(
        f"{market}: {', '.join(names)}" for market, names in fields.items()
    )
    prompt = "\n".join(
        (
            "You are A04. Produce only one StrategySpec.v2 object as JSON; no prose, no code.",
            f"schema: {SCHEMA}; compiler: {COMPILER}; period: 1d; markets: STOCK, FUTURES.",
            (
                "Top-level fields: schema, market, period, entry (BOOL tree), exit (BOOL tree), "
                "sizing {\"kind\":\"target_weight_bps\",\"value\": integer 1..10000}, "
                "execution_ref (host-approved immutable reference), risk_ref (host-approved "
                "immutable reference); optional max_holding_sessions (integer 1..250)."
            ),
            (
                "Node grammar: [operator, args...]; arity counts arguments after the operator "
                "name. Scalar constants are integers only; booleans are not numbers; no floats, "
                "NaN or Infinity; no Python, eval/exec, reflection, files, shell, network or keys."
            ),
            (
                f"Limits: depth <= {MAX_DEPTH}, total nodes <= {MAX_NODES}, each window/lag "
                f"1..{MAX_WINDOW}, total warmup <= {MAX_WARMUP} prior bars "
                f"(requires_bars = warmup + 1), max_holding_sessions 1..{MAX_HELD_SESSIONS}, "
                f"integer literal abs <= {MAX_INT}."
            ),
            f"Field whitelist by market: {field_lines}. Cross-market fields are rejected.",
            (
                "Look-ahead is forbidden: windows use only the current and past visible bars; "
                "lag(x,k) reads t-k; a prior-high breakout is lag(max(high,n),1). A session gap "
                "inside a required window makes the evaluation unavailable."
            ),
            (
                "Operators registered in the active registry (validator and prompt share these "
                "descriptions):"
            ),
            registry.prompt_text(),
            "Example (valid StrategySpec.v2):",
            json.dumps(EXAMPLE_SPEC, indent=2),
        )
    )
    return {
        "schema": SCHEMA,
        "compiler": COMPILER,
        "prompt": prompt,
        "operators": operators,
        "fields": fields,
        "limits": {
            "max_depth": MAX_DEPTH,
            "max_nodes": MAX_NODES,
            "max_window": MAX_WINDOW,
            "max_warmup_prior_bars": MAX_WARMUP,
            "max_holding_sessions": MAX_HELD_SESSIONS,
            "target_weight_bps": [MIN_WEIGHT_BPS, MAX_WEIGHT_BPS],
            "max_int_abs": MAX_INT,
        },
        "example": json.loads(json.dumps(EXAMPLE_SPEC)),
    }
