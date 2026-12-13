from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from poc.research.synthetic_admission import (
    BundleRejected,
    Finding,
    Gate,
    GateEvidence,
    check_research_evidence,
    prerequisite_digest,
)

VERSION = "a" * 64
T0 = datetime(2026, 1, 2, tzinfo=UTC)
T1 = T0 + timedelta(days=1)
T2 = T1 + timedelta(days=1)
GATES = tuple(
    GateEvidence(g, Finding.PASS, VERSION, "b" * 64, T0, T2) for g in Gate if g is not Gate.R
)
REVIEW = GateEvidence(Gate.R, Finding.PASS, VERSION, "c" * 64, T1, T2, prerequisite_digest(GATES))


def test_complete_frozen_bundle_matches_in_any_input_order():
    records = tuple(reversed((*GATES, REVIEW)))
    assert check_research_evidence(VERSION, records, now=T1) == prerequisite_digest(GATES)


@pytest.mark.parametrize("missing", list(Gate))
def test_every_gate_including_independent_r_is_required(missing):
    with pytest.raises(BundleRejected, match="independent R"):
        check_research_evidence(
            VERSION, tuple(record for record in (*GATES, REVIEW) if record.gate != missing), now=T1
        )


def test_veto_cannot_be_hidden_by_a_passing_duplicate():
    veto = replace(GATES[-2], finding=Finding.VETO)
    with pytest.raises(BundleRejected, match="veto"):
        check_research_evidence(VERSION, (*GATES, REVIEW, veto), now=T1)
    with pytest.raises(BundleRejected, match="duplicate"):
        check_research_evidence(VERSION, (*GATES, REVIEW, GATES[0]), now=T1)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"artifact": "d" * 64}, "does not cover"),
        ({"version": "d" * 64}, "version mismatch"),
        ({"finding": Finding.INVALIDATED}, "passing"),
        ({"finding": Finding.FAIL}, "passing"),
        ({"expires_at": T1}, "not current"),
        ({"observed_at": T1 + timedelta(seconds=1)}, "not current"),
    ],
)
def test_changed_or_invalid_prerequisites_block_prior_r(change, message):
    with pytest.raises(BundleRejected, match=message):
        check_research_evidence(VERSION, (replace(GATES[0], **change), *GATES[1:], REVIEW), now=T1)


def test_r_must_follow_latest_prerequisite_even_with_matching_digest():
    records = (replace(GATES[0], observed_at=T1), *GATES[1:])
    approval = replace(REVIEW, observed_at=T0, prerequisites=prerequisite_digest(records))
    with pytest.raises(BundleRejected, match="does not cover"):
        check_research_evidence(VERSION, (*records, approval), now=T1)


def test_r_expiration_and_invalid_time_metadata_are_refused():
    with pytest.raises(BundleRejected, match="not current"):
        check_research_evidence(
            VERSION,
            (*GATES, replace(REVIEW, expires_at=T1 + timedelta(seconds=1))),
            now=T1 + timedelta(seconds=1),
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(REVIEW, observed_at=T1.replace(tzinfo=None))
