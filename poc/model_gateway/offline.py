"""Synthetic model gateway using a trusted, fixed fixture catalog."""

from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from threading import Lock
from typing import Protocol


class Level(IntEnum):
    L0 = 0
    L1 = 1
    L2 = 2
    L3 = 3
    L4 = 4


class Outcome(StrEnum):
    RESPONSE = "response"
    NOT_SENT = "not_sent"
    TIMEOUT = "timeout"


class GatewayError(RuntimeError):
    pass


class Denied(GatewayError):
    pass


class Unavailable(GatewayError):
    pass


class UnknownCost(GatewayError):
    pass


class InvalidOutput(GatewayError):
    pass


def _identifier(value: str) -> None:
    if not (
        isinstance(value, str)
        and 0 < len(value) <= 64
        and value.isascii()
        and all(c.isalnum() or c in "-_." for c in value)
    ):
        raise ValueError("invalid fixture identifier")


def _nonnegative(*values: int) -> None:
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("expected nonnegative integers")


@dataclass(frozen=True)
class Scope:
    project: str
    task: str
    agent: str

    def __post_init__(self) -> None:
        for value in (self.project, self.task, self.agent):
            _identifier(value)


@dataclass(frozen=True)
class Request:
    scope: Scope
    request_id: str
    case: str
    minimum: Level

    def __post_init__(self) -> None:
        _identifier(self.request_id)
        _identifier(self.case)
        if not isinstance(self.scope, Scope) or not isinstance(self.minimum, Level):
            raise TypeError("invalid request scope or model level")


@dataclass(frozen=True)
class Rule:
    models: frozenset[str]
    cases: frozenset[str]
    max_synthetic_cents: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "models", frozenset(self.models))
        object.__setattr__(self, "cases", frozenset(self.cases))
        for value in self.models | self.cases:
            _identifier(value)
        _nonnegative(self.max_synthetic_cents)


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    other_units: int = 0

    def __post_init__(self) -> None:
        _nonnegative(
            self.input_tokens, self.output_tokens, self.cached_input_tokens, self.other_units
        )
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("cached tokens must be a subset of input tokens")


@dataclass(frozen=True)
class FixtureModel:
    model_id: str
    level: Level
    price_version: str
    quote_cents: int = 0
    estimated_latency_ms: int = 0
    input_rate: int = 0
    output_rate: int = 0
    cache_rate: int = 0
    other_rate: int = 0

    def __post_init__(self) -> None:
        _identifier(self.model_id)
        _identifier(self.price_version)
        if not isinstance(self.level, Level):
            raise TypeError("invalid model level")
        _nonnegative(self.quote_cents, self.estimated_latency_ms, *self.rates)
        if self.level is Level.L0 and (self.quote_cents or any(self.rates)):
            raise ValueError("deterministic L0 must be free")
        if not self.quote_cents and any(self.rates):
            raise ValueError("nonzero rates require a positive quote")

    @property
    def rates(self) -> tuple[int, int, int, int]:
        return self.input_rate, self.output_rate, self.cache_rate, self.other_rate

    def synthetic_cost(self, usage: Usage) -> int:
        units = (
            usage.input_tokens - usage.cached_input_tokens,
            usage.output_tokens,
            usage.cached_input_tokens,
            usage.other_units,
        )
        return sum(unit * rate for unit, rate in zip(units, self.rates, strict=True))


@dataclass(frozen=True)
class Fixture:
    outcome: Outcome
    label: str = ""
    summary: str = ""
    usage: Usage | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, Outcome):
            raise TypeError("invalid fixture outcome")
        if self.outcome is not Outcome.RESPONSE and (self.label or self.summary or self.usage):
            raise ValueError("non-response fixture cannot carry output or billed usage")


@dataclass(frozen=True)
class Attempt:
    request: Request
    model_id: str
    price_version: str
    quote_cents: int


class SyntheticBudget(Protocol):
    def claim(self, attempt: Attempt) -> str | None:
        """Atomically reserve and return a fresh claim, or refuse; never replay a claim.

        The reservation remains held across dispatch uncertainty or crashes. A ledger
        reservation id returned by an idempotent replay is not a fresh claim.
        """
        ...

    def settle(self, claim: str, actual_cents: int) -> None:
        """Settle only after a definitive fixture outcome; failures must propagate."""
        ...


