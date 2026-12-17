"""Synthetic eight-dimension data quality scoring with hard veto and quarantine.

Local G-A mechanism only: the batch is a fixed synthetic snapshot, the source
authorization flag is supplied by the caller, and formal data admission (D1-D7)
stays with M05+M02.  Nothing here deletes, fills or rewrites the original rows.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from pathlib import Path

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.data.synthetic_pit import _check_digest, _digest, _encode, _utc

WEIGHTS = {
    "completeness": Decimal(20),
    "accuracy": Decimal(20),
    "consistency": Decimal(15),
    "time_accuracy": Decimal(15),
    "timeliness": Decimal(10),
    "uniqueness": Decimal(5),
    "traceability": Decimal(10),
    "rule_compliance": Decimal(5),
}
ADMISSION_CANDIDATE_THRESHOLD = Decimal(95)
EXPLORATORY_THRESHOLD = Decimal(85)
_CENT = Decimal("0.01")


class QualityDefect(str, Enum):
    FUTURE_LEAKAGE = "FUTURE_LEAKAGE"
    UNAUTHORIZED_SOURCE = "UNAUTHORIZED_SOURCE"
    CRITICAL_RULE_ERROR = "CRITICAL_RULE_ERROR"
    LARGE_PRICE_VOLUME_ERROR = "LARGE_PRICE_VOLUME_ERROR"
    FUTURES_CONTRACT_MAPPING_ERROR = "FUTURES_CONTRACT_MAPPING_ERROR"
    TAMPERED_HISTORY = "TAMPERED_HISTORY"
    UNKNOWN_TIMESTAMP = "UNKNOWN_TIMESTAMP"
    BLIND_DATA_LEAK = "BLIND_DATA_LEAK"


@dataclass(frozen=True, slots=True)
class QualityContext:
    expected_sessions: tuple[datetime, ...]
    decision_time: datetime
    source_id: str
    source_authorized: bool
    lineage_ref: str
    max_ingest_lag: timedelta
    expected_instruments: frozenset[str] | None = None
    source_conflicts: int = 0
    expected_batch_digest: str | None = None
    declared_defects: frozenset[QualityDefect] = frozenset()

    def __post_init__(self) -> None:
        sessions = tuple(_utc(item) for item in self.expected_sessions)
        object.__setattr__(self, "expected_sessions", sessions)
        if not sessions or any(
            sessions[index] >= sessions[index + 1] for index in range(len(sessions) - 1)
        ):
            raise ValueError("strictly increasing expected sessions required")
        object.__setattr__(self, "decision_time", _utc(self.decision_time))
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id required")
        if not isinstance(self.source_authorized, bool):
            raise TypeError("source_authorized must be bool")
        if not isinstance(self.lineage_ref, str):
            raise TypeError("lineage_ref must be text")
        if not isinstance(self.max_ingest_lag, timedelta) or self.max_ingest_lag < timedelta(0):
            raise ValueError("nonnegative ingest lag required")
        if self.expected_instruments is not None:
            instruments = frozenset(self.expected_instruments)
            if any(not isinstance(item, str) or not item for item in instruments):
                raise ValueError("expected instruments must be nonempty text")
            object.__setattr__(self, "expected_instruments", instruments)
        if type(self.source_conflicts) is not int or self.source_conflicts < 0:
            raise ValueError("source_conflicts must be a nonnegative integer")
        if self.expected_batch_digest is not None:
            _check_digest(self.expected_batch_digest)
        if any(not isinstance(item, QualityDefect) for item in self.declared_defects):
            raise ValueError("typed quality defects required")
        object.__setattr__(self, "declared_defects", frozenset(self.declared_defects))


@dataclass(frozen=True, slots=True)
class QualityReport:
    batch_id: str
    report_version: int
    batch_digest: str
    completeness: Decimal
    accuracy: Decimal
    consistency: Decimal
    time_accuracy: Decimal
    timeliness: Decimal
    uniqueness: Decimal
    traceability: Decimal
    rule_compliance: Decimal
    score: Decimal
    disposition: str
    hard_vetoes: tuple[str, ...]
    reasons: tuple[str, ...]
    exploratory_threshold: Decimal = EXPLORATORY_THRESHOLD

    def __post_init__(self) -> None:
        if not isinstance(self.batch_id, str) or not self.batch_id.strip():
            raise ValueError("batch_id required")
        if type(self.report_version) is not int or self.report_version < 1:
            raise ValueError("positive report version required")
        _check_digest(self.batch_digest)
        if self.disposition not in ("ADMISSION_CANDIDATE", "EXPLORATORY_ONLY", "QUARANTINED"):
            raise ValueError("unknown quality disposition")
        if (
            not isinstance(self.exploratory_threshold, Decimal)
            or not self.exploratory_threshold.is_finite()
        ):
            raise ValueError("exploratory_threshold must be a finite Decimal")
        if (
            self.disposition == "QUARANTINED"
            and not self.hard_vetoes
            and self.score >= self.exploratory_threshold
        ):
            raise ValueError("quarantine without hard veto requires score below threshold")

    @property
    def report_id(self) -> str:
        return _digest(self._manifest())

    @property
    def exploratory_allowed(self) -> bool:
        return self.disposition in ("ADMISSION_CANDIDATE", "EXPLORATORY_ONLY")

    @property
    def formal_use_allowed(self) -> bool:
        return False

    def _manifest(self) -> bytes:
        return _encode(
            [
                "synthetic-quality-report-v1",
                self.batch_id,
                self.report_version,
                self.batch_digest,
                str(self.completeness),
                str(self.accuracy),
                str(self.consistency),
                str(self.time_accuracy),
                str(self.timeliness),
                str(self.uniqueness),
                str(self.traceability),
                str(self.rule_compliance),
                str(self.score),
                self.disposition,
                list(self.hard_vetoes),
                list(self.reasons),
            ]
        )

    @classmethod
    def _from_manifest(cls, raw: bytes) -> QualityReport:
        (
            fmt,
            batch_id,
            report_version,
            batch_digest,
            completeness,
            accuracy,
            consistency,
            time_accuracy,
            timeliness,
            uniqueness,
            traceability,
            rule_compliance,
            score,
            disposition,
            hard_vetoes,
            reasons,
        ) = json.loads(raw)
        if fmt != "synthetic-quality-report-v1":
            raise ValueError("unknown quality report format")
        report = cls(
            batch_id,
            report_version,
            batch_digest,
            Decimal(completeness),
            Decimal(accuracy),
            Decimal(consistency),
            Decimal(time_accuracy),
            Decimal(timeliness),
            Decimal(uniqueness),
            Decimal(traceability),
            Decimal(rule_compliance),
            Decimal(score),
            disposition,
            tuple(hard_vetoes),
            tuple(reasons),
        )
        if report._manifest() != raw:
            raise ValueError("noncanonical quality report manifest")
        return report


def batch_digest(bars: tuple[FrozenOHLCV, ...]) -> str:
    return _digest(_encode(["synthetic-quality-batch-v1", sorted(bar.snapshot_id for bar in bars)]))


def _percent(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return Decimal("0.00")
    return (Decimal(numerator) * Decimal(100) / Decimal(denominator)).quantize(
        _CENT, rounding=ROUND_HALF_UP
    )


def evaluate_quality(
    bars: tuple[FrozenOHLCV, ...],
    context: QualityContext,
    *,
    batch_id: str,
    report_version: int = 1,
    weights: dict[str, Decimal] | None = None,
    admission_threshold: Decimal | None = None,
    exploratory_threshold: Decimal | None = None,
) -> QualityReport:
    """Score one frozen synthetic batch; never fills, deletes or repairs rows.

    Optional overrides let a caller use configured weights/thresholds (TBD-007/009).
    Defaults keep the data-layer constants so existing callers are unchanged.
    """
    if (
        not isinstance(bars, tuple)
        or not bars
        or any(not isinstance(bar, FrozenOHLCV) for bar in bars)
    ):
        raise ValueError("nonempty tuple of frozen synthetic bars required")
    effective_weights = WEIGHTS if weights is None else weights
    effective_admission = (
        ADMISSION_CANDIDATE_THRESHOLD if admission_threshold is None else admission_threshold
    )
    effective_exploratory = (
        EXPLORATORY_THRESHOLD if exploratory_threshold is None else exploratory_threshold
    )
    if set(effective_weights) != set(WEIGHTS):
        raise ValueError("weights must cover exactly the eight dimensions")
    if sum(effective_weights.values(), Decimal(0)) != Decimal(100):
        raise ValueError("weights must sum to 100")
    for label, value in (
        ("admission_threshold", effective_admission),
        ("exploratory_threshold", effective_exploratory),
    ):
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError(f"{label} must be a finite Decimal")
    if effective_admission <= effective_exploratory:
        raise ValueError("admission_threshold must exceed exploratory_threshold")
    batch_hash = batch_digest(bars)
    defects: set[QualityDefect] = set()
    reasons: list[str] = []
    for defect in context.declared_defects:
        defects.add(defect)
        reasons.append(f"declared defect {defect.value}")

    leaked = [
        bar
        for bar in bars
        if bar.as_of > context.decision_time or bar.bar.available_at > context.decision_time
    ]
    if leaked:
        defects.add(QualityDefect.FUTURE_LEAKAGE)
        reasons.append(f"{len(leaked)} bars leaked after decision time")
    if not context.source_authorized:
        defects.add(QualityDefect.UNAUTHORIZED_SOURCE)
        reasons.append("source is not authorized")
    if context.expected_batch_digest is not None and batch_hash != context.expected_batch_digest:
        defects.add(QualityDefect.TAMPERED_HISTORY)
        reasons.append("batch content digest differs from expected history")

    expected_set = set(context.expected_sessions)
    sessions_covered = {bar.bar.event_time for bar in bars if bar.bar.event_time in expected_set}
    completeness = _percent(len(sessions_covered), len(expected_set))

    accurate = 0
    timely = 0
    on_session = 0
    rule_ok = 0
    for bar in bars:
        b = bar.bar
        prices = (b.open, b.high, b.low, b.close)
        price_ok = (
            all(price.is_finite() and price > 0 for price in prices)
            and b.high >= max(b.open, b.close)
            and b.low <= min(b.open, b.close)
            and b.low <= b.high
            and all(price % bar.tick_size == 0 for price in prices)
        )
        accurate += int(price_ok)
        timely += int(bar.ingested_at - b.available_at <= context.max_ingest_lag)
        on_session += int(b.event_time in expected_set)
        rule_ok += int(
            price_ok
            and type(b.volume_lots) is int
            and b.volume_lots >= 0
            and (
                context.expected_instruments is None or b.instrument in context.expected_instruments
            )
        )
    accuracy = _percent(accurate, len(bars))
    timeliness = _percent(timely, len(bars))
    time_accuracy = _percent(on_session, len(bars))
    rule_compliance = _percent(rule_ok, len(bars))
    keys = [(bar.bar.instrument, bar.bar.event_time) for bar in bars]
    uniqueness = _percent(len(set(keys)), len(keys))
    consistency = max(Decimal("0.00"), Decimal(100) - Decimal(25) * context.source_conflicts)
    traceability = (Decimal(50) if context.source_id.strip() else Decimal(0)) + (
        Decimal(50) if context.lineage_ref.strip() else Decimal(0)
    )

    scores = {
        "completeness": completeness,
        "accuracy": accuracy,
        "consistency": consistency,
        "time_accuracy": time_accuracy,
        "timeliness": timeliness,
        "uniqueness": uniqueness,
        "traceability": traceability,
        "rule_compliance": rule_compliance,
    }
    score = sum(
        (effective_weights[name] * value for name, value in scores.items()), Decimal(0)
    ) / Decimal(100)
    score = score.quantize(_CENT, rounding=ROUND_HALF_UP)
    hard_vetoes = tuple(sorted(defect.value for defect in defects))
    if hard_vetoes or score < effective_exploratory:
        disposition = "QUARANTINED"
        if score < effective_exploratory and not hard_vetoes:
            reasons.append(
                f"weighted score {score} below exploratory threshold {effective_exploratory}"
            )
    elif score >= effective_admission:
        disposition = "ADMISSION_CANDIDATE"
    else:
        disposition = "EXPLORATORY_ONLY"
    return QualityReport(
        batch_id,
        report_version,
        batch_hash,
        completeness,
        accuracy,
        consistency,
        time_accuracy,
        timeliness,
        uniqueness,
        traceability,
        rule_compliance,
        score,
        disposition,
        hard_vetoes,
        tuple(sorted(set(reasons))),
        exploratory_threshold=effective_exploratory,
    )


class QualityStoreIntegrityError(ValueError):
    """Persisted quality bytes do not match their content ID."""


class SyntheticQualityStore:
    """Append-only local report/quarantine store; original Bronze bytes stay untouched."""

    def __init__(self, path: Path) -> None:
        self._path = path
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_quality_reports "
                "(id TEXT PRIMARY KEY NOT NULL, manifest BLOB NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_quality_quarantine "
                "(id TEXT PRIMARY KEY NOT NULL, report_id TEXT NOT NULL, manifest BLOB NOT NULL)"
            )

    def save(self, report: QualityReport) -> str:
        raw = report._manifest()
        key = report.report_id
        with closing(sqlite3.connect(self._path)) as conn, conn:
            conn.execute(
                "INSERT INTO synthetic_quality_reports VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
                (key, raw),
            )
            if conn.execute(
                "SELECT manifest FROM synthetic_quality_reports WHERE id=?", (key,)
            ).fetchone() != (raw,):
                raise QualityStoreIntegrityError(
                    "existing quality report conflicts with its content ID"
                )
        return key

    def get(self, report_id: str) -> QualityReport:
        _check_digest(report_id)
        with closing(sqlite3.connect(self._path)) as conn:
            row = conn.execute(
                "SELECT manifest FROM synthetic_quality_reports WHERE id=?", (report_id,)
            ).fetchone()
        if row is None or not isinstance(row[0], bytes) or _digest(row[0]) != report_id:
            raise QualityStoreIntegrityError("quality report missing or integrity failure")
        return QualityReport._from_manifest(row[0])

    def quarantine(self, report: QualityReport) -> str:
        if report.disposition != "QUARANTINED":
            raise ValueError("only quarantined batches are recorded in quarantine")
        report_id = self.save(report)
        record = _encode(
            [
                "synthetic-quarantine-v1",
                report_id,
                report.batch_id,
                report.report_version,
                report.batch_digest,
                list(report.hard_vetoes),
            ]
        )
        key = _digest(record)
        with closing(sqlite3.connect(self._path)) as conn, conn:
            conn.execute(
                "INSERT INTO synthetic_quality_quarantine VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (key, report_id, record),
            )
            if conn.execute(
                "SELECT manifest FROM synthetic_quality_quarantine WHERE id=?", (key,)
            ).fetchone() != (record,):
                raise QualityStoreIntegrityError("quarantine record conflict")
        return key

    def re_evaluate(self, previous_report_id: str, report: QualityReport) -> str:
        """Store a repair as a new report version; the prior report is never modified."""
        previous = self.get(previous_report_id)
        if report.batch_id != previous.batch_id:
            raise ValueError("re-evaluation must target the same logical batch")
        if report.report_version <= previous.report_version:
            raise ValueError("re-evaluation requires a strictly newer report version")
        if report.report_id == previous.report_id:
            raise ValueError("re-evaluation must produce a new report")
        return self.save(report)
