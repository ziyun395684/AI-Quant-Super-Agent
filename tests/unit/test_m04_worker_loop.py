"""Local verification: periodic local worker loop over the existing runner."""

from __future__ import annotations

import itertools
import json
import math
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from poc.chat.public_chat import PublicChat
from poc.chat.task_execution import LocalTaskRunner
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.worker_loop import LocalTaskLoop, LocalTaskLoopRejected

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_task_loop.py"
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
BASE = int(NOW.timestamp())


def build(tmp_path: Path, *, failures: frozenset[str] = frozenset()):
    tmp_path.mkdir(parents=True, exist_ok=True)
    chat = PublicChat(tmp_path / "chat.sqlite3")
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(
        create_engine(f"sqlite+pysqlite:///{tmp_path / 'tasks.sqlite3'}")
    )
    journal.initialize()
    runner = LocalTaskRunner(journal, chat, simulated_failures=failures)
    return chat, journal, runner


def wait_for(predicate, timeout: float = 4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out waiting for local worker loop")


def test_loop_validates_configuration(tmp_path: Path) -> None:
    _, _, runner = build(tmp_path)
    with pytest.raises(LocalTaskLoopRejected, match="typed local task runner"):
        LocalTaskLoop(object())  # type: ignore[arg-type]
    for bad in (0, -1, True, math.nan, "5"):
        with pytest.raises(LocalTaskLoopRejected, match="positive finite"):
            LocalTaskLoop(runner, interval_seconds=bad)  # type: ignore[arg-type]
    with pytest.raises(LocalTaskLoopRejected, match="max_tasks"):
        LocalTaskLoop(runner, max_tasks=0)
    with pytest.raises(LocalTaskLoopRejected, match="max_expiries"):
        LocalTaskLoop(runner, max_expiries=True)
    with pytest.raises(LocalTaskLoopRejected, match="utcnow"):
        LocalTaskLoop(runner, utcnow=object())  # type: ignore[arg-type]


def test_loop_tick_executes_task_and_aggregates_status(tmp_path: Path) -> None:
    chat, journal, runner = build(tmp_path)
    journal.create(
        "TASK-1",
        max_attempts=2,
        lease_duration=60,
        retry_delay=5,
        now=BASE,
    )
    loop = LocalTaskLoop(runner, interval_seconds=5, utcnow=lambda: NOW)

    first = loop.tick(task_now=BASE)

    assert first.worker.succeeded == ("TASK-1",)
    assert len(first.receipts) == 1
    assert loop.running is False
    status = loop.status()
    assert status.ticks == 1
    assert status.executed == 1
    assert status.succeeded == 1
    assert status.receipts == 1
    assert status.notifications == 0
    assert status.errors == 0
    as_dict = status.as_dict()
    assert as_dict["ticks"] == 1
    assert as_dict["running"] is False

    second = loop.tick(task_now=BASE + 1)
    assert second.worker.executed == ()
    assert len(chat.messages()) == 1
    assert loop.status().ticks == 2
    assert loop.status().executed == 1


def test_loop_tick_rejects_bad_times(tmp_path: Path) -> None:
    _, _, runner = build(tmp_path)
    loop = LocalTaskLoop(runner)
    with pytest.raises(LocalTaskLoopRejected, match="timezone-aware"):
        loop.tick(now=datetime(2026, 12, 15, 10, 0))
    with pytest.raises(LocalTaskLoopRejected, match="task_now"):
        loop.tick(task_now=-1, now=NOW)
    with pytest.raises(LocalTaskLoopRejected, match="task_now"):
        loop.tick(task_now=True, now=NOW)
    naive_loop = LocalTaskLoop(runner, utcnow=lambda: datetime(2026, 12, 15, 10, 0))
    with pytest.raises(LocalTaskLoopRejected, match="timezone-aware"):
        naive_loop.tick()
    broken_loop = LocalTaskLoop(runner, utcnow=lambda: 1 / 0)
    with pytest.raises(LocalTaskLoopRejected, match="utcnow failed"):
        broken_loop.tick()


def test_run_ticks_advances_clock_for_retry_and_terminal_failure(tmp_path: Path) -> None:
    _, journal, runner = build(tmp_path, failures=frozenset({"TASK-R"}))
    journal.create(
        "TASK-R",
        max_attempts=2,
        lease_duration=60,
        retry_delay=5,
        now=BASE,
    )
    loop = LocalTaskLoop(runner, interval_seconds=5)
    sleeps: list[float] = []

    results = loop.run_ticks(3, task_now=BASE, now=NOW, sleep=sleeps.append)

    assert len(results) == 3
    assert results[0].worker.retried == ("TASK-R",)
    assert results[0].receipts == () and results[0].notifications == ()
    assert results[1].worker.failed == ("TASK-R",)
    assert len(results[1].receipts) == 1
    assert len(results[1].notifications) == 1
    assert results[2].worker.executed == ()
    assert results[2].receipts == () and results[2].notifications == ()
    assert sleeps == [5.0, 5.0]
    status = loop.status()
    assert (status.ticks, status.retried, status.failed) == (3, 1, 1)
    assert (status.receipts, status.notifications) == (1, 1)


def test_run_ticks_honours_stop_event_and_validates_inputs(tmp_path: Path) -> None:
    _, _, runner = build(tmp_path)
    loop = LocalTaskLoop(runner, interval_seconds=2.5, utcnow=lambda: NOW)

    with pytest.raises(LocalTaskLoopRejected, match="count"):
        loop.run_ticks(0)
    with pytest.raises(LocalTaskLoopRejected, match="count"):
        loop.run_ticks(True)
    with pytest.raises(LocalTaskLoopRejected, match="sleep"):
        loop.run_ticks(1, sleep=object())  # type: ignore[arg-type]
    with pytest.raises(LocalTaskLoopRejected, match="stop_event"):
        loop.run_ticks(1, stop_event=object())  # type: ignore[arg-type]

    stopped = threading.Event()
    stopped.set()
    sleeps: list[float] = []
    assert loop.run_ticks(3, sleep=sleeps.append, stop_event=stopped) == ()
    assert sleeps == []
    assert loop.status().ticks == 0

    midway = threading.Event()

    def sleep_and_stop(seconds: float) -> None:
        sleeps.append(seconds)
        midway.set()

    results = loop.run_ticks(3, sleep=sleep_and_stop, stop_event=midway)
    assert len(results) == 1
    assert sleeps == [2.5]
    assert loop.status().ticks == 1


def test_background_loop_starts_executes_and_stops(tmp_path: Path) -> None:
    chat, journal, runner = build(tmp_path)
    base = int(time.time())
    journal.create(
        "TASK-BG",
        max_attempts=2,
        lease_duration=60,
        retry_delay=5,
        now=base - 5,
    )
    loop = LocalTaskLoop(runner, interval_seconds=0.01)

    assert loop.start() is True
    try:
        wait_for(lambda: loop.status().executed >= 1 and loop.status().receipts >= 1)
        assert loop.running is True
        with pytest.raises(LocalTaskLoopRejected, match="already running"):
            loop.start()
        status = loop.status()
        assert status.succeeded == 1
        assert status.notifications == 0
        receipts = [
            message
            for message in chat.messages()
            if message["message_type"] == "control_card"
            and message["card"].get("task_state") == "succeeded"
        ]
        assert len(receipts) == 1
    finally:
        stopped = loop.stop()
    assert stopped is True
    assert loop.running is False
    frozen = loop.status().ticks
    time.sleep(0.08)
    assert loop.status().ticks == frozen
    assert loop.stop() is False


def test_background_loop_records_errors_and_keeps_running(tmp_path, monkeypatch) -> None:
    _, journal, runner = build(tmp_path)
    base = int(time.time())
    journal.create(
        "TASK-ERR",
        max_attempts=2,
        lease_duration=60,
        retry_delay=5,
        now=base - 5,
    )
    original = runner.tick
    calls = {"count": 0}

    def flaky_tick(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("synthetic boom")
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "tick", flaky_tick)
    loop = LocalTaskLoop(runner, interval_seconds=0.01)
    loop.start()
    try:
        wait_for(lambda: loop.status().errors >= 1 and loop.status().executed >= 1)
        status = loop.status()
        assert status.last_error == "RuntimeError: synthetic boom"
        assert status.succeeded == 1
        assert loop.running is True
    finally:
        loop.stop()


def test_cli_bounded_run_prints_aggregate_status(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--chat-database",
            str(tmp_path / "chat.sqlite3"),
            "--tasks-database",
            str(tmp_path / "tasks.sqlite3"),
            "--ticks",
            "2",
            "--interval-seconds",
            "0.01",
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    status = json.loads(result.stdout)
    assert status["ticks"] == 2
    assert status["executed"] == 0
    assert status["errors"] == 0
    assert status["running"] is False
    assert (tmp_path / "chat.sqlite3").exists()
    assert (tmp_path / "tasks.sqlite3").exists()


def test_cli_rejects_invalid_ticks(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--chat-database",
            str(tmp_path / "chat.sqlite3"),
            "--tasks-database",
            str(tmp_path / "tasks.sqlite3"),
            "--ticks",
            "-1",
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=ROOT,
    )
    assert result.returncode == 2
    assert "non-negative" in result.stderr


# Persistent research runs use the same task journal, but require explicit
# data events and authority. The pre-existing periodic chat loop stays separate.
def _mission_fixture(tmp_path, *, projects=1, rounds=4, **settings):
    from poc.scheduler.worker_loop import MissionWorker, WorkerPolicy
    from scripts.mission_worker_host import prepare

    service, hosts = prepare(tmp_path, initialize=True, projects=projects, rounds=rounds)
    clock = [BASE]
    worker = MissionWorker(service, hosts, clock=lambda: clock[0], lease_seconds=7200)
    for i, (spec, _) in enumerate(hosts):
        policy = {"approved_until": BASE + 850000, "priority": 4 if not i else 6, **settings}
        worker.register(spec.mission_id, WorkerPolicy(**policy))
    return worker, service, hosts, clock


def _counts(hosts):
    from sqlalchemy import inspect

    journal = hosts[0][1].journal
    with journal.engine.connect() as conn:
        return tuple(
            conn.exec_driver_sql(f"SELECT COUNT(*) FROM {name}").scalar_one()
            if inspect(conn).has_table(name)
            else 0
            for name in ("aqs_synthetic_task_journal", "aqs_v33_role_calls", "aqs_lab_archives")
        )


def test_v33_t31_seven_days_then_ordered_single_rounds(tmp_path):
    worker, service, hosts, clock = _mission_fixture(tmp_path)
    before = _counts(hosts)
    assert before == (0, 0, 0)
    assert worker.signal("alpha", 2)
    for hour in range(169):
        clock[0] = BASE + 3600 * hour
        assert not worker.tick()["executed"]
    assert _counts(hosts) == before
    assert worker.status("alpha")["state"] == "WAITING"
    print("idle", clock[0] - BASE, "seconds", before, _counts(hosts))
    assert worker.signal("alpha", 1, due=clock[0] + 1)
    assert not worker.tick()["executed"]
    clock[0] += 1
    for version in range(1, 5):
        if version > 2:
            assert worker.signal("alpha", version)
        assert not worker.signal("alpha", version)
        assert worker.tick()["mission"] == "alpha"
        state = worker.status("alpha")
        assert state["rounds"] == version
        assert state["requests"] == _counts(hosts)[1] > 0
        assert _counts(hosts)[2] == version
        if version >= 2:
            counts = _counts(hosts)
            assert not worker.tick()["executed"]
            assert _counts(hosts) == counts
        print(version, state, _counts(hosts))
    assert state["state"] == "COMPLETED"
    archives = service.archive("alpha")["archives"]
    assert [r["archive"]["round_no"] for r in archives] == [1, 2, 3, 4]
    assert all(r["archive"]["mission_id"] == "alpha" for r in archives)
    assert all(
        r["archive"]["previous_archive_digest"] == p["digest"]
        for p, r in itertools.pairwise(archives)
    )
    assert all(
        t.state.value in {"succeeded", "failed", "cancelled"}
        for t in hosts[0][1].journal.list_tasks()
    )


@pytest.mark.parametrize(
    ("settings", "elapsed", "state", "reason"),
    [
        ({"approved_until": BASE + 1}, 1, "PAUSED", "APPROVAL_EXPIRED"),
        ({}, 864000, "COMPLETED", "TIME_LIMIT"),
        ({"request_limit": 1}, 0, "COMPLETED", "REQUEST_LIMIT"),
        ({"compute_limit": 0}, 0, "COMPLETED", "COMPUTE_LIMIT"),
    ],
)
def test_v33_t31_admission_limits_block_new_work(tmp_path, settings, elapsed, state, reason):
    worker, _, hosts, clock = _mission_fixture(tmp_path, **settings)
    worker.signal("alpha", 1)
    clock[0] += elapsed
    assert not worker.tick()["executed"]
    assert (worker.status("alpha")["state"], worker.status("alpha")["reason"]) == (state, reason)
    assert _counts(hosts) == (0, 0, 0)


def test_v33_t31_two_projects_are_isolated_and_fair(tmp_path):
    worker, _, hosts, _ = _mission_fixture(tmp_path, projects=2)
    for mid in ("beta", "alpha"):
        for version in range(1, 4):
            worker.signal(mid, version)
    order = [worker.tick()["mission"] for _ in range(4)]
    assert order[0] == "alpha" and "beta" in order[:3]
    for name in ("beta", "alpha"):
        assert worker.status(name)["rounds"] == order.count(name)
    print("project order", order, _counts(hosts))


def test_v33_t31_lease_takeover_needs_resume_and_rejects_stale_ticket(tmp_path):
    from poc.scheduler.worker_loop import MissionWorker, WorkerRejected

    worker, service, hosts, clock = _mission_fixture(tmp_path)
    worker.signal("alpha", 1)
    ticket = worker.claim()
    other = MissionWorker(service, hosts, clock=lambda: clock[0])
    with pytest.raises(WorkerRejected):
        other.tick()
    clock[0] += 7200
    assert not other.tick()["executed"]
    assert other.status("alpha")["state"] == "PAUSED"
    with pytest.raises(WorkerRejected):
        worker.dispatch(ticket)
    assert _counts(hosts) == (1, 0, 0)
    other.resume("alpha")
    assert other.tick()["executed"]
    assert other.status("alpha")["rounds"] == 1
    with pytest.raises(WorkerRejected):
        worker.tick()


def test_v33_t31_crash_after_archive_does_not_repeat_work(tmp_path):
    from poc.scheduler.worker_loop import MissionWorker, WorkerRejected

    worker, service, hosts, clock = _mission_fixture(tmp_path)
    worker.signal("alpha", 1)
    ticket = worker.claim()
    worker.dispatch(ticket)
    counts = _counts(hosts)
    assert counts[2] == 1
    clock[0] += 7200
    other = MissionWorker(service, hosts, clock=lambda: clock[0])
    assert not other.tick()["executed"]
    assert other.status("alpha")["state"] == "PAUSED"
    with pytest.raises(WorkerRejected):
        worker.commit(ticket)
    other.resume("alpha")
    assert other.status("alpha")["rounds"] == 1
    assert not other.tick()["executed"]
    assert _counts(hosts) == counts


@pytest.mark.parametrize("stop", ["global", "project"])
def test_v33_t31_stop_wins_after_claim_before_dispatch(tmp_path, stop):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, hosts, _ = _mission_fixture(tmp_path)
    worker.signal("alpha", 1)
    ticket = worker.claim()
    if stop == "global":
        hosts[0][1].control.stop(actor="OPERATOR", reason="fixture stop")
    else:
        worker.stop("alpha")
    with pytest.raises(WorkerRejected):
        worker.dispatch(ticket)
    assert not worker.tick()["executed"]
    assert worker.status("alpha")["state"] == "STOPPED"
    assert _counts(hosts) == (1, 0, 0)


def test_v33_t31_data_binding_and_signal_identity(tmp_path):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, hosts, _ = _mission_fixture(tmp_path)
    for bad in (0, True, 5, -1):
        with pytest.raises(WorkerRejected):
            worker.signal("alpha", bad)
    worker.signal("alpha", 1)
    root = hosts[0][1].root
    csv = next(root.glob("*.csv"))
    csv.write_bytes(csv.read_bytes() + b"\n")
    assert not worker.tick()["executed"]
    assert worker.status("alpha")["state"] == "PAUSED"
    assert _counts(hosts) == (0, 0, 0)


def test_v33_t31_reserve_revision_before_new_model_work(tmp_path):
    from poc.scheduler.worker_loop import MissionWorker, WorkerPolicy
    from scripts.mission_worker_host import prepare

    service, hosts = prepare(tmp_path, initialize=True)
    csv = next(hosts[0][1].root.glob("*.csv"))
    lines = csv.read_text(encoding="utf-8").splitlines()
    for pos, price in enumerate((20, 10, 5), 5):
        day, symbol, *_ = lines[pos].split(",")
        lines[pos] = f"{day},{symbol},{price},{price},{price},{price},100"
    csv.write_text("\n".join(lines) + "\n", encoding="utf-8")
    worker = MissionWorker(service, hosts, clock=lambda: BASE)
    worker.register("alpha", WorkerPolicy(BASE + 100, compute_limit=3))
    for version in (1, 2):
        worker.signal("alpha", version)
    assert worker.tick()["executed"]
    assert service.archive("alpha")["archives"][0]["archive"]["reason"] == "BACKTEST_LOSS"
    counts = _counts(hosts)
    assert worker.status("alpha")["reason"] == "COMPUTE_LIMIT"
    assert not worker.tick()["executed"]
    assert _counts(hosts) == counts


def test_v33_t31_inbox_conflict_blocks_before_dispatch(tmp_path):
    from poc.events.store import OutboxStore
    from poc.scheduler.task_wakeup import MissionWakeups

    worker, _, hosts, _ = _mission_fixture(tmp_path)
    worker.signal("alpha", 1)
    window = worker.status("alpha")["windows"][0]
    with hosts[0][1].journal.engine.begin() as conn:
        event = MissionWakeups.read(conn, "alpha", 1, window)
        assert OutboxStore.consume_once(conn, MissionWakeups.consumer, event, lambda *_: None)
    assert not worker.tick()["executed"]
    assert worker.status("alpha")["state"] == "PAUSED"
    assert _counts(hosts) == (0, 0, 0)


def test_v33_t31_pending_unknown_cannot_replay(tmp_path, monkeypatch):
    from poc.research.mission_service import MissionService
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, hosts, _ = _mission_fixture(tmp_path)
    worker.signal("alpha", 1)

    def interrupted(self, mid):
        raise RuntimeError("unknown disposition")

    monkeypatch.setattr(MissionService, "tick", interrupted)
    with pytest.raises(RuntimeError, match="unknown disposition"):
        worker.tick()
    assert worker.status("alpha")["state"] == "PAUSED"
    with pytest.raises(WorkerRejected):
        worker.resume("alpha")
    assert not worker.tick()["executed"]
    assert _counts(hosts) == (1, 0, 0)


@pytest.mark.parametrize(
    ("limits", "reason"),
    [
        ({"no_information_limit": 2}, "NO_INFORMATION_LIMIT"),
        ({"repeat_limit": 1, "no_information_limit": 4}, "REPEAT_LIMIT"),
    ],
)
def test_v33_t31_bounded_no_information(tmp_path, monkeypatch, limits, reason):
    from dataclasses import replace

    from scripts import mission_worker_host

    mock = mission_worker_host._v2_mock

    def wait(request, messages):
        response = mock(request, messages)
        if request.role.value != "A00":
            return response
        doc = json.loads(response.summary)
        doc.update(
            action="WAIT_NEW_DATA",
            selected_ref=None,
            expected_information=0.0,
            rejected_reasons={
                key: {"code": "LOWER_NOVELTY", "detail": "No new information"}
                for key in doc["alternatives"]
            },
        )
        return replace(response, summary=json.dumps(doc, separators=(",", ":")))

    monkeypatch.setattr(mission_worker_host, "_v2_mock", wait)
    worker, _, hosts, _ = _mission_fixture(tmp_path, **limits)
    for version in (1, 2, 3):
        worker.signal("alpha", version)
    assert worker.tick()["executed"]
    assert worker.tick()["executed"]
    status = worker.status("alpha")
    assert (status["state"], status["reason"], status["successful"]) == ("PAUSED", reason, 0)
    counts = _counts(hosts)
    assert not worker.tick()["executed"]
    assert _counts(hosts) == counts and counts[1:] == (4, 2)


def test_v33_t31_registration_reserves_mission_before_first_signal(tmp_path):
    from poc.research.mission_service import MissionServiceError

    worker, service, hosts, _ = _mission_fixture(tmp_path, rounds=2)
    spec = hosts[0][0]
    with pytest.raises(MissionServiceError):
        service.start(spec)
    worker.stop("alpha")
    with pytest.raises(MissionServiceError):
        service.for_worker(lambda *_: None).start(spec)
    assert _counts(hosts) == (0, 0, 0)


def test_v33_t31_lost_worker_cannot_resume_current_session(tmp_path):
    from poc.scheduler.worker_loop import MissionWorker, WorkerRejected

    worker, service, hosts, clock = _mission_fixture(tmp_path)
    assert not worker.tick()["executed"]
    clock[0] += 7200
    other = MissionWorker(service, hosts, clock=lambda: clock[0])
    assert not other.tick()["executed"]
    with pytest.raises(WorkerRejected):
        worker.resume("alpha")
    assert other.status("alpha")["state"] == "PAUSED"
    assert _counts(hosts) == (0, 0, 0)


def test_v33_t31_rejection_limit_is_distinct_from_unsettled_work(tmp_path, monkeypatch):
    from dataclasses import replace

    from scripts import mission_worker_host

    original = mission_worker_host._v2_mock

    def decline(request, messages):
        answer = original(request, messages)
        if request.role.value == "A04":
            doc = json.loads(answer.summary)
            doc["entry"][0] = "unknown"
            return replace(answer, summary=json.dumps(doc, separators=(",", ":")))
        return answer

    monkeypatch.setattr(mission_worker_host, "_v2_mock", decline)
    worker, service, hosts, _ = _mission_fixture(tmp_path, rejection_limit=1)
    for version in (1, 2):
        worker.signal("alpha", version)
    assert worker.tick()["executed"]
    state = worker.status("alpha")
    assert service.archive("alpha")["archives"][0]["archive"]["reason"] == "STRATEGY_REJECTED"
    assert (state["state"], state["reason"], state["rejections"], state["successful"]) == (
        "FAILED",
        "REJECTION_LIMIT",
        1,
        0,
    )
    before = _counts(hosts)
    assert not worker.tick()["executed"] and _counts(hosts) == before == (10, 4, 1)


def test_v33_t31_budget_refusal_precedes_request_reservation(tmp_path):
    from dataclasses import replace

    from poc.scheduler.worker_loop import MissionWorker, WorkerPolicy
    from scripts.mission_worker_host import prepare

    service, hosts = prepare(tmp_path, initialize=True)
    spec, scope = hosts[0]
    spec = replace(spec, limits=replace(spec.limits, model_calls_per_round=1))
    worker = MissionWorker(service, ((spec, scope),), clock=lambda: BASE)
    worker.register("alpha", WorkerPolicy(BASE + 100))
    worker.signal("alpha", 1)
    assert worker.tick()["executed"]
    status = worker.status("alpha")
    assert (status["state"], status["reason"], status["requests"]) == (
        "FAILED",
        "BUDGET_EXHAUSTED",
        1,
    )
    assert _counts(hosts) == (10, 1, 1)


@pytest.mark.parametrize("column", ["status", "prompt_digest", "reserved_units"])
def test_v33_t31_reconciliation_requires_original_settlement(tmp_path, column):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, hosts, _ = _mission_fixture(tmp_path)
    worker.signal("alpha", 1)
    ticket = worker.claim()
    worker.dispatch(ticket)
    worker.release()
    value = {"status": "RESERVED", "prompt_digest": "a" * 64, "reserved_units": 1}[column]
    with worker.engine.begin() as conn:
        conn.exec_driver_sql(f"UPDATE aqs_v33_role_calls SET {column}=? WHERE role='A01'", (value,))
    from poc.scheduler.worker_loop import MissionWorker

    fresh = MissionWorker(worker.service, hosts, clock=lambda: BASE)
    with pytest.raises(WorkerRejected):
        fresh.resume("alpha")
    state = fresh.status("alpha")
    assert (state["state"], state["rounds"]) == ("PAUSED", 0)
    assert _counts(hosts) == (10, 5, 1)


def _fix1_worker(service, hosts, clock):
    from poc.scheduler.worker_loop import MissionWorker

    return MissionWorker(service, hosts, clock=lambda: clock[0], lease_seconds=7200)


def _fix1_session(worker):
    with worker.engine.connect() as conn:
        return tuple(conn.exec_driver_sql("SELECT * FROM m04_worker_session").one())


def _fix1_delivery(worker):
    with worker.engine.connect() as conn:
        return (
            conn.exec_driver_sql("SELECT COUNT(*) FROM aqs_inbox_events").scalar_one(),
            conn.exec_driver_sql(
                "SELECT last_version FROM aqs_consumer_offsets WHERE aggregate_id='mission-data:beta'"
            ).scalar_one_or_none(),
        )


@pytest.mark.parametrize("step", ["waiting", "claimed", "archived"])
def test_v33_t31_fix1_reject_partial_before_takeover(tmp_path, step):
    from poc.scheduler.worker_loop import WorkerRejected

    old, service, hosts, clock = _mission_fixture(tmp_path, projects=2)
    assert not old.tick()["executed"]
    old.signal("beta", 1)
    if step != "waiting":
        ticket = old.claim()
        if step == "archived":
            old.dispatch(ticket)
    clock[0] += 7200
    before = _fix1_session(old)
    saved = [old.status(mid) for mid in ("alpha", "beta")]
    counts = _counts(hosts)
    partial = _fix1_worker(service, hosts[:1], clock)
    with pytest.raises(WorkerRejected):
        partial.tick()
    partial.release()
    assert _fix1_session(old) == before
    assert [old.status(mid) for mid in ("alpha", "beta")] == saved
    assert _counts(hosts) == counts
    full = _fix1_worker(service, hosts[::-1], clock)
    assert not full.tick()["executed"]
    assert all(full.status(mid)["state"] == "PAUSED" for mid in ("alpha", "beta"))
    assert _counts(hosts) == counts
    full.resume("beta")
    assert full.tick()["executed"] == (step != "archived")
    assert _counts(hosts) == (10, 5, 1)
    assert _fix1_delivery(full) == (1, 1)
    assert full.status("alpha")["state"] == "PAUSED"


def test_v33_t31_fix1_release_verifies_live_registry(tmp_path):
    from poc.scheduler.worker_loop import WorkerPolicy, WorkerRejected
    from scripts.mission_worker_host import prepare

    service, hosts = prepare(tmp_path, initialize=True, projects=2)
    clock = [BASE]
    first = _fix1_worker(service, hosts[:1], clock)
    first.register("alpha", WorkerPolicy(BASE + 850000))
    assert not first.tick()["executed"]
    # A second approved project was registered after the session opened.
    full = _fix1_worker(service, hosts, clock)
    full.register("beta", WorkerPolicy(BASE + 850000))
    full.signal("beta", 1)
    before = _fix1_session(first)
    with pytest.raises(WorkerRejected):
        first.release()
    assert _fix1_session(first) == before
    clock[0] += 7200
    assert not full.tick()["executed"]
    assert full.status("beta")["state"] == "PAUSED"
    assert _counts(hosts) == (0, 0, 0)
    full.release()
    assert _fix1_session(full)[1] is None
    reopened = _fix1_worker(service, hosts, clock)
    assert not reopened.tick()["executed"]
    reopened.resume("beta")
    assert reopened.tick()["mission"] == "beta"


def _fix1_interrupt(tmp_path, attempts, *, archive):
    first, service, hosts, clock = _mission_fixture(tmp_path, projects=2)
    first.signal("beta", 1)
    current = first
    for attempt in range(1, attempts + 1):
        ticket = current.claim()
        assert ticket.lease.generation == attempt
        if attempt == attempts and archive:
            current.dispatch(ticket)
        clock[0] += 7200
        previous = current
        current = _fix1_worker(service, hosts, clock)
        assert not current.tick()["executed"]
        assert current.status("beta")["state"] == "PAUSED"
        if attempt < attempts:
            current.resume("beta")
    return current, previous, ticket, hosts, clock


@pytest.mark.parametrize("attempts", [1, 2])
def test_v33_t31_fix1_confirm_is_not_an_execution_retry(tmp_path, attempts):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, old, ticket, hosts, _ = _fix1_interrupt(tmp_path, attempts, archive=True)
    key = ticket.lease.task_id
    before = worker.journal.load(key)
    assert before.attempts == attempts and before.max_attempts == 2
    with pytest.raises(WorkerRejected):
        old.resume("beta")
    with pytest.raises(WorkerRejected):
        old.commit(ticket)
    assert _fix1_delivery(worker) == (0, None)
    worker.resume("beta")
    status = worker.status("beta")
    task = worker.journal.load(key)
    assert task.state.value == "succeeded" and task.result == status["archive"]
    assert (task.attempts, task.max_attempts, task.revision) == (attempts, 2, before.revision + 1)
    assert task.lease is None and task.expires_at is None
    assert (status["rounds"], status["requests"], status["pending"]) == (1, 5, None)
    with pytest.raises(WorkerRejected):
        worker.resume("beta")
    assert not worker.tick()["executed"]
    assert _counts(hosts) == (10, 5, 1) and _fix1_delivery(worker) == (1, 1)
    print(
        "confirmed",
        task.attempts,
        task.max_attempts,
        status["rounds"],
        status["requests"],
        _counts(hosts),
        _fix1_delivery(worker),
    )


def test_v33_t31_fix1_exhausted_before_dispatch_stays_paused(tmp_path):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, ticket, hosts, _ = _fix1_interrupt(tmp_path, 2, archive=False)
    before = worker.journal.load(ticket.lease.task_id)
    with pytest.raises(WorkerRejected):
        worker.resume("beta")
    assert not worker.tick()["executed"]
    assert before == worker.journal.load(ticket.lease.task_id)
    assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(worker) == (0, None)
    worker.signal("alpha", 1)
    worker.resume("alpha")
    assert worker.tick()["mission"] == "alpha"


@pytest.mark.parametrize("block", ["expired", "stop", "missing", "unsettled", "rollback"])
def test_v33_t31_fix1_second_archive_needs_valid_confirmation(tmp_path, block):
    from sqlalchemy.exc import IntegrityError

    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, ticket, hosts, clock = _fix1_interrupt(tmp_path, 2, archive=True)
    key = ticket.lease.task_id
    if block == "expired":
        clock[0] = BASE + 850000
        worker = _fix1_worker(worker.service, hosts, clock)
        assert not worker.tick()["executed"]
    elif block == "stop":
        hosts[0][1].control.stop(actor="OPERATOR", reason="stop before recovery")
    else:
        with worker.engine.begin() as conn:
            if block == "missing":
                conn.exec_driver_sql("DELETE FROM aqs_lab_archives")
            elif block == "unsettled":
                conn.exec_driver_sql(
                    "UPDATE aqs_v33_role_calls SET status='RESERVED' WHERE role='A01'"
                )
            else:
                conn.exec_driver_sql("""CREATE TRIGGER decline_offset BEFORE INSERT ON aqs_consumer_offsets
                BEGIN SELECT RAISE(ABORT,'fixture offset failure'); END""")
    before = worker.journal.load(key)
    counts = _counts(hosts)
    with pytest.raises(IntegrityError if block == "rollback" else WorkerRejected):
        worker.resume("beta")
    assert worker.journal.load(key) == before
    assert worker.status("beta")["rounds"] == 0 and _fix1_delivery(worker) == (0, None)
    assert _counts(hosts) == counts
    if block == "rollback":
        with worker.engine.begin() as conn:
            conn.exec_driver_sql("DROP TRIGGER decline_offset")
        worker.resume("beta")
        assert worker.journal.load(key).attempts == 2 and _fix1_delivery(worker) == (1, 1)
        assert _counts(hosts) == counts


def _gap_reopen(root, clock):
    from scripts.mission_worker_host import prepare

    service, hosts = prepare(root)
    return _fix1_worker(service, hosts, clock)


@pytest.mark.parametrize(
    "interruptions", [("release",), ("timeout",), ("release", "timeout", "release", "timeout")]
)
def test_v33_t31_fix2_repeat_resume_before_reclaim(tmp_path, interruptions):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, first, ticket, hosts, clock = _fix1_interrupt(tmp_path, 1, archive=False)
    key = ticket.lease.task_id
    for mode in interruptions:
        worker.resume("beta")
        task = worker.journal.load(key)
        waiting = worker.status("beta")
        assert (waiting["state"], waiting["pending"], task.state.value) == ("WAITING", key, "ready")
        assert (task.attempts, task.max_attempts) == (1, 2)
        assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(worker) == (0, None)
        if mode == "release":
            worker.release()
        else:
            clock[0] += 7200
        prior = worker
        worker = _gap_reopen(tmp_path, clock)
        assert not worker.tick()["executed"]
        with pytest.raises(WorkerRejected):
            prior.resume("beta")
        with pytest.raises(WorkerRejected):
            first.dispatch(ticket)
        paused = worker.status("beta")
        assert (paused["state"], paused["pending"]) == ("PAUSED", key)
        assert worker.journal.load(key).state.value == "paused"
        print(mode, paused["state"], paused["phase"], task.task_id, task.attempts, _counts(hosts))
    worker.resume("beta")
    assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(worker) == (0, None)
    assert worker.journal.load(key).attempts == 1
    next_ticket = worker.claim()
    assert (next_ticket.lease.task_id, next_ticket.lease.generation) == (key, 2)
    worker.dispatch(next_ticket)
    worker.commit(next_ticket)
    final = worker.journal.load(key)
    status = worker.status("beta")
    assert (final.attempts, final.max_attempts, final.state.value) == (2, 2, "succeeded")
    assert (status["rounds"], status["requests"], status["pending"], status["phase"]) == (
        1,
        5,
        None,
        None,
    )
    assert not worker.signal("beta", 1)
    assert not worker.tick()["executed"]
    assert _counts(hosts) == (10, 5, 1) and _fix1_delivery(worker) == (1, 1)
    with worker.engine.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT COUNT(*) FROM aqs_v33_role_calls WHERE status='SETTLED' AND cost_minor=0"
            ).scalar_one()
            == 5
        )


