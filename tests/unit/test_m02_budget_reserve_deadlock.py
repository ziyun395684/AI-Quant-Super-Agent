"""New M02 AT09 regressions; inject DBAPI-shaped errors, not InnoDB deadlocks."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import OperationalError

from poc.budget.ledger import TIERS, BudgetLedger, ledger, reservations


@pytest.mark.parametrize(
    ("dialect", "errno", "invalidated", "failures", "attempts", "succeeds"),
    [
        pytest.param("mysql", 1213, False, 1, 2, True, id="rolled-back-deadlock"),
        pytest.param("mysql", 1213, False, 5, 3, False, id="retry-cap"),
        pytest.param("mysql", 1205, False, 1, 1, False, id="lock-wait-timeout"),
        pytest.param("mysql", 1213, True, 1, 1, False, id="invalidated-connection"),
        pytest.param("sqlite", 1213, False, 1, 1, False, id="non-mysql"),
    ],
)
def test_reserve_retries_only_mysql_transaction_deadlock(
    monkeypatch, dialect, errno, invalidated, failures, attempts, succeeds
):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    budget = BudgetLedger(engine)
    budget.initialize()
    scopes = dict.fromkeys(TIERS, "deadlock-case")
    for tier, scope in scopes.items():
        budget.configure(tier, scope, 100)
    # Keep SQLite's actual transaction handling; emulate the driver's dialect/error metadata only.
    monkeypatch.setattr(engine.dialect, "name", dialect)
    tries = writes = 0

    def fail_after_first_ledger_write(conn, cursor, statement, params, context, executemany):
        nonlocal tries, writes
        if statement.startswith("INSERT INTO aqs_budget_reservations"):
            tries += 1
            writes = 0
        if statement.startswith("INSERT INTO aqs_budget_ledger"):
            writes += 1
            if writes == 2 and tries <= failures:
                raise OperationalError(
                    None,
                    None,
                    Exception(errno, "synthetic DBAPI failure"),
                    connection_invalidated=invalidated,
                )

    try:
        event.listen(engine, "before_cursor_execute", fail_after_first_ledger_write)
        try:
            if succeeds:
                first = budget.reserve("same-key", 35, scopes)
                assert budget.reserve("same-key", 35, scopes) == first
            else:
                with pytest.raises(OperationalError) as error:
                    budget.reserve("same-key", 35, scopes)
                assert error.value.orig.args[0] == errno
        finally:
            event.remove(engine, "before_cursor_execute", fail_after_first_ledger_write)
        assert tries == attempts
        for tier, scope in scopes.items():
            assert budget.account(tier, scope) == {
                "limit_cents": 100,
                "spent_cents": 0,
                "reserved_cents": 35 if succeeds else 0,
            }
        with engine.connect() as conn:
            assert conn.scalar(select(func.count()).select_from(reservations)) == int(succeeds)
            assert conn.execute(
                select(ledger.c.tier, ledger.c.action, ledger.c.amount_cents)
            ).all() == ([(tier, "RESERVE", 35) for tier in TIERS] if succeeds else [])
    finally:
        engine.dispose()
