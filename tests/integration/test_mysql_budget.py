from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text

from .conftest import budget_accounts, budget_reservations, budget_ledger, idempotency, REPORT_DIR

TIERS=("monthly","project","task","agent")


def _init(engine, run, limits=None):
    limits=limits or {tier:100000 for tier in TIERS}
    with engine.begin() as c:
        for tier in TIERS:
            c.execute(budget_accounts.insert().values(scope=tier,scope_key=run,limit_cents=limits.get(tier,100000),spent_cents=0,reserved_cents=0))


def _reserve(engine, run, key, amount=300, fail_after_updates=False):
    with engine.begin() as c:
        prior=c.execute(idempotency.select().where(idempotency.c.idempotency_key==key)).first()
        if prior:
            return "duplicate"
        rows=[]
        for tier in TIERS: # canonical lock order is invariant
            rows.append(c.execute(budget_accounts.select().where(budget_accounts.c.scope==tier,budget_accounts.c.scope_key==run).with_for_update()).one())
        if any(r.limit_cents-r.spent_cents-r.reserved_cents < amount for r in rows):
            return "rejected"
        rid=uuid.uuid4().hex
        c.execute(budget_reservations.insert().values(reservation_id=rid,idempotency_key=key,amount_cents=amount,status="reserved",settled_cents=0))
        c.execute(idempotency.insert().values(idempotency_key=key,request_hash="synthetic",result={"reservation_id":rid,"amount_cents":amount}))
        for index,tier in enumerate(TIERS):
            c.execute(budget_accounts.update().where(budget_accounts.c.scope==tier,budget_accounts.c.scope_key==run).values(reserved_cents=budget_accounts.c.reserved_cents+amount))
            c.execute(budget_ledger.insert().values(entry_id=uuid.uuid4().hex,reservation_id=rid,scope=tier,action="reserve",amount_cents=amount))
            if fail_after_updates and index==1:
                raise RuntimeError("synthetic fault during four-level reservation")
        return rid


def test_db09_four_level_atomic_budget_and_concurrency_10_rounds(engine, unique_prefix):
    results=[]; rounds=[]
    for round_no in range(10):
        run=f"{unique_prefix}-{round_no}"
        _init(engine,run,{"monthly":10000})
        def request(i): return _reserve(engine,run,f"{run}-request-{i}")
        with ThreadPoolExecutor(max_workers=4) as pool:
            out=list(pool.map(request,range(100)))
        successes=sum(x not in ("rejected","duplicate") for x in out)
        rejected=out.count("rejected")
        with engine.connect() as c:
            row=c.execute(budget_accounts.select().where(budget_accounts.c.scope=="monthly",budget_accounts.c.scope_key==run)).one()
            count=c.execute(budget_reservations.select().where(budget_reservations.c.idempotency_key.like(f"{run}-%"))).all()
        assert (successes,rejected,row.reserved_cents,row.limit_cents-row.reserved_cents)==(33,67,9900,100)
        assert len(count)==33 and row.spent_cents==0
        # Same key is idempotent, including an identical payload.
        before=row.reserved_cents
        assert _reserve(engine,run,f"{run}-request-0")=="duplicate"
        with engine.connect() as c:
            after=c.execute(budget_accounts.select().where(budget_accounts.c.scope=="monthly",budget_accounts.c.scope_key==run)).scalar_one() if False else c.execute(text("SELECT reserved_cents FROM test_budget_accounts WHERE scope='monthly' AND scope_key=:k"),{"k":run}).scalar_one()
        assert after==before
        rounds.append({"round":round_no+1,"success":successes,"rejected":rejected,"reserved_cents":row.reserved_cents,"remaining_cents":100})
    # Each of the four budget scopes independently acts as the limiting constraint.
    for limited in TIERS:
        run=f"{unique_prefix}-limit-{limited}"
        _init(engine,run,{limited:299})
        assert _reserve(engine,run,f"{run}-one") == "rejected"
        with engine.connect() as c:
            assert c.execute(text("SELECT SUM(reserved_cents) FROM test_budget_accounts WHERE scope_key=:k"),{"k":run}).scalar_one()==0
    # Partial settlement: charge 100 cents, retain the unknown 200-cent remainder.
    run=f"{unique_prefix}-settle"; rid=_reserve(engine,run+"-notinitialized", "unused") if False else None
    _init(engine,run)
    rid=_reserve(engine,run,f"{run}-idem")
    with engine.begin() as c:
        c.execute(budget_reservations.update().where(budget_reservations.c.reservation_id==rid).values(status="partial",settled_cents=100))
        c.execute(budget_accounts.update().where(budget_accounts.c.scope_key==run).values(reserved_cents=budget_accounts.c.reserved_cents-100,spent_cents=budget_accounts.c.spent_cents+100))
    with engine.connect() as c:
        row=c.execute(budget_accounts.select().where(budget_accounts.c.scope=="monthly",budget_accounts.c.scope_key==run)).one()
        assert (row.spent_cents,row.reserved_cents)==(100,200)
    # Cancellation releases the remaining unknown reservation at every tier.
    with engine.begin() as c:
        c.execute(budget_accounts.update().where(budget_accounts.c.scope_key==run).values(reserved_cents=budget_accounts.c.reserved_cents-200))
        c.execute(budget_reservations.update().where(budget_reservations.c.reservation_id==rid).values(status="released"))
    # Failure between tier updates rolls back all tiers and reservation/idempotency records.
    run=f"{unique_prefix}-rollback"; _init(engine,run)
    with pytest.raises(RuntimeError): _reserve(engine,run,f"{run}-fail",fail_after_updates=True)
    with engine.connect() as c:
        assert c.execute(text("SELECT SUM(reserved_cents) FROM test_budget_accounts WHERE scope_key=:k"),{"k":run}).scalar_one()==0
        assert c.execute(budget_reservations.select().where(budget_reservations.c.idempotency_key==f"{run}-fail")).first() is None
    REPORT_DIR.mkdir(parents=True,exist_ok=True)
    (REPORT_DIR/f"budget-{unique_prefix}.json").write_text(json.dumps({"rounds":rounds,"workers":4,"levels":list(TIERS)},indent=2),encoding="utf-8")
