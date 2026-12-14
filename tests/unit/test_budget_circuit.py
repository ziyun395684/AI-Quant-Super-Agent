from __future__ import annotations

import pytest
from sqlalchemy import create_engine

from poc.budget.ledger import TIERS, BudgetExceeded, BudgetLedger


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


def test_settling_to_the_limit_opens_and_persists_the_circuit():
    ledger, scopes = setup_ledger()
    reserved = ledger.reserve("run", 1000, scopes)
    ledger.settle(reserved.reservation_id, 1000)
    assert ledger.circuit("project", scopes["project"]) is not None
    assert ledger.usage("project", scopes["project"]).state == "EXHAUSTED"


def test_open_circuit_blocks_new_reservations_even_with_headroom_elsewhere():
    ledger, scopes = setup_ledger()
    reserved = ledger.reserve("run", 1000, scopes)
    ledger.settle(reserved.reservation_id, 1000)
    with pytest.raises(BudgetExceeded, match="circuit is open"):
        ledger.reserve("retry", 1, scopes)
    with pytest.raises(BudgetExceeded, match="circuit is open"):
        ledger.reserve("retry-low", 1, scopes, low_priority=True)


def test_raising_the_limit_closes_the_circuit_and_allows_work():
    ledger, scopes = setup_ledger()
    reserved = ledger.reserve("run", 1000, scopes)
    ledger.settle(reserved.reservation_id, 1000)
    ledger.configure("project", scopes["project"], 1000)
    assert ledger.circuit("project", scopes["project"]) is not None
    for tier in TIERS:
        ledger.configure(tier, scopes[tier], 1500)
    assert ledger.circuit("project", scopes["project"]) is None
    ledger.reserve("next", 400, scopes)
    assert ledger.usage("project", scopes["project"]).used_cents == 1400


def test_partial_settlement_leaves_circuit_closed():
    ledger, scopes = setup_ledger()
    reserved = ledger.reserve("run", 900, scopes)
    ledger.settle(reserved.reservation_id, 500)
    assert ledger.circuit("task", scopes["task"]) is None
    assert ledger.usage("task", scopes["task"]).state == "OK"


def test_circuit_survives_reopening_the_same_database(tmp_path):
    from sqlalchemy import create_engine as make_engine

    path = tmp_path / "budget.sqlite"
    engine = make_engine(f"sqlite+pysqlite:///{path}")
    ledger = BudgetLedger(engine)
    ledger.initialize()
    scopes = {
        "global_monthly": "2026-12",
        "global_daily": "2026-12-14",
        "project": "project-a",
        "task": "task-a",
    }
    for tier in TIERS:
        ledger.configure(tier, scopes[tier], 100)
    reserved = ledger.reserve("run", 100, scopes)
    ledger.settle(reserved.reservation_id, 100)
    engine.dispose()

    reopened = BudgetLedger(make_engine(f"sqlite+pysqlite:///{path}"))
    assert reopened.circuit("global_daily", scopes["global_daily"]) is not None
    with pytest.raises(BudgetExceeded, match="circuit is open"):
        reopened.reserve("after-restart", 1, scopes)
