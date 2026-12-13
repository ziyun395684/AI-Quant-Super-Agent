from dataclasses import replace

import pytest

from poc.model_gateway.offline import (
    Attempt,
    Denied,
    Fixture,
    FixtureModel,
    InvalidOutput,
    Level,
    OfflineGateway,
    Outcome,
    Request,
    Rule,
    Scope,
    Unavailable,
    UnknownCost,
    Usage,
)

SCOPE = Scope("project", "task", "A02")
OTHER = Scope("project", "task", "A06")
REQUEST = Request(SCOPE, "request-1", "classify", Level.L2)
USAGE = Usage(3, 2, 1, 4)
OK = Fixture(Outcome.RESPONSE, "accept", "synthetic fixture", USAGE)
NO_SEND = Fixture(Outcome.NOT_SENT)
TIMEOUT = Fixture(Outcome.TIMEOUT)
FREE = FixtureModel("free", Level.L2, "v1")
PAID = FixtureModel("metered", Level.L2, "synthetic-v2", 12, 10, 2, 1, 1, 1)


class BudgetSpy:
    """Test double, not the four-tier budget authority."""

    def __init__(self):
        self.events = []
        self.claims = {}
        self.refuse = False
        self.fail_settlement = False

    def claim(self, attempt: Attempt) -> str | None:
        self.events.append(("claim", attempt))
        key = (attempt.request.scope, attempt.request.request_id, attempt.model_id)
        if self.refuse or key in self.claims:
            return None
        claim = f"claim-{len(self.claims)}"
        self.claims[key] = claim
        return claim

    def settle(self, claim: str, actual_cents: int) -> None:
        self.events.append(("settle", claim, actual_cents))
        if self.fail_settlement:
            raise OSError("synthetic settlement failure")


def gateway(models, responses, *, budget=None, cap=0, rules=None, cache_size=32):
    if rules is None:
        rules = {SCOPE: Rule(frozenset(model.model_id for model in models), {"classify"}, cap)}
    return OfflineGateway(tuple(models), rules, responses, budget=budget, cache_size=cache_size)


def test_default_zero_disallows_metered_calls_without_touching_budget():
    budget = BudgetSpy()
    subject = gateway([PAID], {("metered", "classify"): OK}, budget=budget)
    with pytest.raises(Denied, match="budget"):
        subject.invoke(REQUEST)
    assert budget.events == []


@pytest.mark.parametrize("budget", [None, BudgetSpy()])
def test_claim_denied_or_absent_fails_before_fixture_lookup(budget):
    if budget is not None:
        budget.refuse = True
    subject = gateway([PAID], {}, budget=budget, cap=12)
    with pytest.raises(Denied, match="budget"):
        subject.invoke(REQUEST)
    if budget is not None:
        assert [event[0] for event in budget.events] == ["claim"]


def test_known_cost_uses_each_dimension_and_refuses_duplicate_claim():
    budget = BudgetSpy()
    subject = gateway([PAID], {("metered", "classify"): OK}, budget=budget, cap=12)
    result = subject.invoke(REQUEST)
    attempt = Attempt(REQUEST, "metered", "synthetic-v2", 12)
    assert result.attempt == attempt
    assert result.usage == USAGE
    assert result.synthetic_cents == 11
    assert budget.events == [("claim", attempt), ("settle", "claim-0", 11)]
    with pytest.raises(Denied, match="already used"):
        subject.invoke(REQUEST)
    assert budget.events[-1] == ("claim", attempt)


@pytest.mark.parametrize(
    "fixture", [TIMEOUT, replace(OK, usage=None), replace(OK, usage=Usage(20, 0))]
)
def test_unknown_holds_reservation_and_never_reaches_fallback(fixture):
    budget = BudgetSpy()
    costly = replace(PAID, model_id="backup", quote_cents=20, estimated_latency_ms=0)
    subject = gateway(
        [costly, PAID],
        {("metered", "classify"): fixture, ("backup", "classify"): OK},
        budget=budget,
        cap=20,
    )
    with pytest.raises(UnknownCost):
        subject.invoke(REQUEST)
    assert budget.events == [("claim", Attempt(REQUEST, "metered", "synthetic-v2", 12))]


