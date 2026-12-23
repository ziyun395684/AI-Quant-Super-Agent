"""Host-only nonblind futures evidence replay, separate from the research ledger."""

import json
from dataclasses import replace
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from poc.audit.synthetic_review import ReviewDecision, ReviewRecord, SyntheticReviewLedger
from poc.backtest.lab_futures_backtest import ContractSpec, Quote
from poc.backtest.lab_futures_evaluation import VERSION, _encode, evaluate_futures_fixture
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research.synthetic_experiment_register import OutcomeKind, SyntheticExperimentRegister


def review_futures_fixture(
    database: Path,
    protocol_id: str,
    report: dict,
    reviews: SyntheticReviewLedger,
    *,
    evaluation_config: Path,
    now: datetime,
) -> ReviewRecord:
    """Reproduce the complete frozen family in disposable audit storage, never rerun research.

    Only matching frozen code/config are supported. Both futures accounting engines
    run again; the original M06 attempts and snapshots are read, not modified.
    """
    if not protocol_id.startswith("SYNTH-FUTURES-"):
        raise ValueError("futures LAB protocol required")
    register = SyntheticExperimentRegister(database)
    digest = sha256(_encode(report)).hexdigest()
    evidence = {"scope": "FUTURES_LAB_NONBLIND", "protocol": protocol_id, "report": digest}
    failures = ()
    try:
        original = register.protocol(protocol_id)
        manifest = json.loads(register.evidence(original.parameters_ref))
        if manifest["policy"]["version"] != VERSION:
            raise ValueError("unknown futures policy")
        # ponytail: a bounded scratch database reuses the exact research orchestration;
        # no new research attempts are created in the authoritative database.
        with TemporaryDirectory(prefix="aqs-futures-audit-") as directory:
            scratch = Path(directory) / "recompute.sqlite"
            quote_rows = tuple(
                Quote(**{**q, "day": date.fromisoformat(q["day"])}) for q in manifest["quotes"]
            )
            expected = evaluate_futures_fixture(
                scratch,
                protocol_id,
                ContractSpec(**manifest["spec"]),
                quote_rows,
                calendar=tuple(map(date.fromisoformat, manifest["calendar"])),
                train=tuple(map(date.fromisoformat, manifest["train"])),
                oos=tuple(map(date.fromisoformat, manifest["oos"])),
                initial_cash=manifest["initial_cash"],
                evaluation_config=evaluation_config,
            )
            replay = SyntheticExperimentRegister(scratch)
            frozen = replay.protocol(protocol_id)
            if replace(frozen, frozen_at=original.frozen_at) != original:
                raise ValueError("frozen configuration, code or snapshot mismatch")
            snapshots = SyntheticSnapshotStore(database)
            for ref in original.snapshot_ids:
                snapshots.get(ref).read(decision_time=original.frozen_at)
            actual = {attempt.attempt_id: attempt for attempt in register.attempts(protocol_id)}
            predicted = {attempt.attempt_id: attempt for attempt in replay.attempts(protocol_id)}
            if actual.keys() != predicted.keys():
                raise ValueError("missing or excess futures attempts")
            for aid, attempt in predicted.items():
                outcome = actual[aid].outcome
                if outcome is None or (outcome.kind, outcome.detail) != (
                    attempt.outcome.kind,
                    attempt.outcome.detail,
                ):
                    raise ValueError("futures outcome mismatch")
                if outcome.kind is OutcomeKind.COMPLETED and register.evidence(
                    outcome.detail
                ) != replay.evidence(outcome.detail):
                    raise ValueError("futures accounting evidence mismatch")
            if _encode(report) != _encode(expected):
                raise ValueError("futures report mismatch")
            evidence.update(
                parameters=original.parameters_ref,
                attempts=sorted(actual),
                code=original.strategy_ref,
            )
    except (ValueError, LookupError, TypeError):
        failures = ("FUTURES_EVIDENCE_RECOMPUTATION_FAILED",)
    decision = ReviewDecision.REJECT if failures else ReviewDecision.INCONCLUSIVE
    evidence_digest = sha256(_encode(evidence)).hexdigest()
    review_id = (
        "SYNTH-FUT-AUD-"
        + sha256(_encode([digest, evidence_digest, decision.value])).hexdigest()[:32].upper()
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
        evidence_digest=evidence_digest,
        decision=decision,
        hard_failures=failures,
        reason_code=failures[0] if failures else "BLIND_REVIEW_NOT_RUN",
        created_at=now,
    )
    reviews.append(record)
    return record


def review_deliveries(study, *, now: datetime):
    """Return the independently reconstructed payload for the isolated review journal."""
    from poc.audit.futures_account import encode

    try:
        summary = study.verify()
    except (ValueError, KeyError, IndexError, ArithmeticError, TypeError):
        failures = ("FUTURES_ACCOUNT_MISMATCH",)
        decision = ReviewDecision.REJECT
        summary = {"identity": study.identity, "market": "FUTURES", "decision": "REJECT"}
    else:
        failures = ()
        decision = ReviewDecision.INCONCLUSIVE
    body = encode(summary)
    evidence = sha256(body).hexdigest()
    record = ReviewRecord(
        "SYNTH-DELIVERY-" + evidence[:32].upper(),
        study.candidate,
        "SYNTH-DELIVERY-REVIEWER",
        study.identity,
        evidence,
        decision,
        failures,
        "DELIVERY_NONBLIND",
        now,
    )
    return record, body