@pytest.mark.parametrize("phase", [None, "UNKNOWN"])
def test_v33_t31_fix2_unproven_phase_stays_blocked(tmp_path, phase):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, ticket, hosts, clock = _fix1_interrupt(tmp_path, 1, archive=False)
    worker.resume("beta")
    worker.release()
    # Simulate a legacy or unknown phase with an otherwise consistent project receipt.
    with worker._write() as conn:
        doc = worker._load(conn, "beta")
        doc["phase"] = phase
        worker._save(conn, doc, clock[0])
    fresh = _gap_reopen(tmp_path, clock)
    assert not fresh.tick()["executed"]
    before = fresh.journal.load(ticket.lease.task_id)
    with pytest.raises(WorkerRejected):
        fresh.resume("beta")
    assert fresh.journal.load(ticket.lease.task_id) == before
    assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(fresh) == (0, None)


@pytest.mark.parametrize("restart", [False, True])
def test_v33_t31_fix2_resume_requires_same_journal_revision(tmp_path, restart):
    from poc.scheduler.task_journal import Action, Command
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, ticket, hosts, clock = _fix1_interrupt(tmp_path, 1, archive=False)
    worker.resume("beta")
    key = ticket.lease.task_id
    # The task was independently paused and restored after the operator's decision.
    for action in (Action.PAUSE, Action.RESUME):
        task = worker.journal.load(key)
        worker.journal.transition(key, Command(action, task.revision, clock[0]))
    if restart:
        worker.release()
        worker = _gap_reopen(tmp_path, clock)
        assert not worker.tick()["executed"]
    before = worker.journal.load(key)
    with pytest.raises(WorkerRejected):
        if restart:
            worker.resume("beta")
        else:
            worker.claim()
    assert worker.journal.load(key) == before and before.attempts == 1
    assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(worker) == (0, None)


