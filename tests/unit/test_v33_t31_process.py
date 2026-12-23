"""Exercise the real offline Mission worker executable against a private SQLite journal."""

import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/run_task_loop.py"


def _cmd(root, action, *args):
    return [
        sys.executable,
        "-B",
        str(SCRIPT),
        "--mission-workspace",
        str(root),
        "--mission-action",
        action,
        *args,
    ]


def _run(root, action, *args):
    result = subprocess.run(_cmd(root, action, *args), check=False, capture_output=True, timeout=45)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return json.loads(result.stdout)["projects"]


def _ledger(root):
    uri = (root / "tasks.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        return tuple(
            conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if table in tables else 0
            for table in ("aqs_synthetic_task_journal", "aqs_v33_role_calls", "aqs_lab_archives")
        )


def test_v33_t31_host_isolated_and_no_reauthorization(tmp_path):
    from scripts.mission_worker_host import prepare

    root = tmp_path / "host"
    _, projects = prepare(root, initialize=True, projects=2)
    (first, a), (second, b) = projects
    try:
        assert (first.mission_id, second.mission_id) == ("alpha", "beta")
        assert a.journal.engine is b.journal.engine is a.control.engine is b.control.engine
        assert a.pool_ref != b.pool_ref
        assert a.root != b.root and a.store.path != b.store.path
        assert a.memory_database != b.memory_database
        assert first.limits.rounds == 4 and first.limits.cost_minor == 0
        assert not any((first.allow_real_transport, first.allow_live_orders, first.allow_blind))
        stopped = a.control.stop(actor="operator", reason="test")
    finally:
        a.journal.engine.dispose()
    with pytest.raises(ValueError):
        prepare(root, initialize=True)
    _, reopened = prepare(root)
    scope = reopened[0][1]
    try:
        assert [spec.digest for spec, _ in reopened] == [first.digest, second.digest]
        assert scope.control.snapshot() == stopped
    finally:
        scope.journal.engine.dispose()


def test_v33_t31_host_rejects_untrusted_workspace(tmp_path, monkeypatch):
    from scripts.mission_worker_host import prepare

    root = tmp_path / "host"
    with pytest.raises(ValueError, match="T31_WORKSPACE_REQUIRED"):
        prepare(root)
    with monkeypatch.context() as mp:
        mp.setenv("AQS_PROFILE", "INVALID")
        with pytest.raises(ValueError, match="LAB_OFFLINE_REQUIRED"):
            prepare(root, initialize=True)
    assert not root.exists()
    root.mkdir()
    sentinel = root / "unrelated"
    sentinel.write_bytes(b"preserve")
    with pytest.raises(ValueError, match="WORKSPACE_NOT_EMPTY"):
        prepare(root, initialize=True)
    assert list(root.iterdir()) == [sentinel] and sentinel.read_bytes() == b"preserve"


def test_v33_t31_cli_bounded_release_then_manual_resume(tmp_path, monkeypatch, capsys):
    from scripts.mission_worker_host import prepare, stop_workspace
    from scripts.run_task_loop import main

    root = tmp_path / "bounded"

    def call(action, *args):
        monkeypatch.setattr(sys, "argv", _cmd(root, action, *args)[2:])
        main()
        return json.loads(capsys.readouterr().out)

    call("init", "--projects", "2")
    idle = call("serve", "--ticks", "3", "--interval-seconds", "0.01")
    assert idle["ticks"] == 3 and idle["executed"] == 0
    for report in (idle, call("serve", "--ticks", "1")):
        assert set(report["projects"]) == {"alpha", "beta"}
        assert all(p["state"] == "PAUSED" for p in report["projects"].values())
    call("resume", "--mission-id", "alpha")
    status = call("status")["projects"]
    assert status["alpha"]["state"] == "WAITING" and status["beta"]["state"] == "PAUSED"
    call("stop", "--mission-id", "alpha")
    status = call("status")["projects"]
    assert status["alpha"]["state"] == "STOPPED" and status["beta"]["state"] == "PAUSED"
    assert _ledger(root) == (0, 0, 0)
    assert call("stop")["control"] == "STOPPING"
    _, entries = prepare(root)
    scope = entries[0][1]
    try:
        stopped = scope.control.snapshot()
        assert stopped.status == "STOPPING"
        # A broken source must not prevent the independent stop or reset the stop round.
        source = next(scope.root.glob("*.csv"))
        source.rename(source.with_suffix(".unavailable"))
        assert stop_workspace(root) == "STOPPING"
        assert scope.control.snapshot() == stopped
    finally:
        scope.journal.engine.dispose()


def test_v33_t31_process_idle_wakeup_and_stop(tmp_path):
    root = tmp_path / "worker"
    initial = _run(root, "init")["alpha"]
    assert initial["state"] == "WAITING" and initial["rounds"] == initial["requests"] == 0
    out = tmp_path / "output"
    err = tmp_path / "error"
    with out.open("wb") as stdout, err.open("wb") as stderr:
        process = subprocess.Popen(
            _cmd(root, "serve", "--ticks", "0", "--interval-seconds", "0.1"),
            stdout=stdout,
            stderr=stderr,
        )
        try:
            # The supervising process signals a worker that is already waiting.
            deadline = time.monotonic() + 45
            while b"\n" not in out.read_bytes() and time.monotonic() < deadline:
                assert process.poll() is None, err.read_bytes()
                time.sleep(0.05)
            assert json.loads(out.read_bytes())["first"]["executed"] is False
            assert _ledger(root) == (0, 0, 0)
            _run(root, "signal", "--mission-id", "alpha", "--version", "1")
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                status = _run(root, "status")["alpha"]
                if status["rounds"] == 1:
                    break
                assert process.poll() is None, err.read_bytes()
            assert status["rounds"] == 1 and status["requests"] > 0
            assert status["state"] == "WAITING"
            counts = _ledger(root)
            assert counts[0] > 0 and counts[1:] == (status["requests"], 1)
            _run(root, "signal", "--mission-id", "alpha", "--version", "1")
            after = _run(root, "status")["alpha"]
            assert (after["rounds"], after["requests"]) == (1, status["requests"])
            assert _ledger(root) == counts
            assert _run(root, "stop")["alpha"]["state"] == "STOPPED"
            assert process.wait(timeout=30) == 0, err.read_bytes()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
    report = json.loads(out.read_bytes().splitlines()[-1])
    assert report["ticks"] >= 3 and report["executed"] == 1
    assert report["projects"]["alpha"]["state"] == "STOPPED"
    assert report["projects"]["alpha"]["rounds"] == 1
    assert _ledger(root) == counts
    print("offline process", report, counts)
