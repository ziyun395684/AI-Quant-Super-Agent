"""Structural checks for a synthetic V1 research-grade evidence bundle."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256


class Gate(StrEnum):
    G1 = "G1"
    G2 = "G2"
    G3 = "G3"
    G4 = "G4"
    G5 = "G5"
    G6 = "G6"
    G7_A = "G7-A"
    R = "R"


class Finding(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    VETO = "VETO"
    INVALIDATED = "INVALIDATED"


class BundleRejected(ValueError):
    """The supplied evidence cannot support the synthetic structural precheck."""


_PREREQUISITES = tuple(gate for gate in Gate if gate is not Gate.R)


def _digest(value: object) -> None:
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("expected a SHA-256 evidence reference")


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware evidence timestamp required")
    try:
        return value.astimezone(UTC)
    except (OverflowError, ValueError) as exc:
        raise ValueError("evidence timestamp is outside the UTC range") from exc


@dataclass(frozen=True, slots=True)
class GateEvidence:
    gate: Gate
    finding: Finding
    version: str
    artifact: str
    observed_at: datetime
    expires_at: datetime
    prerequisites: str | None = None

    def __post_init__(self) -> None:
        if type(self.gate) is not Gate or type(self.finding) is not Finding:
            raise ValueError("typed gate and finding required")
        _digest(self.version)
        _digest(self.artifact)
        observed, expires = _utc(self.observed_at), _utc(self.expires_at)
        if observed >= expires:
            raise ValueError("invalid gate evidence time window")
        object.__setattr__(self, "observed_at", observed)
        object.__setattr__(self, "expires_at", expires)
        if self.gate is Gate.R and self.finding is Finding.PASS:
            _digest(self.prerequisites)
        elif self.prerequisites is not None:
            raise ValueError("only a passing R binds prerequisite evidence")


def _index(records: tuple[GateEvidence, ...]) -> dict[Gate, GateEvidence]:
    if type(records) is not tuple or any(type(record) is not GateEvidence for record in records):
        raise BundleRejected("typed evidence bundle required")
    if any(record.finding is Finding.VETO for record in records):
        raise BundleRejected("audit veto blocks the bundle")
    indexed = {record.gate: record for record in records}
    if len(indexed) != len(records):
        raise BundleRejected("ambiguous duplicate gate evidence")
    return indexed


def prerequisite_digest(records: tuple[GateEvidence, ...]) -> str:
    """Bind the independent R review to exact prerequisite records in canonical gate order."""
    indexed = _index(records)
    if set(indexed) != set(_PREREQUISITES):
        raise BundleRejected("complete G1–G6 and G7-A evidence required")
    payload = json.dumps(
        [
            [
                record.gate.value,
                record.finding.value,
                record.version,
                record.artifact,
                record.observed_at.isoformat(timespec="microseconds"),
                record.expires_at.isoformat(timespec="microseconds"),
            ]
            for record in (indexed[gate] for gate in _PREREQUISITES)
        ],
        separators=(",", ":"),
    ).encode("ascii")
    return sha256(payload).hexdigest()


def check_research_evidence(
    version: str, records: tuple[GateEvidence, ...], *, now: datetime
) -> str:
    """Return the bound prerequisite digest; do not grant or record any qualification."""
    _digest(version)
    checked_at = _utc(now)
    indexed = _index(records)
    if set(indexed) != set(Gate):
        raise BundleRejected("all research gates and independent R are required")
    for record in indexed.values():
        if record.version != version:
            raise BundleRejected("frozen version mismatch")
        if record.finding is not Finding.PASS:
            raise BundleRejected("all gate evidence must be passing")
        if not record.observed_at <= checked_at < record.expires_at:
            raise BundleRejected("gate evidence is not current")

    prerequisites = tuple(indexed[gate] for gate in _PREREQUISITES)
    digest = prerequisite_digest(prerequisites)
    approval = indexed[Gate.R]
    if approval.prerequisites != digest or approval.observed_at < max(
        record.observed_at for record in prerequisites
    ):
        raise BundleRejected("independent R does not cover these prerequisite records")
    return digest
