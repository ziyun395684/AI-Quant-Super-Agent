"""Local, isolated mission integration. Never supply a real model or cloud credential."""

import json
import re
import subprocess
import sys
import threading
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from poc.dashboard.tenant_missions import TenantMissions

PATH = "/api/v1/research/missions"
ORIGIN = "http://127.0.0.1:8788"


def tenant(path, uid):
    root = path / uid / "research"
    root.mkdir(parents=True, exist_ok=True)
    return TenantMissions(root, uid)


def client(host):
    return TestClient(
        host.app, base_url=ORIGIN, headers={"origin": ORIGIN}, client=("127.0.0.1", 50110)
    )


def new(c, mode="AUTONOMOUS", rid=None):
    body = {"mode": mode, "requestId": rid or str(uuid4())}
    r = c.post(PATH, json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def act(c, m, action, **extra):
    return c.post(
        f"{PATH}/{m['id']}/actions",
        json={"action": action, "mode": m["mode"], "version": m["version"], **extra},
    )


def wait(host, condition):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        detail = host.latest()
        if condition(detail):
            return detail
        time.sleep(0.15)
    pytest.fail(str(detail["state"]) + " / " + str(detail["reason"]))


def test_owner_bound_registry_and_chat(tmp_path):
    a, b = tenant(tmp_path, "a" * 32), tenant(tmp_path, "b" * 32)
    try:
        with client(a) as ca, client(b) as cb:
            assert not a.latest() and not a.active_root() and not a.ids()
            assert ca.get("/openapi.json").status_code == 404
            assert ca.get(PATH).json() == {"missions": []}
            req = str(uuid4())
            for bad in [
                {"requestId": req, "mode": "GUIDED", "owner": "b" * 32},
                {"requestId": "../unsafe", "mode": "GUIDED"},
                {"requestId": req, "mode": "REAL"},
            ]:
                assert ca.post(PATH, json=bad).status_code == 422
            aid = new(ca, "GUIDED", req)
            assert aid == new(ca, "GUIDED", req)
            assert ca.post(PATH, json={"mode": "AUTONOMOUS", "requestId": req}).status_code == 409
            assert (
                ca.post(PATH, json={"mode": "APPROVAL", "requestId": str(uuid4())}).status_code
                == 409
            )
            bid = new(cb, "GUIDED", req)
            assert aid != bid
            assert cb.get(f"{PATH}/{aid}").status_code == 404
            assert ca.get(f"{PATH}/{bid}").status_code == 404
            m = a.latest()
            assert aid == m["id"] and m["operator"] and m["mode"] == "GUIDED"
            assert act(ca, m, "START", direction="foreign").status_code == 409
            assert act(cb, {**m, "id": bid}, "PAUSE").status_code == 409
            assert act(ca, m, "PAUSE", owner="other").status_code == 422
            assert a.command("群聊文本") is None
            assert aid in a.command("查询研究进度")
            assert "面板" in a.command("启动研究")
            code = re.search(r"确认研究 ([0-9a-f]{12})", a.command("暂停研究"))[0]
            assert b.command(code) and b.latest()["state"] == "WAITING"
            assert a.command(code) and a.latest()["state"] == "PAUSED"
            assert act(ca, m, "START", direction=m["direction"]).status_code == 409
            assert "失效" in a.command(code)
            code = re.search(r"确认研究 ([0-9a-f]{12})", a.command("恢复研究"))[0]
            assert act(ca, a.latest(), "RESUME").status_code == 200
            assert "失效" in a.command(code)
            with ca.websocket_connect(f"ws://127.0.0.1:8788{PATH}/{aid}/events") as stream:
                assert stream.receive_json()["version"] == a.latest()["version"]
    finally:
        a.close()
        b.close()


def test_background_closure_stop_and_readback(tmp_path):
    uid = "c" * 32
    host = tenant(tmp_path, uid)
    try:
        with client(host) as c:
            mid = new(c)
            m = host.latest()
            assert m["state"] == "WAITING"
            assert act(c, m, "START").status_code == 200
            assert act(c, m, "START").status_code == 409
        saved = wait(host, lambda m: m["state"] == "COMPLETED")
        assert saved["rounds"] == 2 and saved["budget"]["cost"] == 0
        assert saved["run"] == "MOCK" and saved["market"] == "SYNTHETIC"
        assert saved["evidence"][1]["previous"] == saved["evidence"][0]["digest"]
        assert host.archive(mid)["archives"][1]["digest"] == saved["evidence"][1]["digest"]
        assert (host.active_root() / "tasks.db").is_file()
        cli = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "scripts/run_mission_console.py",
                    "--workspace",
                    str(host.active_root()),
                    "status",
                    "--mission",
                    mid,
                ],
                timeout=30,
            )
        )
        for key in ("id", "version", "state", "budget", "evidence", "events"):
            assert cli[key] == saved[key]
    finally:
        host.close()
    opened = tenant(tmp_path, uid)
    try:
        with client(opened) as c:
            assert opened.latest()["version"] == saved["version"]
            gid = new(c, "GUIDED")
            assert gid != mid and list(opened.ids()) == [gid, mid]
            assert c.get(f"{PATH}/{mid}").json()["actions"] == []
            assert act(c, saved, "STOP").status_code == 409
            now = opened.latest()
            assert act(c, now, "STOP").status_code == 200
        result = wait(opened, lambda m: m["control"]["status"] == "STOPPED")
        assert result["state"] == "STOPPED" and not result["control"]["pending"]
    finally:
        opened.close()


