"""Exercise the fixed Windows workspace precheck using only fresh synthetic registrations."""

import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from poc.dashboard import workspace_console as console
from poc.dashboard.model_config_service import build_model_config_service
from poc.security import model_secret_store as store
from poc.security.workspace_vault import WorkspaceVault
from scripts import t12_workspace_precheck as check

pytestmark = pytest.mark.skipif(os.name != "nt", reason="native Windows workspace")
CLI = [sys.executable, "-I", "-B", "scripts/t12_workspace_precheck.py", "--root"]


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    root = tmp_path / "w#"
    account = console.prepare_workspace(root)
    console.activate_workspace(root, secrets.token_urlsafe(24))
    uid = account["id"]
    home = root / "owners" / uid
    home.mkdir()
    master = store.LocalModelSecretStore(root / ".secrets")
    vault = WorkspaceVault(home / ".secrets", uid, master)
    service = build_model_config_service(home / "models.sqlite3", secrets=vault)
    key = "synthetic-" + secrets.token_hex(18)
    service.update_role(
        "A02",
        provider="deepseek",
        model="deepseek-flash",
        base_url="https://api.deepseek.com",
        timeout_seconds=30,
        max_tokens=1024,
        enabled=True,
        api_key=key,
    )
    return root, home, key


def _snapshot(root):
    return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*")}


def test_only_metadata_and_no_execution(site, monkeypatch):
    root, home, key = site
    before = _snapshot(root)
    reads = set()
    connect = sqlite3.connect

    def observe(action, table, column, *_):
        if action == sqlite3.SQLITE_READ:
            reads.add((table, column))
        return sqlite3.SQLITE_OK

    def readonly(database, **kwargs):
        assert kwargs["uri"] and "?mode=ro" in database
        db = connect(database, **kwargs)
        db.set_authorizer(observe)
        return db

    def deny(*args, **kwargs):
        pytest.fail("unexpected I/O")

    original = Path.open

    def sqlite_header(path, mode, *, buffering):
        assert path in (root / "accounts.sqlite3", home / "models.sqlite3")
        assert mode == "rb" and buffering == 0
        return original(path, mode, buffering=buffering)

    monkeypatch.setattr(sqlite3, "connect", readonly)
    monkeypatch.setattr(Path, "open", sqlite_header)
    monkeypatch.setattr(store.LocalModelSecretStore, "get", deny)
    monkeypatch.setattr(WorkspaceVault, "get", deny)
    monkeypatch.setattr(store, "_dpapi_call", deny)
    monkeypatch.setattr(socket, "socket", deny)
    result = check.workspace_precheck(root)
    assert result["reasons"] == []
    assert result["configuration"] == "MATCH"
    assert result["master_present"] and result["version_record"] and result["key_present"]
    assert result["state"] == "WAIT_EXT" and result["real"] == "NOT_RUN"
    assert result["authorized"] is False and result["fee_limit_minor"] == 0
    assert all(result[k] == "UNVERIFIED" for k in ("key_validity", "model_identity", "pricing"))
    binding = check.workspace_binding(root)
    assert binding["model"] == "deepseek-flash" and binding["revision"] == 1
    assert binding["timeout_seconds"] == 30 and binding["max_output_tokens"] == 256
    assert binding["owner_digest"] == sha256(home.name.encode("ascii")).hexdigest()
    assert binding["owner_digest"] not in json.dumps(result)
    assert set(binding) == {
        "owner_digest",
        "provider",
        "model",
        "base_url",
        "revision",
        "key_generation",
        "timeout_seconds",
        "max_output_tokens",
    }
    assert len(binding["key_generation"]) == 64
    assert binding["key_generation"] not in json.dumps(result)
    assert all(s not in json.dumps([result, binding]) for s in [key, home.name, root.name])
    assert reads and not any(
        table in {"workspace_session", "workspace_failure"}
        or column in {"verifier", "salt", "permit", "api_key_hint", "updated_by"}
        for table, column in reads
    )
    assert before == _snapshot(root)