@dataclass(frozen=True)
class Result:
    attempt: Attempt
    label: str
    summary: str
    usage: Usage | None
    synthetic_cents: int
    cache_hit: bool = False


class OfflineGateway:
    """A trusted host supplies immutable fixture data and resource rules, not callers."""

    def __init__(
        self,
        models: tuple[FixtureModel, ...],
        rules: Mapping[Scope, Rule],
        fixtures: Mapping[tuple[str, str], Fixture] | Callable[[tuple[str, str]], Fixture | None],
        *,
        budget: SyntheticBudget | None = None,
        cache_size: int = 32,
    ) -> None:
        _nonnegative(cache_size)
        self._models = {model.model_id: model for model in models}
        if len(self._models) != len(models):
            raise ValueError("duplicate model id")
        self._rules = dict(rules)
        self._read_fixture = dict(fixtures).get if isinstance(fixtures, Mapping) else fixtures
        self._budget = budget
        self._cache_size = cache_size
        self._cache: OrderedDict[tuple[Scope, str, str], tuple[str, str]] = OrderedDict()
        self._cache_lock = Lock()

    def invoke(self, request: Request) -> Result:
        rule = self._rules.get(request.scope)
        if rule is None or request.case not in rule.cases:
            raise Denied("fixture scope or case is not authorized")
        models = sorted(
            (
                model
                for model in self._models.values()
                if model.model_id in rule.models
                and model.level >= request.minimum
                and (request.minimum is not Level.L0 or model.level is Level.L0)
                and model.quote_cents <= rule.max_synthetic_cents
            ),
            key=lambda model: (model.quote_cents, model.estimated_latency_ms, model.model_id),
        )
        if not models:
            raise Denied("no authorized fixture model within capability and budget")
        for model in models[:2]:
            # Fallback is permitted only after a definitive no-send (zero cost).
            result = self._attempt(request, model)
            if result is not None:
                return result
        raise Unavailable("no response within the fixture attempt limit")

    def _attempt(self, request: Request, model: FixtureModel) -> Result | None:
        attempt = Attempt(request, model.model_id, model.price_version, model.quote_cents)
        key = (request.scope, request.case, model.model_id)
        if not model.quote_cents:
            with self._cache_lock:
                if key in self._cache:
                    self._cache.move_to_end(key)
                    label, summary = self._cache[key]
                    return Result(attempt, label, summary, None, 0, cache_hit=True)

        budget = self._budget
        claim = None
        if model.quote_cents:
            if budget is None:
                raise Denied("synthetic budget authority unavailable")
            claim = budget.claim(attempt)
            if not claim:
                raise Denied("synthetic budget claim refused or already used")

        fixture = self._read_fixture((model.model_id, request.case))
        if fixture is None:
            # Missing configuration isn't affirmative evidence of a no-send outcome.
            raise Unavailable("fixture missing from the trusted catalog")
        if fixture.outcome is Outcome.NOT_SENT:
            if budget is not None and claim is not None:
                budget.settle(claim, 0)
            return None
        if fixture.outcome is Outcome.TIMEOUT or not isinstance(fixture.usage, Usage):
            raise UnknownCost("fixture timeout or usage unavailable")

        actual = model.synthetic_cost(fixture.usage)
        if actual > model.quote_cents:
            raise UnknownCost("synthetic usage exceeds reserved quote")
        if budget is not None and claim is not None:
            budget.settle(claim, actual)
        if not (
            isinstance(fixture.label, str)
            and fixture.label in {"accept", "review", "reject"}
            and isinstance(fixture.summary, str)
            and 0 < len(fixture.summary.strip()) <= len(fixture.summary) <= 512
        ):
            raise InvalidOutput("fixture response does not match the result contract")
        if self._cache_size and not model.quote_cents:
            with self._cache_lock:
                self._cache[key] = (fixture.label, fixture.summary)
                self._cache.move_to_end(key)
                if len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return Result(attempt, fixture.label, fixture.summary, fixture.usage, actual)
