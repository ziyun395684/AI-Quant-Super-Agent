"""Preregistered LAB stock studies. No fitting function receives a later slice."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_cost_stress import (
    STOCK_STRESS_CASES,
    STOCK_STRESS_VERSION,
    stock_stress_case,
)
from poc.backtest.outer_window import ENGINE
from poc.backtest.stock_metric_dictionary import VERSION as METRIC_VERSION
from poc.data.research_windows import STOCK_SESSION_BASIS, outer_windows, stock_close
from poc.research.feedback_semantics import normalize_feedback
from poc.research.provisional_evaluation_defaults import stock_assessment_policy
from poc.research.synthetic_experiment_register import TrialLedger


@dataclass(frozen=True, slots=True)
class OuterStudy:
    """Trusted host inputs. Calendar and two exclusion lists are metadata only."""

    mission: str
    symbol: str
    calendar: tuple[datetime, ...]
    days: tuple[datetime, ...]
    visible_at: tuple[datetime, ...]
    prices: tuple[int, ...]
    search_bps: tuple[int, ...]
    train: int
    validation: int
    outer: int
    holding: int
    embargo: int
    cost_bps: int
    trial_limit: int
    compute_limit: int
    comparison: tuple[datetime, ...] = ()
    g6: tuple[datetime, ...] = ()
    assessment: bool = False


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(obj):
    return sha256(_encode(obj).encode()).hexdigest()


def _inputs(spec):
    values = asdict(spec)
    if not spec.assessment:
        del values["assessment"]
    for key in ("comparison", "g6"):
        # The host supplies exclusions only. Retain the bounds, never any reserved samples.
        if len(values[key]) > 2:
            values[key] = (values[key][0], values[key][-1])
    for key in ("calendar", "days", "visible_at", "comparison", "g6"):
        values[key] = [d.isoformat() for d in values[key]]
    return _encode(values)


def _restore(raw):
    values = json.loads(raw)
    for key in ("calendar", "days", "visible_at", "comparison", "g6"):
        values[key] = tuple(map(datetime.fromisoformat, values[key]))
    for key in ("prices", "search_bps"):
        values[key] = tuple(values[key])
    return OuterStudy(**values)


def _plan(spec):
    if type(spec.assessment) is not bool:
        raise ValueError("invalid assessment flag")
    windows = outer_windows(
        spec.calendar,
        train=spec.train,
        validation=spec.validation,
        outer=spec.outer,
        holding=spec.holding,
        embargo=spec.embargo,
        comparison=spec.comparison,
        g6=spec.g6,
    )
    if (
        any(
            type(v) is not tuple for v in (spec.prices, spec.days, spec.visible_at, spec.search_bps)
        )
        or spec.calendar != spec.days
        or spec.days != spec.visible_at
        or len(spec.days) != len(spec.prices)
        or any(type(n) is not int or n <= 0 for n in spec.prices)
        or any(type(n) is not int or n < 0 for n in spec.search_bps)
        or len(spec.search_bps) < 2
        or spec.search_bps != tuple(sorted(set(spec.search_bps)))
        or any(type(s) is not str or not s.strip() for s in (spec.symbol, spec.mission))
        or type(spec.cost_bps) is not int
        or not 0 <= spec.cost_bps < 10000
        or any(type(n) is not int or n < 1 for n in (spec.trial_limit, spec.compute_limit))
    ):
        raise ValueError("invalid or misaligned synthetic close study")
    if len(windows) < 3:
        return windows, None

    def bounds(days):
        return [stock_close(d).date().isoformat() for d in (days[0], days[-1])]

    manifest = {
        "schema": "LAB_OUTER_2",
        "session_basis": STOCK_SESSION_BASIS,
        "market": "STOCK",
        "symbol": spec.symbol,
        "frequency": "1d",
        "family_id": sha256(b"LAB_OFFLINE/STOCK/1d/close-momentum").hexdigest(),
        "feature": "SINGLE_CLOSE_CHANGE_BPS",
        "regime": "SYNTHETIC_NEXT_CLOSE_ONLY",
        "calendar_digest": _digest([stock_close(d).isoformat() for d in spec.calendar]),
        "data_digest": _digest(_inputs(spec)),
        "cutoff": stock_close(spec.days[-1]).isoformat(),
        "holding": spec.holding,
        "embargo": spec.embargo,
        "cost_bps": spec.cost_bps,
        "benchmark": ["buy_hold", "cash"],
        "risk": "ONE_UNIT_LONG_ONLY_FLAT_AT_BOUNDARIES",
        "engine": ENGINE,
        "trial_limit": spec.trial_limit,
        "compute_limit": spec.compute_limit,
        "primary": "NET_RETURN_DESC_THRESHOLD_ASC_TOP_TWO_THEN_ONE",
        "stop": "STOP_ON_ERROR_OR_LIMIT_NO_REUSE",
        "purpose": "OUTER",
        "ranges": {
            key: bounds(dates)
            for key, dates in (
                ("development", spec.days),
                ("comparison", spec.comparison),
                ("g6", spec.g6),
            )
            if dates
        },
        "search_bps": list(spec.search_bps),
        "folds": [{role: bounds(part) for role, part in w.items()} for w in windows],
    }
    if spec.assessment:
        manifest["assessment"] = stock_assessment_policy(
            STOCK_STRESS_VERSION, STOCK_STRESS_CASES, METRIC_VERSION
        )
    return windows, manifest


def _rank(candidate):
    return -Fraction(candidate["result"]["net_return"]), candidate["threshold"]


def _drive(spec, windows, manifest, record):
    """Use the same deterministic selection policy to validate a trace without rescoring."""
    prices = dict(zip(spec.days, spec.prices, strict=True))
    reports = []
    for i, window in enumerate(windows):
        train = tuple(prices[d] for d in window["train"])
        fit_digest = _digest([(d.isoformat(), prices[d]) for d in window["train"]])
        fits = []
        for threshold in spec.search_bps:
            version = _digest(
                [
                    manifest["family_id"],
                    ENGINE,
                    spec.holding,
                    spec.cost_bps,
                    threshold,
                    fit_digest,
                    i,
                ]
            )
            fits.append(record(i, "FIT", version, threshold, None, train))
        valid = tuple(prices[d] for d in window["validation"])
        validations = [
            record(i, "VALIDATE", c["version"], c["threshold"], c["attempt_id"], valid)
            for c in sorted(fits, key=_rank)[:2]
        ]
        winner = min(validations, key=_rank)
        version = winner["version"]
        threshold = winner["threshold"]
        diagnostics = {
            case: record(i, "DIAGNOSTIC", version, threshold, winner["attempt_id"], train, case)
            for case in manifest.get("assessment", {}).get("stress_cases", [])
        }
        sealed = record(i, "SEAL", version, threshold, winner["attempt_id"], ())
        outer = tuple(prices[d] for d in window["outer"])
        score = record(i, "OUTER", version, threshold, sealed["attempt_id"], outer)
        reports.append(
            {
                **({"diagnostics": diagnostics} if diagnostics else {}),
                "fold": i,
                "fit_digest": fit_digest,
                "fits": fits,
                "validation": validations,
                "selected_threshold": threshold,
                "version": version,
                "seal_id": sealed["attempt_id"],
                "outer_prices": list(outer),
                "score": score["result"],
                "outer_id": score["attempt_id"],
            }
        )
    return reports


def _event(pid, aid, i, role, version, parent, bounds, state, evidence):
    return {
        "protocol_id": pid,
        "attempt_id": aid,
        "fold": i,
        "stage": role,
        "version": version,
        "parent": parent,
        "window": bounds if role == "OUTER" else None,
        "statistical_trials": int(role == "FIT"),
        "compute_runs": int(role != "SEAL"),
        "state": state,
        "evidence": evidence,
    }


@contextmanager
def _stores(ledger_path: Path, execution_path: Path, *, existing=False):
    if (
        ledger_path.resolve() == execution_path.resolve()
        or ledger_path.exists() != execution_path.exists()
        or ledger_path.exists()
        and ledger_path.samefile(execution_path)
        or existing
        and not ledger_path.is_file()
    ):
        raise ValueError("expected a matching pair of distinct study stores")
    ledger = TrialLedger(ledger_path)
    with closing(sqlite3.connect(execution_path)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS outer_inputs(protocol_id TEXT PRIMARY KEY, inputs TEXT NOT NULL)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS outer_execution(
            protocol_id TEXT NOT NULL, attempt_id TEXT PRIMARY KEY, stage TEXT NOT NULL, payload TEXT NOT NULL)""")
        db.execute("BEGIN IMMEDIATE")
        saved = {pid: raw for pid, raw in db.execute("SELECT * FROM outer_inputs")}
        if set(saved) != ledger.protocol_ids() or any(
            pid not in saved
            for (pid,) in db.execute("SELECT DISTINCT protocol_id FROM outer_execution")
        ):
            raise ValueError("protocol inventory mismatch")
        for pid, raw in saved.items():
            book = ledger.export(pid)
            if _digest(raw) != book["manifest"]["data_digest"]:
                raise ValueError("snapshot mismatch")
            events = []
            for aid, stage, payload in db.execute(
                "SELECT attempt_id,stage,payload FROM outer_execution WHERE protocol_id=? ORDER BY rowid",
                (pid,),
            ):
                record = json.loads(payload)
                if record.get("stage") != stage or record.get("attempt_id") != aid:
                    raise ValueError("execution metadata mismatch")
                events.append(record)
            ledger.reconcile(pid, events)
            if _encode(book["attempts"]) != _encode(events):
                raise ValueError("attempt sequence mismatch")
        yield ledger, db, saved


