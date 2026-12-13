from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event, func, select

from poc.budget.ledger import (
    TIERS,
    BudgetExceeded,
    BudgetLedger,
    BudgetNotConfigured,
    IdempotencyConflict,
    InvalidSettlement,
)
from poc.budget.ledger import ledger as budget_ledger


def setup_ledger():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    ledger = BudgetLedger(engine)
    ledger.initialize()
    scopes = {
        "global_monthly": "2026-12",
        "global_daily": "2026-12-12",
        "project": "project-a",
        "task": "task-a",
    }
    for tier in TIERS:
        ledger.configure(tier, scopes[tier], 1000)
    return engine, ledger, scopes


def test_missing_or_insufficient_level_rejects_without_partial_reservation():
    engine, ledger, scopes = setup_ledger()
    with pytest.raises(BudgetNotConfigured):
        ledger.reserve("missing", 10, {**scopes, "task": "not-configured"})
    ledger.configure("task", scopes["task"], 5)
    with pytest.raises(BudgetExceeded):
        ledger.reserve("too-large", 10, scopes)
    assert ledger.account("global_monthly", scopes["global_monthly"]) == {
        "limit_cents": 1000,
        "spent_cents": 0,
        "reserved_cents": 0,
    }
    assert ledger.account("task", scopes["task"])["reserved_cents"] == 0
    engine.dispose()


def test_reservation_is_idempotent_and_conflicts_on_changed_content():
    engine, ledger, scopes = setup_ledger()
    first = ledger.reserve("request-1", 250, scopes)
    retry = ledger.reserve("request-1", 250, scopes)
    assert retry == first
    assert ledger.account("project", scopes["project"])["reserved_cents"] == 250
    with pytest.raises(IdempotencyConflict):
        ledger.reserve("request-1", 251, scopes)
    engine.dispose()


def test_unknown_cost_keeps_reservation_until_final_idempotent_settlement():
    engine, ledger, scopes = setup_ledger()
    reservation = ledger.reserve("request-2", 400, scopes)
    unknown = ledger.mark_unknown(reservation.reservation_id)
    assert unknown.status == "UNKNOWN"
    assert ledger.mark_unknown(reservation.reservation_id) == unknown
    with engine.connect() as conn:
        unknown_entries = conn.execute(
            select(func.count())
            .select_from(budget_ledger)
            .where(
                budget_ledger.c.reservation_id == reservation.reservation_id,
                budget_ledger.c.action == "UNKNOWN",
            )
        ).scalar_one()
    assert unknown_entries == len(TIERS)
    assert ledger.account("global_daily", scopes["global_daily"])["reserved_cents"] == 400

    settled = ledger.settle(reservation.reservation_id, 275)
    assert (settled.status, settled.settled_cents) == ("SETTLED", 275)
    assert ledger.account("global_daily", scopes["global_daily"]) == {
        "limit_cents": 1000,
        "spent_cents": 275,
        "reserved_cents": 0,
    }
    assert ledger.settle(reservation.reservation_id, 275) == settled
    with engine.connect() as conn:
        settlement_entries = conn.execute(
            select(func.count())
            .select_from(budget_ledger)
            .where(
                budget_ledger.c.reservation_id == reservation.reservation_id,
                budget_ledger.c.action == "SETTLE",
            )
        ).scalar_one()
    assert settlement_entries == len(TIERS)
    with pytest.raises(IdempotencyConflict):
        ledger.settle(reservation.reservation_id, 276)
    with pytest.raises(InvalidSettlement):
        ledger.mark_unknown(reservation.reservation_id)
    engine.dispose()


def test_invalid_values_and_over_reserved_settlement_are_rejected():
    engine, ledger, scopes = setup_ledger()
    with pytest.raises(ValueError):
        ledger.reserve("bad", 0, scopes)
    with pytest.raises(ValueError):
        ledger.reserve("bad-scopes", 1, {"project": scopes["project"]})
    reservation = ledger.reserve("request-3", 100, scopes)
    with pytest.raises(InvalidSettlement):
        ledger.settle(reservation.reservation_id, 101)
    assert ledger.account("task", scopes["task"])["reserved_cents"] == 100
    engine.dispose()


def test_unknown_transition_rolls_back_all_levels_when_ledger_write_fails():
    engine, ledger, scopes = setup_ledger()
    reservation = ledger.reserve("request-atomic-unknown", 125, scopes)

    unknown_writes = 0

    def fail_on_unknown_record(conn, cursor, statement, parameters, context, executemany):
        nonlocal unknown_writes
        values = parameters.values() if isinstance(parameters, dict) else parameters
        if "INSERT INTO aqs_budget_ledger" in statement and "UNKNOWN" in values:
            unknown_writes += 1
            if unknown_writes == 2:
                raise RuntimeError("injected ledger write failure")

    event.listen(engine, "before_cursor_execute", fail_on_unknown_record)
    try:
        with pytest.raises(RuntimeError, match="injected ledger write failure"):
            ledger.mark_unknown(reservation.reservation_id)
    finally:
        event.remove(engine, "before_cursor_execute", fail_on_unknown_record)

    for tier, scope_key in scopes.items():
        account = ledger.account(tier, scope_key)
        assert account["reserved_cents"] == 125
        assert account["spent_cents"] == 0
    with engine.connect() as conn:
        state = (
            conn.execute(
                select(budget_ledger.c.action).where(
                    budget_ledger.c.reservation_id == reservation.reservation_id
                )
            )
            .scalars()
            .all()
        )
    assert state == ["RESERVE"] * len(TIERS)
    assert unknown_writes == 2
    assert ledger.mark_unknown(reservation.reservation_id).status == "UNKNOWN"
    engine.dispose()
