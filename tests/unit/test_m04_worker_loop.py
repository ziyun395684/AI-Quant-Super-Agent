"""Local verification: periodic local worker loop over the existing runner."""

from __future__ import annotations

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
