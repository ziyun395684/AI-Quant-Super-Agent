"""Account-owned usage with no credentials, model dispatch or external I/O."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates

from . import test_workspace_console as workspace
from .test_workspace_console import ROOT, action, client_for

site = workspace.site

PATH = ROOT + "/usage"
SAMPLE = {
    "prompt_tokens": 1000,
    "prompt_cache_hit_tokens": 400,
    "prompt_cache_miss_tokens": 600,
    "completion_tokens": 200,
    "total_tokens": 1200,
}
RATES = FlashRates("demo", 2, 100, 200)


def test_v33_t12_exact_usage():
    estimate = RATES.estimate(SAMPLE)
    assert estimate["estimated_micro_fen"] == 100800
    assert estimate["budget_minor"] == 1
    assert "actual_minor" not in estimate
    assert estimate["input_tokens"] == 1000 and estimate["output_tokens"] == 200


@pytest.mark.parametrize("field", list(SAMPLE))
@pytest.mark.parametrize("bad", [True, -1, 1.0, None, 2049])
def test_v33_t12_invalid_usage(field, bad):
    with pytest.raises(CallRejected):
        RATES.estimate({**SAMPLE, field: bad})


def test_v33_t12_example_ownership(site):
    c, admin, a, b, root = site
    mine, other, boss = a["token"], b["token"], admin["token"]
    review = ROOT + "/admin/accounts/" + a["user"]["id"] + "/usage"
    assert c.get(PATH).status_code == 401
    assert action(c, "GET", PATH, mine).json() == {"rows": []}
    for payload in ({"account_id": b["user"]["id"]}, {"usage": SAMPLE}, {"price": 0}):
        assert action(c, "POST", PATH + "/example", mine, payload).status_code == 400
    first = action(c, "POST", PATH + "/example", mine, {}).json()["rows"]
    assert len(first) == 1
    row = first[0]
    assert row["estimatedCny"] == "0.00100800"
    assert row["inputTokens"] == 1000 and row["outputTokens"] == 200
    assert row["totalTokens"] == 1200 and row["source"] == "TEST_TRANSPORT"
    assert row["cacheHitTokens"] == 400 and row["cacheMissTokens"] == 600
    assert action(c, "GET", PATH, other).json() == {"rows": []}
    assert action(c, "GET", review, other).status_code == 403
    assert action(c, "GET", review, boss).json()["rows"] == first
    assert action(c, "POST", review, boss, {}).status_code == 405
    assert action(c, "GET", PATH, boss).json() == {"rows": []}
    audit = action(c, "GET", ROOT + "/admin/audit", boss).json()["items"]
    assert any(x["target"] == "owner" and "用量" in x["action"] for x in audit)
    with client_for(root) as reopened:
        rows = action(reopened, "POST", PATH + "/example", mine, {}).json()["rows"]
        assert rows[0]["calls"] == 2 and rows[0]["estimatedCny"] == "0.00201600"


def test_v33_t12_idempotent_event_unknown_and_unpriced(site):
    from poc.dashboard.workspace_library import Library
    from poc.model_gateway.usage import example

    c, _, a, b, root = site
    db = Library(root / "library.sqlite3")
    event = example(a["user"]["id"])
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(db.record_usage, [event] * 5))
    with pytest.raises(ValueError):
        db.record_usage(replace(event, owner=b["user"]["id"]))
    with pytest.raises(ValueError):
        db.record_usage(replace(event, output_tokens=10))
    db.record_usage(
        replace(
            event, event_id="1" * 32, input_tokens=None, output_tokens=None, hit=None, miss=None
        )
    )
    db.record_usage(replace(event, event_id="2" * 32, rates=None))
    rows = action(c, "GET", PATH, a["token"]).json()["rows"]
    assert len(rows) == 2
    counted, unpriced = sorted(rows, key=lambda r: -r["calls"])
    assert counted["calls"] == 2 and counted["unknownCalls"] == 1
    assert counted["estimatedCny"] == "0.00100800" and counted["totalTokens"] == 1200
    assert unpriced["calls"] == unpriced["unpricedCalls"] == 1
    assert unpriced["estimatedCny"] is None and unpriced["totalTokens"] == 1200
    assert action(c, "GET", PATH, b["token"]).json()["rows"] == []
