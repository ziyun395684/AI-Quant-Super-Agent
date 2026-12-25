"""One non-thinking Flash request, using a bound tariff and an optional meter.

Rates are integer CNY fen per million tokens, equivalent to the gate's micro-fen
per token. There are no default prices. The host binds the entire tariff and
authenticates any selected meter separately from the response.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from poc.model_gateway.call_gate import CallRejected, PriceQuote

_MAX = 2**31 - 1
_MILLION = 1_000_000
_USAGE_FIELDS = {
    "prompt_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_tokens_details",
    "completion_tokens_details",
}


def _require(ok: bool) -> None:
    if not ok:
        raise CallRejected("invalid Flash tariff or inconsistent billing evidence")


def _matches(facts: dict, field: str, expected: int) -> None:
    value = facts.get(field)
    _require(type(value) is int and value == expected)


def _check_details(usage: dict, hit: int, output: int, *, provider_usage: bool) -> None:
    # Only the provider projection permits null optional details. A selected
    # independent meter keeps its original, narrower evidence contract.
    for group, field, expected in (
        ("prompt_tokens_details", "cached_tokens", hit),
        ("completion_tokens_details", "reasoning_tokens", 0),
    ):
        details = usage.get(group, {})
        if provider_usage and details is None:
            continue
        completion = provider_usage and group == "completion_tokens_details"
        allowed = {field, "safety_tokens"} if completion else {field}
        _require(type(details) is dict and details.keys() <= allowed)
        if field in details and not (provider_usage and details[field] is None):
            _matches(details, field, expected)
        # Safety tokens are included in completion_tokens, never a surcharge.
        safety = details.get("safety_tokens")
        if safety is not None:
            _require(type(safety) is int and 0 <= safety <= output)


@dataclass(frozen=True, slots=True)
class FlashRates:
    version: str
    hit: int
    miss: int
    output: int

    def __post_init__(self) -> None:
        _require(
            type(self.version) is str
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", self.version) is not None
            and all(
                type(rate) is int and 0 < rate <= _MAX
                for rate in (self.hit, self.miss, self.output)
            )
            and self.hit <= self.miss
        )

    def quote(self) -> PriceQuote:
        """Reserve assuming every input token misses the cache."""
        return PriceQuote(self.version, self.miss, self.output, 0)

    def micro_fen(self, hit: int, miss: int, output: int) -> int:
        _require(all(type(n) is int and 0 <= n <= _MAX for n in (hit, miss, output)))
        _require(0 < hit + miss <= _MAX)
        return hit * self.hit + miss * self.miss + output * self.output

    def amount(self, hit: int, miss: int, output: int) -> int:
        """Round up once for the integer budget, never for usage aggregation."""
        return (self.micro_fen(hit, miss, output) + _MILLION - 1) // _MILLION

    def estimate(self, usage: dict) -> dict:
        """Validate provider counters, never accept a model-reported price."""
        return self._estimate(usage, provider_usage=True)

    def _estimate(self, usage: dict, *, provider_usage: bool) -> dict:
        _require(type(usage) is dict and usage.keys() <= _USAGE_FIELDS)
        hit = usage.get("prompt_cache_hit_tokens")
        miss = usage.get("prompt_cache_miss_tokens")
        output = usage.get("completion_tokens")
        exact = self.micro_fen(hit, miss, output)
        _matches(usage, "prompt_tokens", hit + miss)
        _matches(usage, "total_tokens", hit + miss + output)
        _check_details(usage, hit, output, provider_usage=provider_usage)
        return {
            "input_tokens": hit + miss,
            "output_tokens": output,
            "cache_hit_tokens": hit,
            "cache_miss_tokens": miss,
            "estimated_micro_fen": exact,
            "budget_minor": self.amount(hit, miss, output),
            "price_version": self.version,
        }

    def check(self, usage: dict, meter: dict) -> dict:
        """Require complete usage and exact agreement with the selected independent bill."""
        _require(type(meter) is dict)
        estimate = self._estimate(usage, provider_usage=False)
        fields = ("input_tokens", "output_tokens", "cache_hit_tokens", "cache_miss_tokens")
        for name in fields:
            _matches(meter, name, estimate[name])
        _matches(meter, "actual_minor", estimate["budget_minor"])
        _require(type(meter.get("price_version")) is str and meter["price_version"] == self.version)
        return {k: estimate[k] for k in ("cache_hit_tokens", "cache_miss_tokens", "price_version")}