@pytest.mark.parametrize("control", ["approval", "stop", "exhausted", "missing_event"])
def test_v33_t31_fix2_gap_preserves_control_and_attempt_limit(tmp_path, control):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, ticket, hosts, clock = _fix1_interrupt(tmp_path, 1, archive=False)
    worker.resume("beta")
    key = ticket.lease.task_id
    if control == "exhausted":
        assert worker.claim().lease.generation == 2
    worker.release()
    if control == "approval":
        clock[0] = BASE + 850000
    if control == "stop":
        worker.control.stop(actor="OPERATOR", reason="stop before reclaim")
    if control == "missing_event":
        with worker.engine.begin() as conn:
            conn.exec_driver_sql(
                "DELETE FROM aqs_outbox_events WHERE aggregate_id='mission-data:beta'"
            )
    fresh = _gap_reopen(tmp_path, clock)
    assert not fresh.tick()["executed"]
    before = fresh.journal.load(key)
    with pytest.raises(WorkerRejected):
        fresh.resume("beta")
    assert before.attempts == (2 if control == "exhausted" else 1)
    assert fresh.journal.load(key) == before
    assert not fresh.tick()["executed"]
    assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(fresh) == (0, None)


@pytest.mark.parametrize("loss", ["waiting", "paused", "all"])
def test_v33_t31_fix2_orphan_cannot_skip_recovery_checks(tmp_path, loss):
    from poc.scheduler.worker_loop import WorkerRejected

    worker, _, ticket, hosts, clock = _fix1_interrupt(tmp_path, 1, archive=False)
    worker.resume("beta")
    if loss == "paused":
        worker.release()
        worker = _gap_reopen(tmp_path, clock)
        assert not worker.tick()["executed"]
    # An inconsistent project receipt must not turn a retry into a new first claim.
    with worker._write() as conn:
        doc = worker._load(conn, "beta")
        doc["pending"] = None
        if loss == "all":
            doc["phase"] = None
            doc.pop("reclaim", None)
        worker._save(conn, doc, clock[0])
    before = worker.journal.load(ticket.lease.task_id)
    project = worker.status("beta")
    with pytest.raises(WorkerRejected):
        if loss == "paused":
            worker.resume("beta")
        else:
            worker.claim()
    assert worker.status("beta") == project
    assert worker.journal.load(ticket.lease.task_id) == before and before.attempts == 1
    assert _counts(hosts) == (1, 0, 0) and _fix1_delivery(worker) == (0, None)