def execute_study(spec: OuterStudy, *, ledger_path: Path, execution_path: Path, score, guard=None):
    windows, manifest = _plan(spec)
    if manifest is None:
        return {
            "status": "NOT_EVALUATED",
            "reason": "INSUFFICIENT_OUTER_WINDOWS",
            "attempts": [],
            "folds": [],
            "compute_runs": 0,
            "statistical_trials": 0,
        }
    with _stores(ledger_path, execution_path) as (ledger, db, saved):
        if guard is not None:
            guard()
        pid = ledger.freeze(mission=spec.mission, manifest=manifest)
        if pid in saved:
            raise ValueError("already registered; reconcile instead")
        db.execute("INSERT INTO outer_inputs VALUES(?,?)", (pid, _inputs(spec)))

        def record(i, role, version, threshold, parent, prices, case=None):
            bounds = manifest["folds"][i]["outer"]
            if guard is not None:
                guard()
            aid = ledger.begin(
                pid,
                stage=role,
                version=version,
                parent=parent,
                fold=i,
                window=tuple(bounds) if role == "OUTER" else None,
            )
            evidence = {"threshold": threshold}
            state = "FAILED"
            try:
                # begin() may block on another writer. Account for a revoked
                # reservation without starting a computation on a stale lease.
                if guard is not None:
                    guard()
                if role == "DIAGNOSTIC":
                    evidence["result"] = stock_stress_case(
                        case,
                        prices,
                        threshold=threshold,
                        holding=spec.holding,
                        cost_bps=spec.cost_bps,
                    )
                elif role == "SEAL":
                    evidence.update(window=bounds, benchmark=manifest["benchmark"])
                else:
                    evidence["result"] = score(
                        prices, threshold=threshold, holding=spec.holding, cost_bps=spec.cost_bps
                    )
                if role == "OUTER" and i == len(windows) - 1:
                    evidence["family_at_score"] = ledger.scoring_usage(pid, aid)
                if guard is not None:
                    guard()
                state = "COMPLETED"
            except Exception as exc:
                # A revoked computation may account for its reservation, never publish a result.
                evidence = {"threshold": threshold, "error": type(exc).__name__}
                if spec.assessment:
                    evidence["feedback"] = normalize_feedback(
                        None,
                        ["INVALID_EVIDENCE"],
                        "INVALID",
                        context={"evidence_refs": [aid], "source_digest": version},
                    )
                raise
            finally:
                event = _event(pid, aid, i, role, version, parent, bounds, state, evidence)
                db.execute(
                    "INSERT INTO outer_execution VALUES(?,?,?,?)", (pid, aid, role, _encode(event))
                )
                ledger.finish(aid, state=state, evidence=evidence)
            return dict(version=version, attempt_id=aid, **evidence)

        try:
            _drive(spec, windows, manifest, record)
        finally:
            db.commit()  # persist partial work too; a crash between stores fails closed
    return reconcile_study(pid, ledger_path=ledger_path, execution_path=execution_path)


