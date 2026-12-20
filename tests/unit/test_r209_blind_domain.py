from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from threading import Barrier

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCV, FrozenOHLCVStore
from poc.replay.synthetic_matching import SyntheticBar
from poc.research.local_strategy_forge import forge_strategy
from poc.security import blind_worker
from poc.security.blind_execution import (
    BlindExecutionRejected,
    BlindExecutionService,
    BlindResult,
    BlindResultRejected,
    BlindSet,
    build_run_manifest,
    encode_run_manifest,
    parse_blind_result,
    write_blind_set,
)
from poc.security.sandbox_artifacts import (
    InputSlot,
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)
from poc.security.sandbox_fixture_staging import FixtureStaging
from poc.security.synthetic_audit_submission import (
    SubmissionArtifacts,
    SyntheticAuditSubmissions,
)
from poc.security.synthetic_blind_exposure import SyntheticBlindWindow

SHANGHAI = timezone(timedelta(hours=8))
SESSIONS = tuple(datetime(2026, 2, day, 15, tzinfo=SHANGHAI) for day in (2, 3, 4))
CLOSES = (Decimal("10.00"), Decimal("10.20"), Decimal("10.40"))
REFS = ("a" * 64, "b" * 64, "c" * 64)
CANDIDATE = "SYNTH-R209-CANDIDATE-001"
SUBMISSION = "SYNTH-R209-SUBMISSION-001"


def _window() -> SyntheticBlindWindow:
    return SyntheticBlindWindow("SYNTH-R209-SERIES-001", date(2026, 2, 2), date(2026, 2, 5))


def _blind_set(
    *,
    blind_set_id: str = "SYNTH-R209-BLIND-001",
    lineage_id: str = "SYNTH-R209-LINEAGE-001",
    protocol_id: str = "SYNTH-R209-PROTO-001",
    sha256_hex: str = "d" * 64,
) -> BlindSet:
    return BlindSet(
        blind_set_id=blind_set_id,
        lineage_id=lineage_id,
        protocol_id=protocol_id,
        window=_window(),
        sha256=sha256_hex,
        symbol="AAA",
        sessions=SESSIONS,
        refs=REFS,
    )


def test_scope_digest_ignores_lineage_and_protocol_labels() -> None:
    first = _blind_set()
    second = _blind_set(
        blind_set_id="SYNTH-R209-BLIND-002",
        lineage_id="SYNTH-R209-LINEAGE-002",
        protocol_id="SYNTH-R209-PROTO-002",
    )
    assert first.scope_digest == second.scope_digest
    other = _blind_set(blind_set_id="SYNTH-R209-BLIND-003", lineage_id="SYNTH-R209-LINEAGE-003")
    object.__setattr__(other, "symbol", "BBB")
    assert first.scope_digest != other.scope_digest


def test_reserve_is_atomic_and_rejects_same_scope_under_new_labels(tmp_path) -> None:
    database = tmp_path / "ledger.sqlite"
    service = BlindExecutionService(database)
    first = service.reserve(
        _blind_set(), candidate_id=CANDIDATE, submission_digest="e" * 64
    )
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM blind_attempt").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM synthetic_blind_exposure").fetchone()[0] == 1
    second = _blind_set(
        blind_set_id="SYNTH-R209-BLIND-002",
        lineage_id="SYNTH-R209-LINEAGE-002",
        protocol_id="SYNTH-R209-PROTO-002",
    )
    with pytest.raises(BlindExecutionRejected):
        service.reserve(second, candidate_id=CANDIDATE, submission_digest="e" * 64)
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM blind_attempt").fetchone()[0] == 1
        assert first.attempt_id.startswith("SYNTH-R209-")
        assert len(first.authorization_id) == 32


