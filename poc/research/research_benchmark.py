"""Synchronously seal four private, zero-cost synthetic research arms before exposure."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from poc.backtest.lab_stock_evaluation import score_window
from poc.backtest.outer_study import _digest, _encode, _rank
from poc.research import benchmark_proposals
from poc.research.benchmark_design import (
    ARMS,
    LANES,
    SCOPE,
    BenchmarkPlan,
    design,
    negative_checks,
    synthetic_plan,
)
from poc.research.benchmark_proposals import propose, validate_proposals
from poc.research.benchmark_reconciliation import check_version, reconcile_score
from poc.research.benchmark_statistics import summarize
from poc.research.trial_ledger import TrialLedger

__all__ = ["Benchmark", "BenchmarkPlan", "synthetic_plan"]


def _path(root, *parts):
    current = root
    for part in parts:
        current = current / str(part)
        if (
            current.is_symlink()
            or current.resolve() != current
            or (current.is_file() and current.stat().st_nlink != 1)
        ):
            raise ValueError("private local stores must not alias")
    return current


def _read(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("missing or shared benchmark evidence")
    return json.loads(path.read_bytes())


def _verify(path, expected):
    if _encode(_read(path)) != _encode(expected):
        raise ValueError("frozen benchmark evidence changed")


def _write(path, data):
    with path.open("xb") as f:
        f.write(_encode(data).encode())


@dataclass(frozen=True, slots=True)
class _Rule:
    holding: int
    cost_bps: int


def _execute(lane, block, arm, stage, prices, threshold, study):
    return score_window(prices, threshold=threshold, holding=study.holding, cost_bps=study.cost_bps)


def _time():
    return process_time_ns(), perf_counter_ns()


def _elapsed(start):
    cpu, wall = _time()
    return {"cpu_ns": cpu - start[0], "wall_ns": wall - start[1]}


def _context(study, design_id, lane, i, arm, train, history):
    namespace = _digest([design_id, lane, arm])
    identical = lane == "identical"
    if history and (arm != "D" or identical):
        raise ValueError("unauthorized memory")
    return {
        "arm": arm,
        "namespace": namespace,
        "block": i,
        "seed": study.seed,
        "space": study.study.search_bps,
        "train": train,
        "history": history,
        "identical": identical,
    }


def _protocol(manifest, context, proposal, lane):
    """Reserve this block's two search slots without borrowing from any other block."""
    base = manifest["study"]
    i = context["block"]
    fold = base["folds"][i]
    start, end = fold["train"][0], fold["outer"][1]
    # T21 requires a two-element envelope. An unused slot has no FIT or score.
    slots = list(dict.fromkeys([*proposal["thresholds"], *context["space"]]))[:2]
    return {
        **base,
        "family_id": _digest([context["namespace"], i]),
        "lane": lane,
        "arm": context["arm"],
        "data_digest": _digest(manifest["lanes"][lane][i]),
        "parts": manifest["lanes"][lane][i],
        "folds": [fold],
        "ranges": {"development": [start, end]},
        "cutoff": end + "T15:00:00+08:00",
        "trial_limit": 2,
        "compute_limit": 5,
        "primary": manifest["common_constraints"]["selection"],
        "stop": "NO_RETRY",
        "search_bps": slots,
        "design": _digest(manifest),
        "namespace": context["namespace"],
        "proposal": _digest(proposal),
        "block": i,
        "memory": _digest(context["history"]),
    }


class _ReadLedger(TrialLedger):
    """Replay cannot initialize or repair a missing trial register."""

    def __init__(self, database):
        self._path = database

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self._path.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            yield conn


