"""T35 personal projection. All identities and billing counters are synthetic."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy

import pytest

from poc.dashboard.workspace_library import Library

from .test_workspace_console import ROOT, action, site  # noqa: F401

ENDPOINT = ROOT + "/t35-reports"
OWNER = "a" * 32
OTHER = "b" * 32


def sample():
    def row(n):
        return {
            "round": n,
            "selected": f"C{n:02d}",
            "received": "FIRST" if n == 1 else "LOSS",
            "feedback": "LOSS" if n == 1 else "LEAD",
            "days": 60 + n,
            "fills": n * 2,
            "return_bps": -125 if n == 1 else 245,
            "benchmark_bps": 15 if n == 1 else -50,
            "drawdown_bps": 243 if n == 1 else 137,
            "cost_fen": 2351 * n,
            "weight_bps": 5000 // n,
            "risk": "PASS",
            "audit": "PASS",
            "replay": "MATCHED",
            "protocol": str(n) * 64,
        }

    return {
        "mission": "t35-stock-261225-2331",
        "approval": "a" * 64,
        "status": "STOPPED",
        "rounds": [row(1), row(2)],
        "paused": True,
        "resumed": True,
        "calls": 6,
        "tokens": 21354,
        "estimated_micro_fen": 1234567,
        "qualification": "NOT_RUN",
    }


@pytest.fixture
def lib(tmp_path):
    return Library(tmp_path / "reports.sqlite3")


def snapshot(library):
    with closing(sqlite3.connect(library.database)) as db:
        return list(db.iterdump())


def test_t35_empty_read_does_not_create_anything(lib):
    from poc.dashboard.t35_views import reports

    before = lib.database.read_bytes()
    assert reports(lib, OWNER) == []
    assert lib.database.read_bytes() == before
    assert "t35" not in "".join(snapshot(lib))


def test_t35_publication_immutable_idempotent_and_scoped(lib):
    from poc.dashboard.t35_views import publish, reports

    report = sample()
    before = snapshot(lib)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: publish(lib, OWNER, report), range(2)))
    assert sorted(results) == [False, True]
    assert reports(lib, OWNER) == [report] and not reports(lib, OTHER)
    assert publish(lib, OWNER, dict(reversed(list(report.items())))) is False
    assert all(line in snapshot(lib) for line in before)
    committed = snapshot(lib)
    for owner, payload in [
        (OWNER, dict(report, calls=9)),
        (OWNER, dict(report, approval="c" * 64)),
        (OTHER, report),
    ]:
        with pytest.raises(ValueError):
            publish(lib, owner, payload)
    assert snapshot(lib) == committed
    second = dict(report, approval="d" * 64)
    second["rounds"] = deepcopy(report["rounds"])
    second["rounds"][1].update(feedback="NO_FILL", risk="REJECT", fills=0, cost_fen=0)
    assert publish(lib, OTHER, second)
    assert reports(lib, OWNER) == [report] and reports(lib, OTHER) == [second]


@pytest.mark.parametrize("owner", ["", None, "../", "no-id", 1, "0" * 31])
def test_t35_invalid_owner(lib, owner):
    from poc.dashboard.t35_views import publish, reports

    with pytest.raises(ValueError):
        publish(lib, owner, sample())
    with pytest.raises(ValueError):
        reports(lib, owner)


@pytest.mark.parametrize(
    "change",
    [
        {"mission": "t18"},
        {"approval": "fake"},
        {"status": "RUNNING"},
        {"paused": 1},
        {"resumed": False},
        {"calls": False},
        {"tokens": 0},
        {"estimated_micro_fen": -1},
        {"qualification": "PASS"},
        {"rounds": []},
        {"extra": None},
        {"tokens": 2**53},
    ],
)
def test_t35_invalid_envelope(lib, change):
    from poc.dashboard.t35_views import publish

    with pytest.raises(ValueError):
        publish(lib, OWNER, dict(sample(), **change))
    assert "t35" not in "".join(snapshot(lib))


@pytest.mark.parametrize(
    "change",
    [
        {"round": True},
        {"round": 2},
        {"selected": "C00"},
        {"selected": "real-name"},
        {"received": "LOSS"},
        {"feedback": "FIRST"},
        {"feedback": "LAG"},
        {"days": 0},
        {"fills": -1},
        {"return_bps": 1.25},
        {"benchmark_bps": True},
        {"drawdown_bps": -1},
        {"cost_fen": -1},
        {"weight_bps": 0},
        {"weight_bps": 5001},
        {"risk": "ALLOWED"},
        {"audit": "REJECT"},
        {"replay": "MISMATCH"},
        {"protocol": "z" * 64},
        {"raw": ""},
    ],
)
def test_t35_bad_round_rejected_before_publish(lib, change):
    from poc.dashboard.t35_views import publish

    report = sample()
    report["rounds"][0].update(change)
    with pytest.raises(ValueError):
        publish(lib, OWNER, report)
    assert "t35" not in "".join(snapshot(lib))


def test_t35_missing_or_extra_records(lib):
    from poc.dashboard.t35_views import publish

    report = sample()
    for data in [report["rounds"][:1], report["rounds"] * 2, [None, None]]:
        with pytest.raises(ValueError):
            publish(lib, OWNER, dict(report, rounds=data))
    del report["rounds"][1]["protocol"]
    with pytest.raises(ValueError):
        publish(lib, OWNER, report)


@pytest.mark.parametrize(
    "column,value",
    [
        ("owner", OTHER),
        ("digest", "0" * 64),
        ("payload", json.dumps(dict(sample(), calls=12))),
        ("approval", "c" * 64),
        ("mission", "incorrect"),
        ("payload", "not JSON"),
    ],
)
def test_t35_owner_and_payload_integrity(lib, column, value):
    from poc.dashboard.t35_views import publish, reports

    publish(lib, OWNER, sample())
    with lib.transaction() as db:
        db.execute(f"UPDATE t35_reports SET {column}=?", (value,))
    before = snapshot(lib)
    with pytest.raises(ValueError):
        reports(lib, OTHER if column == "owner" else OWNER)
    with pytest.raises(ValueError):
        publish(lib, OWNER, sample())
    assert before == snapshot(lib)


def test_t35_silent_write_failure_rolls_back(lib):
    from poc.dashboard.t35_views import publish

    publish(lib, OTHER, dict(sample(), approval="0" * 64))
    with lib.transaction() as db:
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON t35_reports BEGIN SELECT RAISE(IGNORE); END"
        )
    before = snapshot(lib)
    with pytest.raises(ValueError):
        publish(lib, OWNER, sample())
    assert snapshot(lib) == before


def test_t35_authenticated_read_only_api(site):  # noqa: F811
    client, admin, owner, peer, path = site
    token = owner["token"]
    assert client.get(ENDPOINT).status_code == 401
    assert action(client, "GET", ENDPOINT, token).json() == {"items": []}
    from poc.dashboard.t35_views import publish

    library = Library(path / "library.sqlite3")
    publish(library, owner["user"]["id"], sample())
    before = snapshot(library)
    for viewer in (admin, peer):
        assert action(client, "GET", ENDPOINT, viewer["token"]).json() == {"items": []}
        assert (
            action(
                client, "GET", ENDPOINT + "?owner=" + owner["user"]["id"], viewer["token"]
            ).status_code
            == 400
        )
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert action(client, method, ENDPOINT, token, sample()).status_code == 405
    response = action(client, "GET", ENDPOINT, token)
    assert (
        response.json() == {"items": [sample()]} and response.headers["Cache-Control"] == "no-store"
    )
    # The pre-existing strategies routes log accesses, so compare the full DB first.
    assert snapshot(library) == before
    assert action(client, "GET", ROOT + "/strategies", token).json() == {"items": []}
    assert action(client, "GET", ROOT + "/admin/strategies", admin["token"]).json() == {"items": []}
    with library.transaction() as db:
        db.execute("UPDATE t35_reports SET digest='bad'")
    denied = action(client, "GET", ENDPOINT, token)
    assert denied.status_code == 503 and "C01" not in denied.text
    assert action(client, "GET", ROOT + "/strategies", token).status_code == 200
    assert action(client, "POST", ROOT + "/logout", token, {}).status_code == 200
    assert action(client, "GET", ENDPOINT, token).status_code == 401