def test_concurrent_reservations_leave_one_attempt(tmp_path) -> None:
    database = tmp_path / "ledger.sqlite"
    service = BlindExecutionService(database)
    barrier = Barrier(4)

    def reserve(index: int) -> bool:
        blind_set = _blind_set()
        barrier.wait()
        try:
            service.reserve(
                blind_set,
                candidate_id=f"SYNTH-R209-CANDIDATE-{index:03d}",
                submission_digest="e" * 64,
            )
        except BlindExecutionRejected:
            return False
        return True

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(reserve, range(4)))
    assert results.count(True) == 1
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM blind_attempt").fetchone()[0] == 1


def test_complete_is_one_shot_and_fail_requires_open_attempt(tmp_path) -> None:
    service = BlindExecutionService(tmp_path / "ledger.sqlite")
    authorization = service.reserve(
        _blind_set(), candidate_id=CANDIDATE, submission_digest="e" * 64
    )
    result = BlindResult(
        attempt_id=authorization.attempt_id,
        status="NOT_EVALUATED",
        outcome=None,
        failure_category="DATA_REJECTED",
        evidence_digest="f" * 64,
    )
    service.complete(authorization, result)
    with pytest.raises(BlindExecutionRejected):
        service.complete(authorization, result)
    with pytest.raises(BlindExecutionRejected):
        service.fail(authorization, "TIMEOUT")


def test_parse_blind_result_whitelists_the_disclosure_schema() -> None:
    attempt = "SYNTH-R209-000000000001"
    raw = json.dumps(
        {
            "schema": 1,
            "attempt_id": attempt,
            "status": "COMPLETED",
            "outcome": "SUPPORTED_ON_FIXTURE",
            "failure_category": None,
            "evidence_digest": "0" * 64,
        },
        sort_keys=True,
    ).encode("ascii")
    parsed = parse_blind_result(raw, expected_attempt_id=attempt)
    assert parsed.outcome == "SUPPORTED_ON_FIXTURE"

    bad_values = (
        {**json.loads(raw), "extra": "raw"},
        {**json.loads(raw), "attempt_id": "SYNTH-R209-OTHER"},
        {**json.loads(raw), "outcome": None, "failure_category": "DATA_REJECTED"},
        {
            **json.loads(raw),
            "status": "NOT_EVALUATED",
            "outcome": None,
            "failure_category": "SOMETHING_ELSE",
        },
    )
    for payload in bad_values:
        with pytest.raises(BlindResultRejected):
            parse_blind_result(
                json.dumps(payload).encode("ascii"), expected_attempt_id=attempt
            )
    for raw_bad in (b"", b"not-json", b"x" * 2049, b'{"schema":1,"x":NaN}'):
        with pytest.raises(BlindResultRejected):
            parse_blind_result(raw_bad, expected_attempt_id=attempt)


def test_run_manifest_has_no_blind_window_or_market_data(tmp_path) -> None:
    service = BlindExecutionService(tmp_path / "ledger.sqlite")
    authorization = service.reserve(
        _blind_set(), candidate_id=CANDIDATE, submission_digest="e" * 64
    )
    manifest = build_run_manifest(authorization, code=b"candidate", parameters=b"parameters")
    assert set(manifest) == {
        "schema",
        "attempt_id",
        "authorization_id",
        "blind_set_id",
        "protocol_id",
        "candidate_id",
        "submission_digest",
        "blind_set_sha256",
        "code_sha256",
        "parameters_sha256",
    }
    encoded = encode_run_manifest(manifest)
    assert b"2026-02" not in encoded and b"SYN_AAA" not in encoded


