from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.replay.synthetic_ledger import LedgerRejected
from poc.replay.synthetic_matching import SyntheticBar, SyntheticLimitOrder
from poc.replay.synthetic_ohlcv_execution import FrozenPlanExecution

NOW = datetime(2026,1,2,tzinfo=UTC)
RUN = "a"*32
ACCOUNT = "SYNTH-EXEC"

def setup(tmp_path, cash="100"):
    service = FrozenPlanExecution(tmp_path / "exec.sqlite")
    service.ledger.create_account(ACCOUNT,cash)
    entries=[]
    for i in range(2):
        at=NOW+timedelta(minutes=i)
        bar=SyntheticBar("SYN_A",at,at,Decimal(10),Decimal(11),Decimal(9),Decimal(10),100)
        entries.append((service.plan.store.save(FrozenOHLCV(1,at,at,bar,Decimal(".1"))),at))
    service.plan.freeze(RUN,tuple(entries),fee_rate=Decimal(".001"))
    order=SyntheticLimitOrder(RUN,1,"SYN_A","BUY",2,Decimal(10),NOW-timedelta(minutes=1))
    return service,order

def test_atomic_fill_and_restart(tmp_path):
    service,order=setup(tmp_path)
    assert service._advance_fixture(RUN,1,ACCOUNT,order)
    reopened=FrozenPlanExecution(service.database)
    assert reopened._advance_fixture(RUN,1,ACCOUNT,order) is False
    assert reopened.ledger.snapshot(ACCOUNT).cash == Decimal("79.98")
    with pytest.raises(ValueError,match="already filled"):
        reopened._advance_fixture(RUN,2,ACCOUNT,order)
    assert reopened._advance_fixture(RUN,2,ACCOUNT,replace(order,ordinal=2))

def test_failure_rolls_back(tmp_path):
    service,order=setup(tmp_path,"1")
    with pytest.raises(LedgerRejected,match="insufficient"):
        service._advance_fixture(RUN,1,ACCOUNT,order)
    assert service.ledger.snapshot(ACCOUNT).ledger_entries == 0
    with pytest.raises(ValueError,match="gap"):
        service._advance_fixture(RUN,2,ACCOUNT,order)

def test_conflicting_retry(tmp_path):
    service,order=setup(tmp_path)
    service._advance_fixture(RUN,1,ACCOUNT,order)
    with pytest.raises(ValueError,match="conflicting"):
        service._advance_fixture(RUN,1,ACCOUNT,replace(order,quantity_lots=3))


def test_guarded_execution_obeys_stop_and_stale_fence(tmp_path):
    from sqlalchemy import create_engine

    from poc.security.control import OperationBlocked, SafetyControl
    service, order = setup(tmp_path)
    engine = create_engine(f"sqlite+pysqlite:///{service.database}")
    control = SafetyControl(engine, services=("executor",), local_fixture=True)
    control.initialize()
    initial = control.snapshot()
    with pytest.raises(OperationBlocked):
        service.advance_guarded(control, RUN, 1, ACCOUNT, order, fencing_token=initial.fencing_token)
    control.acknowledge_stopped(service_id="executor", fencing_token=initial.fencing_token)
    running = control.recover(actor="operator", reason="fixture", human_confirmed=True)
    assert service.advance_guarded(control, RUN, 1, ACCOUNT, order, fencing_token=running.fencing_token)
    control.stop(actor="operator", reason="fixture stop")
    with pytest.raises(OperationBlocked):
        service.advance_guarded(control, RUN, 2, ACCOUNT, replace(order, ordinal=2), fencing_token=running.fencing_token)
    assert service.ledger.snapshot(ACCOUNT).ledger_entries == 1
    engine.dispose()


def test_public_unguarded_advance_is_not_exposed(tmp_path):
    service, _order = setup(tmp_path)
    assert not hasattr(service, "advance")
    assert callable(service.advance_guarded)