def test_explicit_approval_is_per_window(tmp_path):
    host = tenant(tmp_path, "d" * 32)
    try:
        with client(host) as c:
            new(c, "APPROVAL")
            assert act(c, host.latest(), "START").status_code == 200
            first = host.latest()
            grant = first["proposal"]["id"]
            assert act(c, first, "APPROVE", proposal="guessed").status_code == 409
            assert act(c, first, "APPROVE", proposal=grant).status_code == 200
            second = wait(host, lambda m: m["rounds"] == 1)
            assert second["state"] == "WAITING" and "START" in second["actions"]
            assert act(c, second, "START").status_code == 200
            pending = host.latest()
            assert act(c, pending, "APPROVE", proposal=grant).status_code == 409
            assert act(c, pending, "REJECT", proposal=pending["proposal"]["id"]).status_code == 200
            assert host.latest()["rounds"] == 1 and host.latest()["reason"] == "OPERATOR_REJECTED"
    finally:
        host.close()


def test_optional_two_grants_and_off_thread_receipts(tmp_path):
    uid = "e" * 32
    host = tenant(tmp_path, uid)
    ready = threading.Event()
    result = []

    def settled(mid):
        result.append((mid, host.detail(mid)["rounds"], len(host.archive(mid)["archives"])))
        ready.set()

    host.on_settled = settled
    try:
        with client(host) as c:
            payload = {"mode": "AUTONOMOUS", "requestId": str(uuid4())}
            for invalid in [3, 0, False, 4.0, "4"]:
                assert c.post(PATH, json={**payload, "rounds": invalid}).status_code == 422
            response = c.post(PATH, json={**payload, "rounds": 4})
            assert response.status_code == 200
            mid = response.json()["id"]
            assert c.post(PATH, json=payload).status_code == 409
            assert host.latest()["budget"]["roundLimit"] == 4
            confirm = re.search(r"确认研究 ([0-9a-f]{12})", host.command("启动研究"))[0]
            assert "受理" in host.command(confirm)
            assert "失效" in host.command(confirm)
            assert ready.wait(60) and result == [(mid, 2, 2)]
            ready.clear()
            assert "START" in host.latest()["actions"]
            assert act(c, host.latest(), "START").status_code == 200
            assert ready.wait(60) and result[-1] == (mid, 4, 4)
            assert host.latest()["state"] == "COMPLETED"
    finally:
        host.close()


def test_owner_and_offline_directory_guards(tmp_path, monkeypatch):
    uid = "a" * 32
    with pytest.raises(ValueError):
        TenantMissions(tmp_path / uid / "research", "b" * 32)
    with pytest.raises(ValueError):
        TenantMissions(tmp_path / uid / "archive", uid)
    monkeypatch.setenv("LAB_OFFLINE", "0")
    with pytest.raises(ValueError):
        tenant(tmp_path, uid)


def test_release_never_restarts_an_interrupted_grant(tmp_path):
    from scripts.run_mission_console import _open

    console = _open(tmp_path / "worker", "operator", initialize=True)
    worker = console.worker
    try:
        before = console.detail("alpha")
        console.apply("alpha", action="START", version=before["version"], mode=before["mode"])
        assert worker.claim() is not None
        worker.release(completed_batch=True)
        after = console.detail("alpha")
        assert (after["state"], after["reason"]) == ("PAUSED", "RESTART_REVIEW")
        assert "RESUME" not in after["actions"] and not after["evidence"]
    finally:
        worker.engine.dispose()
