"""Local exposure records for synthetic audit windows. No data or qualification access."""

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path


def _validate_id(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise ValueError("invalid synthetic exposure identifier")


class ExposureKind(StrEnum):
    DATA_SEEN = "data_seen"
    FEEDBACK_USED = "feedback_used"


class ExposureConflict(ValueError):
    """A durable exposure identifier cannot be rebound to other evidence."""


@dataclass(frozen=True, slots=True)
class SyntheticBlindWindow:
    series_id: str
    start: date
    stop: date

    def __post_init__(self) -> None:
        _validate_id(self.series_id)
        if type(self.start) is not date or type(self.stop) is not date or self.start >= self.stop:
            raise ValueError("invalid half-open synthetic window")


class SyntheticBlindExposure:
    def __init__(self, database: Path) -> None:
        self._database = database
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS synthetic_blind_exposure (
                    exposure_id TEXT PRIMARY KEY NOT NULL,
                    lineage_id TEXT NOT NULL,
                    series_id TEXT NOT NULL,
                    starts TEXT NOT NULL,
                    stops TEXT NOT NULL,
                    kind TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS synthetic_blind_exposure_windows
                    ON synthetic_blind_exposure (lineage_id, series_id, starts, stops);
                """
            )

    def record(
        self, exposure_id: str, lineage_id: str, window: SyntheticBlindWindow, kind: ExposureKind
    ) -> None:
        _validate_id(exposure_id)
        _validate_id(lineage_id)
        if type(window) is not SyntheticBlindWindow or type(kind) is not ExposureKind:
            raise ValueError("typed synthetic exposure required")
        payload = (
            lineage_id,
            window.series_id,
            window.start.isoformat(),
            window.stop.isoformat(),
            kind.value,
        )
        with closing(sqlite3.connect(self._database)) as conn, conn:
            conn.execute(
                "INSERT INTO synthetic_blind_exposure "
                "(exposure_id, lineage_id, series_id, starts, stops, kind) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (exposure_id) DO NOTHING",
                (exposure_id, *payload),
            )
            row = conn.execute(
                "SELECT lineage_id, series_id, starts, stops, kind FROM synthetic_blind_exposure "
                "WHERE exposure_id = ?",
                (exposure_id,),
            ).fetchone()
            if row != payload:
                raise ExposureConflict("existing synthetic exposure differs")

    def recorded_overlap(self, lineage_id: str, window: SyntheticBlindWindow) -> bool:
        """Find prior exposure under the stable sample series, across snapshot revisions."""
        _validate_id(lineage_id)
        if type(window) is not SyntheticBlindWindow:
            raise ValueError("typed synthetic window required")
        with closing(sqlite3.connect(self._database)) as conn:
            match = conn.execute(
                "SELECT 1 FROM synthetic_blind_exposure WHERE lineage_id = ? AND series_id = ? "
                "AND starts < ? AND stops > ? LIMIT 1",
                (lineage_id, window.series_id, window.stop.isoformat(), window.start.isoformat()),
            ).fetchone()
        return match is not None
