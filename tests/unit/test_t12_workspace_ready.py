"""Only ephemeral Windows activation and synthetic account model registrations."""

import os
import secrets
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from poc.dashboard import workspace_console as console
from poc.security import model_secret_store as store
from poc.security.workspace_accounts import AccountError, Accounts
from poc.security.workspace_vault import WorkspaceVault
from scripts import run_workspace_console as cli

from . import test_workspace_console as workspace

site = workspace.site
URL = workspace.ROOT + "/flash-preflight"
WIN = pytest.mark.skipif(os.name != "nt", reason="actual current-user DPAPI required")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")


@WIN
def test_prepare_preserves_site_and_one_time_activation(tmp_path):
    path = tmp_path / "accounts"
    argv = [sys.executable, "-I", "-B", "scripts/run_workspace_console.py", "--root", str(path)]
    prepared = subprocess.run(
        [*argv, "prepare-admin"], capture_output=True, timeout=20, check=False
    )
    assert prepared.returncode == 0 and not prepared.stderr
    assert len(prepared.stdout) < 240
    with pytest.raises(ValueError):
        console.prepare_workspace(path)
    accounts = Accounts(path / "accounts.sqlite3")
    (admin,) = accounts.list_users()
    assert admin["username"] == "superadmin" and admin["admin"] is True
    with pytest.raises(AccountError):
        accounts.login("superadmin", "superadmin-123456")
    with workspace.client_for(path) as client:
        assert workspace.register(client, "member")["user"]["admin"] is False
        assert "superadmin" not in client.get(workspace.ROOT + "/notice").text
        assert client.post(workspace.ROOT + "/activate-admin", json={}).status_code == 404
    denied = subprocess.run(
        [*argv, "activate-admin"], input=b"ignored", capture_output=True, timeout=20, check=False
    )
    assert denied.returncode == 2
    with closing(sqlite3.connect(path / "accounts.sqlite3")) as db:
        permit = db.execute("SELECT permit FROM workspace_activation").fetchone()[0]
        assert admin["id"].encode() not in permit
    password = secrets.token_urlsafe(32)
    with pytest.raises(AccountError):
        console.activate_workspace(path, "short")
    assert console.activate_workspace(path, password) == admin
    assert accounts.login("superadmin", password)["user"] == admin
    with closing(sqlite3.connect(path / "accounts.sqlite3")) as db, db:
        assert not db.execute("SELECT * FROM workspace_activation").fetchall()
        db.execute("INSERT INTO workspace_activation VALUES(?,?)", (admin["id"], permit))
    with pytest.raises(AccountError):
        console.activate_workspace(path, secrets.token_urlsafe(24))
    assert accounts.login("superadmin", password)["user"] == admin


@WIN
def test_activation_cli_requires_confirmed_hidden_input(tmp_path, monkeypatch, capsys):
    root = tmp_path / "site"
    admin = console.prepare_workspace(root)
    password = secrets.token_urlsafe(32)
    monkeypatch.setattr(sys, "argv", ["workspace", "--root", str(root), "activate-admin"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    replies = iter([password, secrets.token_urlsafe(24), password, password])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: next(replies))
    with pytest.raises(SystemExit) as failure:
        cli.main()
    assert failure.value.code == 2
    cli.main()
    out, err = capsys.readouterr()
    assert "已激活" in out and "两次输入不一致" in err and password not in out + err
    assert Accounts(root / "accounts.sqlite3").login("superadmin", password)["user"] == admin


@WIN
def test_activation_os_binding_corruption_and_race(tmp_path, monkeypatch):
    root = tmp_path / "site"
    console.prepare_workspace(root)
    password = secrets.token_urlsafe(32)
    with monkeypatch.context() as ctx:

        def reject(*args, **kwargs):
            raise store.SecretStoreError("synthetic DPAPI denial")

        ctx.setattr(store, "_dpapi_call", reject)
        with pytest.raises(AccountError):
            console.activate_workspace(root, password)
    with closing(sqlite3.connect(root / "accounts.sqlite3")) as db, db:
        permit = db.execute("SELECT permit FROM workspace_activation").fetchone()[0]
        db.execute("UPDATE workspace_activation SET permit=?", (b"invalid",))
    with pytest.raises(AccountError):
        console.activate_workspace(root, password)
    with closing(sqlite3.connect(root / "accounts.sqlite3")) as db, db:
        db.execute("UPDATE workspace_activation SET permit=?", (permit,))

    def worker(_):
        try:
            console.activate_workspace(root, password)
        except AccountError:
            return False
        return True

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(worker, [1, 2])) == 1


