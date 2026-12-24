"""Offline preflight, disposable local workspace and no Docker dependency."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from poc.model_gateway.call_gate import CallRejected
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.x02_execution_review import ReviewWindow
from scripts import t12_review as station

from . import test_workspace_access as wa

site = wa.site


@pytest.fixture
def context(site):
    c, _, user, _, root = site
    service = wa.prepare(c, user, root)
    old = wa.status(c, user)
    wa.ready(service, user)
    _, job = service.save(
        user["user"],
        {"key": "", "monthFen": 120, "revision": old["revision"], "version": old["version"]},
    )
    service.work(job)
    now = datetime.now(UTC)
    window = ReviewWindow(
        now - timedelta(seconds=3),
        now + timedelta(hours=5),
        now + timedelta(hours=3),
        500,
        FlashRates("example-only", 2, 100, 400),
    )
    owner = user["user"]["id"]
    return root, owner, station.ws.account_binding(root, owner), window, service


def test_readonly_cost_and_hold(context):
    root, owner, meta, window, service = context
    library = root / "library.sqlite3"
    before = library.stat().st_mtime_ns
    quote = station.budget(root, owner, meta, window)
    assert quote["single_limit_fen"] == 1 and quote["remaining_fen"] == 120
    assert quote["max_micro_fen"] == 307200
    assert library.stat().st_mtime_ns == before
    with pytest.raises(CallRejected):
        station.budget(root, owner, dict(meta, key_generation="0" * 64), window)
    service.reserve(owner, station.origin_digest(meta), "3" * 32, 1)
    with pytest.raises(CallRejected):
        station.budget(root, owner, meta, window)


def test_no_grant_even_when_all_paths_exist(context, monkeypatch):
    root, owner, meta, window, _ = context
    monkeypatch.setattr(station.ui, "local", lambda: (root, owner, meta))
    monkeypatch.setattr(
        station.ui,
        "run",
        lambda action: "BOUND_AND_VERIFIED" if action == "verify" else pytest.fail(),
    )
    monkeypatch.setattr(station, "inventory", lambda uid: dict.fromkeys(station.FIELDS, True))
    result = station.check(window)
    assert result["authorized"] is False and result["real"] == "NOT_RUN"
    assert result["calls_sent"] == result["reserved_fen"] == 0
    assert result["state"] == "WAIT_EXT" and owner not in json.dumps(result)
    assert wa.KEY not in json.dumps(result)
    monkeypatch.setattr(station.ui, "run", lambda action: "SYSTEM_PINNED")
    with pytest.raises(CallRejected):
        station.check(window)


def test_only_read_only_mounts_no_account_or_authority():
    args = station.inspector_args("f" * 32)
    mounts = [args[i + 1] for i, item in enumerate(args) if item == "--mount"]
    assert len(mounts) == 3 and all("readonly" in a for a in mounts)
    assert not any("/data" in a or "/authority" in a for a in mounts)
    assert "--network=none" in args and "--read-only" in args and "--pull=never" in args
    assert "--log-driver=none" in args and "--cap-drop=ALL" in args
    with pytest.raises(CallRejected):
        station.inspector_args("bad,volume")


def test_image_pins_allow_absent_volume_field_only(monkeypatch):
    monkeypatch.setattr(station.ui, "volumes", lambda _: None)
    monkeypatch.setattr(station.ui, "memory", lambda: None)
    owner = "f" * 32

    def docker(*args):
        if args[0] == "image":
            assert args[2] == station.ui.HOST
            assert '(index .Config "Volumes")' in args[-1]
            return station.ui.HOST + " null"
        if args[0] == "volume":
            name = args[-1]
            return json.dumps(
                [
                    {
                        "Name": name,
                        "Driver": "local",
                        "Scope": "local",
                        "Labels": {
                            "org.aqs.t12.deployment": "t12-261224-2224",
                            "org.aqs.t12.purpose": name.split("-")[2],
                        },
                    }
                ]
            )
        if args[0] == "ps":
            return station.ui.PROJECT
        assert list(args) == station.inspector_args(owner)
        return json.dumps({k: k == "enrollment" for k in station.FIELDS})

    monkeypatch.setattr(station.ui, "docker", docker)
    assert station.inventory(owner)["enrollment"]
    monkeypatch.setattr(station.ui, "docker", lambda *_: station.ui.HOST + ' {"/data":{}}')
    with pytest.raises(CallRejected):
        station.inventory(owner)


def test_does_not_echo_errors(monkeypatch, capsys):
    monkeypatch.setattr(
        station, "check", lambda *_: (_ for _ in ()).throw(ValueError("private-test-token"))
    )
    assert (
        station.main(
            [
                "--starts",
                "2026-01-01T00:00:00Z",
                "--deadline",
                "2026-01-01T01:00:00Z",
                "--tariff-end",
                "2026-01-01T07:00:00Z",
                "--ceiling-fen",
                "500",
                "--version",
                "a",
                "--rates",
                "2",
                "100",
                "400",
            ]
        )
        == 2
    )
    output = capsys.readouterr()
    assert "private-test-token" not in str(output) and json.loads(output.out)["authorized"] is False
