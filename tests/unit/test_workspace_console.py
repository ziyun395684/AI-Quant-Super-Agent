"""Account workspaces over the actual local app. All identities and data are temporary."""

import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from poc.dashboard.workspace_console import create_workspace, initialize_workspace

URL = "http://127.0.0.1:17866"
ROOT = "/api/workspace"
MODELS = "/api/v1/dashboard/model-config"
DRAFT = {
    "title": "趋势研究",
    "code": "return close / previous - 1",
    "factors": "价格动量",
    "parameters": "窗口 10",
    "backtest": "手工回测记录",
    "research": "仅供自己查看的研究历史",
    "memory": "研究经验",
    "returnPct": 18.23,
    "drawdownPct": 6,
    "sharpe": 1.08,
}


def client_for(path):
    return TestClient(
        create_workspace(path), base_url=URL, client=("127.0.0.1", 12345), headers={"Origin": URL}
    )


def action(client, verb, path, token=None, payload=None):
    return client.request(
        verb, path, headers={"Authorization": "Bearer " + token} if token else {}, json=payload
    )


def register(c, username):
    notice = c.get(ROOT + "/notice").json()
    return c.post(
        ROOT + "/register",
        json={
            "username": username,
            "password": secrets.token_hex(15),
            "accepted": True,
            "version": notice["version"],
        },
    ).json()


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    path = tmp_path / "workspaces"
    password = secrets.token_hex(15)
    initialize_workspace(path, "superadmin", password)
    with client_for(path) as c:
        admin = c.post(
            ROOT + "/login", json={"username": "superadmin", "password": password}
        ).json()
        owner = register(c, "owner")
        visitor = register(c, "visitor")
        yield c, admin, owner, visitor, path


def test_registrations_and_revocation(site):
    c, admin, a, _, _ = site
    assert "管理员" in c.get(ROOT + "/notice").json()["notice"]
    assert a["user"]["admin"] is False and admin["user"]["admin"] is True
    form = {
        "username": "temp",
        "password": secrets.token_hex(16),
        "version": c.get(ROOT + "/notice").json()["version"],
        "accepted": True,
    }
    for change in ({"accepted": False}, {"version": "old"}, {"admin": True}):
        assert c.post(ROOT + "/register", json={**form, **change}).status_code in (400, 422)
    for path in (MODELS, ROOT + "/strategies", ROOT + "/admin/accounts"):
        assert c.get(path).status_code == 401
    assert c.get("/api/v1/dashboard/overview").status_code == 404
    assert c.get("/docs").status_code == 404
    assert (
        c.get(ROOT + "/notice", headers={"Origin": "https://unrelated.invalid"}).status_code == 403
    )
    assert action(c, "POST", ROOT + "/logout", a["token"], {}).status_code == 200
    assert action(c, "GET", ROOT + "/me", a["token"]).status_code == 401


def test_cross_account_read_only_and_history(site):
    c, z, a, b, path = site
    sa, sb, sz = a["token"], b["token"], z["token"]
    url = ROOT + "/strategies"
    assert action(c, "POST", url, sa, {**DRAFT, "ownerId": b["user"]["id"]}).status_code == 400
    row = action(c, "POST", url, sa, DRAFT).json()
    sid = row["strategy"]["id"]
    detail = url + "/" + sid
    assert row["strategy"]["ownerId"] == a["user"]["id"]
    assert action(c, "GET", url, sb).json() == {"items": []}
    assert action(c, "GET", detail, sb).status_code == 404
    for op in ("accounts", "audit", "strategies"):
        assert action(c, "GET", ROOT + "/admin/" + op, sa).status_code == 403
    edit = {**DRAFT, "code": "close / prior - 1", "expectedVersion": 1}
    for token in (sz, sb):
        assert action(c, "POST", detail + "/versions", token, edit).status_code == 404

    def save(_):
        return action(c, "POST", detail + "/versions", sa, edit).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, range(2))) == [200, 409]
    assert action(c, "GET", ROOT + "/admin/strategies", sz).json()["items"][0]["version"] == 2
    d = action(c, "GET", detail, sz).json()
    assert [v["code"] for v in d["versions"]] == [edit["code"], DRAFT["code"]]
    for k, v in DRAFT.items():
        assert d["versions"][1][k] == v
    rows = action(c, "GET", ROOT + "/admin/accounts", sz).json()["items"]
    assert {r["username"]: r["versions"] for r in rows} == {
        "owner": 2,
        "visitor": 0,
        "superadmin": 0,
    }
    audit = action(c, "GET", ROOT + "/admin/audit", sz).json()["items"]
    assert any(r["actor"] == "superadmin" and sid in r["target"] for r in audit)
    assert DRAFT["code"] not in str(audit)
    assert action(c, "GET", detail, sz).headers["cache-control"] == "no-store"
    with closing(sqlite3.connect(path / "library.sqlite3")) as db:
        db.execute(
            "CREATE TRIGGER deny BEFORE INSERT ON access_audit BEGIN SELECT RAISE(ABORT,'audit unavailable'); END"
        )
    failed = action(c, "GET", detail, sz)
    assert failed.status_code == 503 and DRAFT["memory"] not in failed.text