def test_no_manual_reset_or_plaintext_fallback(tmp_path, monkeypatch):
    root = tmp_path / "accounts"
    password = secrets.token_urlsafe(24)
    console.initialize_workspace(root, "superadmin", password)
    with pytest.raises(AccountError):
        console.activate_workspace(root, secrets.token_urlsafe(24))
    assert Accounts(root / "accounts.sqlite3").login("superadmin", password)["user"]["admin"]
    monkeypatch.setattr(store, "_dpapi_available", lambda: False)
    with pytest.raises(AccountError):
        console.prepare_workspace(tmp_path / "unavailable")
    assert not (tmp_path / "unavailable").exists()


def _settings():
    return {
        "provider": "deepseek",
        "model": "deepseek-flash",
        "base_url": "https://api.deepseek.com",
        "timeout_seconds": 30,
        "enabled": True,
        "api_key": "synthetic-" + secrets.token_hex(18),
    }


def test_flash_preflight_is_own_read_only_and_discloses_no_key(site, monkeypatch):
    c, admin, a, b, root = site
    owner = a["token"]
    assert c.get(URL).status_code == 401
    assert workspace.action(c, "GET", URL, owner).json()["configuration"] == "NOT_FOUND"
    folder = root / "owners" / a["user"]["id"]
    assert not folder.exists()
    draft = workspace.action(c, "GET", workspace.MODELS, owner).json()["agents"]
    role = next(row for row in draft if row["agentId"] == "A02")
    assert role["model"] == "deepseek-flash" and role["baseUrl"] == "https://api.deepseek.com"
    assert role["timeoutSeconds"] == 30 and not role["configured"] and not role["enabled"]
    settings = _settings()
    assert workspace.action(c, "PUT", workspace.MODELS + "/A02", owner, settings).status_code == 200
    for token in (admin["token"], b["token"]):
        assert workspace.action(c, "GET", URL, token).json()["configuration"] == "NOT_FOUND"
        assert (
            workspace.action(c, "GET", URL + "?account_id=" + a["user"]["id"], token).status_code
            == 400
        )
    assert workspace.action(c, "POST", URL, owner, {}).status_code == 405

    def forbidden(*args, **kwargs):
        raise AssertionError("no secret reads or network")

    monkeypatch.setattr(WorkspaceVault, "get", forbidden)
    monkeypatch.setattr(store.LocalModelSecretStore, "get", forbidden)
    monkeypatch.setattr(console, "check_offline", forbidden)
    response = workspace.action(c, "GET", URL, owner)
    report = response.json()
    assert report["configuration"] == "MATCH" and report["revision"] == 1
    assert report["version_record"] and report["key_validity"] == "UNVERIFIED"
    assert report["state"] == "WAIT_EXT" and report["real"] == "NOT_RUN"
    assert report["authorized"] is False and report["fee_limit_minor"] == 0
    assert all(
        s not in response.text for s in [settings["api_key"], str(root), "apiKeyHint", "route"]
    )


@pytest.mark.parametrize(
    "fault", ["binding", "generation", "model", "alternate", "timeout", "disabled", "base"]
)
def test_flash_preflight_rejects_incomplete_or_mismatched_plan(site, fault):
    c, _, a, _, root = site
    settings = _settings()
    if fault == "timeout":
        settings["timeout_seconds"] = 31
    if fault == "model":
        settings["model"] = "deepseek-chat"
    if fault == "alternate":
        settings["model"] = "deepseek-v4-flash"
    if fault == "disabled":
        settings["enabled"] = False
    if fault == "base":
        settings["base_url"] = "https://unregistered.invalid"
    assert (
        workspace.action(c, "PUT", workspace.MODELS + "/A02", a["token"], settings).status_code
        == 200
    )
    folder = root / "owners" / a["user"]["id"]
    if fault == "binding":
        with closing(sqlite3.connect(folder / "models.sqlite3")) as db, db:
            db.execute("DELETE FROM role_model_key_versions")
    if fault == "generation":
        key = folder / ".secrets" / "role-model-A02.secret"
        key.touch()
    result = workspace.action(c, "GET", URL, a["token"])
    assert result.json()["configuration"] == "BLOCKED" and result.json()["reasons"]
    if fault == "alternate":
        assert result.json()["reasons"] == ["MODEL"]
    assert "unregistered.invalid" not in result.text
