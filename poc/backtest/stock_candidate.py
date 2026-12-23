"""Read-only T26 projection of a sealed LAB stock backtest for A07 and A06."""

import json
from copy import deepcopy
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.lab_stock_evaluation import EVALUATION_VERSION
from poc.backtest.local_daily_close import close_ticks
from poc.backtest.stock_assessment import _fold, fold_evidence
from poc.backtest.stock_metric_dictionary import VERSION
from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.replay.stock_plan import _read_only_task
from poc.research.lab_archive import summarize_attempts
from poc.research.lab_strategy import encode, load_lab_strategy
from poc.research.provisional_evaluation_defaults import stock_assessment_policy
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_requests import load_task_request
from poc.scheduler.task_state import TaskState


def _published(journal, archived):
    payload = encode(archived["archive"])
    digest = sha256(payload).hexdigest()
    archive = json.loads(payload)
    key = archive["mission_id"]
    if archive["round_no"] == 2:
        key = "r2:" + key
    with journal.engine.connect() as conn:
        stored = conn.exec_driver_sql(
            "SELECT a.payload FROM aqs_lab_archives a JOIN aqs_lab_selection s "
            "ON s.mission=a.mission WHERE a.mission=? AND a.digest=? "
            "AND s.task_id=? AND s.status='BACKTESTED'",
            (key, digest, archive["task_id"]),
        ).scalar_one_or_none()
    if (
        digest != archived["digest"]
        or stored != payload
        or archive["format"] != "LAB_ARCHIVE_V1"
        or archive["scope"] != "LAB_OFFLINE"
        or archive["terminal_status"] != "BACKTESTED"
        or archive["admission"] != "INELIGIBLE"
        or archive["g6"] != "NOT_RUN"
    ):
        raise ValueError("published nonblind LAB stock archive required")
    return archive, digest


def _strategy(journal, register, registry, archive):
    task = journal.load(archive["task_id"])
    request = load_task_request(journal, task.task_id)
    if task.state is not TaskState.SUCCEEDED or request is None or request.kind != "lab_backtest":
        raise ValueError("completed LAB backtest required")
    parent = journal.load(request.payload["parent"])
    strategy = request.payload["strategy"]
    digest = sha256(encode(strategy)).hexdigest()
    if (
        parent.state is not TaskState.SUCCEEDED
        or parent.result != digest
        or task.task_id
        != "lab-" + sha256(f"lab_backtest:{parent.task_id}".encode()).hexdigest()[:60]
        or archive["method"] != strategy["spec"]["operator"]
        or archive["protocol_id"] != strategy["protocol_id"]
        or archive.get("keys") != strategy.get("keys")
        or archive.get("strategy_attempts", []) != strategy.get("strategy_attempts", [])
    ):
        raise ValueError("backtest strategy lineage mismatch")
    # Verifies the protocol commitment, immutable version, compiled code and self-tests.
    load_lab_strategy(registry, register, strategy, expected_digest=digest)
    attempts, count, evaluation = summarize_attempts(
        register, archive["protocol_id"], result_digest=task.result, strategy=strategy
    )
    if (
        count != 1
        or evaluation is None
        or attempts[0]["attempt_id"] != "SYNTH-LAB-RUN-" + strategy["parameters_ref"][:32].upper()
        or archive["excluded_count"] != 0
        or (attempts, count, evaluation)
        != (archive["attempts"], archive["attempt_count"], archive["evaluation"])
        or archive["failure_codes"] != evaluation["failure_codes"]
    ):
        raise ValueError("archive disagrees with the registered A05 ledger")
    return {
        "task_id": task.task_id,
        "strategy_digest": digest,
        "backtest_digest": task.result,
        "attempt_id": attempts[0]["attempt_id"],
        **{
            k: strategy[k]
            for k in ("protocol_id", "strategy_id", "version", "code_digest", "parameters_ref")
        },
    }


def _check_windows(store, params, ledger):
    draft = params["draft"]
    if (
        draft.get("evaluation_policy", {}).get("version") != EVALUATION_VERSION
        or ledger["symbol"] != draft["symbol"]
        or params["max_oos_evaluations"] != 1
    ):
        raise ValueError("registered enhanced stock evaluation required")
    last = None
    for name, refs, end in (
        ("training", draft["train"], params["train_cutoff"]),
        ("oos", params["oos"], params["oos_cutoff"]),
    ):
        cutoff = datetime.fromisoformat(end)
        for ref, row in zip(refs, ledger[name]["rows"], strict=True):
            snapshot = store.get(ref, decision_time=cutoff)
            bar = snapshot.bar
            if (
                snapshot.snapshot_id != row["ref"]
                or bar.instrument != f"SYN_{draft['symbol']}"
                or bar.event_time != bar.available_at
                or bar.available_at != snapshot.ingested_at
                or bar.event_time.isoformat() != row["time"]
                or close_ticks(bar.close) != row["price"]
                or (last is not None and bar.event_time <= last)
                or bar.event_time > cutoff
            ):
                raise ValueError("backtest row outside the frozen daily window")
            last = bar.event_time
        if name == "oos" and last != cutoff:
            raise ValueError("OOS cutoff differs from the registered close")
        last = cutoff


