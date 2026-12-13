from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from poc.security.synthetic_audit_submission import (
    SubmissionArtifacts,
    SubmissionMismatch,
    SyntheticAuditSubmissions,
)

SUBMISSION = "SYNTH-SUBMISSION"
CANDIDATE = "SYNTH-VERSION-1"
ARTIFACTS = SubmissionArtifacts(b"fixed code bytes", b"{}", b"[]", b"fixed protocol")


def test_exact_artifacts_verify_after_reopen(tmp_path):
    database = tmp_path / "audit.sqlite"
    index = SyntheticAuditSubmissions(database)
    digest = index.freeze(SUBMISSION, CANDIDATE, ARTIFACTS)
    assert index.freeze(SUBMISSION, CANDIDATE, ARTIFACTS) == digest
    assert SyntheticAuditSubmissions(database).verify(SUBMISSION, CANDIDATE, ARTIFACTS) == digest


@pytest.mark.parametrize("field", ["code", "parameters", "dependencies", "protocol"])
def test_changed_component_rejected_without_replacing_original(tmp_path, field):
    index = SyntheticAuditSubmissions(tmp_path / "audit.sqlite")
    digest = index.freeze(SUBMISSION, CANDIDATE, ARTIFACTS)
    changed = replace(ARTIFACTS, **{field: b"different"})
    for operation in (index.verify, index.freeze):
        with pytest.raises(SubmissionMismatch):
            operation(SUBMISSION, CANDIDATE, changed)
    assert index.verify(SUBMISSION, CANDIDATE, ARTIFACTS) == digest


def test_unknown_submission_and_changed_candidate_are_refused(tmp_path):
    index = SyntheticAuditSubmissions(tmp_path / "audit.sqlite")
    with pytest.raises(SubmissionMismatch):
        index.verify(SUBMISSION, CANDIDATE, ARTIFACTS)
    index.freeze(SUBMISSION, CANDIDATE, ARTIFACTS)
    with pytest.raises(SubmissionMismatch):
        index.verify(SUBMISSION, "SYNTH-VERSION-2", ARTIFACTS)


def test_concurrent_freeze_has_one_winner(tmp_path):
    index = SyntheticAuditSubmissions(tmp_path / "audit.sqlite")
    barrier = Barrier(2, timeout=5)

    def freeze(artifacts):
        barrier.wait()
        try:
            return index.freeze(SUBMISSION, CANDIDATE, artifacts)
        except SubmissionMismatch:
            return None

    variants = (ARTIFACTS, replace(ARTIFACTS, code=b"other code"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        digests = list(pool.map(freeze, variants))
    assert digests.count(None) == 1
    winner = 1 if digests[0] is None else 0
    assert index.verify(SUBMISSION, CANDIDATE, variants[winner]) == digests[winner]