class _Attempts:
    """Use the same lineage and charged-before-computation journal as T21."""

    def __init__(self, path, protocol, study, lane, arm, *, write):
        if not write and not path.is_file():
            raise ValueError("missing trial register")
        self.ledger = TrialLedger(path) if write else _ReadLedger(path)
        self.study = study
        self.lane = lane
        self.arm = arm
        self.block = protocol["block"]
        self.write = write
        self.mission = _digest([protocol["namespace"], self.block])
        self.protocol = protocol
        self.pid = _digest([self.mission, protocol])
        if write:
            if self.ledger.freeze(mission=self.mission, manifest=protocol) != self.pid:
                raise ValueError("unexpected registered protocol")
            self.records = []
        else:
            self.records = self.ledger.export(self.pid)["attempts"]
        self.cursor = 0
        self.barrier = None

    def run(self, stage, version, threshold, parent, prices):
        check_version(self.protocol, version, threshold, self.study)
        outer = self.protocol["folds"][0]["outer"]
        window = outer if stage == "OUTER" else None
        inputs = {"threshold": threshold, "prices": _digest(prices)}
        if stage == "SEAL":
            inputs["window"] = outer
        else:
            part = {"FIT": "train", "VALIDATE": "validation", "OUTER": "outer"}[stage]
            if inputs["prices"] != self.protocol["parts"][part]:
                raise ValueError("unexpected window data")
        if stage == "OUTER":
            if not self.barrier:
                raise ValueError("missing four-arm seal")
            inputs["barrier"] = self.barrier
        if self.write:
            aid = self.ledger.begin(
                self.pid,
                stage=stage,
                version=version,
                parent=parent,
                window=tuple(window) if window else None,
            )
            try:
                score = (
                    None
                    if stage == "SEAL"
                    else _execute(
                        self.lane, self.block, self.arm, stage, prices, threshold, self.study
                    )
                )
            except (ArithmeticError, ValueError, RuntimeError) as exc:
                state = "FAILED"
                evidence = {**inputs, "error": type(exc).__name__}
            else:
                if stage != "SEAL":
                    try:
                        reconcile_score(score, prices, threshold, self.study)
                    except (ArithmeticError, LookupError, TypeError, ValueError) as exc:
                        # Integrity failures consume this attempt and stop the
                        # experiment. They are never missing-at-random scores.
                        self.ledger.finish(
                            aid,
                            state="FAILED",
                            evidence={**inputs, "error": "INVALID_TRIAL_RESULT"},
                        )
                        raise ValueError(f"inconsistent {stage} account or signal") from exc
                state = "COMPLETED"
                evidence = {**inputs, "result": score}
            self.ledger.finish(aid, state=state, evidence=evidence)
            self.records.append(
                {
                    "attempt_id": aid,
                    "protocol_id": self.pid,
                    "stage": stage,
                    "version": version,
                    "parent": parent,
                    "fold": 0,
                    "window": window,
                    "statistical_trials": int(stage == "FIT"),
                    "compute_runs": int(stage != "SEAL"),
                    "state": state,
                    "evidence": evidence,
                }
            )
        if self.cursor >= len(self.records):
            raise ValueError("missing charged trial")
        rec = self.records[self.cursor]
        self.cursor += 1
        detail = rec["evidence"]
        if (
            rec["stage"] != stage
            or rec["version"] != version
            or rec["parent"] != parent
            or rec["window"] != window
            or rec["fold"] != 0
            or rec["state"] not in ("COMPLETED", "FAILED")
            or rec["compute_runs"] != int(stage != "SEAL")
            or rec["statistical_trials"] != int(stage == "FIT")
            or _encode({k: detail.get(k) for k in inputs}) != _encode(inputs)
        ):
            raise ValueError("unexpected benchmark lineage")
        result = detail.get("result")
        if rec["state"] == "COMPLETED" and stage != "SEAL":
            if set(detail) != set(inputs) | {"result"}:
                raise ValueError("unexpected successful trial evidence")
            if not self.write:
                reconcile_score(result, prices, threshold, self.study)
        elif result is not None or (rec["state"] == "FAILED" and not detail.get("error")):
            raise ValueError("incorrect failure receipt")
        return {
            "threshold": threshold,
            "version": version,
            "attempt_id": rec["attempt_id"],
            "result": result,
            "error": detail.get("error"),
        }

    def verify(self):
        current = self.ledger.export(self.pid)
        if (
            self.ledger.protocol_ids() != {self.pid}
            or _encode(current["manifest"]) != _encode(self.protocol)
            or _encode(current["attempts"]) != _encode(self.records)
            or self.cursor != len(self.records)
        ):
            raise ValueError("unexpected attempts or late budget charge")
        return current