def _inventory(register, parent):
    # Include failed and unlisted children. A06 independently decides completeness.
    attempts = []
    for protocol_id in register.protocol_ids():
        kind = "STRATEGY"
        if protocol_id != parent:
            ref = register.protocol(protocol_id).parameters_ref
            params = json.loads(register.evidence(ref))
            if params.get("parent") != parent:
                continue
            kind = params["kind"]
        for record in register.attempts(protocol_id):
            outcome = record.outcome
            attempts.append(
                {
                    "id": record.attempt_id,
                    "protocol_id": protocol_id,
                    "kind": kind,
                    "status": outcome.kind.value if outcome else "STARTED",
                    "detail": outcome.detail if outcome else None,
                }
            )
    return attempts


def _diagnostic(item):
    # Only the training diagnostics registered by this candidate were executed.
    window = item.get("window")
    triggered = bool(window and (item["kind"] == "THRESHOLD_PLUS_ONE" or window["fees"]))
    return {
        "attempt_id": item["attempt_id"],
        "result": {
            "protocol_id": item["protocol_id"],
            "code_digest": item.get("code_digest"),
            "status": "EVALUATED" if window else "NOT_EVALUATED",
            "reason": item.get("reason"),
            "triggered": triggered,
            "net_return": window["net_return"] if window else None,
        },
    }


def _assessment(ledger, archive, identity):
    """Use T22 account reconciliation and A07 without running another strategy or OOS."""
    oos = ledger["oos"]
    net = Fraction(oos["net_return"])
    gross = net + Fraction(oos["fees"], oos["initial_cash"])
    evaluation = archive["evaluation"]
    score = {
        **oos,
        **evaluation["oos"],
        "gross_return": str(gross),
        "sample": {"daily_intervals": oos["sessions"] - 1},
        "rows": [{**row, "index": i} for i, row in enumerate(oos["rows"])],
    }
    diagnostics = {d["kind"]: _diagnostic(d) for d in ledger["diagnostics"]}
    policy = stock_assessment_policy(EVALUATION_VERSION, tuple(diagnostics), VERSION)
    version = identity["strategy_digest"]
    binding = {"fold": archive["round_no"], "outer_id": identity["attempt_id"], "version": version}
    fold = {
        **binding,
        "score": score,
        "fits": [{"version": version, "result": ledger["training"]}],
        "diagnostics": diagnostics,
    }
    # Treat the evaluator's return as a receipt. Rebuild its evidence from the
    # original accounts, never from returned labels or a second OOS execution.
    assessment = _fold(deepcopy(fold), deepcopy(policy), limit=False)
    expected = {**binding, **fold_evidence(fold, policy, limit=False)}
    if encode(assessment) != encode(expected):
        raise ValueError("stock assessment does not match the sealed trial and account")
    enhanced = evaluation["stock_evaluation"]
    return {
        **{
            k: assessment[k]
            for k in ("metrics", "stress", "dimensions", "risk", "composite", "composite_reason")
        },
        "metric_policy": policy,
        "sample": enhanced["sample_sufficiency"],
        "evaluable": enhanced["admission_decision"]["status"] == "ADMITTED",
        "net_return": str(net),
        "gross_return": str(gross),
        "fee_erosion": gross > 0 >= net,
    }


def assess_candidate(
    journal: SyntheticTaskJournal, store: FrozenOHLCVStore, archived: dict
) -> dict:
    """Bind descriptive metrics to one published LAB task. Never issue an admission."""
    source = Path(journal.engine.url.database).resolve()
    with _read_only_task(source, source.parent) as (frozen, register, registry):
        archive, digest = _published(frozen, archived)
        identity = _strategy(frozen, register, registry, archive)
        params = json.loads(register.evidence(identity["parameters_ref"]))
        ledger = json.loads(register.evidence(identity["backtest_digest"]))
        _check_windows(store, params, ledger)
        attempts = _inventory(register, identity["protocol_id"])
    return {
        **identity,
        **_assessment(ledger, archive, identity),
        "archive_digest": digest,
        "evaluation_policy": params["draft"]["evaluation_policy"],
        "cost": params["draft"]["cost"],
        "train": params["draft"]["train"],
        "oos": params["oos"],
        "train_cutoff": params["train_cutoff"],
        "oos_cutoff": params["oos_cutoff"],
        "attempts": attempts,
        "statistical_trials": archive["attempt_count"],
        "compute_runs": len(attempts),
        "promotion_allowed": False,
    }
