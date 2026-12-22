"""Negative bindings for multi-candidate nomination and topic accounting."""

import pytest

from poc.research import hypothesis_contract as contract


def _nominations():
    candidates = [
        {"topic_ref": f"TOPIC-{symbol}", "symbol": symbol, "snapshot_refs": [symbol]}
        for symbol in ("000001", "000002", "000003")
    ]
    body = {
        "opportunities": [
            {
                "topic_ref": item["topic_ref"],
                "feature": "volume_lots",
                "evidence_ref": item["symbol"],
                "fact": "Volume observed",
            }
            for item in candidates
        ]
    }
    return body, {
        "candidates": candidates,
        "allowed_refs": ("pool", "volume_lots", "000001", "000002", "000003"),
        "decision_time": "2025-01-01T00:00:00Z",
        "pool_ref": "pool",
    }


def test_batch_nominations_bound_by_evidence():
    batch, context = _nominations()
    batch["opportunities"].reverse()
    parsed = contract.nominated_opportunities(batch, **context)
    assert parsed["TOPIC-000002"].candidate_refs == ("000002",)
    batch["opportunities"][1]["evidence_ref"] = "000003"
    with pytest.raises(contract.HypothesisContractRejected):
        contract.nominated_opportunities(batch, **context)


@pytest.mark.parametrize("invalid", ["missing", "duplicate", "unknown", "unapproved_feature"])
def test_reject_invalid_nominations(invalid):
    batch, context = _nominations()
    rows = batch["opportunities"]
    if invalid == "missing":
        rows.pop()
    elif invalid == "duplicate":
        rows[0] = rows[1]
    elif invalid == "unknown":
        rows[0]["topic_ref"] = "TOPIC-000099"
    else:
        rows[0]["feature"] = "pool"
    with pytest.raises(contract.HypothesisContractRejected):
        contract.nominated_opportunities(batch, **context)


def test_partial_decision_cannot_hide_a_nomination():
    topics = ("TOPIC-000001", "TOPIC-000002")
    decision = contract.ResearchDecision(
        "DEC-A",
        "NEW_TOPIC",
        topics[1],
        (topics[1],),
        {},
        (),
        0.25,
        0.0,
        None,
        contract.ResourceLimits(0.0, 3, 0),
    )
    with pytest.raises(contract.HypothesisContractRejected):
        contract.validate_topic_choice(decision, topics)
