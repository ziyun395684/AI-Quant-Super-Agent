"""Controlled in-process worker adapter for synthetic delivery fixtures only."""

from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta

from poc.audit.futures_account import DeliveryTape, digest, encode, events
from poc.backtest.futures_experiment import _prepare
from poc.data.local_daily import SHANGHAI
from poc.replay.lab_futures_replay import delivery_decision
from poc.research.futures_strategy import FuturesRule
from poc.security.blind_execution import BlindAuthorization, BlindSet, parse_blind_result
from poc.security.synthetic_blind_exposure import SyntheticBlindWindow

SCOPE = "LAB_OFFLINE_FUTURES_TEST_ONLY"


@dataclass(frozen=True, slots=True)
class FuturesArtifact:
    market: str
    scope: str
    candidate: str
    protocol: str
    version: str
    strategy: FuturesRule
    rules: str
    initial_cash: int
    threshold_bps: int
    holding: int


def artifact_for(study):
    final = study.outer()[-1]
    e = final["evidence"]
    return FuturesArtifact(
        "FUTURES",
        SCOPE,
        study.candidate,
        study.pid,
        final["version"],
        FuturesRule(**e["strategy"]),
        study.rules,
        study.plan.initial_cash,
        e["threshold_bps"],
        study.plan.holding,
    )


def synthetic_set(study, fixture):
    """Bind disjoint later synthetic dates to the already registered chain."""
    frozen = _prepare(fixture)
    if frozen.dates[0] <= study.tape.days[-1] or frozen.root != study.manifest["root"]:
        raise ValueError("fixture overlaps development or belongs to another market")
    for d in fixture.deliveries:
        if not any(encode(asdict(d)) == encode(spec) for spec in study.manifest["deliveries"]):
            raise ValueError("unregistered worker contract")
    if fixture.deliveries[0].spec.contract != study.tape.chain[-1]:
        raise ValueError("worker must continue the last registered delivery")
    # Stable per product, not per strategy, Mission, or caller-provided alias.
    lineage = "SYNTH-DELIVERY-" + digest(frozen.root)[:24].upper()
    window = SyntheticBlindWindow(lineage, frozen.dates[0], frozen.dates[-1] + timedelta(days=1))
    return BlindSet(
        "SYNTH-SET-" + frozen.data_digest[:32].upper(),
        lineage,
        "SYNTH-FP-" + study.pid[:32].upper(),
        window,
        frozen.data_digest,
        frozen.root,
        tuple(datetime.combine(d, time(15), SHANGHAI) for d in frozen.dates),
        tuple(digest([d, frozen.features[study.tape.chain[-1]][d]]) for d in frozen.dates),
    )


def _execute_fixture(authorization, artifact, fixture):
    """Bounded pure calculation, no host path, grant, arbitrary code or raw output."""
    if (
        type(authorization) is not BlindAuthorization
        or type(artifact) is not FuturesArtifact
        or artifact.market != "FUTURES"
        or artifact.scope != SCOPE
        or authorization.candidate_id != artifact.candidate
        or authorization.submission_digest != digest(asdict(artifact))
        or authorization.blind_set_sha256 != digest(asdict(fixture))
    ):
        raise ValueError("wrong worker artifact")
    tape = DeliveryTape(fixture)
    if not 3 <= len(tape.days) <= 60:
        raise ValueError("invalid test window")
    results = tuple(
        events(
            tape,
            tape.days,
            artifact.threshold_bps,
            artifact.holding,
            artifact.initial_cash,
            decision=delivery_decision(asdict(artifact.strategy)),
        )
    )
    outcome = (
        "SUPPORTED_ON_FIXTURE"
        if results[-1]["settlement"]["equity"] > artifact.initial_cash
        else "FALSIFIED_ON_FIXTURE"
    )
    body = {
        "schema": 1,
        "attempt_id": authorization.attempt_id,
        "status": "COMPLETED",
        "outcome": outcome,
        "failure_category": None,
        "evidence_digest": digest(
            [
                authorization.attempt_id,
                authorization.submission_digest,
                authorization.blind_set_sha256,
                results,
            ]
        ),
    }
    return parse_blind_result(encode(body), expected_attempt_id=authorization.attempt_id)


def _dispatch(service, scope, artifact, fixture):
    """Host-only bridge. Reserve first, including failures and abandoned work."""
    grant = service.reserve(
        scope, candidate_id=artifact.candidate, submission_digest=digest(asdict(artifact))
    )
    try:
        result = _execute_fixture(grant, artifact, fixture)
        service.complete(grant, result)
    except (ValueError, TypeError, ArithmeticError, LookupError, RuntimeError):
        service.fail(grant, "EVAL_REJECTED")
        raise ValueError("synthetic worker rejected execution") from None
    return result
