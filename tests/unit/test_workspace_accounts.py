"""Authenticated workspace identities. All stores and credentials are synthetic and temporary."""

import re
import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from poc.security import workspace_accounts as wa


@pytest.fixture
def credentials():
    return secrets.token_urlsafe(24)


@pytest.fixture
def accounts(tmp_path):
    return wa.Accounts(tmp_path / "accounts.sqlite3")


@pytest.fixture
def initialized(accounts, credentials):
    accounts.create_admin("operator", credentials)
    return accounts


def test_workspace_admin_is_bootstrapped_once_and_not_self_assigned(accounts, credentials):
    assert not accounts.list_users()
    with pytest.raises(wa.AccountError) as exc:
        accounts.register("operator", credentials, True, wa.NOTICE_VERSION)
    assert exc.value.status == 409
    admin = accounts.create_admin("operator", credentials)
    assert admin["admin"] is True
    assert accounts.login("operator", credentials)["user"] == admin
    with pytest.raises(wa.AccountError) as exc:
        accounts.create_admin("another", credentials)
    assert exc.value.status == 409
    assert accounts.list_users() == [admin]


def test_workspace_notice_is_mandatory_versioned_and_persisted(initialized, credentials, tmp_path):
    for field in ("超级管理员", "策略", "记忆", "模型", "用量", "API Key", "审计"):
        assert field in wa.NOTICE
    for accepted, version in ((False, wa.NOTICE_VERSION), (1, wa.NOTICE_VERSION), (True, "old")):
        with pytest.raises(wa.AccountError) as exc:
            initialized.register("alice", credentials, accepted, version)
        assert exc.value.status == 400
    result = initialized.register("alice", credentials, True, wa.NOTICE_VERSION)
    assert set(result) == {"user", "token"}
    user = result["user"]
    assert user["admin"] is False and user["username"] == "alice"
    assert set(user) == {"id", "username", "admin"} and re.fullmatch("[0-9a-f]{32}", user["id"])
    assert initialized.get_user(user["id"]) == user
    assert initialized.resolve(result["token"]) == user
    with closing(sqlite3.connect(tmp_path / "accounts.sqlite3")) as db:
        row = db.execute(
            "SELECT notice_version, accepted_at FROM workspace_account WHERE id=?", (user["id"],)
        ).fetchone()
    assert row[0] == wa.NOTICE_VERSION and row[1] > 0
    with pytest.raises(wa.AccountError) as exc:
        initialized.get_user("f" * 32)
    assert exc.value.status == 404


def test_workspace_separate_credentials_and_restart(initialized, credentials, tmp_path):
    a = initialized.register("alice", credentials, True, wa.NOTICE_VERSION)
    b = initialized.register("alice_2", credentials, True, wa.NOTICE_VERSION)
    assert a["user"]["id"] != b["user"]["id"] and a["token"] != b["token"]
    db_path = tmp_path / "accounts.sqlite3"
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute(
            "SELECT count(DISTINCT salt),count(DISTINCT verifier) FROM workspace_account"
        ).fetchone() == (3, 3)
        assert (
            db.execute("SELECT count(*) FROM workspace_session WHERE length(digest)=32").fetchone()[
                0
            ]
            == 2
        )
    for value in (a["token"], b["token"], credentials):
        assert value.encode() not in db_path.read_bytes()
    restarted = wa.Accounts(db_path)
    assert restarted.resolve(a["token"]) == a["user"]
    assert restarted.resolve(b["token"]) == b["user"]
    restarted.logout(a["token"])
    for value in (None, True, "", "x" * 43, "token", a["token"]):
        with pytest.raises(wa.AccountError) as exc:
            initialized.resolve(value)
        assert exc.value.status == 401
    assert initialized.resolve(b["token"]) == b["user"]


@pytest.mark.parametrize(
    "bad_name", ("ab", "Alice", "a" * 33, "a.1", "用户甲", "abc\n", "1abc", " admin", 123)
)
def test_workspace_names_are_unambiguous(accounts, credentials, bad_name):
    with pytest.raises(wa.AccountError) as exc:
        accounts.create_admin(bad_name, credentials)
    assert exc.value.status == 400
    assert not accounts.list_users()


@pytest.mark.parametrize(
    "password", ("a" * 11, "b" * 129, " " * 12, "a" * 12 + "\0", None, True, "a" * 12 + "\ud800")
)
def test_workspace_invalid_password_is_never_persisted(accounts, password):
    with pytest.raises(wa.AccountError) as exc:
        accounts.create_admin("operator", password)
    assert exc.value.status == 400
    assert not accounts.list_users()


