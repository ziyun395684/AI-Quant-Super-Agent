"""Supervised, synthetic Windows MissionWorker observation. Never opens a user workspace."""

from __future__ import annotations

import ctypes
import json
import multiprocessing
import os
import re
import shutil
import sys
import time
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LEASE = 30
INTERVAL = 10


def require(value, message):
    if not value:
        raise ValueError(message)


def validate_idle(rows):
    """Require continuous real elapsed and wall time, unchanged work and bounded CPU."""
    require(len(rows) >= 2, "missing observations")
    for clock in ("elapsed", "utc"):
        require(rows[-1][clock] - rows[0][clock] >= 1800, "short observation")
    first = rows[0]
    for row in rows:
        require(row["cost"] == row["queue"] == 0, "idle activity")
        require(all(row[k] == first[k] for k in ("calls", "tasks", "archives")), "idle writes")
    for a, b in pairwise(rows):
        for clock in ("utc", "elapsed"):
            require(9 <= b[clock] - a[clock] <= 20, "clock or cadence")
        require(0 <= b["cpu"] - a["cpu"] < 1, "idle CPU")


def resources(root):
    # PROCESS_MEMORY_COUNTERS uses two DWORDs followed by eight SIZE_T values.
    counters = (ctypes.c_size_t * 9)()
    size = ctypes.sizeof(counters)
    counters[0] = size
    kernel = ctypes.windll.kernel32
    require(ctypes.sizeof(ctypes.c_void_p) == 8, "64-bit Windows required")
    require(
        ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(counters), size
        ),
        "working set unavailable",
    )
    memory = (ctypes.c_uint64 * 8)()
    memory[0] = 64
    require(kernel.GlobalMemoryStatusEx(ctypes.byref(memory)), "memory unavailable")
    return {
        "rss": counters[2],
        "peak_rss": counters[1],
        "available_kib": memory[2] // 1024,
        "cpu": time.process_time(),
        "disk_free": shutil.disk_usage(root).free,
        "disk_bytes": sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
    }


def append(file, **row):
    with file.open("a", encoding="ascii") as out:
        print(
            json.dumps(dict(utc=time.time(), elapsed=time.monotonic(), pid=os.getpid(), **row)),
            file=out,
        )
        out.flush()
        os.fsync(out.fileno())


def pressure(root):
    # Native Windows only. Do not start WSL or a Docker daemon for sampling.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMemoryResourceNotification.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateMemoryResourceNotification(0))
    require(handle.value, "low-memory signal unavailable")
    low = ctypes.c_int()
    try:
        require(
            kernel.QueryMemoryResourceNotification(handle, ctypes.byref(low)),
            "unreadable memory signal",
        )
    finally:
        kernel.CloseHandle(handle)
    status = resources(root)
    return {
        "available_kib": status["available_kib"],
        "disk_free": status["disk_free"],
        "low": bool(low.value),
    }


def admit(root, purpose, *, clock=time.monotonic, sleep=time.sleep):
    """Hold new work, never reconciliation or STOP. No resource reclamation."""
    deadline = clock() + 60
    while True:
        reading = pressure(root)
        # Native synthetic processes only. Reserve 512 MiB of system headroom
        # (over 4 times the observed process pair) and 256 MiB in the workspace.
        blocked = (
            reading["low"] or reading["available_kib"] < 524288 or reading["disk_free"] < 2**28
        )
        remaining = deadline - clock()
        expired = remaining <= 0
        action = "timeout" if expired else "pause" if blocked else "admit"
        append(root / "admission.jsonl", action=action, purpose=purpose, **reading)
        if expired:
            raise TimeoutError("native resource hold exhausted")
        if not blocked:
            return
        sleep(min(5, remaining))