def test_cli_never_echoes_data_or_bad_arguments(site):
    root, home, key = site
    for args, expected in [
        ([root], 0),
        ([root, "--account", home.name], 2),
        ([root, "--root", root], 2),
        ([str(root / "missing")], 2),
    ]:
        run = subprocess.run([*CLI, *args], text=True, capture_output=True, timeout=10, check=False)
        assert run.returncode == expected
        assert all(s not in run.stdout + run.stderr for s in [home.name, key, root.name])
        if not expected:
            assert json.loads(run.stdout) == check.workspace_precheck(root)
    assert not (root / "missing").exists()


@pytest.mark.parametrize(
    "problem",
    [
        "master",
        "missing",
        "version",
        "generation",
        "alias",
        "deadline",
        "wrong-owner",
        "two-admins",
        "pending",
        "hardlink",
        "ambiguous-role",
        "db-type",
        "sidecar",
        "wal-db",
        "profile",
    ],
)
def test_reject_untrusted_or_incomplete_snapshot(site, problem, monkeypatch):
    root, home, key = site
    secret = home / ".secrets" / "role-model-A02.secret"
    account_sql = {
        "wrong-owner": "UPDATE workspace_account SET username='other'",
        "two-admins": (
            "DROP INDEX one_admin; INSERT INTO workspace_account VALUES("
            "'00000000000000000000000000000000','other',1,zeroblob(16),zeroblob(32),NULL,NULL)"
        ),
        "pending": "INSERT INTO workspace_activation SELECT id,zeroblob(10) FROM workspace_account",
        "db-type": "PRAGMA application_id=0",
    }
    role_sql = {
        "version": "DELETE FROM role_model_key_versions",
        "alias": "UPDATE role_model_configs SET model='deepseek-v4-flash'",
        "deadline": "UPDATE role_model_configs SET timeout_seconds=31",
        "ambiguous-role": (
            "ALTER TABLE role_model_configs RENAME TO previous;"
            "CREATE TABLE role_model_configs AS SELECT * FROM previous;"
            "INSERT INTO role_model_configs SELECT * FROM previous"
        ),
    }
    if problem in account_sql:
        with closing(sqlite3.connect(root / "accounts.sqlite3")) as db, db:
            db.executescript(account_sql[problem])
    elif problem in role_sql:
        with closing(sqlite3.connect(home / "models.sqlite3")) as db, db:
            db.executescript(role_sql[problem])
    elif problem == "master":
        (root / ".secrets" / "accounts-v1.secret").rename(root / "synthetic-vault")
    elif problem == "missing":
        secret.rename(home / "synthetic-key")
    elif problem == "generation":
        os.utime(secret, ns=(1000000000000000, 1000000000000000))
    elif problem == "hardlink":
        (root / "duplicate").hardlink_to(secret)
    elif problem == "sidecar":
        (root / "accounts.sqlite3-wal").touch()
    elif problem == "wal-db":
        with closing(sqlite3.connect(home / "models.sqlite3")) as db:
            assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    elif problem == "profile":
        monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    before = _snapshot(root)
    result = check.workspace_precheck(root)
    assert result["configuration"] == "BLOCKED" and result["reasons"]
    assert result["authorized"] is False and result["real"] == "NOT_RUN"
    assert check.workspace_binding(root) is None
    assert all(s not in json.dumps(result) for s in [key, home.name, root.name])
    assert before == _snapshot(root)


def test_reject_remote_or_ambiguous_before_io(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("unexpected filesystem lookup")

    monkeypatch.setattr(Path, "lstat", deny)
    monkeypatch.setattr(Path, "resolve", deny)
    for path in (r"\\invalid\offline", "relative", "D:/x/../y", "D:/tmp:stream"):
        assert check.workspace_binding(path) is None
