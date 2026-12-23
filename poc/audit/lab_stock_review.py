"""Trusted-host LAB review of frozen nonblind stock evidence; never grants G6 or R."""

import json
import sqlite3
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from sqlalchemy import URL, create_engine
from sqlalchemy.exc import SQLAlchemyError

from poc.audit.frozen_stock import frozen_inputs
from poc.audit.stock_postings import verify_postings
from poc.audit.stock_reconciliation import StockMismatch, reconcile_stock_windows
from poc.audit.synthetic_review import ReviewRecord, SyntheticReviewLedger
from poc.audit.synthetic_review_service import StockReviewService
from poc.backtest.lab_stock_backtest import build_registered_fold_plan, evaluate_backtest
from poc.backtest.lab_stock_evaluation import verify_fold_plan
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.replay.lab_stock_replay import replay_stock_fixture
from poc.research.lab_archive import summarize_attempts
from poc.research.lab_strategy import encode, load_lab_strategy
from poc.research.local_strategy_registry import LocalStrategyRegistry
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)
from poc.scheduler.agent_roster import AgentId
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
    reviewer: AgentId = AgentId.A06,
) -> ReviewRecord:
    """Recompute from authoritative task, registry and PIT snapshots, not submitted trades."""
    service = StockReviewService(reviews, reviewer=reviewer)
    source = Path(journal.engine.url.database)
    if not source.samefile(register._path) or not source.samefile(registry._path):
        raise ValueError("registration and strategy must belong to this task database")
    archive = json.loads(encode(archived["archive"]))
    digest = archived["digest"]
    if sha256(encode(archive)).hexdigest() != digest or archive["scope"] != "LAB_OFFLINE":
        raise ValueError("invalid LAB archive commitment")
    protocol_id = archive["protocol_id"]
    if not isinstance(protocol_id, str) or not protocol_id.startswith("SYNTH-LAB-"):
        raise ValueError("stock LAB protocol required")
    report = {
        "schema": "StockArchiveAudit.v1",
        "archive": digest,
        "protocol": protocol_id,
        "scope": "STOCK_LAB_NONBLIND",
        "original_engine": "NOT_VERIFIED",
        "independent_accounting": "NOT_VERIFIED",
        "event_comparison": "NOT_VERIFIED",
    }
    failure = None
    try:
        with frozen_inputs(reviews, source, store.path) as (db, bars):
            engine = create_engine(URL.create("sqlite", database=str(db)))
            try:
                _audit(
                    SyntheticTaskJournal(engine),
                    SyntheticExperimentRegister(db),
                    LocalStrategyRegistry(db),
                    FrozenOHLCVStore(bars),
                    archive,
                    report,
                    live_journal=journal,
                )
            except StockMismatch as exc:
                failure = exc.code
            except (
                LookupError,
                ValueError,
                TypeError,
                ArithmeticError,
                sqlite3.Error,
                SQLAlchemyError,
            ):
                failure = "STOCK_EVIDENCE_RECOMPUTATION_FAILED"
            finally:
                engine.dispose()
    except (FileNotFoundError, sqlite3.Error):
        failure = "STOCK_INPUT_UNAVAILABLE"
    return service._publish(protocol_id, digest, report, now, failure)


def _registered(register, parent):
    inventory = {}
    for candidate in register.protocol_ids():
        if candidate == parent:
            continue
        child = register.protocol(candidate)
        # Use the frozen parent reference, not a convention for naming successful trials.
        payload = json.loads(register.evidence(child.parameters_ref))
        if not isinstance(payload, dict):
            raise TypeError("unknown protocol ownership")
        if payload.get("parent") == parent:
            inventory[candidate] = [
                {
                    "id": a.attempt_id,
                    "state": a.outcome.kind.value if a.outcome else "STARTED",
                    "detail": a.outcome.detail if a.outcome else None,
                }
                for a in register.attempts(candidate)
            ]
    return inventory


