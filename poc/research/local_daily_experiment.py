"""Register and run one local daily-bar experiment through the fixed close fixture.

The register is the M06 ledger; snapshots and evidence live in the same local SQLite
file, so a registered attempt can be replayed from what was frozen, nothing else.
"""

from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from poc.backtest.local_daily_close import build_close_version
from poc.backtest.synthetic_close_accounting import (
    CloseStep,
    FixedThreshold,
    FixtureResult,
    accounts_at_next_close,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    FrozenProtocol,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)

RESULT_FORMAT = "aqs-local-close-experiment-v1"


class LocalExperimentRejected(ValueError):
    """The requested local window cannot be frozen and registered as an attempt."""


def _ref(label: str, payload: bytes) -> str:
    return sha256(label.encode("utf-8") + b"\0" + payload).hexdigest()


def _parameters(config: FixedThreshold, start: datetime | None, end: datetime | None) -> bytes:
    return json.dumps(
        [
            "aqs-local-close-params-v1",
            config.initial_cash,
            config.threshold_ticks,
            config.fee_per_change,
            start.isoformat() if start is not None else None,
            end.isoformat() if end is not None else None,
        ],
        separators=(",", ":"),
    ).encode("ascii")


def result_evidence(result: FixtureResult) -> bytes:
    return json.dumps(
        [
            RESULT_FORMAT,
            result.dataset_version,
            [
                result.config.initial_cash,
                result.config.threshold_ticks,
                result.config.fee_per_change,
            ],
            [
                [
                    point.key.symbol,
                    point.key.event_time.isoformat(timespec="microseconds"),
                    point.close_ticks,
                    point.units,
                    point.trade_units,
                    point.fee,
                    point.cash,
                    point.equity,
                ]
                for point in result.points
            ],
            result.total_fees,
            [result.total_return.numerator, result.total_return.denominator],
            [result.max_drawdown.numerator, result.max_drawdown.denominator],
        ],
        separators=(",", ":"),
    ).encode("ascii")


def run_registered_local_experiment(
    csv_path: Path,
    *,
    register_path: Path,
    protocol_id: str,
    attempt_id: str,
    config: FixedThreshold,
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[AttemptOutcome, str | None]:
    """Freeze, register, run, and record one attempt; returns its outcome and evidence ID.

    Registration and outcome time is the last frozen close, so repeating the same
    request reproduces the same protocol, attempt and evidence instead of conflicting.
    """
    version, schedule = build_close_version(csv_path)
    selected = [
        (key, moment)
        for key, moment in schedule
        if (start is None or moment >= start) and (end is None or moment <= end)
    ]
    if len(selected) < 2:
        raise LocalExperimentRejected("at least two trading days are required")
    registered_at = selected[-1][1]

    store = SyntheticSnapshotStore(register_path)
    steps = [
        CloseStep(moment, store.save(version.freeze((key,), as_of=moment)))
        for key, moment in selected
    ]
    parameters = _parameters(config, start, end)
    protocol = FrozenProtocol(
        protocol_id,
        registered_at,
        _ref("local-daily-hypothesis", selected[0][0].symbol.encode("ascii")),
        _ref("fixed-close-fixture", b"accounts-at-next-close"),
        _ref("fixed-threshold-strategy", parameters),
        sha256(parameters).hexdigest(),
        tuple(step.snapshot_id for step in steps),
    )
    register = SyntheticExperimentRegister(register_path)
    register.freeze(protocol, parameters=parameters)
    register.claim_start(attempt_id, protocol_id, started_at=registered_at)

    try:
        result = accounts_at_next_close(store, steps, config)
    except ValueError:
        outcome = AttemptOutcome(registered_at, OutcomeKind.FAILED, StopReason.INVALID_INPUT)
        register.finish(attempt_id, outcome)
        return outcome, None

    evidence = result_evidence(result)
    outcome = AttemptOutcome(registered_at, OutcomeKind.COMPLETED, sha256(evidence).hexdigest())
    register.finish(attempt_id, outcome, evidence=evidence)
    return outcome, outcome.detail
