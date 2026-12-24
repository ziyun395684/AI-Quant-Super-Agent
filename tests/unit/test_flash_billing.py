"""T12 Flash billing contract. All prices and usage are synthetic fixtures."""

from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest

from poc.model_gateway.call_gate import CallRejected, PriceQuote

_VERSION = "test-flash:1.0"
_USAGE = {
    "prompt_tokens": 5,
    "prompt_cache_hit_tokens": 2,
    "prompt_cache_miss_tokens": 3,
    "completion_tokens": 1,
    "total_tokens": 6,
}
_METER = {
    "input_tokens": 5,
    "output_tokens": 1,
    "actual_minor": 1,
    "cache_hit_tokens": 2,
    "cache_miss_tokens": 3,
    "price_version": _VERSION,
    "service_id": "fixture-1",
}


@pytest.fixture
def rates():
    from poc.model_gateway.flash_billing import FlashRates

    return FlashRates(_VERSION, 50_000, 200_000, 300_000)


def test_v33_t12_flash_maximum_quote_and_round_once(rates):
    assert rates.quote() == PriceQuote(_VERSION, 200_000, 300_000, 0)
    bounds = SimpleNamespace(max_input_tokens=5, max_output_tokens=1)
    assert rates.quote().ceiling(bounds) == 2
    assert rates.amount(hit=2, miss=3, output=1) == 1
    assert rates.amount(1, 4, 1) == 2
    assert rates.amount(1, 0, 0) == 1
    assert rates.amount(0, 5, 1) == rates.quote().ceiling(bounds)
    with pytest.raises(FrozenInstanceError):
        rates.hit = 1


@pytest.mark.parametrize("version", [None, False, "", " ", "x\n", "a b", "价", "a" * 129])
def test_v33_t12_flash_invalid_version(rates, version):
    with pytest.raises(CallRejected):
        replace(rates, version=version)


@pytest.mark.parametrize("field", ["hit", "miss", "output"])
@pytest.mark.parametrize("value", [True, 0, -1, 1.0, 2**31])
def test_v33_t12_flash_invalid_rate(rates, field, value):
    with pytest.raises(CallRejected):
        replace(rates, **{field: value})


def test_v33_t12_flash_hit_cannot_exceed_miss(rates):
    with pytest.raises(CallRejected):
        replace(rates, hit=rates.miss + 1)
    assert replace(rates, hit=rates.miss).quote() == rates.quote()


@pytest.mark.parametrize(
    "counts", [(0, 0, 1), (True, 1, 0), (1, -1, 1), (1, 0, 1.0), (2**31, 0, 1)]
)
def test_v33_t12_flash_bad_count(rates, counts):
    with pytest.raises(CallRejected):
        rates.amount(*counts)


@pytest.mark.parametrize(
    "details",
    [
        {},
        {"prompt_tokens_details": {"cached_tokens": 2}},
        {"completion_tokens_details": {"reasoning_tokens": 0}},
        {"completion_tokens_details": {}, "prompt_tokens_details": {}},
    ],
)
def test_v33_t12_flash_usage_does_not_double_bill_details(rates, details):
    usage = {**_USAGE, **details}
    meter = dict(_METER)
    assert rates.check(usage, meter) == {
        "price_version": _VERSION,
        "cache_hit_tokens": 2,
        "cache_miss_tokens": 3,
    }
    assert usage == {**_USAGE, **details} and meter == _METER


@pytest.mark.parametrize(
    "change",
    [
        {"prompt_tokens": 4},
        {"prompt_cache_hit_tokens": 2.0},
        {"prompt_cache_hit_tokens": 1, "prompt_cache_miss_tokens": 4},
        {"completion_tokens": True},
        {"total_tokens": 6.0},
        {"total_tokens": 7},
        {"tool_tokens": 1},
        {"prompt_tokens_details": {"cached_tokens": 3}},
        {"prompt_tokens_details": {"cached_tokens": 2.0}},
        {"prompt_tokens_details": {"audio_tokens": 0}},
        {"completion_tokens_details": {"reasoning_tokens": 1}},
        {"completion_tokens_details": {"reasoning_tokens": False}},
        {"completion_tokens_details": None},
        {"completion_tokens_details": {"tool_tokens": 1}},
    ],
)
def test_v33_t12_flash_rejects_inconsistent_or_extra_usage(rates, change):
    with pytest.raises(CallRejected):
        rates.check({**_USAGE, **change}, _METER)


@pytest.mark.parametrize(
    "change",
    [
        {"actual_minor": True},
        {"actual_minor": 0},
        {"actual_minor": 2},
        {"price_version": "old"},
        {"input_tokens": 5.0},
        {"output_tokens": True},
        {"cache_hit_tokens": 2.0},
        {"cache_miss_tokens": 1},
        {"cache_hit_tokens": 3, "cache_miss_tokens": 2},
    ],
)
def test_v33_t12_flash_rejects_meter_disagreement(rates, change):
    with pytest.raises(CallRejected):
        rates.check(_USAGE, {**_METER, **change})


def test_v33_t12_flash_requires_all_billing_facts(rates):
    for key in _USAGE:
        with pytest.raises(CallRejected):
            rates.check({k: v for k, v in _USAGE.items() if k != key}, _METER)
    for key in _METER.keys() - {"service_id"}:
        with pytest.raises(CallRejected):
            rates.check(_USAGE, {k: v for k, v in _METER.items() if k != key})
    with pytest.raises(CallRejected):
        rates.check(_USAGE, None)
    with pytest.raises(CallRejected):
        rates.check(None, _METER)
