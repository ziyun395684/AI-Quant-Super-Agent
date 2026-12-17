from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.data.synthetic_quality import (
    ADMISSION_CANDIDATE_THRESHOLD,
    EXPLORATORY_THRESHOLD,
    WEIGHTS,
    QualityContext,
    QualityDefect,
    SyntheticQualityStore,
    batch_digest,
    evaluate_quality,
)
from poc.replay.synthetic_matching import SyntheticBar

DAY1 = datetime(2025, 1, 2, 7, 0, tzinfo=UTC)
DAY2 = datetime(2025, 1, 3, 7, 0, tzinfo=UTC)
DAY3 = datetime(2025, 1, 6, 7, 0, tzinfo=UTC)
DECISION = DAY3 + timedelta(hours=2)


def _snapshot(
    event_time: datetime,
    close: str = "10.00",
    *,
    ingested: datetime | None = None,
    instrument: str = "SYN_600000",
    version: int = 1,
) -> FrozenOHLCV:
    available = event_time
    ingested_at = ingested or available + timedelta(minutes=30)
    as_of = max(ingested_at, available)
    bar = SyntheticBar(
        instrument,
        event_time,
        available,
        Decimal("10.00"),
        Decimal(close),
        Decimal("10.00"),
        Decimal(close),
        100,
    )
    return FrozenOHLCV(version, as_of, ingested_at, bar, Decimal("0.01"))


def _context(bars: tuple[FrozenOHLCV, ...], **overrides: object) -> QualityContext:
    kwargs: dict[str, object] = {
        "expected_sessions": (DAY1, DAY2, DAY3),
        "decision_time": DECISION,
        "source_id": "SYNTHETIC-SOURCE-1",
        "source_authorized": True,
        "lineage_ref": "lineage/synthetic/batch-1",
        "max_ingest_lag": timedelta(hours=1),
        "expected_instruments": frozenset({"SYN_600000"}),
        "expected_batch_digest": batch_digest(bars),
    }
    kwargs.update(overrides)
    return QualityContext(**kwargs)  # type: ignore[arg-type]


def _perfect() -> tuple[FrozenOHLCV, ...]:
    return tuple(_snapshot(day) for day in (DAY1, DAY2, DAY3))


def test_complete_batch_scores_100_and_is_only_admission_candidate() -> None:
    bars = _perfect()
    assert sum(WEIGHTS.values()) == Decimal(100)
    report = evaluate_quality(bars, _context(bars), batch_id="SYNTH-BATCH-1")
    assert report.score == Decimal("100.00")
    assert report.completeness == Decimal("100.00")
    assert report.disposition == "ADMISSION_CANDIDATE"
    assert report.exploratory_allowed is True
    assert report.formal_use_allowed is False
    assert report.hard_vetoes == ()


def test_missing_session_lowers_completeness_without_filling() -> None:
    bars = tuple(_snapshot(day) for day in (DAY1, DAY3))
    report = evaluate_quality(bars, _context(bars), batch_id="SYNTH-BATCH-1")
    assert len(bars) == 2
    assert report.completeness == Decimal("66.67")
    assert report.disposition == "EXPLORATORY_ONLY"
    assert report.score >= EXPLORATORY_THRESHOLD
    assert report.score < ADMISSION_CANDIDATE_THRESHOLD


def test_slow_ingest_reduces_timeliness_not_quarantine() -> None:
    bars = _perfect()
    report = evaluate_quality(
        bars, _context(bars, max_ingest_lag=timedelta(minutes=20)), batch_id="SYNTH-BATCH-1"
    )
    assert report.timeliness == Decimal("0.00")
    assert report.disposition == "EXPLORATORY_ONLY"
    assert report.exploratory_allowed is True


def test_low_weighted_score_without_veto_goes_to_quarantine() -> None:
    duplicate = tuple(_snapshot(DAY1) for _ in range(4))
    bars = (_snapshot(DAY2, ingested=DAY2 + timedelta(hours=5)), *duplicate)
    context = _context(
        bars,
        expected_sessions=(DAY1, DAY2, DAY3, datetime(2025, 1, 7, 7, 0, tzinfo=UTC)),
        source_conflicts=3,
        lineage_ref="",
    )
    report = evaluate_quality(bars, context, batch_id="SYNTH-BATCH-1")
    assert report.score < EXPLORATORY_THRESHOLD
    assert report.disposition == "QUARANTINED"
    assert report.hard_vetoes == ()
    assert any("exploratory threshold" in reason for reason in report.reasons)
    assert report.exploratory_allowed is False


def test_every_major_defect_vetoes_even_at_full_score() -> None:
    bars = _perfect()
    base = _context(bars)
    for defect in QualityDefect:
        report = evaluate_quality(
            bars,
            QualityContext(
                base.expected_sessions,
                base.decision_time,
                base.source_id,
                True,
                base.lineage_ref,
                base.max_ingest_lag,
                base.expected_instruments,
                0,
                base.expected_batch_digest,
                frozenset({defect}),
            ),
            batch_id="SYNTH-BATCH-1",
        )
        assert report.score == Decimal("100.00")
        assert defect.value in report.hard_vetoes
        assert report.disposition == "QUARANTINED"
        assert report.exploratory_allowed is False


def test_detected_future_unauthorized_and_tamper_veto() -> None:
    bars = _perfect()
    early = evaluate_quality(
        bars, _context(bars, decision_time=DAY3 - timedelta(hours=1)), batch_id="B1"
    )
    assert "FUTURE_LEAKAGE" in early.hard_vetoes
    unauthorized = evaluate_quality(bars, _context(bars, source_authorized=False), batch_id="B1")
    assert "UNAUTHORIZED_SOURCE" in unauthorized.hard_vetoes
    tampered = evaluate_quality(bars, _context(bars, expected_batch_digest="0" * 64), batch_id="B1")
    assert "TAMPERED_HISTORY" in tampered.hard_vetoes
    assert all(item.disposition == "QUARANTINED" for item in (early, unauthorized, tampered))


def test_store_keeps_history_and_accepts_only_versioned_reevaluation(tmp_path: Path) -> None:
    store = SyntheticQualityStore(tmp_path / "quality.sqlite3")
    bars = tuple(_snapshot(day) for day in (DAY1, DAY3))
    broken = evaluate_quality(
        bars,
        _context(bars, declared_defects=frozenset({QualityDefect.CRITICAL_RULE_ERROR})),
        batch_id="SYNTH-BATCH-1",
    )
    broken_id = store.save(broken)
    assert store.get(broken_id) == broken
    quarantine_id = store.quarantine(broken)
    assert len(quarantine_id) == 64

    repaired_bars = _perfect()
    repaired = evaluate_quality(
        repaired_bars, _context(repaired_bars), batch_id="SYNTH-BATCH-1", report_version=2
    )
    with pytest.raises(ValueError):
        store.quarantine(repaired)
    with pytest.raises(ValueError):
        store.re_evaluate(
            broken_id,
            evaluate_quality(
                bars,
                _context(bars, declared_defects=frozenset({QualityDefect.CRITICAL_RULE_ERROR})),
                batch_id="SYNTH-BATCH-1",
            ),
        )
    with pytest.raises(ValueError):
        store.re_evaluate(
            broken_id,
            evaluate_quality(bars, _context(bars), batch_id="OTHER-BATCH", report_version=2),
        )
    repaired_id = store.re_evaluate(broken_id, repaired)
    assert repaired_id != broken_id
    assert store.get(broken_id) == broken
    assert store.get(repaired_id).disposition == "ADMISSION_CANDIDATE"
