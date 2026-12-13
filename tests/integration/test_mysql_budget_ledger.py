from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, select

from poc.budget.ledger import (
    TIERS,
    BudgetExceeded,
    BudgetLedger,
    IdempotencyConflict,
)
from poc.budget.ledger import ledger as ledger_module


def _scopes(prefix: str, suffix: str) -> dict[str, str]:
    return {tier: f"{prefix}-{suffix}-{tier}" for tier in TIERS}


def _configure(ledger: BudgetLedger, scopes: dict[str, str], limit: int) -> None:
    for tier, scope in scopes.items():
        ledger.configure(tier, scope, limit)


def test_mysql_budget_is_atomic_under_ten_rounds_of_one_hundred_requests(
    engine, unique_prefix: str
):
    ledger = BudgetLedger(engine)
    ledger.initialize()

    for round_no in range(10):
        scopes = _scopes(unique_prefix, f"race-{round_no}")
        _configure(ledger, scopes, 9_900)

        def reserve(
            request_no: int, round_no: int = round_no, scopes: dict[str, int] = scopes
        ) -> str:
            try:
                ledger.reserve(f"{unique_prefix}-{round_no}-{request_no}", 100, scopes)
                return "reserved"
            except BudgetExceeded:
                return "rejected"

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(reserve, range(100)))

        assert results.count("reserved") == 99
        assert results.count("rejected") == 1
        for tier, scope in scopes.items():
            assert ledger.account(tier, scope) == {
                "limit_cents": 9_900,
                "spent_cents": 0,
                "reserved_cents": 9_900,
            }

        same = ledger.reserve(f"{unique_prefix}-{round_no}-0", 100, scopes)
        assert same.status == "RESERVED"
        with pytest.raises(IdempotencyConflict):
            ledger.reserve(f"{unique_prefix}-{round_no}-0", 101, scopes)


def test_mysql_unknown_fee_hold_and_settlement_are_atomic(engine, unique_prefix: str):
    ledger = BudgetLedger(engine)
    ledger.initialize()
    scopes = _scopes(unique_prefix, "unknown")
    _configure(ledger, scopes, 1_000)
    reservation = ledger.reserve(f"{unique_prefix}-unknown-request", 400, scopes)

    unknown_writes = 0

    def fail_unknown_ledger_write(conn, clauseelement, multiparams, params, execution_options):
        nonlocal unknown_writes
        table = getattr(clauseelement, "table", None)
        values = clauseelement.compile().params if table is not None else {}
        if (
            table is not None
            and table.name == "aqs_budget_ledger"
            and values.get("action") == "UNKNOWN"
        ):
            unknown_writes += 1
            if unknown_writes == 2:
                raise RuntimeError("injected MySQL client-side failure")

    event.listen(engine, "before_execute", fail_unknown_ledger_write)
    try:
        with pytest.raises(RuntimeError, match="injected MySQL client-side failure"):
            ledger.mark_unknown(reservation.reservation_id)
    finally:
        event.remove(engine, "before_execute", fail_unknown_ledger_write)

    for tier, scope in scopes.items():
        assert ledger.account(tier, scope) == {
            "limit_cents": 1_000,
            "spent_cents": 0,
            "reserved_cents": 400,
        }
    with engine.connect() as conn:
        actions = (
            conn.execute(
                select(ledger_module.c.action).where(
                    ledger_module.c.reservation_id == reservation.reservation_id
                )
            )
            .scalars()
            .all()
        )
    assert actions == ["RESERVE"] * len(TIERS)
    assert unknown_writes == 2
    assert ledger.mark_unknown(reservation.reservation_id).status == "UNKNOWN"
    settled = ledger.settle(reservation.reservation_id, 275)
    assert (settled.status, settled.settled_cents) == ("SETTLED", 275)
    for tier, scope in scopes.items():
        assert ledger.account(tier, scope) == {
            "limit_cents": 1_000,
            "spent_cents": 275,
            "reserved_cents": 0,
        }
