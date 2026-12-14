"""Bind a registered M06 experiment attempt to M10 admission gate evidence."""

from __future__ import annotations

from datetime import datetime

from poc.research.synthetic_admission import Finding, Gate, GateEvidence
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)


class RegisteredEvidenceRejected(RuntimeError):
    """Raised when an attempt cannot back admission evidence."""


def experiment_artifact(
    register: SyntheticExperimentRegister, *, protocol_id: str, attempt_id: str
) -> str:
    """Return the stored evidence digest of a completed, evidenced attempt."""
    for record in register.attempts(protocol_id):
        if record.attempt_id != attempt_id:
            continue
        outcome = record.outcome
        if outcome is None:
            raise RegisteredEvidenceRejected("attempt has not finished")
        if outcome.kind is not OutcomeKind.COMPLETED:
            raise RegisteredEvidenceRejected("failed or cancelled attempt cannot back a gate")
        try:
            register.evidence(outcome.detail)
        except KeyError as error:
            raise RegisteredEvidenceRejected("completed attempt has no evidence payload") from error
        return outcome.detail
    raise RegisteredEvidenceRejected("attempt is not registered under the protocol")


def gate_evidence_from_attempt(
    register: SyntheticExperimentRegister,
    *,
    gate: Gate,
    protocol_id: str,
    attempt_id: str,
    version: str,
    observed_at: datetime,
    expires_at: datetime,
) -> GateEvidence:
    """Build passing gate evidence whose artifact is the registered experiment digest."""
    artifact = experiment_artifact(register, protocol_id=protocol_id, attempt_id=attempt_id)
    finished = _finished_at(register, protocol_id, attempt_id)
    if observed_at < finished:
        raise RegisteredEvidenceRejected("gate evidence predates the finished attempt")
    return GateEvidence(
        gate=gate,
        finding=Finding.PASS,
        version=version,
        artifact=artifact,
        observed_at=observed_at,
        expires_at=expires_at,
    )


def _finished_at(
    register: SyntheticExperimentRegister, protocol_id: str, attempt_id: str
) -> datetime:
    for record in register.attempts(protocol_id):
        if record.attempt_id == attempt_id and record.outcome is not None:
            return record.outcome.finished_at
    raise RegisteredEvidenceRejected("attempt has not finished")
