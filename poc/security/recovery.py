"""Recovery proof validation for the trusted safety-control host boundary.

This module validates completeness, freshness and fence binding, not the real
origin of the artifacts. The injected provider owns provenance and revocation.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

_HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)


class RecoveryCheck(StrEnum):
    ROOT_CAUSE = "root_cause"
    CONTROL_HEALTH = "control_health"
    DATA_INTEGRITY = "data_integrity"
    BUDGET_RESOURCES = "budget_resources"
    CHECKPOINT_CODE = "checkpoint_code"
    SIM_ACCOUNT = "sim_account"
    AUTHZ_SANDBOX = "authz_sandbox"
    INDEPENDENT_AUDIT = "independent_audit"


class InvalidRecoveryEvidence(ValueError):
    """A recovery proof is missing, invalid, stale, or points to another round."""


@dataclass(frozen=True)
class CheckEvidence:
    check: RecoveryCheck
    passed: bool
    artifact_sha256: str
    observed_at: datetime
    valid_until: datetime


@dataclass(frozen=True)
class RecoveryEvidence:
    stop_fence: int
    checks: tuple[CheckEvidence, ...]


RecoveryEvidenceProvider = Callable[[int], RecoveryEvidence | None]


def _instant(value: datetime) -> datetime:
    if isinstance(value, datetime):
        try:
            if value.utcoffset() is not None:
                return value.astimezone(UTC)
        except (OverflowError, TypeError, ValueError):
            raise InvalidRecoveryEvidence("evidence timestamp is not a valid UTC instant") from None
    raise InvalidRecoveryEvidence("evidence timestamps must be timezone-aware")


def verify_recovery_evidence(
    proof: RecoveryEvidence, *, expected_fence: int, stopped_at: datetime, now: datetime
) -> str:
    """Return canonical evidence SHA-256 or raise; never trust truthiness as PASS."""
    if (
        not isinstance(proof, RecoveryEvidence)
        or type(proof.stop_fence) is not int
        or proof.stop_fence != expected_fence
    ):
        raise InvalidRecoveryEvidence("evidence must match the current stopped fence")
    if type(proof.checks) is not tuple or len(proof.checks) != len(RecoveryCheck):
        raise InvalidRecoveryEvidence("all independent recovery checks are required")

    earliest = _instant(stopped_at)
    current = _instant(now)
    verified: dict[str, dict[str, str]] = {}
    for item in proof.checks:
        if not isinstance(item, CheckEvidence) or not isinstance(item.check, RecoveryCheck):
            raise InvalidRecoveryEvidence("unknown recovery check")
        name = item.check.value
        if name in verified:
            raise InvalidRecoveryEvidence("duplicate recovery check")
        if item.passed is not True:
            raise InvalidRecoveryEvidence("an independent check did not pass")
        if not isinstance(item.artifact_sha256, str) or not _HASH.fullmatch(item.artifact_sha256):
            raise InvalidRecoveryEvidence("invalid evidence digest")
        observed, expires = _instant(item.observed_at), _instant(item.valid_until)
        if not earliest <= observed <= current < expires:
            raise InvalidRecoveryEvidence("a recovery check is outside its valid time window")
        verified[name] = {
            "sha256": item.artifact_sha256,
            "observed_at": observed.isoformat(),
            "valid_until": expires.isoformat(),
        }

    envelope = {"schema": 1, "stop_fence": expected_fence, "checks": verified}
    return hashlib.sha256(
        json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()