def worker_process(path, release, initialize):
    require(release.wait(20), "worker not registered")
    from poc.scheduler.mission_worker import MissionWorker, WorkerPolicy
    from scripts.mission_worker_host import prepare, stop_workspace

    root = path / "workspace"
    service, projects = prepare(root, initialize=initialize, wall_seconds=3600)
    worker = MissionWorker(service, projects, lease_seconds=LEASE)
    mid = "alpha"

    def note(action, **details):
        doc = worker.status(mid)
        with worker.engine.connect() as db:

            def count(table):
                return db.exec_driver_sql(f"SELECT COUNT(*) FROM {table}").scalar_one()

            calls, cost = db.exec_driver_sql(
                "SELECT COUNT(*),COALESCE(SUM(cost_minor),0) FROM aqs_v33_role_calls"
            ).one()
            tasks = count("aqs_synthetic_task_journal")
            archives = count("aqs_lab_archives")
        append(
            path / "timeline.jsonl",
            action=action,
            generation=worker.epoch,
            state=doc["state"],
            reason=doc["reason"],
            rounds=doc["rounds"],
            queue=int(doc["pending"] is not None),
            calls=calls,
            cost=cost,
            tasks=tasks,
            archives=archives,
            **details,
            **resources(root),
        )
        require((calls, cost, archives) == (5, 0, 1), "unexpected accounting")
        return doc

    if initialize:
        admit(path, "register-mission")
        worker.register(mid, WorkerPolicy(approved_until=int(time.time()) + 3600))
        require(worker.signal(mid, 1), "wakeup not created")
        require(not worker.signal(mid, 1), "duplicate delivered")
        start = time.monotonic()
        admit(path, "claim")
        ticket = worker.claim()
        require(ticket is not None, "missing lease")
        worker.dispatch(ticket)
        note("archive_before_ack", round_seconds=time.monotonic() - start)
        os._exit(74)  # Only this registered child. Skip commit and release deliberately.

    try:
        require(not worker.tick()["executed"], "automatic recovery")
        require(note("restart")["state"] == "PAUSED", "restart review missing")
        time.sleep(INTERVAL)
        require(not worker.tick()["executed"], "paused dispatch")
        require(note("paused")["state"] == "PAUSED", "pause not preserved")
        worker.resume(mid)
        doc = note("explicit_resume")
        require((doc["rounds"], doc["state"]) == (1, "WAITING"), "confirmation failed")
        require(not worker.signal(mid, 1), "message replay accepted")
        start = time.monotonic()
        while True:
            require(not worker.tick()["executed"], "idle dispatch")
            require(note("idle")["state"] == "WAITING", "worker not waiting")
            if time.monotonic() - start >= 1802:
                break
            time.sleep(INTERVAL)
        stop_workspace(root)
        require(not worker.tick()["executed"], "execution after STOP")
        require(note("stop")["state"] == "STOPPED", "stop not confirmed")
    finally:
        worker.release()
        worker.engine.dispose()


def observe(name):
    from scripts.mission_worker_host import _workspace

    require(
        os.environ.get("AQS_PROFILE") == "LAB_OFFLINE"
        and os.environ.get("LAB_OFFLINE") == "1"
        and not os.environ.get("AQS_V33_LAB_HOST"),
        "offline only",
    )
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,55}", name), "new local run required")
    path = _workspace(ROOT / "artifacts" / "v33" / "T32" / name / "observation")
    path.mkdir(parents=True, exist_ok=False)
    record = path / "processes.jsonl"
    ctx = multiprocessing.get_context("spawn")
    for init, expected in ((True, 74), (False, 0)):
        admit(path, "start" if init else "reopen")
        release = ctx.Event()
        proc = ctx.Process(target=worker_process, args=(path, release, init))
        proc.start()
        try:
            append(record, action="register", worker=proc.pid, **resources(path))
            release.set()
            proc.join(180 if init else 1960)
            require(proc.exitcode == expected, "unexpected child exit")
        finally:
            if proc.is_alive():
                proc.terminate()
                proc.join(15)
            append(record, action="exit", worker=proc.pid, exit=proc.exitcode, **resources(path))
            proc.close()
        if init:
            time.sleep(LEASE + 1)
    events = [json.loads(s) for s in (path / "timeline.jsonl").read_text().splitlines()]
    idle = [row for row in events if row["action"] == "idle"]
    validate_idle(idle)
    print(
        json.dumps(
            {
                "samples": len(idle),
                "idle_seconds": idle[-1]["elapsed"] - idle[0]["elapsed"],
                "total_seconds": events[-1]["elapsed"] - events[0]["elapsed"],
                "peak_rss": max(r["peak_rss"] for r in events),
            }
        )
    )


if __name__ == "__main__":
    observe(*sys.argv[1:])
