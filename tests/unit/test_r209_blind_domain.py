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


# T29. Exercise durable identities independently of the container lifecycle.
def _t29_claim(path, data, value="a"):
    return BlindExecutionService(path).reserve(
        data, candidate_id=CANDIDATE, submission_digest=value * 64
    )


def _t29_changed(delta=0):
    from dataclasses import replace

    change = timedelta(days=delta)
    old = _blind_set()
    return replace(
        old,
        blind_set_id="SYNTH-OTHER-SET",
        lineage_id="SYNTH-OTHER-LINE",
        protocol_id="SYNTH-OTHER-PROTOCOL",
        sha256="5" * 64,
        window=SyntheticBlindWindow(
            "SYNTH-OTHER-SERIES", old.window.start + change, old.window.stop + change
        ),
        sessions=tuple(t + change for t in old.sessions),
        refs=("6" * 64, "7" * 64, "8" * 64),
    )


@pytest.mark.parametrize("kind", ["same", "range", "revision", "actual", "shared_snapshot", "file"])
def test_v33_t29_coverage_survives_identity_changes(tmp_path, kind):
    from dataclasses import replace

    path = tmp_path / "authority.db"
    first = _blind_set()
    _t29_claim(path, first)
    alt = _t29_changed(2)
    if kind == "same":
        alt = replace(_t29_changed(), refs=first.refs)
    elif kind == "revision":
        alt = _t29_changed()
    elif kind == "actual":
        alt = replace(_t29_changed(9), sessions=first.sessions)
    elif kind == "shared_snapshot":
        alt = replace(_t29_changed(9), refs=(first.refs[-1], "7" * 64, "8" * 64))
    elif kind == "file":
        alt = replace(_t29_changed(9), sha256=first.sha256)
    with pytest.raises(BlindExecutionRejected):
        _t29_claim(path, alt, "b")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT status FROM blind_attempt").fetchall() == [("RESERVED",)]
        assert db.execute("SELECT count(*) FROM synthetic_blind_exposure").fetchone() == (1,)


@pytest.mark.parametrize("finish", ["failed", "completed", "unknown"])
def test_v33_t29_consumed_after_exit_independent_data_still_eligible(tmp_path, finish):
    path = tmp_path / "authority.db"
    first = _t29_claim(path, _blind_set())
    if finish == "failed":
        BlindExecutionService(path).fail(first, "EXECUTION_FAILED")
    elif finish == "completed":
        BlindExecutionService(path).complete(
            first,
            BlindResult(first.attempt_id, "COMPLETED", "SUPPORTED_ON_FIXTURE", None, "f" * 64),
        )
    with pytest.raises(BlindExecutionRejected):
        _t29_claim(path, _t29_changed(1), "b")
    assert _t29_claim(path, _t29_changed(3), "b").attempt_id != first.attempt_id


def test_v33_t29_alias_concurrency(tmp_path):
    path = tmp_path / "authority.db"
    BlindExecutionService(path)
    barrier = Barrier(2, timeout=10)

    def claim(item):
        barrier.wait()
        try:
            return _t29_claim(path, item).attempt_id
        except BlindExecutionRejected:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(claim, [_blind_set(), _t29_changed(2)]))
    assert ids.count(None) == 1
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT attempt_id FROM blind_attempt").fetchall() == [
            (next(i for i in ids if i),)
        ]
        assert db.execute("SELECT count(*) FROM synthetic_blind_exposure").fetchone() == (1,)


def test_v33_t29_v2_worker_fixed_disclosure(tmp_path, monkeypatch):
    from poc.security import blind_v2

    _, auth, _ = _worker_fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        blind_v2.submission(b"arbitrary text", b"{}")
    assert blind_v2.disclose(
        BlindResult(auth.attempt_id, "NOT_EVALUATED", None, "DATA_REJECTED", "f" * 64)
    ) == {"status": "NOT_EVALUATED", "outcome": None}


def _v2_artifact(tmp_path):
    from poc.research import strategy_spec_v2 as ss
    from poc.research.local_strategy_registry import LocalStrategyRegistry, register_artifact_v2
    from poc.research.strategy_runtime import _self_test_digest
    from poc.security import blind_v2

    spec = {
        "schema": "StrategySpec.v2",
        "market": "STOCK",
        "period": "1d",
        "entry": ["gt", ["field", "volume_lots"], ["int", 1]],
        "exit": ["ge", ["held_sessions"], ["int", 4]],
        "sizing": {"kind": "target_weight_bps", "value": 5000},
        "execution_ref": "next-close-v2",
        "risk_ref": "host-policy-fixture-v2",
    }
    compiled = ss.compile_strategy_spec(spec)
    registry = LocalStrategyRegistry(tmp_path / "registry.db")
    artifact, _ = register_artifact_v2(
        registry,
        "stock-t29",
        spec,
        compiler_version=compiled.compiler,
        tests_digest=_self_test_digest(compiled),
        model_call_ref="fixture-t29",
    )
    return blind_v2.package(registry, artifact)


