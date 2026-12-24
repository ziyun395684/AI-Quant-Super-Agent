"""One non-thinking Flash request, using an independently supplied tariff and meter.

Rates are integer CNY fen per million tokens, equivalent to the gate's micro-fen
per token. There are no default prices. The host binds the entire tariff and
authenticates the meter separately from the response and its usage declaration.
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

    def amount(self, hit: int, miss: int, output: int) -> int:
        """Round up once, after summing all three disjoint charges."""
        _require(all(type(n) is int and 0 <= n <= _MAX for n in (hit, miss, output)))
        _require(0 < hit + miss <= _MAX)
        micro_fen = hit * self.hit + miss * self.miss + output * self.output
        return (micro_fen + _MILLION - 1) // _MILLION

    def check(self, usage: dict, meter: dict) -> dict:
        """Require complete usage and exact agreement with the host's independent bill."""
        _require(type(usage) is dict and type(meter) is dict and usage.keys() <= _USAGE_FIELDS)
        hit = usage.get("prompt_cache_hit_tokens")
        miss = usage.get("prompt_cache_miss_tokens")
        output = usage.get("completion_tokens")
        actual = self.amount(hit, miss, output)
        _matches(usage, "prompt_tokens", hit + miss)
        _matches(usage, "total_tokens", hit + miss + output)
        for group, field, expected in (
            ("prompt_tokens_details", "cached_tokens", hit),
            ("completion_tokens_details", "reasoning_tokens", 0),
        ):
            if group in usage:
                details = usage[group]
                _require(type(details) is dict and details.keys() <= {field})
                if field in details:
                    _matches(details, field, expected)
        _matches(meter, "input_tokens", hit + miss)
        _matches(meter, "output_tokens", output)
        _matches(meter, "cache_hit_tokens", hit)
        _matches(meter, "cache_miss_tokens", miss)
        _matches(meter, "actual_minor", actual)
        _require(type(meter.get("price_version")) is str and meter["price_version"] == self.version)
        return {"cache_hit_tokens": hit, "cache_miss_tokens": miss, "price_version": self.version}