def reconcile_study(protocol_id: str, *, ledger_path: Path, execution_path: Path) -> dict:
    """Read the two independent histories and reconstruct all parent and selection edges."""
    with _stores(ledger_path, execution_path, existing=True) as (ledger, _, saved):
        book = ledger.export(protocol_id)
        spec = _restore(saved[protocol_id])
        windows, manifest = _plan(spec)
        if not manifest or manifest != book["manifest"] or spec.mission != book["mission"]:
            raise ValueError("manifest mismatch")
        events = iter(book["attempts"])

        def record(i, role, version, threshold, parent, prices, case=None):
            row = next(events, None)
            if not row or row["state"] != "COMPLETED":
                raise ValueError("incomplete study")
            bounds = manifest["folds"][i]["outer"]
            aid = row["attempt_id"]
            evidence = {"threshold": threshold}
            if role == "DIAGNOSTIC":
                result = row["evidence"].get("result")
                if (
                    not result
                    or result["case"] != case
                    or result["version"] != manifest["assessment"]["stress_version"]
                ):
                    raise ValueError("wrong diagnostic or version")
                evidence["result"] = result
            elif role == "SEAL":
                evidence.update(window=bounds, benchmark=manifest["benchmark"])
            else:
                result = row["evidence"].get("result")
                if (
                    not result
                    or result["threshold_bps"] != threshold
                    or result["engine"] != ENGINE
                    or result["cost_bps"] != spec.cost_bps
                    or result["holding"] != spec.holding
                    or [r["price"] for r in result["rows"]] != list(prices)
                ):
                    raise ValueError("wrong scoring inputs")
                evidence["result"] = result
            if role == "OUTER" and i == len(windows) - 1:
                evidence["family_at_score"] = ledger.scoring_usage(protocol_id, aid)
            expected = _event(
                protocol_id, aid, i, role, version, parent, bounds, "COMPLETED", evidence
            )
            if _encode(row) != _encode(expected):
                raise ValueError("unexpected selection or lineage")
            return dict(version=version, attempt_id=aid, **evidence)

        folds = _drive(spec, windows, manifest, record)
        if next(events, None) is not None:
            raise ValueError("unexpected attempts")
        # The two stores and all attempts (including later protocols) have been
        # checked. Only the report uses the verified, score-time family totals.
        usage = book["attempts"][-1]["evidence"]["family_at_score"]
        for key in ("family_statistical_trials", "family_compute_runs"):
            book[key] = usage[key]
        return dict(status="EVALUATED", folds=folds, **book)


