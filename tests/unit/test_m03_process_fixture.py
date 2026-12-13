from subprocess import Popen
from threading import Event, Timer
from time import monotonic

import pytest

from poc.model_gateway import process_fixture
from poc.model_gateway.offline import (
    FixtureModel,
    Level,
    OfflineGateway,
    Request,
    Rule,
    Scope,
    Unavailable,
    UnknownCost,
    Usage,
)
from poc.model_gateway.process_fixture import ProcessFixture

SCOPE = Scope("project", "task", "A02")
MODEL = FixtureModel("mock-v1", Level.L2, "synthetic-v1", 10, input_rate=1, output_rate=1)
BACKUP = FixtureModel("backup", Level.L2, "synthetic-v1", 20)


class BudgetSpy:
    def __init__(self):
        self.claims = []
        self.settlements = []

    def claim(self, attempt):
        self.claims.append(attempt.model_id)
        return attempt.model_id

    def settle(self, claim, actual_cents):
        self.settlements.append((claim, actual_cents))


def test_child_response_produces_structured_result_and_known_synthetic_usage():
    budget = BudgetSpy()
    fixture = ProcessFixture(timeout=5, cancelled=Event())
    rule = Rule({MODEL.model_id}, {"respond"}, 10)
    gateway = OfflineGateway((MODEL,), {SCOPE: rule}, fixture, budget=budget)
    result = gateway.invoke(Request(SCOPE, "request", "respond", Level.L2))
    assert (result.label, result.summary, result.usage, result.synthetic_cents) == (
        "review",
        "Fixed Mock output",
        Usage(2, 1),
        3,
    )
    assert budget.claims == [MODEL.model_id]
    assert budget.settlements == [(MODEL.model_id, 3)]


def test_cancel_before_launch_settles_zero_without_spawning(monkeypatch):
    budget = BudgetSpy()
    cancelled = Event()
    cancelled.set()
    fixture = ProcessFixture(timeout=1, cancelled=cancelled)

    def unexpected_launch(*args, **kwargs):
        pytest.fail("cancelled before launch")

    monkeypatch.setattr(process_fixture.subprocess, "Popen", unexpected_launch)
    rule = Rule({MODEL.model_id}, {"hold"}, 10)
    gateway = OfflineGateway((MODEL,), {SCOPE: rule}, fixture, budget=budget)
    with pytest.raises(Unavailable):
        gateway.invoke(Request(SCOPE, "request", "hold", Level.L2))
    assert budget.settlements == [(MODEL.model_id, 0)]


@pytest.mark.parametrize("cancel_during_call", [False, True])
def test_inflight_uncertainty_reaps_child_and_holds_budget(monkeypatch, cancel_during_call):
    children = []
    cancelled = Event()
    timer = Timer(0.1, cancelled.set)

    def track_child(*args, **kwargs):
        child = Popen(*args, **kwargs)
        children.append(child)
        if cancel_during_call:
            timer.start()
        return child

    monkeypatch.setattr(process_fixture.subprocess, "Popen", track_child)
    budget = BudgetSpy()
    fixture = ProcessFixture(timeout=8 if cancel_during_call else 0.2, cancelled=cancelled)
    rule = Rule({MODEL.model_id, BACKUP.model_id}, {"hold"}, 20)
    gateway = OfflineGateway((MODEL, BACKUP), {SCOPE: rule}, fixture, budget=budget)
    started = monotonic()
    try:
        with pytest.raises(UnknownCost):
            gateway.invoke(Request(SCOPE, "request", "hold", Level.L2))
        assert monotonic() - started < 6
        assert cancelled.is_set() is cancel_during_call
        assert len(children) == 1
        assert children[0].poll() not in (None, 0)
        assert budget.claims == [MODEL.model_id]
        assert budget.settlements == []
    finally:
        timer.cancel()
        if timer.ident is not None:
            timer.join()
