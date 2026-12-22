import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from poc.research.mission_service import LabHostScope, MissionService, MissionServiceError
from poc.research.mission_spec import parse_mission_spec


def spec(**changes):
    raw = {
        "schema": "MissionSpec.v33",
        "mission_id": "v33-test",
        "mode": "AUTONOMOUS",
        "market": "STOCK",
        "periods": ["1d"],
        "model_source": "MOCK",
        "data_kind": "SYNTHETIC",
        "pool_ref": "fixture-stock-v33",
        "calendar_ref": "fixture-calendar-v33",
        "clock_policy_ref": "rolling-split-v2",
        "execution_ref": "next-close-fixture-v2",
        "evaluation_ref": "provisional-v33",
        "memory_mode": "VALIDATED_PLUS_OWN_PREVIOUS",
        "limits": {
            "rounds": 1,
            "candidate_count": 1,
            "strategy_trials_per_round": 1,
            "max_compute_runs": 120,
            "model_calls_per_round": 12,
            "tokens_per_round": 9000,
            "repair_per_artifact": 1,
            "concurrency": 1,
            "wall_seconds": 1800,
            "cost_minor": 0,
        },
        "allow_real_transport": False,
        "allow_blind": False,
        "allow_live_orders": False,
    }
    raw.update(changes)
    return parse_mission_spec(json.dumps(raw))


def scope():
    calendar = tuple(datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=i) for i in range(40))
    return LabHostScope(
        "fixture-stock-v33",
        "fixture-calendar-v33",
        "rolling-split-v2",
        "next-close-fixture-v2",
        "provisional-v33",
        ("000001",),
        calendar,
    )


def test_v33_t07_plan_read_only(tmp_path):
    service = MissionService((scope(),))
    result = service.plan(spec())
    assert result["state"] == "PLANNED"
    assert result["plan"]["windows"][0]["train"][-1] < result["plan"]["windows"][0]["oos"][0]
    assert not list(tmp_path.iterdir())
    with pytest.raises(MissionServiceError):
        service.plan(spec(pool_ref="unknown"))


def test_v33_t07_reject_capacity_and_modes():
    service = MissionService((scope(),))
    configuration = spec()
    assert (
        service.plan(replace(configuration, limits=replace(configuration.limits, rounds=3)))[
            "state"
        ]
        == "BLOCKED"
    )
    assert (
        service.plan(
            replace(configuration, limits=replace(configuration.limits, tokens_per_round=1))
        )["state"]
        == "BLOCKED"
    )
    assert service.plan(spec(mode="GUIDED"))["state"] == "BLOCKED"
    assert service.plan(spec(mode="APPROVAL"))["state"] == "BLOCKED"
    with pytest.raises((PermissionError, MissionServiceError)):
        service.start(configuration)


def test_v33_t07_insufficient_calendar():
    service = MissionService((replace(scope(), calendar=scope().calendar[:3]),))
    assert service.plan(spec())["state"] == "BLOCKED"


