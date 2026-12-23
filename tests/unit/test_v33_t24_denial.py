"""A veto cannot obscure the independent LAB nonblind restriction."""

from dataclasses import replace

import pytest

from poc.audit.synthetic_review import ReviewDecision, ReviewRejected, SyntheticReviewLedger

from .test_m08_synthetic_review_ledger import record


@pytest.mark.parametrize("reuse_id", [True, False])
def test_v33_t24_nonblind_veto_keeps_both_reasons_and_no_append(tmp_path, reuse_id):
    db = tmp_path / "stock.sqlite"
    ledger = SyntheticReviewLedger(db)
    denied = replace(
        record(decision=ReviewDecision.REJECT, failures=("MISSING_TRIAL",)),
        candidate_id="SYNTH-LAB-STOCK",
    )
    digest = ledger.append(denied)
    request = replace(record("SYNTH-OTHER"), candidate_id=denied.candidate_id)
    if reuse_id:
        request = replace(request, review_id=denied.review_id)
    with pytest.raises(ReviewRejected, match="audit veto") as caught:
        ledger.append(request)
    assert "nonblind review cannot pass" in str(caught.value)
    reopened = SyntheticReviewLedger(db)
    assert reopened.verify() == 1 and reopened.get(denied.review_id) == denied
    assert reopened.append(denied) == digest


def test_v33_t24_other_veto_does_not_imply_nonblind(tmp_path):
    ledger = SyntheticReviewLedger(tmp_path / "stock.sqlite")
    ledger.append(record(decision=ReviewDecision.REJECT, failures=("MISSING_TRIAL",)))
    with pytest.raises(ReviewRejected, match="audit veto") as caught:
        ledger.append(record("SYNTH-NEW"))
    assert "nonblind" not in str(caught.value)
    assert ledger.verify() == 1
