from __future__ import annotations

import pytest
from sqlalchemy import create_engine

from poc.budget.ledger import TIERS, BudgetExceeded, BudgetLedger, usage_of


def setup_ledger(limit: int = 1000):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    ledger = BudgetLedger(engine)
    ledger.initialize()
    scopes = {
        "global_monthly": "2026-12",
        "global_daily": "2026-12-14",
        "project": "project-a",
        "task": "task-a",
    }
    for tier in TIERS:
        ledger.configure(tier, scopes[tier], limit)
    return ledger, scopes


def test_usage_states_follow_warning_and_restriction_thresholds():
    assert usage_of(1000, 0, 0).state == "OK"
    assert usage_of(1000, 500, 249).state == "OK"
    assert usage_of(1000, 500, 250).state == "WARNING"
    assert usage_of(1000, 500, 400).state == "RESTRICTED"
    assert usage_of(1000, 1000, 0).state == "EXHAUSTED"
    assert usage_of(0, 0, 0).state == "EXHAUSTED"
    assert usage_of(1000, 749, 0).percent == 74
    assert usage_of(1000, 1000, 0).percent == 100


def test_reservation_under_warning_threshold_is_still_allowed():
    ledger, scopes = setup_ledger()
    ledger.reserve("warm", 800, scopes)
    assert ledger.usage("task", scopes["task"]).state == "WARNING"
    ledger.reserve("low-priority-work", 50, scopes, low_priority=True)
    assert ledger.usage("task", scopes["task"]).used_cents == 850


def test_restricted_level_rejects_low_priority_work_only():
    ledger, scopes = setup_ledger()
    ledger.reserve("baseline", 950, scopes)
    assert ledger.usage("project", scopes["project"]).state == "RESTRICTED"
    with pytest.raises(BudgetExceeded, match="restricted to high-priority work"):
        ledger.reserve("background-tuning", 10, scopes, low_priority=True)
    ledger.reserve("audit-follow-up", 10, scopes)
    assert ledger.usage("project", scopes["project"]).used_cents == 960


def test_restriction_is_idempotent_for_a_reused_reservation():
    ledger, scopes = setup_ledger()
    first = ledger.reserve("batch", 950, scopes)
    repeated = ledger.reserve("batch", 950, scopes, low_priority=True)
    assert repeated.reservation_id == first.reservation_id


def test_exhausted_level_blocks_every_new_reservation():
    ledger, scopes = setup_ledger()
    reserved = ledger.reserve("final", 1000, scopes)
    assert ledger.usage("global_daily", scopes["global_daily"]).state == "EXHAUSTED"
    ledger.settle(reserved.reservation_id, 1000)
    assert ledger.usage("global_daily", scopes["global_daily"]).state == "EXHAUSTED"
    with pytest.raises(BudgetExceeded, match="insufficient balance"):
        ledger.reserve("after", 1, scopes)
    with pytest.raises(BudgetExceeded, match="insufficient balance"):
        ledger.reserve("after-low", 1, scopes, low_priority=True)


def test_zero_limit_level_reports_exhausted_without_reserving():
    ledger, scopes = setup_ledger()
    ledger.configure("task", scopes["task"], 0)
    assert ledger.usage("task", scopes["task"]).state == "EXHAUSTED"
    with pytest.raises(BudgetExceeded, match="insufficient balance"):
        ledger.reserve("any", 1, scopes)
