"""T23 local deterministic graph lifecycle, delivery, and crash boundaries."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Barrier

import pytest

from poc.scheduler import task_journal as api
from poc.scheduler.task_state import TransitionDenied


def register(tmp_path, *, approval=1000, mode="CANDIDATE"):
    j = api.GraphJournal(tmp_path / "graph.db")
    j.register("m", mode=mode, now=10, approval_until=approval, binding="a" * 64)
    return j


def handler(name, inputs, prior):
    detail = {"failure": prior is not None}
    if name in ("audit", "replay"):
        detail["source"] = "CONTRACT_FIXTURE"
    return {"status": "PASS", "detail": detail, "ref": "f" * 64}


def test_v33_t23_restart_and_no_duplicate_paths(tmp_path):
    j = register(tmp_path)
    calls = []

    def invoke(name, inputs, prior):
        calls.append(name)
        return handler(name, inputs, prior)

    for _ in range(14):
        j = register(tmp_path)
        final = j.step("m", now=10, handler=invoke)
    assert final["status"] == "COMPLETED" and final["reason"] is None
    assert calls == [
        "pool",
        "scan",
        "select",
        "hypothesis",
        "split",
        "build",
        "evaluate",
        "risk",
        "audit",
        "replay",
        "archive",
        "decide",
    ]
    assert set(final["outputs"]) == set(calls)
    for name in calls:
        node = final["nodes"][name]
        assert node["state"] == "succeeded" and node["fence"]
        assert node["result"] == final["outputs"][name]["digest"]
    with pytest.raises(TransitionDenied):
        register(tmp_path, mode="EXPLORATION")
    with pytest.raises(TransitionDenied):
        register(tmp_path, approval=1001)
    assert j.read("m") == final


@pytest.mark.parametrize("code", ["REJECT", "NO_OP", "MISSING", "CANCELLED", "ERROR", "WAITING"])
def test_v33_t23_failure_archive_once(tmp_path, code):
    j = register(tmp_path)
    calls = []

    def fail(name, inputs, prior):
        calls.append(name)
        if name == "pool":
            return {"status": code, "detail": {"reason": "NO_INPUT"}, "ref": "2" * 64}
        assert name == "archive" and prior == "NO_INPUT"
        return handler(name, inputs, prior)

    for _ in range(4):
        s = j.step("m", now=11, handler=fail)
    assert s["status"] == "FAILED" and s["outcome"] == code
    assert calls == ["pool", "archive"]
    assert s["outputs"]["archive"]["inputs"] == {"pool": s["outputs"]["pool"]["digest"]}
    assert s["outputs"]["pool"]["payload"]["status"] == code
    assert all(n["state"] in ("cancelled", "failed", "succeeded") for n in s["nodes"].values())


def test_v33_t23_two_workers_fence_and_pause(tmp_path):
    j = register(tmp_path)
    gate = Barrier(2, timeout=5)

    def claim(_):
        gate.wait()
        return j.claim("m", now=11)

    with ThreadPoolExecutor(2) as pool:
        leases = [x for x in pool.map(claim, range(2)) if x is not None]
    (old,) = leases
    paused = j.pause("m", now=12)
    assert j.step("m", now=13, handler=handler) == paused
    assert j.resume("m", now=14)["status"] == "RUNNING"
    new = j.claim("m", now=15)
    assert new.generation > old.generation
    for bad in (old, replace(new, worker_id="A00"), replace(new, task_id="other")):
        with pytest.raises(TransitionDenied):
            j.execute("m", bad, now=15, handler=handler)
    assert j.execute("m", new, now=15, handler=handler)["current"] == "scan"
    with pytest.raises(TransitionDenied):
        j.execute("m", new, now=15, handler=handler)


def test_v33_t23_approval_expiry_before_claim_or_dispatch(tmp_path):
    j = register(tmp_path, approval=12)
    old = j.claim("m", now=11)
    calls = []

    def observe(name, inputs, prior):
        calls.append(name)
        return handler(name, inputs, prior)

    with pytest.raises(TransitionDenied):
        j.execute("m", old, now=12, handler=observe)
    for _ in range(3):
        s = j.step("m", now=12, handler=observe)
    assert s["status"] == "FAILED" and s["reason"] == "APPROVAL_EXPIRED"
    assert calls == ["archive"]


def test_v33_t23_lost_worker_no_permanent_wait(tmp_path):
    j = register(tmp_path)
    old = j.claim("m", now=20)
    with pytest.raises(TransitionDenied):
        j.execute("m", old, now=80, handler=handler)
    j = api.GraphJournal(tmp_path / "graph.db")
    for _ in range(3):
        s = j.step("m", now=80, handler=handler)
    assert s["status"] == "FAILED" and s["reason"] == "LEASE_EXPIRED"
    assert set(s["outputs"]) == {"archive"}


@pytest.mark.parametrize("during", [False, True])
def test_v33_t23_stop_blocks_writes_until_reconciliation(tmp_path, during):
    j = register(tmp_path)
    calls = []

    def halt(name, inputs, prior):
        calls.append(name)
        raise api.GraphStopped

    if during:
        stopped = j.step("m", now=11, handler=halt)
    else:
        old = j.claim("m", now=10)
        stopped = j.stop("m", now=11)
        with pytest.raises(TransitionDenied):
            j.execute("m", old, now=11, handler=halt)
    assert stopped["status"] == "STOPPED"
    raw = (tmp_path / "graph.db").read_bytes()
    assert j.step("m", now=13, handler=halt) == stopped
    assert (tmp_path / "graph.db").read_bytes() == raw
    assert len(calls) == int(during)
    assert j.resume("m", now=14)["current"] == "archive"
    s = j.step("m", now=15, handler=handler)
    assert s["status"] == "FAILED" and set(s["outputs"]) == {"archive"}


def test_v33_t23_aggregate_order_and_replay(tmp_path):
    j = register(tmp_path)
    j.step("m", now=10, handler=handler)
    events = j.events("m")
    assert [e["aggregate_version"] for e in events] == list(range(1, len(events) + 1))
    last = events[-1]
    for bad in (
        last | {"event_id": "e" * 64},
        last | {"aggregate_version": 1},
        last | {"aggregate_version": 1000},
    ):
        with pytest.raises(TransitionDenied):
            j.consume("m", bad)
    assert j.consume("m", last) == len(events)
    assert j.consume("m", events[0]) == j.consume("m", last) == 0


def test_v33_t23_outbox_rollback_and_snapshot_integrity(tmp_path):
    j = register(tmp_path)
    prior = j.read("m")
    with closing(sqlite3.connect(tmp_path / "graph.db")) as db, db:
        db.execute(
            "CREATE TRIGGER reject_write BEFORE INSERT ON graph_outbox BEGIN SELECT RAISE(ABORT,'fault'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="fault"):
        j.claim("m", now=10)
    assert j.read("m") == prior
    with closing(sqlite3.connect(tmp_path / "graph.db")) as db, db:
        db.execute("UPDATE graph_runs SET snapshot='{}'")
    with pytest.raises(TransitionDenied):
        j.read("m")


def test_v33_t23_interrupted_execution_must_not_repeat(tmp_path):
    j = register(tmp_path)
    calls = []

    def crash(name, inputs, prior):
        calls.append(name)
        raise SystemExit

    with pytest.raises(SystemExit):
        j.step("m", now=12, handler=crash)
    j = api.GraphJournal(tmp_path / "graph.db")
    for _ in range(3):
        s = j.step("m", now=80, handler=handler)
    assert s["status"] == "FAILED" and calls == ["pool"]
    assert set(s["outputs"]) == {"archive"}


def advance(j, target):
    for _ in range(14):
        if j.read("m")["current"] == target:
            return
        j.step("m", now=11, handler=handler)
    raise AssertionError(target)


@pytest.mark.parametrize("stage", ["pending", "paused", "claimed", "expired", "prior_error"])
def test_v33_t23_expiry_or_stop_before_archive(tmp_path, stage):
    j = register(tmp_path, approval=14, mode="EXPLORATION")
    calls = []
    if stage == "prior_error":
        j.step(
            "m",
            now=11,
            handler=lambda *a: {"status": "REJECT", "ref": "a" * 64, "detail": {"reason": "RISK"}},
        )
    else:
        advance(j, "archive")
    if stage == "claimed":
        old = j.claim("m", now=11)
    if stage == "paused":
        j.pause("m", now=11)
    if stage != "expired":
        j.stop("m", now=12)
        j.resume("m", now=13)
    if stage == "claimed":
        with pytest.raises(TransitionDenied):
            j.execute("m", old, now=14, handler=handler)

    def observe(name, inputs, prior):
        calls.append((name, prior))
        return handler(name, inputs, prior)

    for _ in range(3):
        s = j.step("m", now=14, handler=observe)
    assert s["status"] == "FAILED" and s["outputs"]["archive"]["payload"]["detail"]["failure"]
    assert calls == [("archive", s["reason"])] and s["reason"]


@pytest.mark.parametrize(
    "deadline,delay,reason", [(13, 13, "APPROVAL_EXPIRED"), (1000, 71, "LEASE_EXPIRED")]
)
def test_v33_t23_release_guard(tmp_path, deadline, delay, reason):
    register(tmp_path, approval=deadline)
    clock = [11]
    j = api.GraphJournal(tmp_path / "graph.db", clock=lambda: clock[0])

    def slow(name, inputs, prior):
        clock[0] = delay
        return handler(name, inputs, prior)

    failed = j.step("m", now=11, handler=slow)
    assert failed["reason"] == reason and failed["current"] == "archive"
    assert not failed["outputs"]
    assert j.step("m", now=delay, handler=handler)["status"] == "FAILED"


@pytest.mark.parametrize("stage", ["archive", "decide"])
def test_v33_t23_last_handler_failures_do_not_rearchive(tmp_path, stage):
    j = register(tmp_path, mode="EXPLORATION")
    advance(j, stage)
    calls = []

    def crash(name, inputs, prior):
        calls.append(name)
        raise ArithmeticError

    for _ in range(3):
        s = j.step("m", now=13, handler=crash)
    assert s["status"] == "FAILED" and s["reason"] == "HANDLER_ArithmeticError"
    assert s == j.read("m")
    assert calls == [stage]


@pytest.mark.parametrize(
    "bad", [None, "bad", {"status": "PASS"}, {"status": "PASS", "detail": {"a": 1}, "ref": "NaN"}]
)
def test_v33_t23_forged_or_missing_receipts_fail_closed(tmp_path, bad):
    j = register(tmp_path)
    failed = j.step("m", now=11, handler=lambda *args: bad)
    assert failed["reason"] == "INVALID_HANDOFF"
    assert j.step("m", now=12, handler=handler)["status"] == "FAILED"
    with pytest.raises(TransitionDenied):
        j.consume("m", bad)


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_v33_t23_inflight_control_fences_late_results(tmp_path, action):
    j = register(tmp_path)

    def concurrent(name, inputs, prior):
        other = api.GraphJournal(tmp_path / "graph.db")
        getattr(other, action)("m", now=12)
        return handler(name, inputs, prior)

    state = j.step("m", now=11, handler=concurrent)
    assert state["status"] == ("STOPPED" if action == "stop" else "PAUSED")
    assert not state["outputs"]
    j.resume("m", now=13)
    state = j.step("m", now=14, handler=handler)
    assert state["status"] == "FAILED" and set(state["outputs"]) == {"archive"}