def _study_requirements(spec: OuterStudy) -> tuple[dict, dict]:
    windows, manifest = _plan(spec)
    if manifest is None:
        raise ValueError("INSUFFICIENT_OUTER_WINDOWS")
    folds = len(windows)
    # _drive scores every fit, validates the top two, then scores one outer
    # window and each registered diagnostic. SEAL records no computation.
    trials = folds * len(spec.search_bps)
    validations = 2 * folds
    stress = folds * len(manifest.get("assessment", {}).get("stress_cases", []))
    runs = trials + validations + folds + stress
    return manifest, {
        "folds": folds,
        "statistical_trials": trials,
        "validation_runs": validations,
        "outer_runs": folds,
        "stress_runs": stress,
        "compute_runs": runs,
        "over_family_limit": trials > spec.trial_limit or runs > spec.compute_limit,
    }


def study_workload(spec: OuterStudy) -> dict:
    """Count a fresh study without opening stores or reserving family capacity."""
    return _study_requirements(spec)[1]


def preflight_study(
    spec: OuterStudy, *, ledger_path: Path, execution_path: Path
) -> tuple[int, int]:
    """Check feasibility before dispatch. Freeze and begin must still recheck atomically."""
    manifest, workload = _study_requirements(spec)
    if workload["over_family_limit"]:
        raise ValueError("FAMILY_LIMIT")
    if ledger_path.exists() or execution_path.exists():
        with _stores(ledger_path, execution_path, existing=True) as (ledger, _, _):
            ledger.freeze(mission=spec.mission, manifest=manifest, check_only=True)
    return workload["statistical_trials"], workload["compute_runs"]
