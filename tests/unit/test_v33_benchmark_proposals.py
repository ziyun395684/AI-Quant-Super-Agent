"""T27. Synthetic proposals see a common training window and a private history."""

import json
import random
from hashlib import sha256

import pytest

from poc.research import benchmark_proposals as benchmark

SPACE = (0, 50, 100)
TRAIN = (2000, 2010, 2000, 2010, 2000)


def digest(value):
    return sha256(value.encode()).hexdigest()


def proposals(arm, **changes):
    args = {
        "arm": arm,
        "namespace": digest(arm),
        "block": 0,
        "seed": 912,
        "space": SPACE,
        "train": TRAIN,
        "history": (),
    }
    return benchmark.propose(**(args | changes))


def fact(block=0, threshold=50, net_return="-1/100", **changes):
    return {
        "namespace": digest("D"),
        "arm": "D",
        "block": block,
        "threshold": threshold,
        "net_return": net_return,
        "source": digest(f"source-{block}"),
    } | changes


def validate(result, arm="B", identical=False):
    benchmark.validate_proposals(result, arm=arm, space=SPACE, identical=identical)


def test_v33_t27_preregistered_fixed_and_uniform_search_are_replayable():
    policy = benchmark.policy()
    assert json.loads(json.dumps(policy)) == policy
    assert policy["proposal_limit"] == 2
    policy["proposal_limit"] = 3
    assert benchmark.policy()["proposal_limit"] == 2
    assert proposals("A")["proposals"] == [{"threshold": 0, "status": "ACCEPTED"}]
    state = random.getstate()
    for block in range(8):
        actual = proposals("B", block=block)
        assert actual == proposals("B", block=block, train=(100,) * 5)
        assert actual["thresholds"] == random.Random(f"912:{block}").sample(SPACE, 2)
        assert actual["model_calls"] == actual["tokens"] == 0
    assert random.getstate() == state
    assert len({tuple(proposals("B", seed=i)["thresholds"]) for i in range(64)}) == 6


def test_v33_t27_identical_artifact_disables_research_and_memory():
    baseline = proposals("A")
    for arm in "ABCD":
        same = proposals(arm, identical=True)
        assert same == baseline
        validate(same, arm, True)
    with pytest.raises(ValueError):
        proposals("D", identical=True, block=1, history=(fact(),))


def test_v33_t27_same_mock_only_prior_own_feedback_changes_proposals():
    cold = proposals("C")
    assert cold == proposals("D")
    assert cold["model_calls"] == 1 and cold["tokens"] == 0
    assert cold["thresholds"] == [50, 0]
    assert proposals("C", train=(100,) * 5)["thresholds"] == [0, 50]
    assert proposals("D", train=(100, 101, 100, 101, 100))["thresholds"] == [100, 50]
    past = fact()
    warm = proposals("D", block=1, history=(past,))
    assert warm["thresholds"] == [0, 100]
    memory = warm["memory"]
    assert memory["retrieved"] == memory["adopted"] == [past["source"]]
    assert memory["rejected"] == [] and memory["changed"] is True
    assert memory["before"] == cold["thresholds"] and memory["after"] == warm["thresholds"]
    assert proposals("C", block=1) == proposals("D", block=1) == cold


def test_v33_t27_only_latest_non_neutral_evidence_per_threshold_affects_rank():
    history = (fact(), fact(1, 50, "0"), fact(2, 100, "1/100"))
    warm = proposals("D", block=3, history=history)
    sources = [item["source"] for item in history]
    assert warm["thresholds"] == [100, 50]
    assert warm["memory"]["retrieved"] == sources
    assert warm["memory"]["adopted"] == sources[2:]
    assert warm["memory"]["rejected"] == sources[:2]
    neutral = proposals("D", block=3, history=history[:2])
    assert neutral["thresholds"] == [50, 0]
    assert neutral["memory"]["changed"] is False


@pytest.mark.parametrize("arm", ["A", "B", "C"])
def test_v33_t27_refuse_history_even_before_fixed_or_random_selection(arm):
    with pytest.raises(ValueError, match="memory"):
        proposals(arm, block=1, history=(fact(),))
    result = proposals(arm)
    result["memory"] = proposals("D", block=1, history=(fact(),))["memory"]
    with pytest.raises(ValueError):
        validate(result, arm)


@pytest.mark.parametrize(
    "history",
    [
        (fact(arm="C"),),
        (fact(namespace=digest("other-D")),),
        (fact(2),),
        (fact(3),),
        (fact(-1),),
        (fact(True),),
        (fact(0, 12),),
        (fact(0, False),),
        (fact(net_return="1/0"),),
        (fact(net_return="nan"),),
        (fact(net_return=1),),
        (fact(source="other"),),
        (fact(context="other arm"),),
        (fact(), fact()),
        (fact(1), fact()),
        (fact(), fact(1, source=fact()["source"])),
    ],
)
def test_v33_t27_d_requires_older_ordered_in_scope_sources(history):
    with pytest.raises(ValueError, match="memory"):
        proposals("D", block=2, history=history)


def test_v33_t27_repeated_attempts_consume_budget_without_an_extra_fit():
    result = proposals("B")
    first = result["thresholds"][0]
    result["proposals"][1] = {"threshold": first, "status": "DUPLICATE"}
    result["thresholds"] = [first]
    validate(result)
    result["proposals"].append({"threshold": first, "status": "DUPLICATE"})
    with pytest.raises(ValueError, match="limit"):
        validate(result)
    result["proposals"][2] = {"threshold": 999, "status": "REJECTED"}
    with pytest.raises(ValueError, match="limit"):
        validate(result)


@pytest.mark.parametrize(
    "bad",
    [
        {"model_calls": 1},
        {"model_calls": False},
        {"tokens": 1},
        {"tokens": False},
        {"thresholds": [50, 100, 0]},
        {"thresholds": [50, 100.0]},
        {"thresholds": []},
        {"proposals": [{"threshold": 50, "status": "DUPLICATE"}] * 2},
        {"proposals": [{"threshold": 50, "status": "ACCEPTED"}] * 2},
        {"proposals": [{"threshold": 1000, "status": "ACCEPTED"}] * 2},
        {"context": "other arm"},
    ],
)
def test_v33_t27_b_cannot_bypass_budget_or_shape(bad):
    with pytest.raises(ValueError):
        validate(proposals("B") | bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"seed": False},
        {"block": -1},
        {"namespace": "unbound"},
        {"space": (1, 2)},
        {"space": (1, 2, 2)},
        {"space": (1, 0, 2)},
        {"space": (False, 1, 2)},
        {"space": (-1, 0, 1)},
        {"train": (1,)},
        {"train": (1, 1, 0, 1, 1)},
        {"train": (1, True, 1, 1, 1)},
        {"identical": 1},
    ],
)
def test_v33_t27_invalid_opportunity_rejected_before_proposals(bad):
    with pytest.raises(ValueError):
        proposals("C", **bad)
