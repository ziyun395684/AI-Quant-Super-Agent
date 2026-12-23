"""Provision or reopen a private LAB_OFFLINE synthetic stock worker fixture."""

import json
import os
import stat
from dataclasses import replace
from pathlib import Path

from sqlalchemy import URL, create_engine, inspect

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.mission_service import LabHostScope, MissionService
from poc.research.mission_spec import MissionLimits, MissionSpec
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.security.application import SafetyControlApplication
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from scripts.run_autonomous_research import _V2_CALENDAR, _V2_REFS, _V2_SYMBOLS, _v2_mock

_PROJECTS = ("alpha", "beta")
_ACTOR = "T31_LOCAL_FIXTURE"


def _private(path: Path) -> None:
    """Refuse links, device files and shared files before opening any fixture store."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or not (
        stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    ):
        raise ValueError("PRIVATE_WORKSPACE_REQUIRED")


def _workspace(root: Path) -> Path:
    if (
        os.environ.get("LAB_OFFLINE", "1") != "1"
        or os.environ.get("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
    ):
        raise ValueError("LAB_OFFLINE_REQUIRED")
    root = root.absolute()
    if str(root).startswith(("\\\\", "//")) or ".." in root.parts:
        raise ValueError("LOCAL_WORKSPACE_REQUIRED")
    for path in (*reversed(root.parents), root):
        _private(path)
    return root


def _database(path: Path, *, required: bool = False) -> Path:
    for suffix in ("", "-journal", "-wal", "-shm"):
        _private(path.with_name(path.name + suffix))
    if required and not path.is_file():
        raise ValueError("MISSING_FIXTURE_DATABASE")
    return path


def _authorizer():
    principal = Principal(_ACTOR, Role.HUMAN_ADMIN, "LOCAL_FIXTURE_ONLY")
    return ServerAuthorizer(lambda token: principal if token == _ACTOR else None)


def stop_workspace(root: Path) -> str:
    """Close the common gate first, even if the research inputs can no longer be loaded."""
    root = _workspace(root)
    manifest = root / "t31-fixture.json"
    _private(manifest)
    if not manifest.is_file():
        raise ValueError("T31_WORKSPACE_REQUIRED")
    database = _database(root / "tasks.db", required=True)
    engine = create_engine(URL.create("sqlite", database=str(database)))
    try:
        if not inspect(engine).has_table("m04_worker_projects"):
            raise ValueError("T31_WORKSPACE_REQUIRED")
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        state = control.snapshot()
        if state.status in ("RUNNING", "RECOVERING"):
            state = SafetyControlApplication(control, _authorizer()).request_emergency_stop(
                _ACTOR, reason="operator requested offline worker stop"
            )
        return state.status
    finally:
        engine.dispose()


def _project(root, index, journal, control, limits, initialize, console_mode):
    mid = _PROJECTS[index]
    symbol = _V2_SYMBOLS[index]
    base = root / mid
    data = base / "data"
    csv = data / f"{symbol}.csv"
    for path in (base, data, csv):
        _private(path)
    if initialize:
        data.mkdir(parents=True)
        with csv.open("x", encoding="utf-8") as stream:
            stream.write("日期,股票代码,开盘,收盘,最高,最低,成交量\n")
            for i, day in enumerate(_V2_CALENDAR):
                p = 10 + i + index
                stream.write(f"{day.date()},{symbol},{p},{p},{p},{p},100\n")
    elif not csv.is_file() and not console_mode:
        raise ValueError("MISSING_SYNTHETIC_INPUT")
    refs = {**_V2_REFS, "pool_ref": f"fixture-stock-t31-{mid}"}
    spec = MissionSpec(
        schema="MissionSpec.v33",
        mission_id=mid,
        mode="AUTONOMOUS",
        market="STOCK",
        periods=("1d",),
        model_source="MOCK",
        data_kind="SYNTHETIC",
        memory_mode="VALIDATED_PLUS_OWN_PREVIOUS",
        allow_real_transport=False,
        allow_blind=False,
        allow_live_orders=False,
        limits=limits,
        **refs,
    )
    scope = LabHostScope(
        **refs,
        symbols=(symbol,),
        calendar=_V2_CALENDAR,
        root=data,
        journal=journal,
        control=control,
        store=FrozenOHLCVStore(_database(base / "bars.db", required=not initialize)),
        memory_database=_database(base / "memory.db"),
        v2_mock=_v2_mock,
    )
    return replace(spec, mode=console_mode) if console_mode else spec, scope


def prepare(
    root: Path, *, initialize=False, projects=1, rounds=4, wall_seconds=864000, console_mode=None
) -> tuple[MissionService, tuple[tuple[MissionSpec, LabHostScope], ...]]:
    """Create only in a fresh workspace. Reopening cannot grant or renew permission."""
    root = _workspace(root)
    manifest = root / "t31-fixture.json"
    _private(manifest)
    if initialize is not True:
        if initialize is not False or not manifest.is_file() or manifest.stat().st_size > 256:
            raise ValueError("T31_WORKSPACE_REQUIRED")
        config = json.loads(manifest.read_bytes())
        if type(config) is not dict:
            raise ValueError("INVALID_FIXTURE_CONFIG")
        console_mode = config.pop("console_mode", None)
        if set(config) != {"projects", "rounds", "wall_seconds"}:
            raise ValueError("INVALID_FIXTURE_CONFIG")
        projects, rounds, wall_seconds = (
            config["projects"],
            config["rounds"],
            config["wall_seconds"],
        )
    if (
        console_mode not in (None, "AUTONOMOUS", "GUIDED", "APPROVAL")
        or type(projects) is not int
        or not 1 <= projects <= len(_PROJECTS)
        or type(rounds) is not int
        or not 1 <= rounds <= len(_V2_CALENDAR) // 8
    ):
        raise ValueError("INVALID_FIXTURE_CAPACITY")
    limits = MissionLimits(
        rounds=rounds,
        candidate_count=1,
        strategy_trials_per_round=1,
        max_compute_runs=120,
        model_calls_per_round=12,
        tokens_per_round=9000,
        repair_per_artifact=1,
        concurrency=1,
        wall_seconds=wall_seconds,
        cost_minor=0,
    )
    database = _database(root / "tasks.db", required=not initialize)
    if initialize:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if any(root.iterdir()):
            raise ValueError("WORKSPACE_NOT_EMPTY")
        database.touch(exist_ok=False)
    engine = create_engine(URL.create("sqlite", database=str(database)))
    try:
        journal = SyntheticTaskJournal(engine)
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        if initialize:
            journal.initialize()
            control.initialize()
            control.acknowledge_stopped(
                service_id="scheduler", fencing_token=control.snapshot().fencing_token
            )
            reason = "private offline synthetic stock worker"
            control.recover(actor=_ACTOR, reason=reason, human_confirmed=True)
            SafetyControlApplication(control, _authorizer()).switch_global_mode(
                _ACTOR, mode=console_mode or "AUTONOMOUS", reason=reason, confirmed=True
            )
        else:
            control.snapshot()
        entries = tuple(
            _project(root, i, journal, control, limits, initialize, console_mode)
            for i in range(projects)
        )
        service = MissionService(
            tuple(scope for _, scope in entries),
            authorizer=_authorizer(),
            credential=_ACTOR,
            pipeline="AUTONOMOUS_V2",
        )
        if initialize:
            with manifest.open("x", encoding="utf-8") as stream:
                json.dump(
                    {"projects": projects, "rounds": rounds, "wall_seconds": wall_seconds}
                    | ({"console_mode": console_mode} if console_mode else {}),
                    stream,
                )
        return service, entries
    except Exception:
        engine.dispose()
        raise
