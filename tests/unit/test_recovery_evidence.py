from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from poc.security.recovery import (
    CheckEvidence,
    InvalidRecoveryEvidence,
    RecoveryCheck,
    RecoveryEvidence,
    verify_recovery_evidence,
)

STOPPED = datetime(2026, 12, 12, 0, 0, tzinfo=UTC)
NOW = STOPPED + timedelta(seconds=5)
EXPIRES = NOW + timedelta(seconds=5)
FENCE = 1
PROOF = RecoveryEvidence(
    FENCE, tuple(CheckEvidence(check, True, "a" * 64, STOPPED, EXPIRES) for check in RecoveryCheck)
)


def _verify(proof):
    return verify_recovery_evidence(proof, expected_fence=FENCE, stopped_at=STOPPED, now=NOW)


def test_digest_is_order_and_offset_independent_and_content_bound():
    local = timezone(timedelta(hours=8))
    reordered = RecoveryEvidence(
        FENCE,
        tuple(
            replace(item, observed_at=item.observed_at.astimezone(local))
            for item in reversed(PROOF.checks)
        ),
    )
    assert _verify(PROOF) == _verify(reordered)
    changed = replace(PROOF.checks[0], artifact_sha256="b" * 64)
    assert _verify(PROOF) != _verify(replace(PROOF, checks=(changed, *PROOF.checks[1:])))


@pytest.mark.parametrize(
    "proof",
    [
        replace(PROOF, stop_fence=0),
        replace(PROOF, stop_fence=True),
        replace(PROOF, checks=PROOF.checks[1:]),
        replace(PROOF, checks=(*PROOF.checks[1:], PROOF.checks[1])),
        replace(PROOF, checks=list(PROOF.checks)),
    ],
)
def test_invalid_set_and_round_are_rejected(proof):
    with pytest.raises(InvalidRecoveryEvidence):
        _verify(proof)


@pytest.mark.parametrize(
    "changes",
    [
        {"check": "root_cause"},
        {"passed": False},
        {"passed": 1},
        {"artifact_sha256": "bad digest"},
        {"observed_at": STOPPED - timedelta(microseconds=1)},
        {"observed_at": STOPPED.replace(tzinfo=None)},
        {"observed_at": NOW + timedelta(microseconds=1)},
        {"valid_until": NOW},
    ],
)
def test_invalid_individual_check_prevents_recovery(changes):
    proof = replace(PROOF, checks=(replace(PROOF.checks[0], **changes), *PROOF.checks[1:]))
    with pytest.raises(InvalidRecoveryEvidence):
        _verify(proof)


@pytest.mark.parametrize(
    "changes",
    [
        {"observed_at": datetime.min.replace(tzinfo=timezone(timedelta(hours=8)))},
        {"valid_until": datetime.max.replace(tzinfo=timezone(-timedelta(hours=8)))},
    ],
)
def test_unrepresentable_utc_evidence_time_is_rejected(changes):
    proof = replace(PROOF, checks=(replace(PROOF.checks[0], **changes), *PROOF.checks[1:]))
    with pytest.raises(InvalidRecoveryEvidence, match="valid UTC instant"):
        _verify(proof)
