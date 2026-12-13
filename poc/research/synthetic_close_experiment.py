"""Run the fixed accounting fixture against preregistered synthetic snapshots."""

import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from poc.backtest.synthetic_close_accounting import (
    CloseStep,
    FixedThreshold,
)
from poc.backtest.synthetic_batch_accounting import reconcile, ReconciliationMismatch
from poc.data.synthetic_pit import NotAvailable
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    FrozenProtocol,
    OutcomeKind,
    RegistrationConflict,
    StopReason,
    SyntheticExperimentRegister,
)

_STRATEGY = sha256(b"synthetic-fixed-threshold-next-close-v1").hexdigest()
_EVALUATION = sha256(b"synthetic-dual-accounting-reconciliation-v2").hexdigest()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _encode_scalar(value: object) -> str | list[int]:
    if isinstance(value, datetime):
        return value.isoformat(timespec="microseconds")
    if isinstance(value, Fraction):
        return [value.numerator, value.denominator]
    raise TypeError("unsupported synthetic evidence value")


def _encode(payload: dict) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=_encode_scalar
    ).encode("ascii")


class SyntheticCloseExperiment:
    def __init__(self, database: Path, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self._register = SyntheticExperimentRegister(database)
        self._snapshots = SyntheticSnapshotStore(database)
        self._clock = clock

    def run(
        self,
        *,
        protocol_id: str,
        attempt_id: str,
        frozen_at: datetime,
        hypothesis_ref: str,
        steps: tuple[CloseStep, ...],
        config: FixedThreshold,
    ) -> str:
        """Return the persisted result digest. An existing attempt never executes twice."""
        if type(steps) is not tuple or not 1 <= len(steps) <= 256:
            raise ValueError("one to 256 ordered synthetic steps required")
        if type(config) is not FixedThreshold or any(type(step) is not CloseStep for step in steps):
            raise ValueError("fixed close fixture inputs required")
        parameters = _encode(
            {"schema": 1, "config": asdict(config), "steps": [asdict(step) for step in steps]}
        )
        protocol = FrozenProtocol(
            protocol_id,
            frozen_at,
            hypothesis_ref,
            _EVALUATION,
            _STRATEGY,
            sha256(parameters).hexdigest(),
            tuple(step.snapshot_id for step in steps),
        )
        self._register.freeze(protocol, parameters=parameters)
        if not self._register.claim_start(attempt_id, protocol_id, started_at=self._clock()):
            raise RegistrationConflict("attempt was already registered")
        try:
            result = reconcile(self._snapshots, steps, config)
            evidence = _encode({"schema": 2, "reconciliation": "EXACT_MATCH", "result": asdict(result)})
        except ReconciliationMismatch as exc:
            diagnostic = _encode({"schema": 1, "kind": "RECONCILIATION_MISMATCH",
                                  "fields": list(exc.differences)})
            self._register.finish(
                attempt_id,
                AttemptOutcome(self._clock(), OutcomeKind.FAILED, StopReason.RECONCILIATION_MISMATCH),
                diagnostic=diagnostic,
            )
            raise
        except (KeyError, NotAvailable, ValueError):
            self._fail(attempt_id, StopReason.INVALID_INPUT)
            raise
        except Exception:
            self._fail(attempt_id, StopReason.FIXTURE_ERROR)
            raise
        digest = sha256(evidence).hexdigest()
        self._register.finish(
            attempt_id,
            AttemptOutcome(self._clock(), OutcomeKind.COMPLETED, digest),
            evidence=evidence,
        )
        return digest

    def _fail(self, attempt_id: str, reason: StopReason) -> None:
        self._register.finish(attempt_id, AttemptOutcome(self._clock(), OutcomeKind.FAILED, reason))