def _select(ctx, proposal, journal, valid):
    """Only training and validation prices are supplied to selection."""
    train = ctx["train"]
    fits = []
    for threshold in proposal["thresholds"]:
        version = _digest(
            [
                journal.protocol["engine"],
                _digest(train),
                threshold,
                journal.study.holding,
                journal.study.cost_bps,
            ]
        )
        fits.append(journal.run("FIT", version, threshold, None, train))
    validations = [
        journal.run("VALIDATE", v["version"], v["threshold"], v["attempt_id"], valid)
        for v in sorted((x for x in fits if not x["error"]), key=_rank)
    ]
    failed = [r["error"] for r in fits + validations if r["error"]]
    seal = winner = None
    if validations and not failed and len(set(train)) > 1:
        winner = min(validations, key=_rank)
        seal = journal.run("SEAL", winner["version"], winner["threshold"], winner["attempt_id"], ())
    reason = failed[0] if failed else None if seal else "NO_ELIGIBLE_CANDIDATE"
    return {
        "arm": ctx["arm"],
        "namespace": ctx["namespace"],
        "block": ctx["block"],
        "protocol_id": journal.pid,
        "proposal": proposal,
        "seal": seal,
        "reason": reason,
        "train_return": next(
            (
                r["result"]["net_return"]
                for r in fits
                if winner and winner["version"] == r["version"]
            ),
            None,
        ),
        "selection_digest": _digest(journal.records[: journal.cursor]),
    }


def _score(lane, block, arm, selection, journal, prices):
    if (lane, block, arm) != (journal.lane, journal.block, journal.arm):
        raise ValueError("foreign outer dispatch")
    return _consume(selection, journal, prices)


def _consume(selection, journal, prices):
    seal = selection["seal"]
    if not seal:
        if selection["reason"] == "NO_ELIGIBLE_CANDIDATE":
            return "NO_CANDIDATE", selection["reason"], None
        return "FAILED", selection["reason"], None
    score = journal.run("OUTER", seal["version"], seal["threshold"], seal["attempt_id"], prices)
    return _classification(score["result"], score["error"])


def _classification(result, error):
    if error:
        return "FAILED", error, None
    if not result["orders"]:
        return "CASH", "NO_SIGNAL", result
    if not result["fills"]:
        return "REJECTED", "NO_EXECUTABLE_ORDER", None
    return "SCORED", None, result


def _history(blocks, namespace):
    facts = []
    for block in blocks:
        row = block["arms"]["D"]
        if row["namespace"] != namespace:
            raise ValueError("foreign history")
        if row["status"] in ("SCORED", "CASH"):
            facts.append(
                {
                    "arm": "D",
                    "namespace": namespace,
                    "block": block["block"],
                    "threshold": row["threshold"],
                    "net_return": row["score"]["net_return"],
                    "source": _digest(row),
                }
            )
    return tuple(facts)


def _barrier(experiment, lane, number, selections):
    return {
        "experiment": experiment,
        "lane": lane,
        "block": number,
        "seals": {k: _digest(selections[k]) for k in ARMS},
    }


def _outcome(sel, journal, outcome, timing, barrier):
    status, reason, result = outcome
    if (
        set(timing) != {"cpu_ns", "wall_ns", "memory_ns"}
        or any(type(n) is not int or n < 0 for n in timing.values())
        or timing["memory_ns"] > timing["wall_ns"]
        or not 0 < timing["wall_ns"] <= 60 * 10**9
    ):
        raise ValueError("invalid or exhausted benchmark timing")
    register = journal.verify()
    seal = sel["seal"] or {}
    if _digest(sel) != barrier["seals"][journal.arm]:
        raise ValueError("selection changed after synchronous seal")
    if seal:
        last = register["attempts"][-1]
        detail = last["evidence"]
        if (
            last["stage"] != "OUTER"
            or last["parent"] != seal["attempt_id"]
            or last["version"] != seal["version"]
            or detail["threshold"] != seal["threshold"]
            or detail["barrier"] != _digest(barrier)
            or _encode(outcome)
            != _encode(_classification(detail.get("result"), detail.get("error")))
        ):
            raise ValueError("benchmark outcome differs from charged outer trial")
    elif result is not None or status not in ("NO_CANDIDATE", "FAILED"):
        raise ValueError("unsealed benchmark outcome")
    proposal = sel["proposal"]
    usage = {
        **timing,
        "model_calls": proposal["model_calls"],
        "tokens": proposal["tokens"],
        "cost_minor": proposal.get("cost_minor", 0),
        "memory_reads": len(proposal["memory"]["retrieved"]),
        "compute_runs": register["compute_runs"],
        "statistical_trials": register["statistical_trials"],
        "failures": sum(a["state"] == "FAILED" for a in register["attempts"]),
        "retries": 0,
    }
    return {
        **{k: sel[k] for k in ("arm", "namespace", "protocol_id", "train_return")},
        "status": status,
        "reason": reason,
        "score": result,
        "usage": usage,
        "version": seal.get("version"),
        "threshold": seal.get("threshold"),
        "proposals": proposal["proposals"],
        "memory": proposal["memory"],
        **({"decision": proposal["decision"]} if "decision" in proposal else {}),
        "selection": _digest(sel),
        "barrier": _digest(barrier),
        "ledger": _digest(register),
        "attempt_ids": [a["attempt_id"] for a in register["attempts"]],
    }