def _worker_fixture(tmp_path, monkeypatch):
    blind_dir = tmp_path / "blind"
    blind_dir.mkdir()
    database = blind_dir / "blind.sqlite"
    store = FrozenOHLCVStore(database)
    refs: list[str] = []
    for session, close in zip(SESSIONS, CLOSES, strict=True):
        bar = SyntheticBar("SYN_AAA", session, session, close, close, close, close, 1000)
        snapshot = FrozenOHLCV(1, session, session, bar, Decimal("0.01"))
        refs.append(store.save(snapshot))
    write_blind_set(
        database,
        blind_set_id="SYNTH-R209-BLIND-001",
        protocol_id="SYNTH-R209-PROTO-001",
        symbol="AAA",
        sessions=SESSIONS,
        refs=tuple(refs),
    )
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("PRAGMA journal_mode = DELETE")
    db_hash = sha256(database.read_bytes()).hexdigest()

    ledger = tmp_path / "ledger.sqlite"
    code = forge_strategy(
        mode="breakout",
        threshold_ticks=20,
        fee_per_change=5,
        initial_cash=100_000,
        max_drawdown_pct=20,
    ).code.encode("utf-8")
    parameters = json.dumps(
        {
            "schema": 1,
            "initial_cash": 100_000,
            "threshold_ticks": 20,
            "fee_per_change": 5,
            "mode": "breakout",
            "max_drawdown_pct": 20,
            "min_volume_lots": 1,
            "feature": "CLOSE_DELTA",
            "sell_surcharge": 0,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    protocol = json.dumps(
        {"schema": 1, "protocol_id": "SYNTH-R209-PROTO-001", "g6": "NOT_RUN"},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    submission_digest = SyntheticAuditSubmissions(ledger).freeze(
        SUBMISSION,
        CANDIDATE,
        SubmissionArtifacts(code, parameters, b"python-stdlib", protocol),
    )
    service = BlindExecutionService(ledger)
    authorization = service.reserve(
        _blind_set(sha256_hex=db_hash),
        candidate_id=CANDIDATE,
        submission_digest=submission_digest,
    )
    run = build_run_manifest(authorization, code=code, parameters=parameters)
    run_bytes = encode_run_manifest(run)
    staging = FixtureStaging.prepare(
        tmp_path,
        SandboxArtifactManifest(
            SandboxRunScope("r209-unit", "a" * 32, 0),
            (
                InputSlot("input_run", len(run_bytes), sha256(run_bytes).hexdigest()),
                InputSlot("input_code", len(code), sha256(code).hexdigest()),
                InputSlot("input_parameters", len(parameters), sha256(parameters).hexdigest()),
            ),
            (OutputSlot("output_result", 2048),),
        ),
        {"input_run": run_bytes, "input_code": code, "input_parameters": parameters},
    )
    monkeypatch.setattr(blind_worker, "BLIND_DB", database)
    monkeypatch.setattr(blind_worker, "INPUT_DIR", staging.inputs)
    monkeypatch.setattr(blind_worker, "OUTPUT_DIR", staging.outputs)
    return service, authorization, staging


def test_worker_computes_controlled_result_without_raw_data(tmp_path, monkeypatch) -> None:
    service, authorization, staging = _worker_fixture(tmp_path, monkeypatch)
    blind_worker._run_worker()
    batch = staging.collect_after_writer_exit()
    assert [artifact.name for artifact in batch.artifacts] == ["output_result"]
    result = parse_blind_result(
        batch.artifacts[0].data, expected_attempt_id=authorization.attempt_id
    )
    assert result.status == "COMPLETED"
    assert result.outcome in ("SUPPORTED_ON_FIXTURE", "FALSIFIED_ON_FIXTURE")
    assert result.failure_category is None
    service.complete(authorization, result)


def test_worker_reports_only_category_on_input_tamper(tmp_path, monkeypatch) -> None:
    service, authorization, staging = _worker_fixture(tmp_path, monkeypatch)
    (staging.inputs / "input_code").write_bytes(b"not the frozen candidate")
    blind_worker._run_worker()
    raw = (staging.outputs / "output_result").read_bytes()
    result = parse_blind_result(raw, expected_attempt_id=authorization.attempt_id)
    assert result.status == "NOT_EVALUATED"
    assert result.failure_category == "DATA_REJECTED"
    assert result.outcome is None
    assert result.evidence_digest != sha256(raw).hexdigest()
    service.complete(authorization, result)
