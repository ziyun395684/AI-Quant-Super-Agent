"""T34 integration across real account sessions and research services, local fixtures only."""

import secrets
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from poc.dashboard.workspace_console import create_workspace, initialize_workspace

from .test_workspace_console import DRAFT, MODELS, ROOT, URL, action, register

CONSOLE = ROOT + "/console"
CHAT = CONSOLE + "/chat"
DASH = CONSOLE + "/dashboard/"
MISSIONS = CONSOLE + "/research/missions"
MESSAGES = CHAT + "/messages"
SOCKET = CONSOLE + "/ws/events"


@pytest.fixture
def tenant_site(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    path = tmp_path / "tenants"
    password = secrets.token_hex(17)
    initialize_workspace(path, "superadmin", password)
    with TestClient(
        create_workspace(path), base_url=URL, client=("127.0.0.1", 5021), headers={"Origin": URL}
    ) as c:
        admin = c.post(
            ROOT + "/login", json={"username": "superadmin", "password": password}
        ).json()
        yield c, register(c, "first"), register(c, "second"), admin, path


def test_console_requires_active_owner_and_rejects_owner_overrides(tenant_site):
    c, a, b, admin, path = tenant_site
    for url in [MESSAGES, MISSIONS, DASH + "overview", DASH + "model-config/audits"]:
        assert c.get(url).status_code == 401
        assert action(c, "GET", url + "?tenantId=" + b["user"]["id"], a["token"]).status_code == 400
    assert not list((path / "owners").iterdir())
    for url in ["/api/chat/messages", "/api/v1/research/missions", "/api/v1/dashboard/overview"]:
        assert action(c, "GET", url, admin["token"]).status_code == 404
    for user in (a, b, admin):
        response = action(c, "GET", MESSAGES, user["token"])
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert action(
        c, "POST", MESSAGES, a["token"], {"content": "one-only", "owner": b["user"]["id"]}
    ).status_code in (400, 422)
    assert action(c, "POST", MESSAGES, a["token"], {"content": "one-only"}).status_code == 200
    assert "one-only" in action(c, "GET", MESSAGES, a["token"]).text
    for identity in (b, admin):
        for url in [MESSAGES, CHAT + "/search?keyword=one-only", CHAT + "/unread"]:
            response = action(c, "GET", url, identity["token"])
            assert response.status_code == 200 and "one-only" not in response.text
    assert action(c, "POST", ROOT + "/logout", a["token"], {}).status_code == 200
    assert action(c, "GET", MESSAGES, a["token"]).status_code == 401


def connect(c, path):
    return c.websocket_connect(URL.replace("http:", "ws:") + path, headers={"origin": URL})


def test_overview_stays_connected_if_chat_commits_during_handshake(tenant_site, monkeypatch):
    from pathlib import Path

    c, a, _, _, root = tenant_site
    assert action(c, "GET", DASH + "overview", a["token"]).status_code == 200
    journal = root / "owners" / a["user"]["id"] / "research" / "chat.db-journal"
    journal.touch(exist_ok=False)
    original = Path.lstat
    observed = []

    def commit_before_inspection(path, *args, **kwargs):
        if path == journal and not observed:
            observed.append(path)
            journal.unlink()
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", commit_before_inspection)
    with connect(c, DASH + "events") as socket:
        socket.send_json({"token": a["token"]})
        assert socket.receive_json()["type"] == "overview.invalidated"
    assert observed == [journal]
    journal.mkdir()
    with connect(c, DASH + "events") as socket, pytest.raises(WebSocketDisconnect):
        socket.send_json({"token": a["token"]})
        socket.receive_json()


def test_transient_database_failure_sends_no_data_and_allows_new_connection(
    tenant_site, monkeypatch
):
    from poc.dashboard import tenant_console

    c, a, _, _, _ = tenant_site
    original = tenant_console.ConsoleGateway._target
    attempts = []

    def transient(*args):
        if not attempts:
            attempts.append(1)
            raise sqlite3.OperationalError("busy")
        return original(*args)

    monkeypatch.setattr(tenant_console.ConsoleGateway, "_target", transient)
    with connect(c, DASH + "events") as ws, pytest.raises(WebSocketDisconnect) as failure:
        ws.send_json({"token": a["token"]})
        ws.receive_json()
    assert failure.value.code == 1011
    with connect(c, DASH + "events") as ws:
        ws.send_json({"token": a["token"]})
        assert ws.receive_json()["type"] == "overview.invalidated"


def test_two_live_subscriptions_separate_and_logout_closes(tenant_site):
    c, a, b, admin, _ = tenant_site
    with connect(c, SOCKET) as left, connect(c, SOCKET) as right:
        for user, ws in ((a, left), (b, right)):
            ws.send_json({"token": user["token"]})
            assert ws.receive_json()["event_type"] == "chat.room.ready"
        for user, ws, sample in ((a, left, "ONLY-LEFT"), (b, right, "ONLY-RIGHT")):
            assert (
                action(c, "POST", MESSAGES, user["token"], {"content": sample}).status_code == 200
            )
            event = ws.receive_json()
            assert event["event_type"] == "chat.message.posted" and event["aggregate_version"] == 1
        assert "ONLY-LEFT" not in action(c, "GET", MESSAGES, b["token"]).text
        assert action(c, "POST", ROOT + "/logout", a["token"], {}).status_code == 200
        with pytest.raises(WebSocketDisconnect) as error:
            left.receive_json()
        assert error.value.code == 4401
    for packet in [{}, {"token": a["token"]}, {"token": admin["token"], "owner": b["user"]["id"]}]:
        with connect(c, SOCKET) as socket, pytest.raises(WebSocketDisconnect):
            socket.send_json(packet)
            socket.receive_json()


def test_console_centers_and_model_detail(tenant_site):
    c, a, b, admin, _ = tenant_site
    for center in [
        "overview",
        "research",
        "memory",
        "data",
        "assets",
        "audit",
        "replay",
        "resources",
        "safety",
        "evaluation",
    ]:
        r = action(c, "GET", DASH + center, a["token"])
        assert r.status_code == 200 and r.json()["revision"] == 0
    secret = "synthetic-" + secrets.token_hex(20)
    saved = action(
        c,
        "PUT",
        MODELS + "/A02",
        a["token"],
        {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash",
            "enabled": True,
            "api_key": secret,
        },
    )
    assert saved.status_code == 200
    for user, n in [(a, 1), (b, 0), (admin, 0)]:
        r = action(c, "GET", DASH + "model-config/audits?limit=1&offset=0", user["token"])
        assert r.status_code == 200 and r.json()["total"] == n
        assert secret not in r.text
    with connect(c, DASH + "events") as socket:
        socket.send_json({"token": a["token"]})
        assert socket.receive_json()["type"] == "overview.invalidated"
        assert "evaluation" in {socket.receive_json()["center"] for _ in range(9)}


def test_archived_synthetic_centers_are_scoped_and_verified(tenant_site):
    from scripts.run_workspace_console import run_fixture

    _, a, b, _, path = tenant_site
    with TestClient(
        create_workspace(path, runner=run_fixture),
        base_url=URL,
        client=("127.0.0.1", 5021),
        headers={"Origin": URL},
    ) as c:
        response = action(c, "POST", ROOT + "/synthetic", a["token"], {})
        assert response.status_code == 200
        for center, key in (
            ("research", "protocols"),
            ("evaluation", "evaluations"),
            ("data", "snapshots"),
            ("audit", "reviews"),
            ("replay", "accounts"),
            ("assets", "assets"),
        ):
            own = action(c, "GET", DASH + center, a["token"])
            assert own.status_code == 200 and own.json()[key], center
            assert action(c, "GET", DASH + center, b["token"]).json()[key] == []
        ref = CONSOLE + "/research/stock-reference"
        assert len(action(c, "GET", ref, a["token"]).json()["rounds"]) == 2
        assert action(c, "GET", ref, b["token"]).status_code == 404
        with closing(sqlite3.connect(path / "library.sqlite3")) as db, db:
            db.execute("UPDATE research_views SET payload='{}'")
        assert action(c, "GET", DASH + "evaluation", a["token"]).status_code == 503
        assert action(c, "GET", DASH + "evaluation", b["token"]).status_code == 200


def test_run_linkage_and_duplicate_archive(tenant_site):
    from poc.dashboard.workspace_library import Library

    c, a, _, _, path = tenant_site
    library = Library(path / "library.sqlite3")
    views = {
        "protocols": [{"protocolId": "P", "attempts": [{"attemptId": "A"}]}],
        "evaluations": [{"protocolId": "P", "attemptId": "A", "totalReturn": 0.03}],
        "assets": [{"assetId": "S", "reviewId": "R"}],
        "reviews": [{"reviewId": "R"}],
    }
    result = {"views": views, "versions": [DRAFT], "costMinor": 0, "requests": 1, "tokens": 0}
    run = "lab-" + "e" * 32
    initial = library.archive(a["user"], result, run=run)
    assert library.archive(a["user"], result, run=run) == initial

    def center(name, field):
        return action(c, "GET", DASH + name, a["token"]).json()[field][0]

    trial = center("evaluation", "evaluations")
    protocol = center("research", "protocols")
    assert trial["protocolId"] == protocol["protocolId"]
    assert trial["attemptId"] == protocol["attempts"][0]["attemptId"]
    assert center("audit", "reviews")["reviewId"] == center("assets", "assets")["reviewId"]
    for changed in ({"views": {}}, {"requests": 2}, {"versions": [{**DRAFT, "code": "other"}]}):
        with pytest.raises(ValueError):
            library.archive(a["user"], {**result, **changed}, run=run)
    with closing(sqlite3.connect(path / "library.sqlite3")) as db, db:
        db.execute("UPDATE research_views SET run='replaced'")
    with pytest.raises(ValueError):
        library.research_views(a["user"])