class Benchmark:
    """Single-use workspace. A crash retains charged attempts and never authorizes retry."""

    def __init__(self, root: Path, plan: BenchmarkPlan):
        if str(root).startswith(("//", "\\\\")) or root.is_symlink():
            raise ValueError("local private directory required")
        self.root = root.resolve()
        self.plan = plan

    def _design(self):
        if (
            os.getenv("LAB_OFFLINE", "1") != "1"
            or os.getenv("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
        ):
            raise ValueError("offline DEV only")
        manifest, sequences = design(self.plan)
        return {"id": _digest(manifest), "manifest": manifest}, sequences

    def freeze(self):
        design_record, _ = self._design()
        self.root.mkdir(exist_ok=True, parents=True)
        path = _path(self.root, "plan.json")
        if path.exists():
            _verify(path, design_record)
            _verify(_path(self.root, "frozen.json"), {"experiment": design_record["id"]})
        else:
            if any(self.root.iterdir()):
                raise ValueError("new experiment requires a fresh workspace")
            _write(_path(self.root, "frozen.json"), {"experiment": design_record["id"]})
            _write(path, design_record)
        return design_record["id"]

    def _confirm(self, record):
        _verify(_path(self.root, "frozen.json"), {"experiment": record["id"]})
        _verify(_path(self.root, "plan.json"), record)
        _verify(_path(self.root, "started.json"), {"experiment": record["id"]})

    def run(self):
        exp, series = self._design()
        _verify(_path(self.root, "frozen.json"), {"experiment": exp["id"]})
        _verify(_path(self.root, "plan.json"), exp)
        if _path(self.root, "receipt.json").exists():
            return self.read()
        if set(self.root.iterdir()) != {self.root / "plan.json", self.root / "frozen.json"}:
            raise ValueError("experiment already consumed or interrupted")
        _write(self.root / "started.json", {"experiment": exp["id"]})
        try:
            report = self._drive(exp, series, write=True)
            self._confirm(exp)
            record = {"digest": _digest(report), "experiment": exp["id"]}
            del report
            # Reconstruct every persisted result and verify its provenance before
            # declaring completion. A failed first readback consumes this workspace.
            verified_exp, verified_series = self._design()
            self._confirm(verified_exp)
            verified = self._drive(verified_exp, verified_series, write=False)
            self._confirm(exp)
            if _digest(verified) != record["digest"] or _path(self.root, "stopped.json").exists():
                raise ValueError("benchmark changed before verified completion")
            _write(self.root / "receipt.json", record)
            _verify(_path(self.root, "receipt.json"), record)
        except Exception as exc:
            _write(
                self.root / "stopped.json", {"experiment": exp["id"], "reason": type(exc).__name__}
            )
            raise
        return verified

    def read(self):
        exp, series = self._design()
        self._confirm(exp)
        if (self.root / "stopped.json").exists() or not (self.root / "receipt.json").is_file():
            raise ValueError("missing benchmark completion")
        report = self._drive(exp, series, write=False)
        self._confirm(exp)
        _verify(self.root / "receipt.json", {"digest": _digest(report), "experiment": exp["id"]})
        return report

    def _drive(self, exp, series, *, write):
        lanes = {}
        # Each new control repeats the entire research process in its own namespace.
        for lane in LANES:
            blocks = lanes[lane] = []
            for i, parts in enumerate(series[lane]):
                self._confirm(exp)
                block = self._block(exp, lane, i, parts, blocks, write=write)
                blocks.append(block)
        checks, rotations = negative_checks(self.plan, lanes)
        return {
            "experiment": exp["id"],
            "scope": SCOPE,
            "blocks": lanes["main"],
            "identical": lanes["identical"],
            "no_information": lanes["no_information"],
            "permutation": lanes["permutation"],
            "rotations": rotations,
            "controls": checks,
            "statistics": summarize(lanes["main"], controls=checks),
            "control_statistics": {
                lane: summarize(lanes[lane], controls=checks)
                for lane in ("permutation", "no_information")
            },
            "identical_statistics": summarize(lanes["identical"], controls=checks),
        }

    def _proposal(self, ctx, lane, location, *, write):
        response = propose(**ctx) if write else _read(_path(location, "selection.json"))["proposal"]
        validate_proposals(response, arm=ctx["arm"], space=ctx["space"], identical=ctx["identical"])
        if _encode(response) != _encode(benchmark_proposals.propose(**ctx)):
            raise ValueError("proposal differs from preregistered policy")
        return response

    def _block(self, exp, lane, i, parts, blocks, *, write):
        root = _path(self.root, lane, i)
        selections, journals, times = {}, {}, {}
        window = exp["manifest"]["study"]["folds"][i]
        study = self.plan.study
        for arm in ARMS:
            start = _time()
            location = _path(root, arm)
            if write:
                location.mkdir(parents=True)
            memory = ()
            if arm == "D" and lane != "identical" and blocks:
                for older in blocks:
                    if older["window"]["outer"][1] >= window["train"][0]:
                        raise ValueError("history not yet visible")
                    prior = _path(self.root, lane, older["block"], arm)
                    row = older["arms"][arm]
                    _verify(prior / "outcome.json", row)
                    db = _path(prior, "trials.db")
                    if (
                        not db.is_file()
                        or _digest(_ReadLedger(db).export(row["protocol_id"])) != row["ledger"]
                    ):
                        raise ValueError("stale research history")
                memory = _history(blocks, _digest([exp["id"], lane, arm]))
            retrieval = perf_counter_ns() - start[1] if memory else 0
            ctx = _context(self.plan, exp["id"], lane, i, arm, parts["train"], memory)
            response = self._proposal(ctx, lane, location, write=write)
            protocol = _protocol(exp["manifest"], ctx, response, lane)
            journal = journals[arm] = _Attempts(
                _path(location, "trials.db"),
                protocol,
                _Rule(study.holding, study.cost_bps),
                lane,
                arm,
                write=write,
            )
            selection = selections[arm] = _select(ctx, response, journal, parts["validation"])
            if write:
                journal.verify()
                _write(location / "selection.json", selection)
            times[arm] = {**_elapsed(start), "memory_ns": retrieval}
        barrier = _barrier(exp["id"], lane, i, selections)
        for arm in ARMS:
            _verify(_path(root, arm, "selection.json"), selections[arm])
        if write:
            _write(root / "barrier.json", barrier)

        rows = {}
        for arm in ARMS:
            self._confirm(exp)
            _verify(root / "barrier.json", barrier)
            for owner in ARMS:
                _verify(_path(root, owner, "selection.json"), selections[owner])
                if write:
                    journals[owner].verify()
            location = _path(root, arm)
            path = location / "outcome.json"
            journal = journals[arm]
            journal.barrier = _digest(barrier)
            start = _time()
            sel = selections[arm]
            timing = times[arm]
            if write:
                if timing["wall_ns"] >= 60 * 10**9:
                    raise ValueError("research budget exhausted")
                outcome = _score(lane, i, arm, sel, journal, parts["outer"])
                for k, v in _elapsed(start).items():
                    timing[k] += v
            else:
                outcome = _consume(sel, journal, parts["outer"])
                usage = _read(path)["usage"]
                timing = {k: usage[k] for k in timing}
            self._confirm(exp)
            _verify(root / "barrier.json", barrier)
            row = rows[arm] = _outcome(sel, journal, outcome, timing, barrier)
            if write:
                _write(path, row)
            else:
                _verify(path, row)
        regime = "UP" if parts["train"][-1] > parts["train"][0] else "DOWN_OR_FLAT"
        return {
            "block": i,
            "phase": "COLD" if not i else "LATER",
            "regime": regime,
            "window": window,
            "barrier": _digest(barrier),
            "arms": rows,
        }