@pytest.fixture
def provisioned(tmp_path):
    from sqlalchemy import create_engine

    from poc.data.local_daily import SHANGHAI
    from poc.data.synthetic_ohlcv import FrozenOHLCVStore
    from poc.model_gateway.offline import Fixture, Outcome, Usage
    from poc.scheduler.agent_roster import AgentId
    from poc.scheduler.task_journal import SyntheticTaskJournal
    from poc.security.authz import Principal, Role, ServerAuthorizer
    from poc.security.control import SafetyControl

    engine = create_engine(f"sqlite:///{tmp_path / 'tasks.db'}")
    journal = SyntheticTaskJournal(engine)
    journal.initialize()
    control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
    control.initialize()
    control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
    control.recover(actor="fixture", reason="offline", human_confirmed=True)
    root = tmp_path / "data"
    root.mkdir()
    calendar = tuple(
        datetime(2025, 1, 1, 15, tzinfo=SHANGHAI) + timedelta(days=i) for i in range(40)
    )
    rows = [f"{d.date()},000001,{p},{p},{p},{p},100\n" for d, p in zip(calendar, range(10, 50))]
    (root / "000001.csv").write_text(
        "日期,股票代码,开盘,收盘,最高,最低,成交量\n" + "".join(rows), encoding="utf-8"
    )
    seen = []

    def mock(req, messages):
        seen.append(req.role)
        if req.role is AgentId.A01:
            body = {"ref": req.refs[0]}
        elif req.role is AgentId.A00:
            body = {"decision": "SELECT", "ref": req.refs[0]}
        elif req.role is AgentId.A02:
            body = {"ref": req.refs[0], "method": "MOMENTUM"}
        else:
            body = {"operator": json.loads(messages[-1].content)["operator"], "window": 2}
        return Fixture(Outcome.RESPONSE, "review", json.dumps(body), Usage(5, 5))

    host = replace(
        scope(),
        calendar=calendar,
        root=root,
        journal=journal,
        control=control,
        store=FrozenOHLCVStore(tmp_path / "bars.db"),
        mock=mock,
    )
    authorizer = ServerAuthorizer(
        lambda credential: (
            Principal("fixture", Role.HUMAN_ADMIN, "fixture")
            if credential == "local-fixture"
            else None
        )
    )
    yield host, authorizer, seen
    engine.dispose()


def test_v33_t07_actual_run_and_binding(provisioned):
    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    assert service.start(spec())["state"] == "READY"
    assert service.pause("v33-test")["state"] == "PAUSED"
    with pytest.raises(MissionServiceError):
        service.tick("v33-test")
    assert not seen
    # Reconstruct the service; pause, configuration and dispatch counters persist.
    service = MissionService((host,), auth, "local-fixture")
    assert service.status("v33-test")["state"] == "PAUSED"
    with pytest.raises(MissionServiceError):
        service.start(replace(spec(), limits=replace(spec().limits, wall_seconds=3600)))
    assert service.resume("v33-test")["state"] == "READY"
    result = service.run(spec())
    assert result["archives"] and result["round_refs"]
    assert result["state"] == "BACKTESTED"
    assert seen
    assert result["admitted_count"] == 0
    assert result["usage"]["cost_minor"] == 0
    assert (
        service.plan(spec(mission_id="other"))["plan"]["windows"][0]["train"][0]
        > service.plan(spec())["plan"]["windows"][0]["oos"][-1]
    )
    assert service.stop("v33-test")["state"] == "BLOCKED"
    assert host.control.snapshot().status == "STOPPING"


def test_v33_t07_actual_mode_change_blocks_dispatch(provisioned):
    from poc.security.application import SafetyControlApplication
    from poc.security.control import OperationBlocked

    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    denied = MissionService((host,), auth, "wrong")
    with pytest.raises(PermissionError):
        denied.start(spec())
    service.start(spec())
    app = SafetyControlApplication(host.control, auth)
    app.switch_global_mode("local-fixture", mode="APPROVAL", reason="fixture", confirmed=True)
    with pytest.raises(OperationBlocked):
        service.tick("v33-test")
    assert not seen
    assert service.status("v33-test")["state"] == "BLOCKED"
    with pytest.raises(MissionServiceError):
        service.start(spec(mode="APPROVAL"))
    app.switch_global_mode("local-fixture", mode="AUTONOMOUS", reason="fixture", confirmed=True)
    with pytest.raises(OperationBlocked):
        service.tick("v33-test")
    assert not seen


def test_v33_t07_plan_existing_binding_is_read_only(provisioned):
    from pathlib import Path

    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    service.start(spec())
    database = Path(host.journal.engine.url.database)
    before = database.read_bytes(), host.store.path.read_bytes()
    assert service.plan(spec())["state"] == "PLANNED"
    assert (database.read_bytes(), host.store.path.read_bytes()) == before
    assert not seen