def test_confirmed_no_send_can_settle_zero_before_authorized_fallback():
    budget = BudgetSpy()
    second = replace(PAID, model_id="second", quote_cents=20)
    subject = gateway(
        [second, PAID],
        {("metered", "classify"): NO_SEND, ("second", "classify"): OK},
        budget=budget,
        cap=20,
    )
    assert subject.invoke(REQUEST).attempt.model_id == "second"
    assert budget.events == [
        ("claim", Attempt(REQUEST, "metered", "synthetic-v2", 12)),
        ("settle", "claim-0", 0),
        ("claim", Attempt(REQUEST, "second", "synthetic-v2", 20)),
        ("settle", "claim-1", 11),
    ]


def test_settlement_failure_does_not_return_or_fallback():
    budget = BudgetSpy()
    budget.fail_settlement = True
    second = replace(PAID, model_id="second", quote_cents=20)
    subject = gateway(
        [second, PAID],
        {("metered", "classify"): NO_SEND, ("second", "classify"): OK},
        budget=budget,
        cap=20,
    )
    with pytest.raises(OSError, match="settlement failure"):
        subject.invoke(REQUEST)
    assert [event[0] for event in budget.events] == ["claim", "settle"]


def test_invalid_output_is_not_returned_even_with_known_settled_cost():
    budget = BudgetSpy()
    subject = gateway(
        [PAID],
        {("metered", "classify"): replace(OK, label="outside-contract")},
        budget=budget,
        cap=12,
    )
    with pytest.raises(InvalidOutput):
        subject.invoke(REQUEST)
    assert budget.events[-1] == ("settle", "claim-0", 11)


def test_safety_level_authorization_and_cost_are_hard_route_filters():
    audit = replace(FREE, model_id="audit", level=Level.L4)
    other_audit = replace(FREE, model_id="other-audit", level=Level.L4)
    expensive_audit = replace(PAID, level=Level.L4)
    rules = {SCOPE: Rule({"audit", "free", "metered"}, {"classify"}, 5)}
    subject = gateway(
        [other_audit, FREE, expensive_audit, audit],
        {(model, "classify"): OK for model in ("other-audit", "free", "metered")}
        | {("audit", "classify"): NO_SEND},
        rules=rules,
    )
    with pytest.raises(Unavailable):
        subject.invoke(replace(REQUEST, minimum=Level.L4))
    with pytest.raises(Denied):
        subject.invoke(replace(REQUEST, scope=OTHER))
    with pytest.raises(Denied):
        subject.invoke(replace(REQUEST, case="not-authorized"))
    with pytest.raises(Denied):
        subject.invoke(replace(REQUEST, minimum=Level.L0))


def test_route_orders_by_latency_then_id_and_has_a_two_attempt_limit():
    models = [
        replace(FREE, model_id=key, estimated_latency_ms=ms)
        for key, ms in (("a-slow", 2), ("c", 1), ("b", 1), ("d", 1))
    ]
    responses = {(model.model_id, "classify"): OK for model in models}
    assert gateway(models, responses).invoke(REQUEST).attempt.model_id == "b"
    responses[("b", "classify")] = NO_SEND
    assert gateway(models, responses).invoke(REQUEST).attempt.model_id == "c"
    responses[("c", "classify")] = NO_SEND
    with pytest.raises(Unavailable, match="limit"):
        gateway(models, responses).invoke(REQUEST)


def test_cache_is_bounded_scope_isolated_and_does_not_replay_usage():
    local = FixtureModel("local", Level.L0, "v1")
    rules = {scope: Rule({"local"}, {"classify"}) for scope in (SCOPE, OTHER)}
    subject = gateway([local], {("local", "classify"): OK}, rules=rules, cache_size=1)
    first = replace(REQUEST, minimum=Level.L0)
    assert subject.invoke(first).usage == USAGE
    cached = subject.invoke(replace(first, request_id="request-2"))
    assert cached.attempt.request.request_id == "request-2"
    assert cached.cache_hit and cached.usage is None
    assert not subject.invoke(replace(first, scope=OTHER)).cache_hit
    assert not subject.invoke(first).cache_hit


@pytest.mark.parametrize(
    "make",
    [
        lambda: Usage(1, 0, 2),
        lambda: Usage(True, 0),
        lambda: replace(REQUEST, request_id="https://outside"),
        lambda: replace(REQUEST, minimum=2),
        lambda: replace(PAID, quote_cents=0),
        lambda: replace(PAID, level=Level.L0),
        lambda: Fixture(Outcome.NOT_SENT, usage=USAGE),
    ],
)
def test_invalid_contracts_fail_before_routing(make):
    with pytest.raises((TypeError, ValueError)):
        make()
