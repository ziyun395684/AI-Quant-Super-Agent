"""Small account-scoped usage facts. No response content, credentials or endpoint."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import uuid4

from poc.model_gateway._x02_loopback import offline
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_MODELS


@dataclass(frozen=True, slots=True)
class UsageEvent:
    event_id: str
    owner: str
    day: str
    source: str
    model: str
    role: str
    task: str
    rates: FlashRates | None
    input_tokens: int | None
    output_tokens: int | None
    hit: int | None
    miss: int | None

    def __post_init__(self):
        if (
            not all(re.fullmatch("[0-9a-f]{32}", v) for v in (self.owner, self.event_id))
            or date.fromisoformat(self.day).isoformat() != self.day
            or self.source not in ("TEST_TRANSPORT", "CONTROLLED_HOST")
            or not re.fullmatch("[A-Za-z0-9._:-]{1,128}", self.model)
            or not re.fullmatch("A0[0-9]", self.role)
            or not re.fullmatch("[A-Za-z0-9._:-]{1,128}", self.task)
            or (
                self.rates is not None
                and (type(self.rates) is not FlashRates or self.model not in FLASH_MODELS)
            )
        ):
            raise ValueError("invalid usage binding")
        counts = (self.input_tokens, self.output_tokens, self.hit, self.miss)
        if all(v is None for v in counts):
            return
        if (
            any(type(v) is not int or not 0 <= v <= 2**31 - 1 for v in counts if v is not None)
            or not self.input_tokens
            or self.output_tokens is None
        ):
            raise ValueError("invalid usage counters")
        if self.hit is None and self.miss is None and self.rates is None:
            return
        if self.hit is None or self.miss is None or self.hit + self.miss != self.input_tokens:
            raise ValueError("invalid cache split")

    @property
    def estimated_micro_fen(self) -> int | None:
        if self.rates is None or self.input_tokens is None:
            return None
        return self.rates.micro_fen(self.hit, self.miss, self.output_tokens)


def example(owner: str) -> UsageEvent:
    """A fixed in-memory example, isolated from saved model settings and budgets."""
    if not offline():
        raise ValueError("offline example only")
    rates = FlashRates("example-v1", 2, 100, 200)
    facts = rates.estimate(
        {
            "prompt_tokens": 1000,
            "prompt_cache_hit_tokens": 400,
            "prompt_cache_miss_tokens": 600,
            "completion_tokens": 200,
            "total_tokens": 1200,
        }
    )
    return UsageEvent(
        uuid4().hex,
        owner,
        datetime.now(UTC).date().isoformat(),
        "TEST_TRANSPORT",
        "deepseek-flash",
        "A02",
        "example",
        rates,
        facts["input_tokens"],
        facts["output_tokens"],
        facts["cache_hit_tokens"],
        facts["cache_miss_tokens"],
    )
