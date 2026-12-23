"""T21: causality, attempt provenance, failure visibility and consumed outer samples."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from fractions import Fraction

import pytest

from poc.backtest import local_daily_walk_forward as walk


def study(*, n=90, mission="LAB-01", shift=0):
    days = tuple(datetime(2024, 1, 1, 7, tzinfo=UTC) + timedelta(days=i + shift) for i in range(n))
    pattern = (100, 104, 99, 108, 102, 111, 100, 102, 96, 111, 127, 114, 121, 122, 123, 99, 121)
    return walk.OuterStudy(
        mission=mission,
        symbol="000001",
        calendar=days,
        days=days,
        visible_at=days,
        prices=tuple(pattern[i % len(pattern)] for i in range(n)),
        search_bps=(50, 400, 700),
        train=7,
        validation=6,
        outer=7,
        holding=1,
        embargo=1,
        cost_bps=1,
        trial_limit=36,
        compute_limit=72,
    )


def stores(folder):
    folder.mkdir(parents=True, exist_ok=True)
    return {"ledger_path": folder / "family.sqlite", "execution_path": folder / "records.sqlite"}


def test_v33_t21_three_distinct_refits_and_sealed_scores(tmp_path):
    spec = study()
    paths = stores(tmp_path)
    res = walk.run_outer_study(spec, **paths)
    assert res["status"] == "EVALUATED"
    assert (res["statistical_trials"], res["compute_runs"]) == (9, 18)
    assert len(res["folds"]) == 3 and len(res["attempts"]) == 21
    assert len({fold["fit_digest"] for fold in res["folds"]}) == 3
    for fold in res["folds"]:
        assert len(fold["fits"]) == 3 and len(fold["validation"]) == 2
        winner = max(
            fold["validation"], key=lambda x: (Fraction(x["result"]["net_return"]), -x["threshold"])
        )
        assert fold["selected_threshold"] == winner["threshold"]
        assert fold["version"] == winner["version"]
        outer = fold["score"]
        assert len(outer["rows"]) == spec.outer
        assert [row["price"] for row in outer["rows"]] == fold["outer_prices"]
        assert set(outer["baselines"]) == {"buy_hold", "cash"}
        assert outer["rows"][-1]["units"] == 0
    assert walk.reconcile_study(res["protocol_id"], **paths) == res


def test_v33_t21_future_changes_do_not_affect_earlier_choices(tmp_path):
    spec = study()
    first = walk.run_outer_study(spec, **stores(tmp_path / "first"))
    future = replace(spec, prices=spec.prices[:52] + tuple(300 - x for x in spec.prices[52:]))
    second = walk.run_outer_study(future, **stores(tmp_path / "other"))
    assert first["family_id"] == second["family_id"]
    assert first["protocol_id"] != second["protocol_id"]
    for a, b in zip(first["folds"][:2], second["folds"][:2], strict=True):
        for field in ("fit_digest", "selected_threshold", "version", "score"):
            assert a[field] == b[field]
    assert first["folds"][-1]["outer_prices"] != second["folds"][-1]["outer_prices"]


@pytest.mark.parametrize(
    "shift,grid", [(0, (50, 400, 700)), (1, (51, 399, 698)), (-40, (50, 400, 690))]
)
def test_v33_t21_exposed_window_is_not_renewable(tmp_path, shift, grid):
    paths = stores(tmp_path)
    r = walk.run_outer_study(study(), **paths)
    with pytest.raises(ValueError):
        walk.run_outer_study(
            replace(study(mission="RENAMED", shift=shift), search_bps=grid), **paths
        )
    assert walk.reconcile_study(r["protocol_id"], **paths) == r


def test_v33_t21_short_and_delayed_data(tmp_path):
    path = stores(tmp_path)
    result = walk.run_outer_study(study(n=52), **path)
    assert result["status"] == "NOT_EVALUATED" and not result["attempts"]
    spec = study()
    for bad in (
        replace(spec, days=spec.days[1:] + spec.days[:1]),
        replace(spec, visible_at=spec.days[:-1] + (spec.days[-1] + timedelta(hours=1),)),
        replace(spec, holding=6),
        replace(spec, prices=spec.prices[:-1]),
    ):
        with pytest.raises(ValueError):
            walk.run_outer_study(bad, **path)


def test_v33_t21_exposure_barrier_and_failed_attempt(tmp_path, monkeypatch):
    from poc.research import synthetic_experiment_register as registers

    paths = stores(tmp_path)
    spec = study()
    original = walk.score_window
    seen = []
    pid = []
    freeze = registers.TrialLedger.freeze

    def capture(self, **kwargs):
        result = freeze(self, **kwargs)
        pid.append(result)
        return result

    def inspect(prices, **kw):
        book = registers.TrialLedger(paths["ledger_path"]).export(pid[0])
        current = book["attempts"][-1]
        assert current["state"] == "STARTED"
        seen.append(current["stage"])
        if current["stage"] == "OUTER":
            seal = book["attempts"][-2]
            assert seal["state"] == "COMPLETED" and seal["stage"] == "SEAL"
            assert current["parent"] == seal["attempt_id"]
            assert seal["version"] == current["version"]
            raise ArithmeticError("post exposure fault")
        return original(prices, **kw)

    monkeypatch.setattr(registers.TrialLedger, "freeze", capture)
    monkeypatch.setattr(walk, "score_window", inspect)
    with pytest.raises(ArithmeticError):
        walk.run_outer_study(spec, **paths)
    assert seen == ["FIT"] * 3 + ["VALIDATE"] * 2 + ["OUTER"]
    record = registers.TrialLedger(paths["ledger_path"]).export(pid[0])
    assert record["attempts"][-1]["state"] == "FAILED"
    assert record["compute_runs"] == 6 and record["statistical_trials"] == 3
    with pytest.raises(ValueError):
        walk.run_outer_study(replace(spec, mission="OTHER"), **paths)
    assert len(seen) == 6


@pytest.mark.parametrize(
    "sql",
    [
        'DELETE FROM outer_execution WHERE stage="VALIDATE"',
        'UPDATE outer_execution SET stage="FIT" WHERE stage="OUTER"',
        'UPDATE outer_execution SET payload="{}" WHERE stage="SEAL"',
    ],
)
def test_v33_t21_cross_database_must_match(tmp_path, sql):
    paths = stores(tmp_path)
    res = walk.run_outer_study(study(), **paths)
    with closing(sqlite3.connect(paths["execution_path"])) as conn, conn:
        conn.execute(sql)
    with pytest.raises(ValueError):
        walk.reconcile_study(res["protocol_id"], **paths)


def test_v33_t21_no_extra_charge_or_record_after_limit(tmp_path):
    paths = stores(tmp_path)
    spec = replace(study(), trial_limit=9, compute_limit=18)
    prior = walk.run_outer_study(spec, **paths)
    before = [p.read_bytes() for p in paths.values()]
    with pytest.raises(ValueError, match="limit"):
        walk.run_outer_study(replace(study(shift=100), trial_limit=9, compute_limit=18), **paths)
    assert before == [p.read_bytes() for p in paths.values()]
    assert prior == walk.reconcile_study(prior["protocol_id"], **paths)


def test_v33_t21_no_substitute_or_incomplete_stores(tmp_path):
    paths = stores(tmp_path)
    walk.run_outer_study(study(), **paths)
    with pytest.raises(ValueError):
        walk.run_outer_study(
            study(shift=100), ledger_path=tmp_path / "new", execution_path=paths["execution_path"]
        )
    with closing(sqlite3.connect(paths["execution_path"])) as db, db:
        db.execute("DELETE FROM outer_execution WHERE stage='SEAL'")
    with pytest.raises(ValueError):
        walk.run_outer_study(study(shift=100), **paths)


@pytest.mark.parametrize("purpose", ["comparison", "g6"])
def test_v33_t21_reserved_dates_survive_renaming_and_restart(tmp_path, purpose):
    paths = stores(tmp_path)
    later = study(shift=100, mission="other")
    walk.run_outer_study(replace(study(), **{purpose: later.days}), **paths)
    with pytest.raises(ValueError):
        walk.run_outer_study(later, **paths)


def _west_close(spec):
    zone = timezone(timedelta(hours=-10))
    days = tuple(day.astimezone(zone) for day in spec.days)
    return replace(spec, calendar=days, days=days, visible_at=days)


@pytest.mark.parametrize(
    "prior,subsequent",
    [
        ("outer", "train"),
        ("development", "train"),
        ("g6", "train"),
        ("comparison", "train"),
        ("g6", "outer"),
        ("comparison", "outer"),
        ("g6", "comparison"),
        ("comparison", "g6"),
    ],
)
def test_v33_t21_session_identity_rejects_relabelled_boundary(
    tmp_path, monkeypatch, prior, subsequent
):
    # Exactly three windows consume 76 sessions. The 90-day fixture also has
    # a development tail that was registered but never entered the final score.
    paths = stores(tmp_path)
    first = study(n=76 if prior == "outer" else 90)
    if subsequent == "train":
        first = _west_close(first)
        old_boundary = first.days[-1]
        if prior in ("g6", "comparison"):
            exclusion = _west_close(study(shift=100, n=11)).days
            first = replace(first, **{prior: exclusion})
            old_boundary = exclusion[-1]
        shift = (old_boundary - first.days[0]).days
        second = study(shift=shift, mission="RENAMED")
        new_boundary = second.days[0]
    else:
        exclusion = study(shift=210, n=11).days
        old_boundary = exclusion[0]
        first = replace(first, **{prior: exclusion})
        if subsequent == "outer":
            second = _west_close(study(shift=210 - 75, n=76, mission="RENAMED"))
            new_boundary = second.days[-1]
        else:
            second = _west_close(study(shift=100, mission="RENAMED"))
            later_exclusion = _west_close(study(shift=200, n=11)).days
            second = replace(second, **{subsequent: later_exclusion})
            new_boundary = later_exclusion[-1]
    assert first.symbol == second.symbol and first.mission != second.mission
    assert old_boundary == new_boundary and old_boundary.date() != new_boundary.date()
    original = walk.run_outer_study(first, **paths)
    before = [path.read_bytes() for path in paths.values()]

    def forbidden(*args, **kwargs):
        pytest.fail("overlap reached a new computation")

    monkeypatch.setattr(walk, "score_window", forbidden)
    with pytest.raises(ValueError):
        walk.run_outer_study(second, **paths)
    assert before == [path.read_bytes() for path in paths.values()]
    assert walk.reconcile_study(original["protocol_id"], **paths) == original


def test_v33_t21_session_identity_allows_next_distinct_session(tmp_path):
    paths = stores(tmp_path)
    first = _west_close(study())
    reserved = _west_close(study(shift=100, n=11)).days
    walk.run_outer_study(replace(first, g6=reserved), **paths)
    second = study(shift=111, mission="NEXT")
    assert second.days[0] - reserved[-1] == timedelta(days=1)
    result = walk.run_outer_study(second, **paths)
    assert result["status"] == "EVALUATED"
    assert (result["statistical_trials"], result["compute_runs"]) == (9, 18)
