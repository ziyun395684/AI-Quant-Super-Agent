"""Trusted-host LAB review of frozen nonblind stock evidence; never grants G6 or R."""

import json
from datetime import datetime
from hashlib import sha256

from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger
from poc.backtest.lab_stock_backtest import _label_span, evaluate_backtest
from poc.backtest.lab_stock_evaluation import build_fold_plan, verify_fold_plan
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.research.lab_archive import summarize_attempts
from poc.research.lab_strategy import encode, load_lab_strategy
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_request
from poc.scheduler.task_state import TaskState


def review_stock_archive(
    journal: SyntheticTaskJournal,
    register: SyntheticExperimentRegister,
    registry: LocalStrategyRegistry,
    store: FrozenOHLCVStore,
    reviews: SyntheticReviewLedger,
    archived: dict,
    *,
    now: datetime,
) -> ReviewRecord:
    """Recompute from authoritative task, registry and PIT snapshots, not submitted trades."""
    archive = archived["archive"]
    digest = archived["digest"]
    if sha256(encode(archive)).hexdigest() != digest or archive["scope"] != "LAB_OFFLINE":
        raise ValueError("invalid LAB archive commitment")
    protocol_id = archive["protocol_id"]
    if not isinstance(protocol_id, str) or not protocol_id.startswith("SYNTH-LAB-"):
        raise ValueError("stock LAB protocol required")
    failures = ()
    evidence = {"archive": digest, "protocol": protocol_id, "scope": "STOCK_LAB_NONBLIND"}
    try:
        task = journal.load(archive["task_id"])
        request = load_task_request(journal, task.task_id)
        if (
            request is None
            or request.kind != "lab_backtest"
            or task.state is not TaskState.SUCCEEDED
        ):
            raise ValueError("completed backtest task required")
        strategy = request.payload["strategy"]
        parent = journal.load(request.payload["parent"])
        strategy_digest = sha256(encode(strategy)).hexdigest()
        if (
            parent.state is not TaskState.SUCCEEDED
            or parent.result != strategy_digest
            or task.task_id
            != "lab-" + sha256(f"lab_backtest:{parent.task_id}".encode()).hexdigest()[:60]
            or strategy["protocol_id"] != protocol_id
        ):
            raise ValueError("strategy task lineage mismatch")
        code = load_lab_strategy(registry, register, strategy, expected_digest=strategy_digest)
        protocol = register.protocol(protocol_id)
        params = json.loads(register.evidence(protocol.parameters_ref))
        attempts, count, evaluation = summarize_attempts(
            register, protocol_id, result_digest=task.result, strategy=strategy
        )
        if (
            count != 1
            or evaluation is None
            or (attempts, count, evaluation)
            != (archive["attempts"], archive["attempt_count"], archive["evaluation"])
            or archive["excluded_count"] != 0
        ):
            raise ValueError("archive or attempt ledger mismatch")
        children = set()

        def check_trial(kind, refs, compute):
            manifest = encode(
                {
                    "parent": protocol_id,
                    "kind": kind,
                    "refs": refs,
                    "strategy_digest": strategy_digest,
                }
            )
            ref = sha256(manifest).hexdigest()
            child_id = "SYNTH-WF-" + ref[:40].upper()
            attempt_id = "SYNTH-WF-RUN-" + ref[:40].upper()
            child = register.protocol(child_id)
            (attempt,) = register.attempts(child_id)
            result = compute()
            if (
                child.parameters_ref != ref
                or register.evidence(ref) != manifest
                or attempt.attempt_id != attempt_id
                or attempt.outcome is None
                or attempt.outcome.kind.value != result["status"]
                or (
                    attempt.outcome.kind is OutcomeKind.COMPLETED
                    and register.evidence(attempt.outcome.detail) != encode(result)
                )
            ):
                raise ValueError("diagnostic recomputation mismatch")
            children.add(child_id)
            return {**result, "attempt_id": attempt_id, "protocol_id": child_id}

        def sessions(refs, cutoff):
            return tuple(
                store.get(ref, decision_time=datetime.fromisoformat(cutoff)).bar.event_time
                for ref in refs
            )

        policy = params["draft"].get("evaluation_policy") or {}
        if policy.get("version") == "LAB_STOCK_EVAL_V2":
            # Audit verifies the stored archive carries the same immutable FoldPlan that the
            # evaluator and archive recomputation used; mismatch is a hard reject.
            ledger = json.loads(register.evidence(task.result))
            plan = ledger.get("fold_plan")
            if not isinstance(plan, dict) or plan.get("schema") != "FOLD_PLAN_V2":
                raise ValueError("fold plan missing in audited ledger")
            verified = verify_fold_plan(plan)
            expected_plan = build_fold_plan(
                n_train=len(params["draft"]["train"]),
                policy=policy,
                label_span=_label_span(params["draft"], policy),
                **(
                    {"max_holding": params["draft"]["horizon"]}
                    if type(params["draft"].get("horizon")) is int
                    else {}
                ),
            )
            if expected_plan["plan_digest"] != verified["plan_digest"]:
                raise ValueError("fold plan digest mismatch")
        expected = evaluate_backtest(
            code,
            params,
            strategy,
            store=store,
            train_sessions=sessions(params["draft"]["train"], params["train_cutoff"]),
            oos_sessions=sessions(params["oos"], params["oos_cutoff"]),
            record_run=check_trial,
        )
        # Enumerate the ledger, not just the reported diagnostic list.
        actual = set()
        for child_id in register.protocol_ids():
            if child_id.startswith("SYNTH-WF-"):
                child = register.protocol(child_id)
                manifest = json.loads(register.evidence(child.parameters_ref))
                if manifest["parent"] == protocol_id:
                    actual.add(child_id)
        if actual != children or expected != register.evidence(task.result):
            raise ValueError("omitted trial or recomputation mismatch")
        evidence.update(result=task.result, children=sorted(children), strategy=strategy_digest)
    except (KeyError, ValueError, TypeError, LookupError):
        failures = ("STOCK_EVIDENCE_RECOMPUTATION_FAILED",)
    # Even matching nonblind fixture results are not independent blind-test evidence.
    decision = ReviewDecision.REJECT if failures else ReviewDecision.INCONCLUSIVE
    evidence_digest = sha256(encode(evidence)).hexdigest()
    review_id = (
        "SYNTH-STOCK-"
        + sha256(encode([digest, evidence_digest, decision.value])).hexdigest()[:32].upper()
    )
    try:
        return reviews.get(review_id)
    except KeyError:
        pass
    record = ReviewRecord(
        review_id=review_id,
        candidate_id=protocol_id,
        reviewer_id="SYNTH-A06",
        submission_digest=digest,
        evidence_digest=sha256(encode(evidence)).hexdigest(),
        decision=decision,
        hard_failures=failures,
        reason_code=failures[0] if failures else "BLIND_REVIEW_NOT_RUN",
        created_at=now,
    )
    reviews.append(record)
    return record