@pytest.mark.parametrize(
    "invalid", ["none", "code", "manifest", "compiler", "candidate", "symbol", "db"]
)
def test_v33_t29_controlled_v2_interpreter(tmp_path, monkeypatch, invalid):
    from poc.security import blind_v2

    _, old, stage = _worker_fixture(tmp_path, monkeypatch)
    code, params = _v2_artifact(tmp_path)
    candidate, artifacts, _ = blind_v2.submission(code, params)
    db = tmp_path / "second.db"
    token = SyntheticAuditSubmissions(db).freeze(old.protocol_id, candidate, artifacts)
    data = _blind_set(sha256_hex=old.blind_set_sha256)
    host = BlindExecutionService(db)
    auth = host.reserve(data, candidate_id=candidate, submission_digest=token)
    run = build_run_manifest(auth, code=code, parameters=params)
    if invalid == "code":
        code = b"invalid"
    elif invalid == "compiler":
        params = params.replace(b'"compiler":', b'"extra":')
        run["parameters_sha256"] = sha256(params).hexdigest()
    elif invalid == "manifest":
        run["submission_digest"] = "0" * 64
    elif invalid == "db":
        run["blind_set_sha256"] = "0" * 64
    elif invalid == "candidate":
        run["candidate_id"] = "SYNTH-ALIAS"
    elif invalid == "symbol":
        load = blind_worker._read_blind_set
        monkeypatch.setattr(
            blind_worker, "_read_blind_set", lambda manifest: ("BAD", load(manifest)[1])
        )
    for name, body in [
        ("input_run", encode_run_manifest(run)),
        ("input_code", code),
        ("input_parameters", params),
    ]:
        (stage.inputs / name).write_bytes(body)
    blind_worker._run_v2()
    raw = (stage.outputs / "output_result").read_bytes()
    result = parse_blind_result(raw, expected_attempt_id=auth.attempt_id)
    assert result.status == ("COMPLETED" if invalid == "none" else "NOT_EVALUATED")
    if invalid == "none":
        assert result.outcome == "SUPPORTED_ON_FIXTURE"
    else:
        assert result.outcome is None
    assert set(blind_v2.disclose(result)) == {"status", "outcome"}
    host.complete(auth, result)
    with pytest.raises(BlindExecutionRejected):
        _t29_claim(db, _t29_changed())


def test_v33_t29_sample_write_rollback_and_legacy(tmp_path):
    path = tmp_path / "authority.db"
    BlindExecutionService(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TRIGGER no_sample BEFORE INSERT ON blind_sample BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(BlindExecutionRejected):
        _t29_claim(path, _blind_set())
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT count(*) FROM blind_attempt").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM synthetic_blind_exposure").fetchone() == (0,)
        db.execute("DROP TRIGGER no_sample")
    _t29_claim(path, _blind_set())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TABLE blind_sample")
    with pytest.raises(BlindExecutionRejected):
        _t29_claim(path, _t29_changed(1))
    assert _t29_claim(path, _t29_changed(4))


def test_v33_t29_worker_cannot_repeat_after_compute(tmp_path, monkeypatch):
    from poc.security import blind_v2

    _, old, stage = _worker_fixture(tmp_path, monkeypatch)
    code, params = _v2_artifact(tmp_path)
    candidate, artifacts, _ = blind_v2.submission(code, params)
    db = tmp_path / "crash.db"
    token = SyntheticAuditSubmissions(db).freeze(old.protocol_id, candidate, artifacts)
    auth = BlindExecutionService(db).reserve(
        _blind_set(sha256_hex=old.blind_set_sha256), candidate_id=candidate, submission_digest=token
    )
    run = build_run_manifest(auth, code=code, parameters=params)
    for name, raw in (
        ("input_run", encode_run_manifest(run)),
        ("input_code", code),
        ("input_parameters", params),
    ):
        (stage.inputs / name).write_bytes(raw)
    calls = []
    load = blind_worker._read_blind_set

    def counted(run):
        calls.append(1)
        return load(run)

    def interrupt(*values):
        assert values[1] == "COMPLETED"
        raise InterruptedError

    monkeypatch.setattr(blind_worker, "_read_blind_set", counted)
    monkeypatch.setattr(blind_worker, "_write_result", interrupt)
    with pytest.raises(InterruptedError):
        blind_worker._run_v2()
    with pytest.raises(FileExistsError):
        blind_worker._run_v2()
    assert calls == [1] and not (stage.outputs / "output_result").exists()


