"""T12 Flash provider usage only. Synthetic wire replies, no dispatch or credentials."""

from copy import deepcopy
from dataclasses import replace

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.flash_preflight import FLASH_BASIS, FLASH_ENDPOINT
from poc.model_gateway.research_roles import _encode
from poc.model_gateway.x02_protocol import REF, build_request, digest
from poc.model_gateway.x02_provider import ExchangeRejected, verify_reply

from .test_x02_provider import _reply

RATES = FlashRates("synthetic-usage", 1000, 20_000, 90_000)
CORE = {
    "prompt_tokens": 42,
    "prompt_cache_hit_tokens": 2,
    "prompt_cache_miss_tokens": 40,
    "completion_tokens": 12,
    "total_tokens": 54,
}
OPTIONAL = [
    {"completion_tokens_details": {"safety_tokens": 0}},
    {"completion_tokens_details": {"safety_tokens": 12, "reasoning_tokens": 0}},
    {"completion_tokens_details": {"safety_tokens": 3, "reasoning_tokens": None}},
    {"completion_tokens_details": {"safety_tokens": None}},
    {"completion_tokens_details": None},
    {"prompt_tokens_details": None},
    {"prompt_tokens_details": {"cached_tokens": None}},
    {
        "prompt_tokens_details": {"cached_tokens": 2},
        "completion_tokens_details": {"reasoning_tokens": 0, "safety_tokens": 6},
    },
]


def exchange(usage, *, independent=False, meter_change=None, content=None):
    req, response, meter = _reply()
    model = "deepseek-flash"
    req = replace(
        req,
        endpoint=FLASH_ENDPOINT,
        model=model,
        max_input_tokens=42,
        max_output_tokens=12,
        price_version=RATES.version,
        message_digest=digest(build_request(model, 12)),
    )
    response.update(model=model, usage=usage)
    if content is not None:
        response["choices"][0]["message"]["content"] = content
    raw = _encode(response)
    meter.update(
        intent=req.intent_key,
        request_digest=req.message_digest,
        response_digest=digest(raw),
        charge_basis=FLASH_BASIS,
        actual_minor=2,
        cache_hit_tokens=2,
        cache_miss_tokens=40,
        price_version=RATES.version,
    )
    meter.update(meter_change or {})
    result = verify_reply(
        raw, req, meter if independent else None, flash_rates=RATES, estimate_only=not independent
    )
    assert result["response_digest"] == digest(raw)
    return result


@pytest.mark.parametrize(
    "details", OPTIONAL + [{}, {"prompt_tokens_details": {"cached_tokens": 2}}]
)
def test_provider_breakdown_is_included_once(details):
    usage = {**CORE, **details}
    snapshot = deepcopy(usage)
    facts = exchange(usage)
    assert facts["decision"] == {"method": "MOMENTUM", "ref": REF}
    assert facts["input_tokens"] == 42 and facts["output_tokens"] == 12
    assert facts["cache_hit_tokens"] == 2 and facts["cache_miss_tokens"] == 40
    assert facts["estimated_micro_fen"] == 1_882_000 and facts["budget_minor"] == 2
    assert facts["actual_minor"] is None and facts["charge_basis"] == "PROVIDER_USAGE"
    assert RATES.estimate(usage) == RATES.estimate(CORE)
    assert usage == snapshot


def test_provider_invalid_decision_still_has_usage():
    facts = exchange({**CORE, "completion_tokens_details": {"safety_tokens": 4}}, content="{}")
    assert facts["decision"] is None and facts["estimated_micro_fen"] == 1_882_000


@pytest.mark.parametrize("field", CORE)
@pytest.mark.parametrize("bad", [None, True, -1, 1.0, "1", "missing"])
def test_provider_requires_integer_core_counters(field, bad):
    usage = {**CORE, "completion_tokens_details": {"safety_tokens": 2}}
    if bad == "missing":
        del usage[field]
    else:
        usage[field] = bad
    with pytest.raises(ExchangeRejected) as err:
        exchange(usage)
    assert err.value.stage == "USAGE"


@pytest.mark.parametrize(
    "change",
    [
        {"total_tokens": 55},
        {"prompt_cache_hit_tokens": 1},
        {"prompt_tokens": 43, "prompt_cache_miss_tokens": 41, "total_tokens": 55},
        {"completion_tokens": 13, "total_tokens": 55},
        {"prompt_tokens_details": {"cached_tokens": 3}},
        {"prompt_tokens_details": {"cached_tokens": 2.0}},
        {"prompt_tokens_details": {"audio_tokens": 0}},
        {"prompt_tokens_details": {"safety_tokens": 0}},
        {"prompt_tokens_details": []},
        {"completion_tokens_details": False},
        {"completion_tokens_details": {"reasoning_tokens": 1}},
        {"completion_tokens_details": {"reasoning_tokens": False}},
        {"completion_tokens_details": {"tool_tokens": 1}},
        {"completion_tokens_details": {"safety_tokens": 3, "tool_tokens": None}},
        {"completion_tokens_details": {"safety_tokens": 3, "reasoning_tokens": 1}},
        {"tool_tokens": 1},
        {"tool_calls": 1},
        {"cost": 0},
        *[{"completion_tokens_details": {"safety_tokens": v}} for v in (-1, 13, 1.0, False, "3")],
    ],
)
def test_provider_conflicts_and_overages_fail_closed(change):
    usage = {**CORE, "completion_tokens_details": {"safety_tokens": 2}, **change}
    with pytest.raises(ExchangeRejected) as err:
        exchange(usage)
    assert err.value.stage == "USAGE"


@pytest.mark.parametrize("details", OPTIONAL)
def test_independent_bill_keeps_its_original_detail_contract(details):
    with pytest.raises(ExchangeRejected) as err:
        exchange({**CORE, **details}, independent=True)
    assert err.value.stage == "USAGE"


def test_independent_bill_still_requires_an_exact_match():
    usage = {**CORE, "completion_tokens_details": {"reasoning_tokens": 0}}
    assert exchange(usage, independent=True)["actual_minor"] == 2
    for change in ({"actual_minor": 1}, {"output_tokens": 13}, {"cache_hit_tokens": 3}):
        with pytest.raises(CallRejected):
            exchange(usage, independent=True, meter_change=change)