def test_byok_per_user_and_admin_projection(site):
    c, z, a, b, path = site
    key = "synthetic-" + secrets.token_hex(24)
    settings = {
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "enabled": True,
        "api_key": key,
    }
    route = MODELS + "/A02"
    owner = a["token"]
    assert action(c, "PUT", route, owner, {**settings, "actor": "other"}).status_code == 400
    response = action(c, "PUT", route, owner, settings)
    assert response.status_code == 200 and key not in response.text
    assert response.json()["apiKeyConfigured"] and response.json()["apiKeyHint"] is None
    assert action(c, "PUT", route, b["token"], {**settings, "api_key": None}).status_code == 400
    target = ROOT + "/admin/accounts/" + a["user"]["id"] + "/models"
    assert action(c, "GET", target, b["token"]).status_code == 403
    assert action(c, "PUT", target, z["token"], settings).status_code == 405
    snapshot = action(c, "GET", target, z["token"])
    assert (
        key not in snapshot.text
        and key not in action(c, "GET", ROOT + "/admin/audit", z["token"]).text
    )
    assert not any(
        row["apiKeyConfigured"] for row in action(c, "GET", MODELS, b["token"]).json()["agents"]
    )
    agent = next(r for r in snapshot.json()["agents"] if r["agentId"] == "A02")
    assert agent["apiKeyConfigured"] and agent["apiKeyHint"] is None
    assert (
        action(c, "POST", route + "/test", owner, {"mode": "OFFLINE", "revision": 2}).status_code
        == 409
    )
    probe = action(c, "POST", route + "/test", owner, {"mode": "OFFLINE", "revision": 1})
    assert probe.json()["ok"] and probe.json()["modelSource"] == "TEST_TRANSPORT"
    assert key not in probe.text
    assert all(key.encode() not in f.read_bytes() for f in path.rglob("*") if f.is_file())
    assert not action(
        c,
        "PUT",
        route,
        owner,
        {**settings, "enabled": False, "api_key": None, "clear_api_key": True},
    ).json()["apiKeyConfigured"]


def test_input_validation_and_nonexecution(site):
    c, _, a, _, path = site
    url = ROOT + "/strategies"
    for change in [
        {"sharpe": True},
        {"drawdownPct": -1},
        {"code": ""},
        {"title": "x" * 97},
        {"source": "SYNTHETIC"},
    ]:
        assert action(c, "POST", url, a["token"], {**DRAFT, **change}).status_code == 400
    payload = {**DRAFT, "code": "raise RuntimeError('untrusted text')"}
    assert (
        action(c, "POST", url, a["token"], payload).json()["versions"][0]["code"] == payload["code"]
    )
    assert action(c, "POST", url, a["token"], {**DRAFT, "code": "!" * 600000}).status_code == 413
    with pytest.raises(ValueError):
        initialize_workspace(path, "other", secrets.token_hex(16))