def test_v33_t07_deadline_not_reset_by_restart(provisioned, monkeypatch):
    import poc.research.mission_service as module

    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    clock = module.time()
    monkeypatch.setattr(module, "time", lambda: clock)
    service.start(spec())
    monkeypatch.setattr(module, "time", lambda: clock + 1801)
    service = MissionService((host,), auth, "local-fixture")
    assert service.status("v33-test")["reason"] == "MISSION_DEADLINE"
    from poc.security.control import OperationBlocked

    with pytest.raises(OperationBlocked):
        service.start(spec())
    with pytest.raises(MissionServiceError):
        service.tick("v33-test")
    assert not seen


def test_v33_t07_mode_change_during_mock_blocks_publication(provisioned):
    from sqlalchemy import text

    from poc.security.application import SafetyControlApplication
    from poc.security.control import OperationBlocked

    host, auth, seen = provisioned
    app = SafetyControlApplication(host.control, auth)
    original = host.mock

    def change_mode(req, messages):
        reply = original(req, messages)
        app.switch_global_mode("local-fixture", mode="GUIDED", reason="fixture", confirmed=True)
        return reply

    service = MissionService((replace(host, mock=change_mode),), auth, "local-fixture")
    service.start(spec())
    with pytest.raises(OperationBlocked):
        service.tick("v33-test")
    assert len(seen) == 1
    with host.journal.engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM aqs_lab_model_calls")).scalar() == "RESERVED"
    assert service.status("v33-test")["state"] == "BLOCKED"


@pytest.mark.parametrize("damage", ["spec", "digest", "scope"])
def test_review_t07_stop_with_damaged_binding(provisioned, damage):
    from sqlalchemy import text

    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    service.start(spec())
    with host.journal.engine.begin() as conn:
        conn.execute(text(f"UPDATE aqs_v33_mission_binding SET {damage}='invalid'"))
    with pytest.raises(PermissionError):
        MissionService((host,), auth, "wrong").stop("v33-test")
    with pytest.raises(MissionServiceError):
        service.stop("unknown")
    assert host.control.snapshot().status == "RUNNING"
    assert service.stop("v33-test")["state"] == "BLOCKED"
    assert host.control.snapshot().status == "STOPPING"
    assert not seen


def test_review_t07_archive_corruption(provisioned):
    from sqlalchemy import text

    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    service.start(spec())
    assert service.archive("v33-test")["state"] == "READY"
    assert service.run(spec())["archives"]
    with host.journal.engine.begin() as conn:
        conn.execute(text("UPDATE aqs_lab_archives SET payload=X'00'"))
    calls = list(seen)
    for result in (service.status("v33-test"), service.archive("v33-test"), service.run(spec())):
        assert result["state"] == "BLOCKED"
        assert result["reason"] == "ARCHIVE_EVIDENCE_MISMATCH"
        assert not result["round_refs"] and not result["evidence_index"]
    assert seen == calls


def test_review_t07_second_round_no_op_archived(provisioned):
    from poc.model_gateway.offline import Fixture, Outcome, Usage
    from poc.scheduler.agent_roster import AgentId

    host, auth, seen = provisioned
    original = host.mock

    def decline_second(req, messages):
        if req.round_no == 2 and req.role is AgentId.A00:
            seen.append(req.role)
            return Fixture(
                Outcome.RESPONSE, "review", '{"decision":"NO_OP","ref":null}', Usage(5, 5)
            )
        return original(req, messages)

    config = replace(spec(), limits=replace(spec().limits, rounds=2))
    service = MissionService((replace(host, mock=decline_second),), auth, "local-fixture")
    result = service.run(config)
    assert result["state"] == "NO_OP"
    assert [entry["archive"]["terminal_status"] for entry in result["archives"]] == [
        "BACKTESTED",
        "NO_OP",
    ]
    calls = list(seen)
    assert service.run(config) == result
    assert seen == calls
    # A missing second archive at the durable tick ceiling is not a successful NO_OP.
    with host.journal.engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM aqs_lab_archives WHERE mission='r2:v33-test'")
        conn.exec_driver_sql("UPDATE aqs_v33_mission_binding SET ticks=16")
    for incomplete in (
        service.status("v33-test"),
        service.archive("v33-test"),
        service.run(config),
    ):
        assert incomplete["state"] == "BLOCKED"
        assert incomplete["reason"] == "MISSION_DISPATCH_LIMIT"
    assert seen == calls


