from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.registered_experiment_evidence import (
    RegisteredEvidenceRejected,
    experiment_artifact,
    gate_evidence_from_attempt,
)
from poc.research.synthetic_admission import (
    BundleRejected,
    Finding,
    Gate,
    GateEvidence,
    check_research_evidence,
    prerequisite_digest,
)
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    SyntheticExperimentRegister,
)

NOW = datetime(2025, 2, 1, tzinfo=UTC)
VERSION = sha256(b"version").hexdigest()
PROTOCOL = "SYNTH-REGISTERED-GATE"
ATTEMPT = "SYNTH-REGISTERED-ATTEMPT"
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=700, fee_per_change=100)

CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,715,720,725,710,1000,720000
2025-01-03,600000,721,735,740,720,1200,882000
2025-01-06,600000,736,735,740,730,900,661500
2025-01-07,600000,734,745,750,730,1100,819500
"""


def registered(tmp_path: Path, attempt: str = ATTEMPT) -> tuple[Path, str]:
    source = tmp_path / "600000.csv"
    source.write_text(CSV, encoding="utf-8")
    database = tmp_path / "register.sqlite"
    _, digest = run_registered_local_experiment(
        source,
        register_path=database,
        protocol_id=PROTOCOL,
        attempt_id=attempt,
        config=CONFIG,
    )
    assert digest is not None
    return database, digest


def test_registered_experiment_backs_admission_gate(tmp_path: Path) -> None:
    database, digest = registered(tmp_path)
    register = SyntheticExperimentRegister(database)
    evidence = gate_evidence_from_attempt(
        register,
        gate=Gate.G5,
        protocol_id=PROTOCOL,
        attempt_id=ATTEMPT,
        version=VERSION,
        observed_at=NOW,
        expires_at=NOW + timedelta(days=5),
    )
    assert evidence.artifact == digest

    others = tuple(
        GateEvidence(
            gate=gate,
            finding=Finding.PASS,
            version=VERSION,
            artifact=sha256(gate.value.encode()).hexdigest(),
            observed_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(days=5),
        )
        for gate in (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G6, Gate.G7_A)
    )
    bounded = prerequisite_digest((*others, evidence))
    approval = GateEvidence(
        gate=Gate.R,
        finding=Finding.PASS,
        version=VERSION,
        artifact=sha256(b"review").hexdigest(),
        observed_at=NOW,
        expires_at=NOW + timedelta(days=5),
        prerequisites=bounded,
    )
    assert check_research_evidence(VERSION, (*others, evidence, approval), now=NOW) == bounded

    fabricated = GateEvidence(
        gate=Gate.G5,
        finding=Finding.PASS,
        version=VERSION,
        artifact=sha256(b"fabricated").hexdigest(),
        observed_at=NOW,
        expires_at=NOW + timedelta(days=5),
    )
    with pytest.raises(BundleRejected, match="does not cover"):
        check_research_evidence(VERSION, (*others, fabricated, approval), now=NOW)


def test_unfinished_attempt_cannot_back_a_gate(tmp_path: Path) -> None:
    database, _ = registered(tmp_path)
    register = SyntheticExperimentRegister(database)
    register.claim_start("SYNTH-SECOND", PROTOCOL, started_at=NOW)
    with pytest.raises(RegisteredEvidenceRejected, match="has not finished"):
        experiment_artifact(register, protocol_id=PROTOCOL, attempt_id="SYNTH-SECOND")


def test_failed_attempt_cannot_back_a_gate(tmp_path: Path) -> None:
    database, _ = registered(tmp_path)
    register = SyntheticExperimentRegister(database)
    register.claim_start("SYNTH-SECOND", PROTOCOL, started_at=NOW)
    register.finish(
        "SYNTH-SECOND",
        AttemptOutcome(NOW + timedelta(minutes=1), OutcomeKind.FAILED, "FIXTURE_ERROR"),
    )
    with pytest.raises(RegisteredEvidenceRejected, match="failed or cancelled"):
        experiment_artifact(register, protocol_id=PROTOCOL, attempt_id="SYNTH-SECOND")


def test_unknown_attempt_is_rejected(tmp_path: Path) -> None:
    database, _ = registered(tmp_path)
    register = SyntheticExperimentRegister(database)
    with pytest.raises(RegisteredEvidenceRejected, match="not registered"):
        experiment_artifact(register, protocol_id=PROTOCOL, attempt_id="SYNTH-MISSING")


def test_evidence_cannot_predate_the_finished_attempt(tmp_path: Path) -> None:
    database, _ = registered(tmp_path)
    register = SyntheticExperimentRegister(database)
    with pytest.raises(RegisteredEvidenceRejected, match="predates"):
        gate_evidence_from_attempt(
            register,
            gate=Gate.G5,
            protocol_id=PROTOCOL,
            attempt_id=ATTEMPT,
            version=VERSION,
            observed_at=NOW - timedelta(days=30),
            expires_at=NOW + timedelta(days=5),
        )
