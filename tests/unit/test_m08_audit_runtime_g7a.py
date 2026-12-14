"""M08 audit coordination derives G7-A from the M09 replay runtime when configured."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest

from poc.audit.synthetic_review import ReviewDecision, SyntheticReviewLedger
from poc.audit.synthetic_review_service import (
    AuditCoordinationRejected,
    SyntheticAuditCoordinator,
)
from poc.data.synthetic_pit import (
    CloseRevision,
    PointKey,
    SyntheticBatch,
    SyntheticCloseVersion,
)
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_matching import (
    SyntheticBar,
    SyntheticLimitOrder,
    match_limit_order,
)
from poc.replay.synthetic_runtime import ReplayRuntimeConflict, SyntheticReplayRuntime
from poc.research.synthetic_admission import Finding, Gate, GateEvidence
from poc.security.synthetic_audit_submission import (
    SubmissionArtifacts,
    SyntheticAuditSubmissions,
)
from poc.security.synthetic_blind_exposure import (
    ExposureKind,
    SyntheticBlindExposure,
    SyntheticBlindWindow,
)

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
NOW = BASE + timedelta(hours=1)
ACCOUNT = "SYNTH-AUDIT-REPLAY"
RUN = "SYNTH-AUDIT-RUN"
ORDER_RUN = "00112233445566778899aabbccddeeff"
VERSION = sha256(b"version").hexdigest()
ARTIFACTS = SubmissionArtifacts(b"code", b"{}", b"[]", b"protocol")
WINDOW = SyntheticBlindWindow("SYNTH-TEST-SERIES", NOW.date(), (NOW + timedelta(days=10)).date())


def _snapshots(database):
    rows = tuple(
        CloseRevision(
            PointKey("SYNTH-A", BASE + timedelta(minutes=index)),
            BASE + timedelta(minutes=index + 1),
            BASE + timedelta(minutes=index + 1),
            100 + index,
        )
        for index in (0, 1)
    )
    dataset = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(rows),))
    store = SyntheticSnapshotStore(database)
    return tuple(store.save(dataset.freeze((row.key,), as_of=row.available_at)) for row in rows)


def _fill():
    order = SyntheticLimitOrder(
        run_id=ORDER_RUN,
        ordinal=1,
        instrument="SYN_A",
        side="BUY",
        quantity_lots=1,
        limit_price=Decimal(10),
        submitted_at=BASE,
    )
    bar = SyntheticBar(
        instrument="SYN_A",
        event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1),
        open=Decimal(10),
        high=Decimal(11),
        low=Decimal(9),
        close=Decimal(10),
        volume_lots=10,
    )
    fill = match_limit_order(
        order,
        bar,
        replay_time=BASE + timedelta(minutes=1),
        tick_size="0.01",
        fee_rate="0.001",
    )
    assert fill is not None
    return fill


def _completed_replay(database):
    ids = _snapshots(database)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT, fill=_fill())
    assert runtime.advance_tick(RUN, 2, ids[1], account_id=ACCOUNT)
    return runtime, runtime.completion_digest(RUN, account_id=ACCOUNT)


def _evidence(replay_digest):
    expires = NOW + timedelta(days=10)
    return tuple(
        GateEvidence(
            gate=gate,
            finding=Finding.PASS,
            version=VERSION,
            artifact=(
                replay_digest if gate is Gate.G7_A else sha256(gate.value.encode()).hexdigest()
            ),
            observed_at=NOW - timedelta(minutes=1),
            expires_at=expires,
        )
        for gate in (Gate.G1, Gate.G2, Gate.G3, Gate.G4, Gate.G5, Gate.G6, Gate.G7_A)
    )


def _coordinator(database, runtime):
    submissions = SyntheticAuditSubmissions(database)
    submissions.freeze("SYNTH-SUBMISSION", "SYNTH-CANDIDATE", ARTIFACTS)
    return SyntheticAuditCoordinator(
        database,
        submissions,
        SyntheticBlindExposure(database),
        SyntheticReviewLedger(database),
        runtime=runtime,
        replay_account=ACCOUNT,
    )


def _call(coordinator, digest, **overrides):
    args = {
        "review_id": "SYNTH-REVIEW",
        "candidate_id": "SYNTH-CANDIDATE",
        "reviewer_id": "SYNTH-REVIEWER",
        "submission_id": "SYNTH-SUBMISSION",
        "artifacts": ARTIFACTS,
        "evidence": _evidence(digest),
        "replay_run_id": RUN,
        "lineage_id": "SYNTH-LINEAGE",
        "blind_windows": (WINDOW,),
        "now": NOW,
    }
    args.update(overrides)
    return coordinator.review(**args)


def test_runtime_digest_supplies_g7a_for_a_pass_decision(tmp_path):
    database = tmp_path / "audit.sqlite"
    runtime, digest = _completed_replay(database)
    coordinator = _coordinator(database, runtime)
    record = _call(coordinator, digest)
    assert record.decision is ReviewDecision.PASS
    assert record.reason_code == "SYNTHETIC_GATES_PASS"


def test_plan_digest_from_caller_is_rejected_when_runtime_is_configured(tmp_path):
    database = tmp_path / "audit.sqlite"
    runtime, digest = _completed_replay(database)
    coordinator = _coordinator(database, runtime)
    with pytest.raises(AuditCoordinationRejected, match="differs from the replay runtime"):
        _call(coordinator, digest, replay_digest=sha256(b"plan").hexdigest())


def test_incomplete_replay_run_cannot_supply_g7a(tmp_path):
    database = tmp_path / "partial.sqlite"
    ids = _snapshots(database)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100000")
    runtime.clock.freeze(RUN, ids)
    assert runtime.advance_tick(RUN, 1, ids[0], account_id=ACCOUNT)
    coordinator = _coordinator(database, runtime)
    with pytest.raises(AuditCoordinationRejected, match="cannot supply G7-A"):
        _call(coordinator, "0" * 64)


def test_runtime_requires_a_run_identifier_and_paired_account(tmp_path):
    database = tmp_path / "audit.sqlite"
    runtime, digest = _completed_replay(database)
    coordinator = _coordinator(database, runtime)
    with pytest.raises(AuditCoordinationRejected, match="run identifier"):
        _call(coordinator, digest, replay_run_id=None)
    with pytest.raises(ValueError, match="provided together"):
        SyntheticAuditCoordinator(
            database,
            SyntheticAuditSubmissions(database),
            SyntheticBlindExposure(database),
            SyntheticReviewLedger(database),
            runtime=runtime,
        )


def test_blind_overlap_still_overrides_a_runtime_passing_decision(tmp_path):
    database = tmp_path / "audit.sqlite"
    runtime, digest = _completed_replay(database)
    coordinator = _coordinator(database, runtime)
    coordinator._exposures.record(
        "SYNTH-EXPOSURE",
        "SYNTH-LINEAGE",
        SyntheticBlindWindow("SYNTH-TEST-SERIES", NOW.date(), (NOW + timedelta(days=2)).date()),
        ExposureKind.DATA_SEEN,
    )
    record = _call(coordinator, digest)
    assert record.decision is ReviewDecision.REJECT
    assert record.hard_failures == ("BLIND_SAMPLE_EXPOSED",)


def test_replay_conflict_surfaces_as_audit_rejection(tmp_path):
    database = tmp_path / "audit.sqlite"
    runtime, digest = _completed_replay(database)
    coordinator = _coordinator(database, runtime)
    with pytest.raises(AuditCoordinationRejected, match="cannot supply G7-A"):
        _call(coordinator, digest, replay_run_id="SYNTH-UNKNOWN-RUN")


def test_replay_runtime_conflict_type_is_raised_by_the_runtime(tmp_path):
    database = tmp_path / "audit.sqlite"
    runtime, _ = _completed_replay(database)
    with pytest.raises(ReplayRuntimeConflict):
        runtime.completion_digest(RUN, account_id="SYNTH-OTHER")
