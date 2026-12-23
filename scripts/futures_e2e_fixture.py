"""Local, deterministic T39 deliveries. No files, feeds or models are imported."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import URL, create_engine

from poc.backtest.lab_futures_backtest import ContractSpec
from poc.data.futures_panel import ContractBar, Delivery, FuturesPanel, TradingDay
from poc.data.local_daily import SHANGHAI
from poc.data.tdx_futures_daily import TdxFuturesBar
from poc.research.futures_mission import FuturesHost
from poc.research.mission_service import LabHostScope, MissionService
from poc.research.mission_spec import MissionLimits, MissionSpec
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from scripts.stock_e2e_fixture import _new_workspace

CASES = ("roll", "control", "empty")
_REFS = {
    "pool_ref": "synthetic-delivery-pool",
    "calendar_ref": "synthetic-two-months",
    "clock_policy_ref": "delivery-close-v1",
    "execution_ref": "delivery-next-close-v1",
    "evaluation_ref": "synthetic-roll-cost-v1",
}


def _panels(case):
    if case == "empty":
        return ()
    start = date(2026, 1, 5)
    days = [d for i in range(60) if (d := start + timedelta(days=i)).weekday() < 5]
    # The control changes only the old delivery close fee. Round two is identical.
    a = Delivery(
        ContractSpec("SYN_T2601", 10, 1, 1200, 800, 400, 10 if case == "control" else 400, 1),
        start,
        date(2026, 1, 30),
    )
    b = Delivery(ContractSpec("SYN_T2604", 5, 1, 1500, 1100, 400, 400, 1), start, date(2026, 4, 30))

    def make(calendar, chain, rolls):
        rows = []
        for i, d in enumerate(calendar):
            for c in chain:
                j = i % 7
                close = Decimal((100, 100, 101, 102, 102, 100, 100)[j] + 10 * int(c == b))
                gap = Decimal(2 if j == 0 else 0)
                if j == 1 and not rolls:
                    gap = Decimal("-0.5")
                bar = TdxFuturesBar(d, close - gap, close + 3, close - 3, close, 10, 15, close)
                rows.append(ContractBar(c.spec.contract, bar, True, True))
        return FuturesPanel(
            "FUTURES",
            "SYNTHETIC",
            tuple(TradingDay(d, calendar[i - 1] if i else None) for i, d in enumerate(calendar)),
            chain,
            tuple(rows),
            rolls,
        )

    return make(days[:19], (a, b), (days[15],)), make(days[21:40], (b,), ())


def prepare_futures_case(root: Path, case: str):
    """Provision one fresh offline control domain for a single synthetic Mission."""
    if case not in CASES:
        raise ValueError("unknown delivery fixture")
    root = _new_workspace(root)
    engine = create_engine(URL.create("sqlite", database=str(root / "tasks.db")))
    try:
        journal = SyntheticTaskJournal(engine)
        journal.initialize()
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        control.initialize()
        control.acknowledge_stopped(
            service_id="scheduler", fencing_token=control.snapshot().fencing_token
        )
        actor = "T39_LOCAL_FIXTURE"
        reason = "isolated synthetic delivery fixture"
        control.recover(actor=actor, reason=reason, human_confirmed=True)
        control.set_operation_mode("AUTONOMOUS", actor=actor, reason=reason, human_confirmed=True)
        panels = _panels(case)
        calendar = tuple(
            datetime.combine(s.day, time(15), SHANGHAI) for p in panels for s in p.calendar
        )
        host = FuturesHost.freeze("SYN_T", panels)
        scope = LabHostScope(
            **_REFS,
            symbols=(host.product,),
            calendar=calendar or (datetime(2026, 1, 5, 7, tzinfo=UTC),),
            root=root,
            journal=journal,
            control=control,
            futures=host,
        )
        spec = MissionSpec(
            "MissionSpec.v33",
            "t39-" + case,
            "AUTONOMOUS",
            "FUTURES",
            ("1d",),
            "MOCK",
            "SYNTHETIC",
            **_REFS,
            memory_mode="VALIDATED_PLUS_OWN_PREVIOUS",
            limits=MissionLimits(2, 2, 2, 10, 3, 9000, 1, 1, 1800, 0),
            allow_blind=False,
            allow_real_transport=False,
            allow_live_orders=False,
        )
        principal = Principal(actor, Role.HUMAN_ADMIN, "LOCAL_FIXTURE_ONLY")
        return (
            MissionService(
                (scope,),
                ServerAuthorizer(lambda token: principal if token == actor else None),
                actor,
            ),
            spec,
            scope,
        )
    except Exception:
        engine.dispose()
        raise