def _audit(journal, register, registry, store, archive, evidence, *, live_journal):
    protocol_id = archive["protocol_id"]
    with journal.engine.connect() as conn:
        stored = conn.exec_driver_sql(
            "SELECT payload FROM aqs_lab_archives WHERE digest=?", (evidence["archive"],)
        ).one()
        if stored[0] != encode(archive):
            raise ValueError("submission is not the published archive")
    evidence["registered"] = _registered(register, protocol_id)
    task = journal.load(archive["task_id"])
    request = load_task_request(journal, task.task_id)
    if request is None or request.kind != "lab_backtest" or task.state is not TaskState.SUCCEEDED:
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
    (parent_attempt,) = register.attempts(protocol_id)
    if (
        protocol_id != "SYNTH-LAB-" + protocol.parameters_ref[:40].upper()
        or parent_attempt.attempt_id != "SYNTH-LAB-RUN-" + protocol.parameters_ref[:32].upper()
        or protocol.frozen_at != datetime.fromisoformat(params["oos_cutoff"])
        or protocol.hypothesis_ref != sha256(encode(params["draft"])).hexdigest()
        or protocol.evaluation_ref != sha256(b"lab-nonblind-oos-v1").hexdigest()
        or protocol.strategy_ref != sha256(b"lab-strategy-pending-v1").hexdigest()
        or protocol.snapshot_ids != tuple(sorted(params["draft"]["train"] + params["oos"]))
    ):
        raise ValueError("frozen protocol mismatch")
    evidence["attempt"] = parent_attempt.attempt_id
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
            or child.frozen_at != protocol.frozen_at
            or child.hypothesis_ref != protocol.hypothesis_ref
            or child.evaluation_ref != protocol.evaluation_ref
            or child.strategy_ref != strategy_digest
            or child.snapshot_ids != tuple(sorted(refs))
            or (
                attempt.outcome is not None
                and attempt.outcome.kind is OutcomeKind.FAILED
                and attempt.outcome.detail != StopReason.INVALID_INPUT
            )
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
        expected_plan = build_registered_fold_plan(params["draft"], policy)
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
    if set(evidence["registered"]) != children or expected != register.evidence(task.result):
        raise ValueError("omitted trial or recomputation mismatch")
    evidence.update(
        result=task.result,
        children=sorted(children),
        strategy=strategy_digest,
        original_engine="MATCH",
        version=strategy["version"],
        task=task.task_id,
        mission=archive["mission_id"],
        round_no=archive["round_no"],
    )
    # Freeze the evidence, never the authority. The replay reopens the registered
    # version read-only while the live scheduler fences each atomic close.
    db = Path(journal.engine.url.database).with_name("event.sqlite")
    replay = replay_stock_fixture(
        live_journal,
        store,
        db,
        task.task_id,
        expected_identity=(protocol_id, protocol.parameters_ref, strategy_digest, task.result),
    )
    event = replay["replay"]
    if (
        sha256(encode(event)).hexdigest() != replay["digest"]
        or event["status"] != "RECONCILED"
        or event["strategy_digest"] != strategy_digest
        or event["backtest_digest"] != task.result
        or event["parameters_ref"] != protocol.parameters_ref
        or event["protocol_id"] != protocol_id
        or event["task_id"] != task.task_id
    ):
        raise ValueError("replay identity mismatch")
    evidence["event_digest"] = replay["digest"]
    result = reconcile_stock_windows(
        params=params,
        strategy=strategy,
        store=store,
        ledger=json.loads(expected),
        event_window=event["window"],
        replay=event,
        identity={
            "scope": "LAB_OFFLINE",
            "engine": "lab-stock-clock-replay-v2",
            "protocol_id": protocol_id,
            "task_id": task.task_id,
            "strategy_digest": strategy_digest,
            "parameters_ref": protocol.parameters_ref,
            "backtest_digest": task.result,
            "version": strategy["version"],
            "code_digest": strategy["code_digest"],
            "attempt_id": parent_attempt.attempt_id,
        },
    )
    first = store.get(params["oos"][0], decision_time=protocol.frozen_at)
    verify_postings(db, event, first.dataset_version)
    evidence.update(result)
