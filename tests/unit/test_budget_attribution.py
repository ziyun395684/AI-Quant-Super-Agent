from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from poc.budget.ledger import TIERS, BudgetLedger


def setup_ledger():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    ledger = BudgetLedger(engine)
    ledger.initialize()
    base = {
        "global_monthly": "2026-12",
        "global_daily": "2026-12-14",
        "project": "project-a",
        "task": "task-a",
    }
    for tier in TIERS:
        ledger.configure(tier, base[tier], 100000)
    return ledger, base


def scoped(base: dict[str, str], **overrides: str) -> dict[str, str]:
    return {**base, **overrides}


def test_attribution_sums_confirmed_cost_per_scope():
    ledger, base = setup_ledger()
    ledger.configure("project", "project-b", 100000)
    first = ledger.reserve("a-1", 300, scoped(base, project="project-a"))
    second = ledger.reserve("a-2", 200, scoped(base, project="project-a"))
    third = ledger.reserve("b-1", 500, scoped(base, project="project-b"))
    for reserved, actual in ((first, 250), (second, 200), (third, 500)):
        ledger.settle(reserved.reservation_id, actual)
    window = (
        datetime.now(UTC) - timedelta(minutes=5),
        datetime.now(UTC) + timedelta(minutes=5),
    )
    report = ledger.attribution("project", since=window[0], until=window[1])
    assert report == {"project-a": 450, "project-b": 500}


def test_attribution_ignores_reserved_and_unknown_costs():
    ledger, base = setup_ledger()
    settled = ledger.reserve("settled", 100, base)
    ledger.settle(settled.reservation_id, 100)
    unknown = ledger.reserve("unknown", 900, base)
    ledger.mark_unknown(unknown.reservation_id)
    ledger.reserve("reserved", 400, scoped(base, project="project-a"))
    window = (
        datetime.now(UTC) - timedelta(minutes=5),
        datetime.now(UTC) + timedelta(minutes=5),
    )
    assert ledger.attribution("project", since=window[0], until=window[1]) == {"project-a": 100}


def test_attribution_window_and_tier_validation():
    ledger, base = setup_ledger()
    reserved = ledger.reserve("old", 100, base)
    ledger.settle(reserved.reservation_id, 100)
    now = datetime.now(UTC)
    assert (
        ledger.attribution(
            "project", since=now + timedelta(seconds=1), until=now + timedelta(minutes=1)
        )
        == {}
    )
    assert (
        ledger.attribution(
            "project", since=now - timedelta(minutes=1), until=now - timedelta(seconds=1)
        )
        == {}
    )
    assert ledger.attribution(
        "project", since=now - timedelta(minutes=1), until=now + timedelta(minutes=1)
    ) == {"project-a": 100}
    with pytest.raises(ValueError, match="invalid budget tier"):
        ledger.attribution("hourly", since=now, until=now)
    with pytest.raises(ValueError, match="since must not be after until"):
        ledger.attribution("project", since=now, until=now - timedelta(seconds=1))