def test_workspace_session_deadline_is_absolute(initialized, monkeypatch, credentials):
    now = 1800000000
    monkeypatch.setattr(wa, "_now", lambda: now)
    a = initialized.register("alice", credentials, True, wa.NOTICE_VERSION)
    now += 3599
    assert initialized.resolve(a["token"]) == a["user"]
    now += 1
    with pytest.raises(wa.AccountError) as exc:
        initialized.resolve(a["token"])
    assert exc.value.status == 401
    fresh = initialized.login("alice", credentials)
    assert fresh["token"] != a["token"] and fresh["user"] == a["user"]
    now -= 1
    with pytest.raises(wa.AccountError):
        initialized.resolve(fresh["token"])


def test_workspace_login_limit_is_durable_and_per_account(
    initialized, credentials, tmp_path, monkeypatch
):
    now = 1800000000
    monkeypatch.setattr(wa, "_now", lambda: now)
    unknown = "not_a_user"
    wrong = secrets.token_urlsafe(24)
    with pytest.raises(wa.AccountError) as missing:
        initialized.login(unknown, wrong)
    assert missing.value.status == 401 and wrong not in str(missing.value)
    for _ in range(5):
        with pytest.raises(wa.AccountError) as exc:
            initialized.login("operator", wrong)
        assert exc.value.status == 401 and str(exc.value) == str(missing.value)
    restarted = wa.Accounts(tmp_path / "accounts.sqlite3")
    with pytest.raises(wa.AccountError) as exc:
        restarted.login("operator", credentials)
    assert exc.value.status == 429
    other = restarted.register("alice", credentials, True, wa.NOTICE_VERSION)
    assert restarted.resolve(other["token"])["admin"] is False
    now += 60
    assert initialized.login("operator", credentials)["user"]["admin"] is True


@pytest.mark.parametrize("admin", (True, False))
def test_workspace_registration_race_is_atomic(accounts, credentials, tmp_path, admin):
    if not admin:
        accounts.create_admin("operator", credentials)
    wait = Barrier(2, timeout=10)

    def submit(index):
        instance = wa.Accounts(tmp_path / "accounts.sqlite3")
        wait.wait()
        try:
            if admin:
                instance.create_admin("operator" + str(index), credentials)
            else:
                instance.register("alice", credentials, True, wa.NOTICE_VERSION)
        except wa.AccountError as error:
            return error.status
        return 201

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [201, 409]
    users = accounts.list_users()
    assert len(users) == (1 if admin else 2)
    assert sum(user["admin"] for user in users) == 1


def test_workspace_storage_error_refuses_authentication(accounts, tmp_path, credentials):
    new = tmp_path / "moved.sqlite3"
    (tmp_path / "accounts.sqlite3").rename(new)
    with pytest.raises(wa.AccountError) as exc:
        accounts.login("operator", credentials)
    assert exc.value.status == 503 and str(new) not in str(exc.value)
    assert not (tmp_path / "accounts.sqlite3").exists()


def test_workspace_rejects_foreign_store(tmp_path):
    other = tmp_path / "unrelated.sqlite3"
    with closing(sqlite3.connect(other)) as db:
        db.execute("CREATE TABLE unrelated(x)")
    old = other.read_bytes()
    with pytest.raises(wa.AccountError) as exc:
        wa.Accounts(other)
    assert exc.value.status == 503 and old == other.read_bytes()


def test_workspace_session_failure_rolls_back_registration(initialized, credentials, monkeypatch):
    def fail_session(*args, **kwargs):
        raise sqlite3.OperationalError("synthetic storage failure")

    monkeypatch.setattr(wa, "_issue", fail_session)
    with pytest.raises(wa.AccountError) as exc:
        initialized.register("alice", credentials, True, wa.NOTICE_VERSION)
    assert exc.value.status == 503 and "synthetic" not in str(exc.value)
    assert [u["username"] for u in initialized.list_users()] == ["operator"]


def test_workspace_sessions_bounded_per_identity(initialized, credentials, monkeypatch):
    monkeypatch.setattr(wa, "_now", lambda: 1800000000)
    a = initialized.register("alice", credentials, True, wa.NOTICE_VERSION)
    b = initialized.register("bob", credentials, True, wa.NOTICE_VERSION)
    latest = [initialized.login("alice", credentials)["token"] for _ in range(8)]
    with pytest.raises(wa.AccountError) as exc:
        initialized.resolve(a["token"])
    assert exc.value.status == 401
    assert all(initialized.resolve(token) == a["user"] for token in latest)
    assert initialized.resolve(b["token"]) == b["user"]


def test_workspace_invalid_storage_type_is_rejected(initialized, credentials, tmp_path):
    with closing(sqlite3.connect(tmp_path / "accounts.sqlite3")) as db, db:
        db.execute("UPDATE workspace_account SET verifier=?", ("x" * 32,))
    with pytest.raises(wa.AccountError) as exc:
        initialized.login("operator", credentials)
    assert exc.value.status == 503