def test_v33_t29_staging_does_not_include_audit_generator(tmp_path):
    from scripts.t29_blind_domain import stage

    stage(tmp_path)
    inventory = json.loads((tmp_path / "sources.json").read_bytes())
    assert "scripts/t29_blind_domain.py" not in inventory
    assert not (tmp_path / "runtime/scripts/t29_blind_domain.py").exists()
    assert "scripts/t29_research_worker.py" in inventory
    symbols = set()
    for case in ("normal", "invalid", "interrupted"):
        with closing(sqlite3.connect(tmp_path / case / "blind" / "blind.sqlite")) as conn:
            symbol = json.loads(conn.execute("SELECT manifest FROM blind_set").fetchone()[0])[
                "symbol"
            ]
        symbols.add(symbol)
        assert len(symbol) >= 16
    assert len(symbols) == 1


def _t29_ledger(path):
    with closing(sqlite3.connect(path)) as conn:
        return tuple(
            conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
            for table in ("synthetic_blind_exposure", "blind_attempt", "blind_sample")
        )


@pytest.mark.parametrize("history", [None, "data_seen", "feedback_used"])
@pytest.mark.parametrize(("start", "stop", "prior"), [(3, 5, (1, 3)), (2, 4, (4, 6))])
def test_v33_t29_fix1_missing_session_day_is_read_only(tmp_path, history, start, stop, prior):
    from dataclasses import replace

    from poc.security.synthetic_blind_exposure import ExposureKind, SyntheticBlindExposure

    path = tmp_path / "ledger.sqlite"
    data = _blind_set()
    BlindExecutionService(path)
    if history:
        previous = SyntheticBlindWindow(data.window.series_id, *(date(2026, 2, d) for d in prior))
        SyntheticBlindExposure(path).record(
            "SYNTH-PRIOR", data.lineage_id, previous, ExposureKind(history)
        )
    claimed = replace(data.window, start=date(2026, 2, start), stop=date(2026, 2, stop))
    before = _t29_ledger(path)
    for digest in ("d", "e"):
        with pytest.raises(BlindExecutionRejected):
            _t29_claim(path, replace(data, window=claimed), digest)
        assert _t29_ledger(path) == before
    if history:
        with pytest.raises(BlindExecutionRejected):
            _t29_claim(path, data)
        assert _t29_ledger(path) == before
    else:
        assert _t29_claim(path, data)


@pytest.mark.parametrize("padding", [0, 1])
def test_v33_t29_fix1_adjacent_exposure_uses_full_window_and_utc(tmp_path, padding):
    from dataclasses import replace

    from poc.security.synthetic_blind_exposure import ExposureKind, SyntheticBlindExposure

    path = tmp_path / "ledger.sqlite"
    data = _blind_set()
    previous = replace(data.window, start=date(2026, 2, 1), stop=data.window.start)
    SyntheticBlindExposure(path).record(
        "SYNTH-PRIOR", data.lineage_id, previous, ExposureKind.FEEDBACK_USED
    )
    # The first local date is February 1, but the first UTC date is February 2.
    sessions = tuple(t.astimezone(timezone(timedelta(hours=-10))) for t in SESSIONS)
    window = replace(data.window, start=data.window.start - timedelta(days=padding))
    claim = replace(data, sessions=sessions, window=window)
    if padding:
        with pytest.raises(BlindExecutionRejected):
            _t29_claim(path, claim)
        assert tuple(map(len, _t29_ledger(path))) == (1, 0, 0)
    else:
        assert _t29_claim(path, claim)
        assert tuple(map(len, _t29_ledger(path))) == (2, 1, 3)


def test_v33_t29_fix1_invalid_claim_cannot_win_race(tmp_path):
    from dataclasses import replace

    path = tmp_path / "ledger.sqlite"
    BlindExecutionService(path)
    data = _blind_set()
    short = replace(data, window=replace(data.window, stop=date(2026, 2, 4)))
    ready = Barrier(2)

    def reserve(item):
        ready.wait(timeout=10)
        try:
            return _t29_claim(path, item).window
        except BlindExecutionRejected:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(reserve, [short, data])) == [None, data.window]
    assert tuple(map(len, _t29_ledger(path))) == (1, 1, 3)
