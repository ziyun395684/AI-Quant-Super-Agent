"""T21 §6.5. Local synthetic stock registrations and accounting."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from threading import Barrier

import pytest

from poc.research import synthetic_experiment_register as register


def digest(text):
    return sha256(text.encode()).hexdigest()


def plan(month=1, **changes):
    def window(start, end):
        return [f"2024-{month:02}-{day:02}" for day in (start, end)]

    return {
        "family_id": digest("LAB_OFFLINE/STOCK/1d/close-momentum"),
        "trial_limit": 3,
        "compute_limit": 9,
        "schema": "v1",
        "data_digest": digest("prices"),
        "market": "STOCK",
        "symbol": "SIM",
        "frequency": "1d",
        "regime": "test",
        "feature": "momentum",
        "cutoff": window(1, 28)[1],
        "calendar_digest": digest("calendar"),
        "search_bps": [5, 10, 15],
        "holding": 1,
        "embargo": 1,
        "benchmark": "cash",
        "cost_bps": 1,
        "risk": "local",
        "primary": "net",
        "stop": "limit",
        "purpose": "OUTER",
        "engine": "engine",
        "folds": [{"train": window(1, 7), "validation": window(10, 17), "outer": window(20, 25)}],
    } | changes


@pytest.fixture
def db(tmp_path):
    return register.TrialLedger(tmp_path / "trials.sqlite")


def test_v33_t21_atomic_limits_across_missions(db):
    def reserve(args):
        protocol, version = args
        gate.wait(timeout=5)
        try:
            return db.begin(protocol, stage="FIT", version=version)
        except ValueError as exc:
            assert "limit" in str(exc)
            return None

    # Both plans fit at freeze. Two charges leave just one statistical trial.
    left, right = [db.freeze(mission=str(i), manifest=plan(i)) for i in (1, 2)]
    for pid in (left, right):
        first = db.begin(pid, stage="FIT", version=digest("first"))
        db.finish(first, evidence={"score": 1})
    gate = Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(reserve, [(left, digest("a")), (right, digest("b"))]))
    assert results.count(None) == 1
    assert db.export(left)["family_statistical_trials"] == 3
    assert db.export(right)["family_compute_runs"] == 3
    with pytest.raises(ValueError, match="limit"):
        db.freeze(mission="third", manifest=plan(3))


def test_v33_t21_restarts_failures_repair_subfold_and_reconciliation(db, tmp_path):
    protocol = db.freeze(mission="first", manifest=plan(compute_limit=5, search_bps=[5, 10]))

    def run(stage, version, parent=None, state="COMPLETED"):
        a = db.begin(protocol, stage=stage, version=digest(version), parent=parent)
        db.finish(a, state=state, evidence={"reason": state})
        return a

    fit = run("FIT", "a", state="FAILED")
    with pytest.raises(ValueError):
        run("FIT", "a")
    repair = run("REPAIR", "a", fit)
    run("SUBFOLD", "a", repair)
    run("DIAGNOSTIC", "a", repair, state="CANCELLED")
    run("REGENERATE", "b", repair, state="REJECTED")
    copy = register.TrialLedger(tmp_path / "trials.sqlite")
    with pytest.raises(ValueError, match="limit"):
        run("FIT", "c")
    report = copy.export(protocol)
    assert (report["statistical_trials"], report["compute_runs"]) == (2, 5)
    rows = report["attempts"]
    assert [r["parent"] for r in rows] == [None, fit, repair, repair, repair]
    assert [r["state"] for r in rows] == [
        "FAILED",
        "COMPLETED",
        "COMPLETED",
        "CANCELLED",
        "REJECTED",
    ]
    copy.reconcile(protocol, list(reversed(rows)))
    for bad in (
        rows[:-1],
        rows + [rows[0]],
        rows[1:] + [rows[1]],
        [rows[0] | {"state": "COMPLETED"}, *rows[1:]],
        [rows[0] | {"statistical_trials": True}, *rows[1:]],
        [*rows, rows[0] | {"attempt_id": "extra"}],
    ):
        with pytest.raises(ValueError):
            copy.reconcile(protocol, bad)
    with pytest.raises(ValueError):
        copy.finish(fit, evidence={"reason": "different"})
    assert copy.export(protocol) == report


def test_v33_t21_sealed_lineage_exposure_and_chronology(db):
    manifest = plan()
    pid = db.freeze(mission="first", manifest=manifest)
    early = db.freeze(mission="early", manifest=plan(2))
    window = tuple(manifest["folds"][0]["outer"])
    version = digest("version")

    def begin(stage, parent=None, **overrides):
        kwargs = {"stage": stage, "parent": parent, "version": version}
        return db.begin(pid, **(kwargs | overrides))

    parent = None
    for stage in ("FIT", "VALIDATE", "SEAL"):
        with pytest.raises(ValueError):
            begin("OUTER", parent, window=window)
        attempt = begin(stage, parent)
        if stage == "SEAL":
            with pytest.raises(ValueError):
                begin("OUTER", attempt, window=window)
            with pytest.raises(ValueError):
                db.finish(attempt, evidence={"window": list(reversed(window))})
        db.finish(attempt, evidence={"window": list(window)})
        parent = attempt
    with pytest.raises(ValueError):
        begin("OUTER", parent, window=window, version=digest("modified"))
    with pytest.raises(ValueError):
        begin("OUTER", parent, window=(window[0], "2024-01-26"))
    outer = begin("OUTER", parent, window=window)
    with pytest.raises(ValueError):
        begin("OUTER", parent, window=window)
    db.finish(outer, state="FAILED", evidence={"reason": "interrupted"})
    with pytest.raises(ValueError):
        begin("OUTER", parent, window=window)
    with pytest.raises(ValueError):
        begin("FIT", version=digest("changed"))
    assert db.export(pid)["compute_runs"] == 3
    db.begin(early, stage="FIT", version=digest("new"))
    with pytest.raises(ValueError):
        db.freeze(mission="other", manifest=plan(1, symbol="RENAMED"))


def test_v33_t21_freeze_reserves_closed_intervals_and_immutable_manifest(db):
    manifest = plan()
    pid = db.freeze(mission="first", manifest=manifest)
    assert db.freeze(mission="first", manifest=manifest) == pid
    manifest["folds"][0]["outer"][1] = "2024-01-26"
    assert db.export(pid)["manifest"] == plan()
    with pytest.raises(ValueError):
        db.freeze(mission="second", manifest=manifest)
    invalid = plan(2)
    invalid["folds"][0]["outer"][0] = invalid["folds"][0]["validation"][1]
    for bad in (invalid, plan(2, purpose="G6"), plan(2, trial_limit=True), plan(2, primary="")):
        with pytest.raises(ValueError):
            db.freeze(mission="new", manifest=bad)


@pytest.mark.parametrize(
    "changes",
    [
        {"trial_limit": 2},
        {"compute_limit": 5},
        {"folds": plan()["folds"] + plan(2)["folds"], "trial_limit": 5, "compute_limit": 12},
        {"folds": plan()["folds"] + plan(2)["folds"], "trial_limit": 6, "compute_limit": 11},
    ],
)
def test_v33_t21_freeze_checks_whole_plan_before_reserving(db, changes):
    with pytest.raises(ValueError, match="limit"):
        db.freeze(mission="short", manifest=plan(**changes))
    # The refusal cannot occupy any dates or pin a failed budget.
    db.freeze(mission="usable", manifest=plan())


@pytest.mark.parametrize(
    "column", ["statistical_trials=0", "compute_runs=-1", "version='changed'", "fold=1"]
)
def test_v33_t21_corrupted_charges_cannot_be_reused(db, tmp_path, column):
    pid = db.freeze(mission="first", manifest=plan())
    db.begin(pid, stage="FIT", version=digest("a"))
    with closing(sqlite3.connect(tmp_path / "trials.sqlite")) as conn, conn:
        conn.execute("UPDATE trial_attempts SET " + column)
    with pytest.raises(ValueError):
        db.begin(pid, stage="FIT", version=digest("b"))


def test_v33_t21_manifest_corruption_fails_before_first_attempt(db, tmp_path):
    pid = db.freeze(mission="first", manifest=plan())
    with closing(sqlite3.connect(tmp_path / "trials.sqlite")) as conn, conn:
        conn.execute("UPDATE trial_protocols SET mission='retargeted'")
    with pytest.raises(ValueError, match="digest"):
        db.begin(pid, stage="FIT", version=digest("b"))


def test_v33_t21_exposure_blocks_retroactive_search_and_stale_frozen_plan(db):
    previous = db.freeze(mission="month2", manifest=plan(2, trial_limit=9))
    pid = db.freeze(mission="month3", manifest=plan(3, trial_limit=9))
    window = tuple(plan(3)["folds"][0]["outer"])
    parent = None
    for stage in ("FIT", "VALIDATE", "SEAL", "OUTER"):
        parent = db.begin(
            pid,
            stage=stage,
            version=digest("a"),
            parent=parent,
            window=window if stage == "OUTER" else None,
        )
        db.finish(parent, evidence={"window": list(window)})
    with pytest.raises(ValueError, match="past"):
        db.freeze(mission="month1", manifest=plan(1, trial_limit=9))
    with pytest.raises(ValueError, match="past"):
        db.begin(previous, stage="FIT", version=digest("b"))
    assert db.export(previous)["attempts"] == []


def test_v33_t21_legacy_outer_protocol_lacks_reliable_session_basis(db, tmp_path):
    import json

    from poc.backtest.outer_study import _plan
    from poc.research.trial_ledger import _identity

    from .test_v33_walk_forward import study

    _, manifest = _plan(study())
    old = dict(manifest, schema="LAB_OUTER_1")
    old.pop("session_basis", None)
    pid = _identity("old", old)
    with closing(sqlite3.connect(tmp_path / "trials.sqlite")) as conn, conn:
        conn.execute("INSERT INTO trial_protocols VALUES (?,?,?)", (pid, "old", json.dumps(old)))
    _, later = _plan(study(shift=100))
    with pytest.raises(ValueError):
        db.freeze(mission="next", manifest=later)
    with closing(sqlite3.connect(tmp_path / "trials.sqlite")) as conn:
        assert conn.execute("SELECT protocol_id FROM trial_protocols").fetchall() == [(pid,)]
        assert conn.execute("SELECT COUNT(*) FROM trial_attempts").fetchone() == (0,)


def test_v33_t21_host_market_session_basis_and_ranges_are_bound(db):
    from dataclasses import replace
    from datetime import timedelta, timezone

    from poc.backtest.outer_study import _plan

    from .test_v33_walk_forward import study

    raw = study()
    other = tuple(d.astimezone(timezone(-timedelta(hours=10))) for d in raw.days)
    _, local = _plan(raw)
    _, converted = _plan(replace(raw, days=other, calendar=other, visible_at=other))
    for key in ("ranges", "folds", "calendar_digest", "cutoff"):
        assert local[key] == converted[key]
    for change in (
        {"session_basis": "UNKNOWN"},
        {"ranges": {}},
        {"ranges": {"development": local["folds"][0]["train"]}},
        {"ranges": local["ranges"] | {"g6": local["ranges"]["development"]}},
    ):
        with pytest.raises(ValueError):
            db.freeze(mission="invalid", manifest=local | change)
    delayed = tuple(d + timedelta(hours=1) for d in raw.days)
    with pytest.raises(ValueError):
        _plan(replace(raw, days=delayed, calendar=delayed, visible_at=delayed))
    assert not db.protocol_ids()