def test_review_t07_second_round_cancelled_archived(provisioned):
    from time import time

    from sqlalchemy import text

    from poc.scheduler.task_journal import Action, Command

    host, auth, seen = provisioned
    config = replace(spec(), limits=replace(spec().limits, rounds=2))
    service = MissionService((host,), auth, "local-fixture")
    service.start(config)
    for _ in range(8):
        service.tick("v33-test")
        with host.journal.engine.connect() as conn:
            task_id = conn.execute(
                text("SELECT task_id FROM aqs_lab_selection WHERE mission='r2:v33-test'")
            ).scalar()
        if task_id:
            break
    assert task_id
    task = host.journal.load(task_id)
    host.journal.transition(task_id, Command(Action.CANCEL, task.revision, int(time())))
    result = service.run(config)
    assert result["state"] == "CANCELLED"
    assert [entry["archive"]["terminal_status"] for entry in result["archives"]] == [
        "BACKTESTED",
        "CANCELLED",
    ]
    calls = list(seen)
    assert service.run(config) == result
    assert seen == calls


def _insert_binding(host, mission_id, *, pipeline=None):
    import time

    from sqlalchemy import inspect, text

    config = spec(mission_id=mission_id)
    data = {
        "mission": mission_id,
        "spec": json.dumps(config.to_dict()),
        "digest": config.digest,
        "scope": host.identity,
        "pool": host.pool_ref,
        "end_session": host.calendar[6].astimezone(UTC).isoformat(),
        "offset": 0,
        "fence": host.control.snapshot().fencing_token,
        "mode_revision": host.control.operation_mode().revision,
        "started": time.time(),
        "ticks": 0,
        "busy": 0,
        "paused": 0,
        "reason": "",
    }
    with host.journal.engine.begin() as conn:
        if not inspect(conn).has_table("aqs_v33_mission_binding"):
            suffix = (
                ", pipeline TEXT NOT NULL DEFAULT 'LAB_V1'"
                if pipeline is not None
                else ""
            )
            conn.exec_driver_sql(
                "CREATE TABLE aqs_v33_mission_binding ("
                "mission TEXT PRIMARY KEY, spec TEXT NOT NULL, digest TEXT NOT NULL, "
                "scope TEXT NOT NULL, pool TEXT NOT NULL, end_session TEXT NOT NULL, "
                "offset INTEGER NOT NULL, fence INTEGER NOT NULL, "
                "mode_revision INTEGER NOT NULL, started REAL NOT NULL, "
                "ticks INTEGER NOT NULL DEFAULT 0, busy INTEGER NOT NULL DEFAULT 0, "
                "paused INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT ''"
                f"{suffix})"
            )
        else:
            names = {
                column["name"]
                for column in inspect(conn).get_columns("aqs_v33_mission_binding")
            }
            if pipeline is not None and "pipeline" not in names:
                conn.exec_driver_sql(
                    "ALTER TABLE aqs_v33_mission_binding ADD COLUMN pipeline "
                    "TEXT NOT NULL DEFAULT 'LAB_V1'"
                )
        names = {
            column["name"]
            for column in inspect(conn).get_columns("aqs_v33_mission_binding")
        }
        if "pipeline" in names:
            data["pipeline"] = pipeline or "LAB_V1"
        columns = ", ".join(data)
        values = ", ".join(f":{key}" for key in data)
        conn.execute(
            text(f"INSERT INTO aqs_v33_mission_binding({columns}) VALUES({values})"), data
        )
    return config


