"""Typed operator whitelist for StrategySpec.v2 (T14).

This module is descriptive only: executable semantics live in
``strategy_spec_v2``'s host interpreter and are dispatched by operator name.
A registry entry may carry a trusted host implementation for a newly
whitelisted operator; the interpreter never calls a method by operator name and
never evaluates model-supplied Python.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

RESULT_TYPES = ("NUMBER", "BOOL")
# LITERAL is syntax, never a value produced by a registered implementation.
_NUMERIC_UNITS = ("PRICE", "VOLUME", "SESSIONS", "RETURN", "SCALAR")
KINDS = ("window", "binary", "unary", "value", "stateful", "field")

# Market adapter surface.  A spec can only read the fields of its own market;
# ``settle`` is a FUTURES field and is rejected for STOCK.
MARKET_FIELDS: dict[str, tuple[str, ...]] = {
    "STOCK": ("open", "high", "low", "close", "volume_lots"),
    "FUTURES": ("open", "high", "low", "close", "volume_lots", "settle"),
}

FIELD_UNITS: dict[str, str] = {
    "open": "PRICE",
    "high": "PRICE",
    "low": "PRICE",
    "close": "PRICE",
    "settle": "PRICE",
    "volume_lots": "VOLUME",
}

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ARITY_RE = re.compile(r"^([0-9]+)\+$")

_DEFAULT_VISIBILITY = "point-in-time only: current and past sessions; no future bar is readable"
_DEFAULT_MISSING = "returns unavailable with a reason code; never a false zero"
_DEFAULT_PRECISION = (
    "Decimal fixed point, precision 28, rounding HALF_EVEN; compiler/version aqs-strategy-spec-v2"
)


class OperatorRegistrationError(ValueError):
    """An operator descriptor cannot be added to a registry."""


@dataclass(frozen=True, slots=True)
class OperatorSpec:
    """Description of one whitelisted operator.

    ``arity`` counts arguments after the operator name (an int, or ``"2+"``
    for variadic operators).  ``implementation`` is reserved for trusted host
    code registered with a new whitelist operator; it is called by the
    strategy interpreter with already-evaluated child values. Extensions
    may declare positional input units (or BOOL) and one numeric result unit.
    Without a declaration, numeric arguments must agree and the result of
    a NUMBER extension is a computed SCALAR, never a comparison literal.
    """

    name: str
    signature: str
    description: str
    result_type: str
    kind: str
    arity: int | str
    stateful: bool = False
    requires_history: bool = False
    visibility: str = _DEFAULT_VISIBILITY
    missing: str = _DEFAULT_MISSING
    precision: str = _DEFAULT_PRECISION
    implementation: Callable[..., object] | None = None
    input_units: tuple[str, ...] | None = None
    result_unit: str | None = None


def _render(spec: OperatorSpec) -> str:
    units = ()
    if spec.name not in _BUILTINS:
        inputs = (
            ", ".join(spec.input_units) if spec.input_units is not None else "same numeric unit"
        )
        output = "BOOL" if spec.result_type == "BOOL" else spec.result_unit or "SCALAR"
        units = (f"  input_units: {inputs}, result_unit: {output}",)
    return "\n".join(
        (
            f"{spec.name}: {spec.signature}",
            f"  description: {spec.description}",
            f"  result_type: {spec.result_type}; kind: {spec.kind}; arity: {spec.arity}",
            (
                f"  stateful: {'yes' if spec.stateful else 'no'}; "
                f"requires_history: {'yes' if spec.requires_history else 'no'}"
            ),
            *units,
            f"  visibility: {spec.visibility}",
            f"  missing: {spec.missing}",
            f"  precision/version: {spec.precision}",
        )
    )


class OperatorRegistry:
    """Named operator whitelist shared by the prompt generator and validator."""

    def __init__(self, specs: tuple[OperatorSpec, ...] | list[OperatorSpec] = ()) -> None:
        self._specs: dict[str, OperatorSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: OperatorSpec) -> OperatorSpec:
        if not isinstance(spec, OperatorSpec):
            raise OperatorRegistrationError("only OperatorSpec instances can be registered")
        if not isinstance(spec.name, str) or not _NAME_RE.match(spec.name):
            raise OperatorRegistrationError(f"invalid operator name: {spec.name!r}")
        if spec.result_type not in RESULT_TYPES:
            raise OperatorRegistrationError(f"invalid result_type: {spec.result_type!r}")
        if spec.kind not in KINDS:
            raise OperatorRegistrationError(f"invalid kind: {spec.kind!r}")
        if isinstance(spec.arity, bool) or not isinstance(spec.arity, (int, str)):
            raise OperatorRegistrationError(f"invalid arity: {spec.arity!r}")
        if isinstance(spec.arity, int) and spec.arity < 0:
            raise OperatorRegistrationError(f"invalid arity: {spec.arity!r}")
        if isinstance(spec.arity, str) and not _ARITY_RE.match(spec.arity):
            raise OperatorRegistrationError(f"invalid arity: {spec.arity!r}")
        if spec.name in _BUILTINS and spec != _BUILTINS[spec.name]:
            raise OperatorRegistrationError("built-in operator descriptions are immutable")
        if spec.input_units is not None and (
            not isinstance(spec.input_units, tuple)
            or len(spec.input_units) != spec.arity
            or any(unit not in (*_NUMERIC_UNITS, "BOOL") for unit in spec.input_units)
        ):
            raise OperatorRegistrationError(f"invalid input_units for {spec.name}")
        if spec.result_unit is not None and (
            spec.result_type != "NUMBER" or spec.result_unit not in _NUMERIC_UNITS
        ):
            raise OperatorRegistrationError(f"invalid result_unit for {spec.name}")
        if spec.name in self._specs:
            raise OperatorRegistrationError(f"duplicate operator: {spec.name}")
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> OperatorSpec:
        return self._specs[name]

    def describe(self, name: str) -> str:
        return _render(self.get(name))

    def prompt_text(self) -> str:
        return "\n\n".join(self.describe(name) for name in self.names())

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))

    def specs(self) -> tuple[OperatorSpec, ...]:
        return tuple(self._specs[name] for name in self.names())

    def __contains__(self, name: object) -> bool:
        return name in self._specs


def _spec(
    name: str,
    signature: str,
    description: str,
    result_type: str,
    kind: str,
    arity: int | str,
    *,
    stateful: bool = False,
    requires_history: bool = False,
) -> OperatorSpec:
    return OperatorSpec(
        name=name,
        signature=signature,
        description=description,
        result_type=result_type,
        kind=kind,
        arity=arity,
        stateful=stateful,
        requires_history=requires_history,
    )


_MINIMAL_OPERATORS: tuple[OperatorSpec, ...] = (
    _spec(
        "field",
        "field(name: field) -> NUMBER[PRICE|VOLUME]",
        "Input: a field name from the active market whitelist and its unit "
        "(open/high/low/close are PRICE, volume_lots is VOLUME, settle is PRICE and FUTURES-only). "
        "Output: NUMBER carrying that field's unit, read from the current visible daily bar.",
        "NUMBER",
        "field",
        1,
    ),
    _spec(
        "int",
        "int(value: int) -> NUMBER[LITERAL]",
        "Input: an integer literal (no unit) in +/-1000000000; booleans, floats and non-finite "
        "values are rejected. Output: direct comparison threshold in the other operand's unit. "
        "All calculations consume the literal as SCALAR.",
        "NUMBER",
        "value",
        1,
    ),
    _spec(
        "lag",
        "lag(x: NUMBER, k: int) -> NUMBER[same unit as x]",
        "Input: x NUMBER (any unit) and k integer 1..120. Output: NUMBER with the same unit as x, "
        "equal to x at t-k, strictly past.",
        "NUMBER",
        "window",
        2,
        requires_history=True,
    ),
    _spec(
        "mean",
        "mean(x: NUMBER, n: int) -> NUMBER[same unit as x]",
        "Input: x NUMBER (any unit) and n integer 1..120. Output: NUMBER with the same unit as x, "
        "the arithmetic mean of the last n visible observations t-n+1..t.",
        "NUMBER",
        "window",
        2,
        requires_history=True,
    ),
    _spec(
        "max",
        "max(x: NUMBER, n: int) -> NUMBER[same unit as x]",
        "Input: x NUMBER (any unit) and n integer 1..120. Output: NUMBER with the same unit as x, "
        "the maximum of the last n visible observations t-n+1..t; a prior-high breakout is written "
        "as lag(max(high,n),1).",
        "NUMBER",
        "window",
        2,
        requires_history=True,
    ),
    _spec(
        "min",
        "min(x: NUMBER, n: int) -> NUMBER[same unit as x]",
        "Input: x NUMBER (any unit) and n integer 1..120. Output: NUMBER with the same unit as x, "
        "the minimum of the last n visible observations t-n+1..t.",
        "NUMBER",
        "window",
        2,
        requires_history=True,
    ),
    _spec(
        "std",
        "std(x: NUMBER, n: int) -> NUMBER[same unit as x]",
        "Input: x NUMBER (any unit) and n integer 1..120. Output: NUMBER with the same unit as x, "
        "the population standard deviation (divide by n) of the last n visible observations.",
        "NUMBER",
        "window",
        2,
        requires_history=True,
    ),
    _spec(
        "return_n",
        "return_n(x: NUMBER, n: int) -> NUMBER[RETURN]",
        "Input: x NUMBER (any unit) and n integer 1..120. Output: NUMBER in unit RETURN, "
        "(x(t)-x(t-n))/x(t-n); a zero denominator is runtime unavailable DIV_ZERO.",
        "NUMBER",
        "window",
        2,
        requires_history=True,
    ),
    _spec(
        "sub",
        "sub(a: NUMBER, b: NUMBER) -> NUMBER[same unit]",
        "Input: a and b NUMBER with the same unit. Output: NUMBER in that unit, a-b, evaluated "
        "element-wise at the current bar.",
        "NUMBER",
        "binary",
        2,
    ),
    _spec(
        "div_safe",
        "div_safe(a: NUMBER, b: NUMBER) -> NUMBER[quotient unit]",
        "Input: two NUMBERs. Output: a/b, SCALAR for equal units, unit of a for SCALAR b, "
        "otherwise the ordered quotient unit (a/b). A zero denominator "
        "is runtime unavailable DIV_ZERO instead of a signal.",
        "NUMBER",
        "binary",
        2,
    ),
    _spec(
        "gt",
        "gt(a: NUMBER, b: NUMBER) -> BOOL",
        "Input: a and b NUMBER with the same unit, or one direct int threshold. Output: BOOL, a>b.",
        "BOOL",
        "binary",
        2,
    ),
    _spec(
        "ge",
        "ge(a: NUMBER, b: NUMBER) -> BOOL",
        "Input: a and b NUMBER with the same unit, or one direct int threshold. Output: BOOL, a>=b.",
        "BOOL",
        "binary",
        2,
    ),
    _spec(
        "lt",
        "lt(a: NUMBER, b: NUMBER) -> BOOL",
        "Input: a and b NUMBER with the same unit, or one direct int threshold. Output: BOOL, a<b.",
        "BOOL",
        "binary",
        2,
    ),
    _spec(
        "le",
        "le(a: NUMBER, b: NUMBER) -> BOOL",
        "Input: a and b NUMBER with the same unit, or one direct int threshold. Output: BOOL, a<=b.",
        "BOOL",
        "binary",
        2,
    ),
    _spec(
        "and",
        "and(*nodes: BOOL[2+]) -> BOOL",
        "Input: two or more BOOL expressions. Output: BOOL logical conjunction. Every child is "
        "evaluated; any unavailable child makes the node unavailable.",
        "BOOL",
        "binary",
        "2+",
    ),
    _spec(
        "or",
        "or(*nodes: BOOL[2+]) -> BOOL",
        "Input: two or more BOOL expressions. Output: BOOL logical disjunction. Every child is "
        "evaluated; any unavailable child makes the node unavailable.",
        "BOOL",
        "binary",
        "2+",
    ),
    _spec(
        "not",
        "not(a: BOOL) -> BOOL",
        "Input: one BOOL expression. Output: BOOL logical negation.",
        "BOOL",
        "unary",
        1,
    ),
    _spec(
        "held_sessions",
        "held_sessions() -> NUMBER[SESSIONS]",
        "Input: none. Output: NUMBER in unit SESSIONS supplied by the host from actual fills: 0 on "
        "the fill session and incremented on each subsequent held session. Stateful execution "
        "state, not market data; reads no bar history.",
        "NUMBER",
        "stateful",
        0,
        stateful=True,
    ),
)

_BUILTINS = {spec.name: spec for spec in _MINIMAL_OPERATORS}
DEFAULT_REGISTRY = OperatorRegistry(_MINIMAL_OPERATORS)
