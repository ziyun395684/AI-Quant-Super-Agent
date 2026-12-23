"""Trusted synchronous controller for a single, bounded LAB research round."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from time import time

from poc.backtest.lab_stock_evaluation import read_stock_assessment, run_stock_assessment
from poc.backtest.outer_study import OuterStudy, preflight_study
from poc.memory.synthetic_store import MemoryRejected
from poc.model_gateway.research_roles_v2 import (
    ResearchRoleV2Rejected,
    RoleBudgetExhausted,
    read_role_calls,
)
from poc.research.autonomous_mission import _NodeAbort
from poc.research.hypothesis_contract import assess_stock_risk
from poc.research.mission_service import graph_workload
from poc.research.synthetic_invalidation_bridge import PropagationRejected
from poc.research.trial_ledger import TrialLedger
from poc.scheduler.agent_dispatcher import mission_graph
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.discussion import resolve_dissent
from poc.scheduler.task_journal import GraphJournal, GraphStopped
from poc.security.authz import Action
from poc.security.control import OperationBlocked


def _digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def _result(detail, status="PASS"):
    data = json.loads(json.dumps(detail, allow_nan=False))
    return {"status": status, "detail": data, "ref": _digest(data)}


def _reject(reason, status="REJECT", **facts):
    return _result({"reason": reason, **facts}, status)


@dataclass(frozen=True, slots=True)
class ContractGate:
    """Test-only shape check. No arbitrary executor, approval or admission path."""

    owner: AgentId
    expected_candidate: str | None = None

    def inspect(self, owner, candidate, inputs):
        ok = self.owner is owner and (
            self.expected_candidate is None or self.expected_candidate == candidate
        )
        body = {
            "candidate": candidate,
            "source": "CONTRACT_FIXTURE",
            "inputs": inputs,
            "authority": False,
            "executor": owner.value,
        }
        if not ok:
            return _reject("GATE_MISMATCH", **body)
        return _result(body)


@dataclass(frozen=True, slots=True)
class StockGraphHost:
    """One host-approved secondary evaluation. Its calendar must follow V2 discovery."""

    study: OuterStudy
    approval_until: int
    mode: str = "CANDIDATE"
    audit: ContractGate | None = None
    replay: ContractGate | None = None

    @property
    def identity(self):
        raw = asdict(self)
        for name in ("days", "calendar", "visible_at", "g6", "comparison"):
            raw["study"][name] = [day.isoformat() for day in raw["study"][name]]
        return _digest(raw)

    def validate(self, spec, scope):
        mission_graph(self.mode)
        if (
            type(self.study) is not OuterStudy
            or self.study.mission != spec.mission_id
            or self.study.symbol not in scope.symbols
            or spec.limits.rounds != 1
            or spec.model_source != "MOCK"
            or not scope.explore
            or scope.evaluation_config is None
            or type(self.approval_until) is not int
            or self.approval_until < 0
            or not self.study.days
            or not scope.calendar
            or self.study.days[0] <= scope.calendar[-1]
            or self.study.days[-1].timestamp() > time()
            or any(
                g is not None and (type(g) is not ContractGate or type(g.owner) is not AgentId)
                for g in (self.audit, self.replay)
            )
            or self.mode == "EXPLORATION"
            and (self.audit or self.replay)
        ):
            raise ValueError("invalid or overlapping graph scope")


def _now():
    return int(time())


_NODES = {
    "pool": "pool",
    "scan": "opportunity",
    "select": "decision",
    "hypothesis": "hypothesis",
    "split": "split",
    "build": "strategy",
    "evaluate": "backtest",
    "risk": "risk",
    "archive": "archive",
}


class StockGraph:
    """The host retains the live typed objects. Lost execution context never causes redispatch."""

    def __init__(self, service, spec, scope, row, runner):
        self._svc, self._spec, self._scope, self._row, self._runner = (
            service,
            spec,
            scope,
            row,
            runner,
        )
        self._host = scope.graph
        self._mission = spec.mission_id
        self._train, self._oos = runner._windows[0]
        self._lineage = Path(scope.memory_database or runner._db)
        self._paths = {
            "ledger_path": self._lineage.with_suffix(".family.sqlite"),
            "execution_path": self._lineage.with_suffix(".execution.sqlite"),
        }
        self._journal = GraphJournal(
            runner._db.with_suffix(".graph.sqlite"), clock=_now, archive_usage=self._archive_usage
        )
        self._runner._dispatch_guard = self._guard
        self._nodes = mission_graph(self._host.mode)
        self._until = min(self._host.approval_until, int(row.started + spec.limits.wall_seconds))
        self._binding = _digest([spec.digest, scope.identity, row.fence, row.mode_revision])
        self._journal.register(
            self._mission,
            mode=self._host.mode,
            now=_now(),
            approval_until=self._until,
            binding=self._binding,
        )
        self._calls = []
        self._stage = {
            "adopted": (),
            "exploration": {
                "pool": sorted(scope.symbols),
                "screening": None,
                "history": {},
                "ranking": [],
                "prior": None,
                "comparison": None,
                "capability_request": None,
                "spent_before": 0,
                "training_receipt": None,
            },
        }
        self._last = None

    def read(self):
        self._svc._require(Action.VIEW_AUTHORIZED_PROGRESS)
        state = self._journal.read(self._mission)
        if state["binding"] != self._binding:
            raise ValueError("controller binding mismatch")
        return state

    def pause(self):
        self._svc._require(Action.PAUSE_ABNORMAL_TASK)
        return self._journal.pause(self._mission, now=_now())

    def resume(self):
        self._svc._require(Action.ASSIGN_RESEARCH_TASK)
        state = self.read()
        if state["status"] == "STOPPED":
            self._svc._require(Action.RECOVER_GLOBAL_RUN)
            # Independent safety recovery is external. Never reuse a pre-stop grant.
            snap = self._scope.control.snapshot()
            if snap.status != "RUNNING":
                raise OperationBlocked("independent recovery required")
        else:
            self._guard(check_time=False)
        return self._journal.resume(self._mission, now=_now())

    def stop(self):
        self._svc.stop(self._mission)
        return self._journal.stop(self._mission, now=_now())

    def _guard(self, *, check_time=True, recovery=False):
        self._svc._require(Action.ASSIGN_RESEARCH_TASK)
        if recovery:
            if self._scope.control.snapshot().status != "RUNNING":
                raise GraphStopped
            return
        try:
            with self._scope.control.engine.begin() as conn:
                self._runner._control.assert_allowed(conn, self._row.fence)
        except OperationBlocked as exc:
            raise GraphStopped from exc
        if check_time:
            self._journal.require_dispatch(self._mission, now=_now())

    def step(self):
        before = self.read()
        if before["status"] != "RUNNING":
            return before
        self._svc._require(Action.ASSIGN_RESEARCH_TASK)
        if self._scope.control.snapshot().status != "RUNNING":
            return self._journal.stop(self._mission, now=_now())
        result = self._journal.step(self._mission, now=_now(), handler=self._dispatch)
        if result["outputs"]:
            self._last = {k: v["digest"] for k, v in result["outputs"].items()}
        return result

    def run(self):
        for _ in range(len(self._nodes) + 2):
            state = self.read()
            if state["status"] != "RUNNING":
                return state
            after = self.step()
            if after["version"] == state["version"]:
                return after  # active lease, recovery is bounded by its deadline
        raise RuntimeError("graph failed to converge")

    def _dispatch(self, name, inputs, prior_error):
        if name != "archive" or prior_error:
            return self._node(name, inputs, prior_error)
        # A09 itself can be rejected. Its single durable receipt must then
        # serve as failure custody; never request another disposition.
        try:
            result = self._node(name, inputs, prior_error)
        except (ValueError, LookupError, ArithmeticError, OSError, sqlite3.Error) as exc:
            result = _reject("ARCHIVE_" + type(exc).__name__, "ERROR")
        if result["status"] == "PASS":
            return result
        self._guard()
        failure = self._archive(inputs, result["detail"]["reason"])
        return _result({**failure["detail"], "refusal": result}, result["status"])

    def _node(self, name, inputs, prior_error):
        seq = next(i for i, n in enumerate(self._nodes, 1) if n.name == name)
        task_id = self._runner._task_id(1, seq, name)
        if name == "archive" and prior_error:
            self._guard(check_time=False, recovery=True)
            return self._archive(inputs, prior_error)
        self._guard()
        if inputs and any((self._last or {}).get(k) != v for k, v in inputs.items()):
            return _reject("INTERRUPTED_CONTEXT", "ERROR")
        run = lambda: self._perform(name, inputs, seq, task_id)
        try:
            payload = self._runner._memory_guard(
                task_id, self._train[-1], () if name == "select" else self._stage["adopted"], run
            )
            self._guard()
            # The family may have filled while an executor (including A09)
            # was running. Preserve its usage, never publish a new success.
            if (
                payload["status"] == "PASS"
                and name in ("risk", "audit", "replay", "archive", "decide")
                and self._limit_reached()
            ):
                return _reject("FAMILY_LIMIT", "ERROR")
            return payload
        except (MemoryRejected, PropagationRejected):
            return _reject("MEMORY_DEPENDENCY_INVALID", source="NOT_EXECUTED")
        except _NodeAbort as exc:
            return _reject(
                exc.reason,
                exc.status if exc.status in ("NO_OP", "CANCELLED") else "REJECT",
                codes=list(exc.codes),
                receipt=exc.digest,
            )
        except RoleBudgetExhausted:
            return _reject("BUDGET_EXHAUSTED")
        except ResearchRoleV2Rejected as exc:
            return _reject(exc.code, "ERROR")
        except OperationBlocked as exc:
            raise GraphStopped from exc

    def _v2(self, name, seq, task_id):
        return self._runner._execute_node(
            _NODES[name],
            1,
            seq,
            task_id,
            self._train,
            self._oos,
            None,
            self._stage,
            self._calls,
            self._lineage,
        )

    def _perform(self, name, inputs, seq, task_id):
        stage = self._stage
        if name in ("pool", "build", "evaluate"):
            try:
                workload = graph_workload(self._host.study, self._spec.limits)
                study = workload["study"]
                if study["over_family_limit"]:
                    return _reject("STUDY_UNAVAILABLE", cause="FAMILY_LIMIT")
                if workload["over_budget"]:
                    return _reject(
                        "BUDGET_EXHAUSTED",
                        phase="PREFLIGHT",
                        target="build",
                        executed=False,
                        workload=workload,
                    )
                required = preflight_study(
                    replace(self._host.study, assessment=True), **self._paths
                )
                if required != (study["statistical_trials"], study["compute_runs"]):
                    raise ValueError("inconsistent study requirements")
            except ValueError as exc:
                return _reject("STUDY_UNAVAILABLE", cause=str(exc)[:150])
            self._guard()
        if name == "build" and stage["candidate"].symbol != self._host.study.symbol:
            return _reject("STUDY_SYMBOL_MISMATCH")
        if name in ("audit", "replay", "archive", "decide"):
            self._verify_pair()
            if self._limit_reached():
                return _reject("FAMILY_LIMIT", "ERROR")
        if name in ("audit", "replay"):
            gate = getattr(self._host, name)
            owner = AgentId.A06 if name == "audit" else AgentId.A08
            if gate is None:
                return _reject("MISSING_" + owner.value, "MISSING", source="MISSING")
            self._guard()
            return gate.inspect(owner, self._candidate, inputs)
        if name == "decide":
            return _result(
                {
                    "action": "WAIT_NEW_DATA",
                    "evidence": inputs,
                    "new_information": False,
                    "reason": "CONSUMED_DATA",
                    "remaining_trials": 0,
                    "promotion_allowed": False,
                }
            )
        if name == "archive":
            self._guard()
        digest, summary, body, _, _ = self._v2(name, seq, task_id)
        if name == "evaluate":
            self._guard()
            report = run_stock_assessment(self._host.study, guard=self._guard, **self._paths)
            if not report["protocol_id"]:
                return _reject(report["status"], feedback=report["feedback"])
            self._assessment = report
            self._candidate = _digest([digest, stage["spec_digest"], report["protocol_id"]])
            return _result(
                {
                    "candidate": self._candidate,
                    "candidate_evidence": digest,
                    "summary": stage["outcome"]["summary"],
                    "protocol_id": report["protocol_id"],
                    "assessment_digest": _digest(report),
                    "compute_runs": workload["candidate"]["compute_runs"] + report["compute_runs"],
                    "statistical_trials": workload["candidate"]["statistical_trials"]
                    + report["statistical_trials"],
                }
            )
        if name == "risk":
            return self._risk(digest, inputs)
        if name == "archive":
            self._verify_pair()
            return self._archive(inputs, None)
        if name == "select":
            action = stage["decision_action"]
            if action in ("NO_OP", "STOP", "PAUSE", "WAIT_NEW_DATA"):
                return _reject(
                    "A00_" + action, "NO_OP" if action == "NO_OP" else "CANCELLED", decision=body
                )
        return _result({"artifact": digest, "summary": summary, "decision": body})

    def _verify_pair(self):
        report = read_stock_assessment(self._assessment["protocol_id"], **self._paths)
        if _digest(report) != _digest(self._assessment):
            raise ValueError("study changed after evaluation")
        return report

    def _limit_reached(self):
        # The assessment is immutable. Only a live family read can authorize
        # further work. New computations still reserve in TrialLedger.begin.
        book = TrialLedger(self._paths["ledger_path"]).export(self._assessment["protocol_id"])
        return (
            book["family_statistical_trials"] >= book["manifest"]["trial_limit"]
            or book["family_compute_runs"] >= book["manifest"]["compute_limit"]
        )

    def _risk(self, digest, inputs):
        report = self._verify_pair()
        outcome = self._stage["outcome"]
        rows = outcome["rows"]
        peak = rows[0]["equity"]
        drawdown = Fraction(0)
        completed = 0
        held = False
        for row in rows:
            peak = max(peak, row["equity"])
            drawdown = max(drawdown, Fraction(peak - row["equity"], peak))
            if held and row["units"] == 0:
                completed += 1
            held = row["units"] > 0
        review = assess_stock_risk(
            net_return=Fraction(outcome["summary"]["net_return"]),
            max_drawdown=drawdown,
            completed_trades=completed,
        )
        facts = {
            "policy": digest,
            "assessment": report["status"],
            "feedback": report["feedback"],
            "candidate": self._candidate,
            "candidate_completed": completed,
            "max_drawdown": str(drawdown),
        }
        codes = list(review.reason_codes)
        if not completed:
            codes.append("INSUFFICIENT_SAMPLE")
        if (
            report["stop"]
            or report["status"] != "EXPLORATORY_PASS"
            or report["risk"]["status"] != "PASS"
        ):
            codes.append(report["stop_reason"] or "STUDY_FAILED")
        elif self._limit_reached():
            codes.append("FAMILY_LIMIT")
        if codes:
            ref = inputs["evaluate"]
            dissent = resolve_dissent(
                action="REPLICATE",
                evidence=(ref,),
                objections=({"owner": "A07", "evidence": ref, "reason": codes[0]},),
            )
            if dissent["action"] == "STOP":
                return _reject(codes[0], discussion=dissent, **facts)
        return _result(facts)

    def _archive_usage(self, mission):
        calls = read_role_calls(self._scope.control, mission)
        not_sent = [
            c["call_id"] for c in calls if (c["transport"] or {}).get("state") == "NOT_SENT"
        ]
        return {
            "model_calls": len(calls) - len(not_sent),
            "not_sent_calls": not_sent,
            "call_evidence": _digest(calls),
            "call_ids": [c["call_id"] for c in calls],
            "pending_calls": [c["call_id"] for c in calls if c["status"] == "RESERVED"],
        }

    def _archive(self, inputs, reason):
        return _result(
            {
                "failure": bool(reason),
                "reason": reason,
                "inputs": inputs,
                "candidate": getattr(self, "_candidate", None),
                "promotion_allowed": False,
                "missing": ["A06", "A08"],
                **self._archive_usage(self._mission),
                "mode": self._host.mode,
                "disposition": "REJECT" if reason else "LAB_ONLY",
            }
        )