def test_v33_t17_pipeline_binding_rejects_cross_pipeline(provisioned):
    host, auth, seen = provisioned
    service = MissionService((host,), auth, "local-fixture")
    assert service.start(spec())["state"] == "READY"
    v2 = MissionService(
        (
            replace(
                host,
                v2_mock=lambda *_: pytest.fail("cross-pipeline V2 fixture must not run"),
            ),
        ),
        auth,
        "local-fixture",
        pipeline="AUTONOMOUS_V2",
    )
    for call in (
        lambda: v2.plan(spec()),
        lambda: v2.start(spec()),
        lambda: v2.status("v33-test"),
        lambda: v2.tick("v33-test"),
        lambda: v2.archive("v33-test"),
    ):
        with pytest.raises(MissionServiceError, match="pipeline"):
            call()
    assert not seen

    v2_id = "v33-v2-row"
    _insert_binding(host, v2_id, pipeline="AUTONOMOUS_V2")
    for call in (
        lambda: service.plan(spec(mission_id=v2_id)),
        lambda: service.start(spec(mission_id=v2_id)),
        lambda: service.status(v2_id),
        lambda: service.tick(v2_id),
        lambda: service.archive(v2_id),
    ):
        with pytest.raises(MissionServiceError, match="pipeline"):
            call()
    # Same pipeline continues; emergency stop never depends on the pipeline column.
    assert service.plan(spec())["state"] == "PLANNED"
    assert service.status("v33-test")["state"] == "READY"
    assert v2.stop("v33-test")["state"] == "BLOCKED"
    assert host.control.snapshot().status == "STOPPING"


def test_v33_t17_legacy_binding_without_pipeline_migrates_as_lab_v1(provisioned):
    from sqlalchemy import inspect, text

    host, auth, seen = provisioned
    _insert_binding(host, "v33-legacy", pipeline=None)
    legacy = MissionService((host,), auth, "local-fixture")
    assert legacy.status("v33-legacy")["state"] == "BLOCKED"
    assert legacy.status("v33-legacy")["reason"] == "MISSION_NOT_STARTED"
    assert legacy.plan(spec(mission_id="v33-legacy"))["state"] == "PLANNED"
    v2 = MissionService(
        (
            replace(
                host,
                v2_mock=lambda *_: pytest.fail("cross-pipeline V2 fixture must not run"),
            ),
        ),
        auth,
        "local-fixture",
        pipeline="AUTONOMOUS_V2",
    )
    with pytest.raises(MissionServiceError, match="pipeline"):
        v2.plan(spec(mission_id="v33-legacy"))
    assert legacy.start(spec(mission_id="v33-legacy"))["state"] == "READY"
    with host.journal.engine.connect() as conn:
        names = {
            column["name"]
            for column in inspect(conn).get_columns("aqs_v33_mission_binding")
        }
        row = conn.execute(
            text("SELECT pipeline FROM aqs_v33_mission_binding WHERE mission=:id"),
            {"id": "v33-legacy"},
        ).one()
    assert "pipeline" in names
    assert row.pipeline == "LAB_V1"
    assert not seen


def test_review_t07_stop_rejects_ambiguous_domains(provisioned, tmp_path):
    from sqlalchemy import create_engine

    from poc.scheduler.task_journal import SyntheticTaskJournal
    from poc.security.control import SafetyControl

    host, auth, _ = provisioned
    MissionService((host,), auth, "local-fixture").start(spec())
    engine = create_engine(f"sqlite:///{tmp_path / 'other.db'}")
    try:
        journal = SyntheticTaskJournal(engine)
        journal.initialize()
        control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
        control.initialize()
        control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
        control.recover(actor="fixture", reason="offline", human_confirmed=True)
        other = replace(host, journal=journal, control=control, pool_ref="other-pool")
        MissionService((other,), auth, "local-fixture").start(spec(pool_ref="other-pool"))
        service = MissionService((host, other), auth, "local-fixture")
        with pytest.raises(MissionServiceError, match="ambiguous"):
            service.stop("v33-test")
        assert host.control.snapshot().status == control.snapshot().status == "RUNNING"
        wrong_domain = replace(host, control=control)
        with pytest.raises(MissionServiceError):
            MissionService((wrong_domain,), auth, "local-fixture").stop("v33-test")
        assert host.control.snapshot().status == control.snapshot().status == "RUNNING"
    finally:
        engine.dispose()
