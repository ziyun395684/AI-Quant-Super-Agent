"""Single-use, local synthetic stock inputs for the T07 MissionService entry."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import URL, create_engine

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.mission_service import LabHostScope, MissionService
from poc.research.mission_spec import MissionLimits, MissionSpec
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from scripts.run_autonomous_research import _mock

CASES = ("candidate", "fees", "veto")
_POLICY = Path(__file__).resolve().parents[1] / "config/evaluation_defaults.json"
_FIRST = datetime(2026, 10, 1, 7, tzinfo=UTC)
_CALENDAR = tuple(_FIRST + timedelta(days=i) for i in range(48))
_REFS = {
    "pool_ref": "synthetic-stock-t26",
    "calendar_ref": "synthetic-calendar-t26",
    "clock_policy_ref": "rolling-split-v2",
    "execution_ref": "next-close-fixture-v2",
    "evaluation_ref": "provisional-v33",
}


def _write_bars(root: Path, case: str) -> tuple[str, ...]:
    """One visible symbol per window. Only the initial final close changes with fees."""
    final_close = 1050 if case == "fees" else 1070
    windows = [
        (
            "000001",
            (1000, 1001, 999, 998, 1040, 1050, 1060, 1000, 1020, 1030, 1020, 1050),
            (1100, 1090, 1080, 1070, 1060, 1050, 1040, 1050, 1040, final_close),
        )
    ]
    if case == "fees":
        windows.append(
            (
                "000002",
                (1000, 990, 980, 970, 960, 950, 940, 920, 910, 900, 930, 900),
                (900, 910, 920, 930, 940, 950, 960, 950, 960, 990),
            )
        )
    for i, (symbol, training, oos) in enumerate(windows):
        # The two one-session gaps separate training, held-out prices and the next decision.
        days = _CALENDAR[i * 24 : (i + 1) * 24]
        sessions = days[:12] + days[13:23]
        with (root / f"{symbol}.csv").open("x", encoding="utf-8") as out:
            out.write("日期,股票代码,开盘,收盘,最高,最低,成交量\n")
            for day, ticks in zip(sessions, training + oos, strict=True):
                p = f"{ticks // 100}.{ticks % 100:02d}"
                out.write(f"{day.date()},{symbol},{p},{p},{p},{p},100\n")
    return tuple(item[0] for item in windows)


def _new_workspace(root: Path) -> Path:
    if (
        os.environ.get("LAB_OFFLINE", "1") != "1"
        or os.environ.get("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
    ):
        raise ValueError("LAB_OFFLINE_REQUIRED")
    if str(root).startswith(("\\\\", "//")) or root.is_symlink():
        raise ValueError("LOCAL_WORKSPACE_REQUIRED")
    root = root.resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("WORKSPACE_NOT_EMPTY")
    # Exclusive creation also prevents two simultaneous fixture runs sharing a journal.
    (root / "data").mkdir(parents=True)
    return root


def prepare_stock_case(root: Path, case: str) -> tuple[MissionService, MissionSpec, LabHostScope]:
    """Provision inputs only. The caller runs the service and disposes the journal engine."""
    if case not in CASES:
        raise ValueError("INVALID_STOCK_CASE")
    root = _new_workspace(root)
    symbols = _write_bars(root / "data", case)
    evaluation = root / "evaluation.json"
    with evaluation.open("xb") as out:
        out.write(_POLICY.read_bytes())
    spec = MissionSpec(
        schema="MissionSpec.v33",
        mission_id=f"v33-stock-{case}",
        mode="AUTONOMOUS",
        market="STOCK",
        periods=("1d",),
        model_source="MOCK",
        data_kind="SYNTHETIC",
        memory_mode="VALIDATED_PLUS_OWN_PREVIOUS",
        allow_real_transport=False,
        allow_blind=False,
        allow_live_orders=False,
        limits=MissionLimits(
            rounds=2 if case == "fees" else 1,
            candidate_count=len(symbols),
            strategy_trials_per_round=1,
            max_compute_runs=120,
            model_calls_per_round=12,
            tokens_per_round=9000,
            repair_per_artifact=1,
            concurrency=1,
            wall_seconds=1800,
            cost_minor=0,
        ),
        **_REFS,
    )
    service, scope = _fixture_host(root, symbols, evaluation, initialize=True)
    return service, spec, scope


def read_stock_reference(root: Path):
    """Recheck the optional synthetic fees case. Do not initialize or recover it."""
    from scripts.mission_worker_host import _database, _private, _workspace

    root = _workspace(root)
    for path in root.rglob("*"):
        _private(path)
    for name in ("tasks.db", "bars.db", "memory.db", "evaluation.json"):
        _database(root / name, required=True)
    service, scope = _fixture_host(
        root, ("000001", "000002"), root / "evaluation.json", initialize=False
    )
    try:
        return service.stock_report("v33-stock-fees")
    finally:
        scope.journal.engine.dispose()


def _fixture_host(root, symbols, evaluation, *, initialize):
    engine = create_engine(URL.create("sqlite", database=str(root / "tasks.db")))
    try:
        journal = SyntheticTaskJournal(engine)
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        actor = "T26_LOCAL_FIXTURE"
        if initialize:
            journal.initialize()
            control.initialize()
            control.acknowledge_stopped(
                service_id="scheduler", fencing_token=control.snapshot().fencing_token
            )
            reason = "isolated synthetic stock fixture"
            control.recover(actor=actor, reason=reason, human_confirmed=True)
            control.set_operation_mode(
                "AUTONOMOUS", actor=actor, reason=reason, human_confirmed=True
            )
        scope = LabHostScope(
            **_REFS,
            symbols=symbols,
            calendar=_CALENDAR,
            root=root / "data",
            journal=journal,
            control=control,
            store=FrozenOHLCVStore(root / "bars.db"),
            mock=_mock,
            memory_database=root / "memory.db",
            evaluation_config=evaluation,
        )
        principal = Principal(actor, Role.HUMAN_ADMIN, "LOCAL_FIXTURE_ONLY")
        service = MissionService(
            (scope,),
            authorizer=ServerAuthorizer(lambda token: principal if token == actor else None),
            credential=actor,
        )
        return service, scope
    except Exception:
        engine.dispose()
        raise
