"""Actual local workspace orchestration using isolated synthetic inputs only."""

from __future__ import annotations

import secrets
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from poc.dashboard.workspace_console import create_workspace, initialize_workspace
from poc.security.workspace_accounts import AccountError

from .test_workspace_console import DRAFT, MODELS, ROOT, URL, action, register


@pytest.fixture(autouse=True)
def lab(monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")


def local(path, **options):
    return TestClient(
        create_workspace(path, **options),
        base_url=URL,
        client=("127.0.0.1", 17866),
        headers={"Origin": URL},
    )


def test_initialization_error_preserves_unused_directory(tmp_path):
    root = tmp_path / "private"
    with pytest.raises(AccountError):
        initialize_workspace(root, "superadmin", "short")
    assert not root.exists()
    initialize_workspace(root, "superadmin", secrets.token_hex(12))
    assert root.is_dir()


def test_only_offline_and_new_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    with pytest.raises(ValueError):
        initialize_workspace(tmp_path / "unavailable", "superadmin", secrets.token_hex(12))
    assert not list(tmp_path.iterdir())


def test_read_after_restart_and_new_private_vault(tmp_path):
    root = tmp_path / "private"
    password = secrets.token_hex(20)
    initialize_workspace(root, "superadmin", password)
    credentials = {"username": "superadmin", "password": password}
    with local(root) as c:
        token = c.post(ROOT + "/login", json=credentials).json()["token"]
        action(c, "POST", ROOT + "/strategies", token, DRAFT).raise_for_status()
        action(
            c,
            "PUT",
            MODELS + "/A02",
            token,
            {
                "provider": "deepseek",
                "base_url": "https://api.deepseek.com",
                "api_key": "synthetic-" + secrets.token_hex(16),
                "enabled": True,
                "model": "deepseek-flash",
            },
        ).raise_for_status()
        action(c, "POST", ROOT + "/logout", token, {}).raise_for_status()
    with local(root) as c:
        assert action(c, "GET", ROOT + "/me", token).status_code == 401
        token = c.post(ROOT + "/login", json=credentials).json()["token"]
        assert len(action(c, "GET", ROOT + "/strategies", token).json()["items"]) == 1
        role = next(
            r for r in action(c, "GET", MODELS, token).json()["agents"] if r["agentId"] == "A02"
        )
        assert role["apiKeyConfigured"] and role["apiKeyHint"] is None
        action(
            c,
            "PUT",
            MODELS + "/A02",
            token,
            {
                "provider": "deepseek",
                "base_url": "https://api.deepseek.com",
                "clear_api_key": True,
                "enabled": False,
                "model": "deepseek-flash",
            },
        ).raise_for_status()


def test_busy_and_revoked_task_never_delivered(tmp_path):
    entered = threading.Event()
    finish = threading.Event()

    def wait_for_finish():
        entered.set()
        assert finish.wait(timeout=10)
        return {"versions": [DRAFT], "requests": 0, "tokens": 0, "costMinor": 0}

    path = tmp_path / "instance"
    initialize_workspace(path, "superadmin", secrets.token_hex(16))
    with local(path, runner=wait_for_finish) as c, ThreadPoolExecutor(1) as pool:
        a, b = register(c, "first")["token"], register(c, "second")["token"]
        job = pool.submit(action, c, "POST", ROOT + "/synthetic", a, {})
        try:
            assert entered.wait(timeout=5)
            assert action(c, "POST", ROOT + "/synthetic", b, {}).status_code == 409
            action(c, "POST", ROOT + "/logout", a, {}).raise_for_status()
        finally:
            finish.set()
        assert job.result().status_code == 401
        assert action(c, "GET", ROOT + "/strategies", b).json() == {"items": []}


def test_hosted_research_uses_actual_isolated_worker(tmp_path):
    from scripts.run_workspace_console import run_fixture

    path = tmp_path / "private"
    pwd = secrets.token_hex(12)
    initialize_workspace(path, "superadmin", pwd)
    with local(path, runner=run_fixture) as c:
        a = register(c, "first")["token"]
        b = register(c, "second")["token"]
        admin = c.post(ROOT + "/login", json={"username": "superadmin", "password": pwd}).json()[
            "token"
        ]
        report = action(c, "POST", ROOT + "/synthetic", a, {})
        assert report.status_code == 200, report.text
        detail = report.json()
        assert [v["version"] for v in detail["versions"]] == [2, 1]
        assert detail["strategy"]["source"] == "SYNTHETIC"
        assert all("PARAMETERS =" in v["code"] for v in detail["versions"])
        url = ROOT + "/strategies/" + detail["strategy"]["id"]
        assert action(c, "GET", url, b).status_code == 404
        assert action(c, "GET", url, admin).json() == detail
        assert (
            action(c, "POST", url + "/versions", a, {**DRAFT, "expectedVersion": 2}).status_code
            == 409
        )
        items = action(c, "GET", ROOT + "/admin/accounts", admin).json()["items"]
        users = {r["username"]: r for r in items}
        assert users["first"]["requests"] == 8 and users["first"]["costMinor"] == 0
        assert users["second"]["requests"] is None
