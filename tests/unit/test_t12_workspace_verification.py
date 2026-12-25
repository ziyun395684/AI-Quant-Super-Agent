"""One authenticated workspace action, no browser credentials in the worker."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from poc.dashboard import workspace_console as app
from poc.model_gateway.call_gate import CallRejected

from . import test_workspace_access as access
from . import test_workspace_console as api

site = api.site
URL = access.URL + "/verify"


def intent(state):
    return {
        "version": state["version"],
        "revision": state["revision"],
        "purpose": "A02_SYNTHETIC",
        "limitFen": 7,
    }


@pytest.fixture
def workspace(site):
    _, _, a, b, path = site
    jobs = []

    def verify(root, ticket):
        from poc.dashboard.workspace_verification import claim

        assert root == path
        grant = claim(root, ticket)
        jobs.append(grant)
        with pytest.raises(CallRejected):
            claim(root, ticket)
        return "UNKNOWN"

    with TestClient(
        app.create_workspace(path, installer=lambda *_: True, verifier=verify),
        base_url=api.URL,
        client=("127.0.0.1", 12345),
        headers={"Origin": api.URL},
    ) as client:
        access.save(client, a, access.status(client, a), access.KEY, 100)
        state = access.status(client, a)
        assert state["state"] == "INSTALLED" and not jobs
        yield client, a, b, state, jobs, path


def test_explicit_logged_in_action_once_only(workspace, monkeypatch):
    c, a, b, state, jobs, _ = workspace
    monkeypatch.setattr("getpass.getpass", lambda *_: pytest.fail("no password prompt"))
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("no terminal approval"))
    body = intent(state)
    with ThreadPoolExecutor(2) as pool:
        r = list(pool.map(lambda _: api.action(c, "POST", URL, a["token"], body), range(2)))
    assert sorted(x.status_code for x in r) == [202, 409]
    assert len(jobs) == 1 and jobs[0]["owner"] == a["user"]["id"]
    assert access.KEY not in str(jobs) and a["token"] not in str(jobs)
    assert api.action(c, "GET", URL, a["token"]).json()["state"] == "UNKNOWN"
    assert api.action(c, "GET", URL, b["token"]).json()["state"] == "IDLE"
    assert api.action(c, "POST", URL, a["token"], body).status_code == 409
    assert len(jobs) == 1


def test_verify_rejects_other_owner_stale_edited_or_signed_out(workspace):
    c, a, b, state, jobs, _ = workspace
    data = intent(state)
    assert c.post(URL, json=data).status_code == 401
    assert api.action(c, "POST", URL, b["token"], data).status_code == 409
    for patch in (
        {"owner": b["user"]["id"]},
        {"url": "alternate"},
        {"key": "no"},
        {"limitFen": 500},
        {"limitFen": 7.0},
        {"version": True},
        {"purpose": "OTHER"},
        {"revision": -1},
    ):
        assert api.action(c, "POST", URL, a["token"], {**data, **patch}).status_code in (400, 409)
    assert api.action(c, "POST", URL + "?owner=x", a["token"], data).status_code == 400
    assert access.save(c, a, state, limit=0).status_code == 200
    assert api.action(c, "POST", URL, a["token"], data).status_code == 409
    assert api.action(c, "POST", api.ROOT + "/logout", a["token"], {}).status_code == 200
    assert api.action(c, "POST", URL, a["token"], data).status_code == 401
    assert jobs == []


def test_default_offline_does_not_dispatch(site):
    c, _, a, _, _ = site
    state = access.status(c, a)
    assert api.action(c, "GET", URL, a["token"]).json()["enabled"] is False
    assert api.action(c, "POST", URL, a["token"], intent(state)).status_code == 403
