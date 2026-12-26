"""T40 synthetic bridge tests. No Docker or actual blind sets here."""

import json
from dataclasses import asdict, replace

import pytest

from poc.audit.futures_account import digest
from poc.security import futures_worker
from scripts import t40_isolation as host
from scripts import t40_isolation_research as researcher
from scripts import t40_isolation_worker as worker


def test_t40_real_mission_to_once_only_worker(tmp_path):
    host.prepare(tmp_path)
    researcher.research(tmp_path / "research")
    for case in host.CASES:
        root = tmp_path / case
        host.reserve(tmp_path, case)
        auth, candidate = worker.request(root / "input")
        if case == "cross":
            assert candidate.market == "STOCK"
            # Even when a wrong market carries a matching digest it must fail.
            different = replace(auth, submission_digest=digest(asdict(candidate)))
            with pytest.raises(ValueError, match="wrong worker artifact"):
                futures_worker._execute_fixture(different, candidate, None)
        else:
            panel = worker.fixture(root / "blind")
            with pytest.raises(ValueError, match="wrong worker artifact"):
                futures_worker._execute_fixture(auth, replace(candidate, version="0" * 64), panel)
            with pytest.raises(ValueError, match="wrong worker artifact"):
                futures_worker._execute_fixture(auth, candidate, replace(panel, market="STOCK"))
        # No cross-market access to data, even if the input path does not exist.
        blind = root / ("absent" if case == "cross" else "blind")
        status = worker.evaluate(case, root / "input", blind, root / "output")
        assert status == (74 if case == "interrupted" else 0)
        with pytest.raises(FileExistsError):
            worker.evaluate(case, root / "input", blind, root / "output")
        host.reconcile(tmp_path, case)
        receipt = json.loads((root / "audit.json").read_bytes())
        assert receipt["claims"] == receipt["exposures"] == 1
        assert receipt["repeat_denials"] == 3
        assert (
            receipt["ledger"]
            == {"normal": "COMPLETED", "cross": "FAILED", "interrupted": "RESERVED"}[case]
        )
    public = json.loads((tmp_path / "disclosures/outcomes.json").read_bytes())
    researcher.approved(public)
    assert public["cross"] == {"status": "NOT_EVALUATED", "outcome": None}
    assert "interrupted" not in public
    host.check_stores(tmp_path)
    (tmp_path / "research/failure.log").write_bytes((tmp_path / "normal/blind/marker").read_bytes())
    with pytest.raises(ValueError, match="marker"):
        host.check_stores(tmp_path)


@pytest.mark.parametrize(
    "field", ["equity", "candidate", "attempt_id", "failure_category", "evidence_digest"]
)
def test_t40_minimal_disclosure(field):
    ok = {"status": "COMPLETED", "outcome": "FALSIFIED_ON_FIXTURE"}
    refused = {"status": "NOT_EVALUATED", "outcome": None}
    researcher.approved({"normal": ok, "cross": refused})
    for payload in (
        {"normal": {**ok, field: 0}, "cross": refused},
        {"normal": ok, "cross": ok},
        {"normal": ok, "cross": refused, "interrupted": refused},
    ):
        with pytest.raises(ValueError):
            researcher.approved(payload)


def test_t40_untrusted_run(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    with pytest.raises(ValueError):
        host.run_root(str(tmp_path))
    with pytest.raises(ValueError):
        host.run_root("../../../tmp")
    with pytest.raises(ValueError):
        host.run_root("live01/../live02")
