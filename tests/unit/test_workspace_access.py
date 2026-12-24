"""Session-owned installation and spending limits. Only synthetic local accounts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from poc.dashboard.workspace_library import Library
from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.usage import UsageEvent, example

from . import test_workspace_console as api

site = api.site
URL = api.ROOT + "/model-access"
KEY = "synthetic-only-test-credential"


def status(c, a):
    response = api.action(c, "GET", URL, a["token"])
    assert response.status_code == 200
    return response.json()


def save(c, a, current, key="", limit=500, **extra):
    return api.action(
        c,
        "POST",
        URL,
        a["token"],
        {
            "key": key,
            "monthFen": limit,
            "version": current["version"],
            "revision": current["revision"],
            **extra,
        },
    )


def test_owner_and_no_browser_authority(site):
    c, admin, a, b, _ = site
    assert c.get(URL).status_code == 401
    state = status(c, a)
    assert state["monthFen"] == 0 and not state["hasKey"]
    assert save(c, a, state).status_code == 400
    for invalid in (-1, True, 1.23, "100", 10**18):
        assert save(c, a, state, KEY, invalid).status_code == 400
    for extra in ({"account_id": b["user"]["id"]}, {"route": "other"}, {"authorized": True}):
        assert save(c, admin, state, KEY, **extra).status_code == 400
    assert api.action(c, "GET", URL + "?user=someone", a["token"]).status_code == 400
    r = save(c, a, state, KEY)
    assert r.status_code == 200 and KEY not in r.text and r.json()["authorized"] is False
    assert save(c, a, state, KEY).status_code == 409
    mine = status(c, a)
    assert mine["hasKey"] and mine["monthFen"] == 500 and mine["state"] == "FAILED"
    assert not status(c, b)["hasKey"] and not status(c, admin)["hasKey"]
    assert save(c, a, mine, limit=0).json()["state"] == "PAUSED"
    assert status(c, a)["hasKey"]
    assert api.action(c, "POST", api.ROOT + "/logout", a["token"], {}).status_code == 200
    assert save(c, a, mine, KEY).status_code == 401


def prepare(c, a, path):
    from poc.dashboard.model_access import Access

    service = Access(path, Library(path / "library.sqlite3"))
    state = status(c, a)
    assert save(c, a, state, KEY, 100).status_code == 200
    return service


def ready(service, a):
    user = a["user"]
    jobs = []

    def worker(root, job):
        assert root == service.root and user["id"] == job["owner"]
        assert KEY not in str(job) and "token" not in job
        jobs.append(job)
        return True

    service.run = worker
    return jobs


def test_same_role_and_changed_role(site):
    c, _, a, _, path = site
    service = prepare(c, a, path)
    old = status(c, a)
    jobs = ready(service, a)
    result = service.save(
        a["user"],
        {"key": "", "monthFen": 120, "revision": old["revision"], "version": old["version"]},
    )
    service.work(result[1])
    st = status(c, a)
    assert len(jobs) == 1 and st["state"] == "INSTALLED" and st["revision"] == old["revision"]
    assert save(c, a, st, limit=110).json()["state"] == "INSTALLED"
    api.action(
        c,
        "PUT",
        api.MODELS + "/A02",
        a["token"],
        {
            "provider": "deepseek",
            "model": "deepseek-flash",
            "base_url": "https://api.deepseek.com",
            "clear_api_key": True,
            "enabled": False,
        },
    ).raise_for_status()
    assert status(c, a)["state"] == "STALE"
    assert save(c, a, st).status_code == 409
    assert save(c, a, status(c, a), limit=0).json()["state"] == "PAUSED"


def test_stale_background_completion_and_replay(site):
    c, _, a, b, path = site
    service = prepare(c, a, path)
    old = status(c, a)
    _, job = service.save(
        a["user"],
        {"key": "", "monthFen": 120, "revision": old["revision"], "version": old["version"]},
    )

    def interrupt(*_):
        assert save(c, a, status(c, a), limit=0).status_code == 200
        return True

    service.run = interrupt
    service.work(job)
    service.run = lambda *_: pytest.fail("replayed")
    service.work(job)
    assert status(c, a)["state"] == "PAUSED"
    assert status(c, b)["monthFen"] == 0


def test_existing_advanced_key_and_rotation(site):
    from poc.dashboard.model_access import Access

    c, _, a, b, path = site
    settings = {
        "provider": "deepseek",
        "model": "deepseek-flash",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": KEY,
        "enabled": True,
        "max_tokens": 256,
        "timeout_seconds": 30,
    }
    api.action(c, "PUT", api.MODELS + "/A02", a["token"], settings).raise_for_status()
    s = Access(path, Library(path / "library.sqlite3"))
    jobs = ready(s, a)
    a0 = status(c, a)
    assert a0["hasKey"] and a0["monthFen"] == 0

    def change(st, key):
        return s.save(
            a["user"],
            {"key": key, "monthFen": 250, "revision": st["revision"], "version": st["version"]},
        )

    a1, first = change(a0, "")
    assert a1["revision"] == a0["revision"]
    s.work(first)
    a2 = status(c, a)
    assert a2["state"] == "INSTALLED"
    a3, second = change(a2, KEY + "-2")
    assert second["origin"] != first["origin"] and second["binding"] is None
    assert a3["revision"] == a2["revision"] + 1
    with pytest.raises(CallRejected):
        s.reserve(a["user"]["id"], first["origin"], uuid4().hex, 1)
    assert save(c, a, a3, KEY).status_code == 409
    s.work(second)
    assert len(jobs) == 2
    assert status(c, a)["state"] == "INSTALLED" and not status(c, b)["hasKey"]


def test_unknown_provider_is_not_repointed(site):
    c, _, a, _, _ = site
    settings = {
        "provider": "deepseek",
        "model": "some-other-model",
        "base_url": "https://api.deepseek.com",
        "api_key": KEY,
        "enabled": True,
    }
    api.action(c, "PUT", api.MODELS + "/A02", a["token"], settings).raise_for_status()
    st = status(c, a)
    assert not st["compatible"]
    assert save(c, a, st, KEY + "-2").status_code == 409
    assert status(c, a) == st


def test_monthly_limit_persists_and_unknown_blocks(site):
    c, _, a, _, path = site
    service = prepare(c, a, path)
    old = status(c, a)
    ready(service, a)
    _, job = service.save(
        a["user"],
        {"key": "", "monthFen": 2, "revision": old["revision"], "version": old["version"]},
    )
    service.work(job)
    owner = a["user"]["id"]
    service.library.record_usage(example(owner))
    assert status(c, a)["remainingFen"] == 2

    def attempt(run):
        try:
            service.reserve(owner, job["origin"], run, 2)
            return run
        except CallRejected:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        wins = list(filter(None, pool.map(attempt, [uuid4().hex, uuid4().hex])))
    assert len(wins) == 1 and status(c, a)["remainingFen"] == 0
    day = datetime.now(UTC).date().isoformat()
    price = FlashRates("synthetic", 2, 100, 200)
    service.library.record_usage(
        UsageEvent(
            wins[0],
            owner,
            day,
            "CONTROLLED_HOST",
            "deepseek-flash",
            "A02",
            "test",
            price,
            10,
            1,
            0,
            10,
        )
    )
    st = status(c, a)
    assert st["remainingFen"] == 1 and not attempt(wins[0])
    assert save(c, a, st, limit=3).json()["remainingFen"] == 2
    service.library.record_usage(
        UsageEvent(
            uuid4().hex,
            owner,
            day,
            "CONTROLLED_HOST",
            "deepseek-flash",
            "A02",
            "test",
            price,
            None,
            None,
            None,
            None,
        )
    )
    assert status(c, a)["remainingFen"] is None and not attempt(uuid4().hex)
