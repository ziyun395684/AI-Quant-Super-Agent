"""Fixed synthetic historical close points; not a market-data or authorization API."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime


class NotAvailable(LookupError):
    """The event exists in the future or has no eligible publication yet."""


class MissingPoint(LookupError):
    """No observation exists for the requested historical key."""


class QuarantinedPoint(LookupError):
    """The selected revision fails the fixture's close-value invariant."""


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return value.astimezone(UTC)


def _time_text(value: datetime) -> str:
    return value.isoformat(timespec="microseconds")


def _encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _check_digest(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("expected a SHA-256 content ID")


def _check_version(value: int) -> None:
    if type(value) is not int or value < 1:
        raise ValueError("positive integer dataset version required")


@dataclass(frozen=True, order=True, slots=True)
class PointKey:
    symbol: str
    event_time: datetime

    def __post_init__(self) -> None:
        if re.fullmatch(r"SYNTH-[A-Z0-9]{1,16}", self.symbol) is None:
            raise ValueError("synthetic instrument required")
        object.__setattr__(self, "event_time", _utc(self.event_time))


@dataclass(frozen=True, slots=True)
class CloseRevision:
    key: PointKey
    available_at: datetime
    ingested_at: datetime
    close_ticks: int | None

    def __post_init__(self) -> None:
        available, ingested = _utc(self.available_at), _utc(self.ingested_at)
        if not self.key.event_time <= available <= ingested:
            raise ValueError("invalid close-point chronology")
        if self.close_ticks is not None and type(self.close_ticks) is not int:
            raise ValueError("close must be integer ticks or missing")
        object.__setattr__(self, "available_at", available)
        object.__setattr__(self, "ingested_at", ingested)

    def _record(self) -> tuple[str, str, str, str, int | None]:
        return (
            self.key.symbol,
            _time_text(self.key.event_time),
            _time_text(self.available_at),
            _time_text(self.ingested_at),
            self.close_ticks,
        )


@dataclass(frozen=True, slots=True)
class SyntheticBatch:
    """Raw rows are frozen in original order, including defects and duplicates."""

    rows: tuple[CloseRevision, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))
        if not self.rows or not all(isinstance(row, CloseRevision) for row in self.rows):
            raise ValueError("nonempty synthetic close batch required")

    @property
    def batch_id(self) -> str:
        return _digest(_encode(["synthetic-close-batch-v1", [row._record() for row in self.rows]]))


@dataclass(frozen=True, slots=True)
class SnapshotPoint:
    row: CloseRevision
    source_batch_id: str

    def __post_init__(self) -> None:
        _check_digest(self.source_batch_id)
        if self.row.close_ticks is None or self.row.close_ticks <= 0:
            raise QuarantinedPoint("selected revision has missing or invalid close")

    @property
    def close_ticks(self) -> int:
        assert self.row.close_ticks is not None  # checked at construction
        return self.row.close_ticks


@dataclass(frozen=True, slots=True)
class SyntheticSnapshot:
    dataset_version: int
    as_of: datetime
    _points: tuple[SnapshotPoint, ...]

    def __post_init__(self) -> None:
        _check_version(self.dataset_version)
        object.__setattr__(self, "as_of", _utc(self.as_of))
        points = tuple(sorted(self._points, key=lambda item: item.row.key))
        if not points or len({point.row.key for point in points}) != len(points):
            raise ValueError("snapshot requires a nonempty unique point set")
        if any(point.row.available_at > self.as_of for point in points):
            raise NotAvailable("snapshot contains a revision newer than its cutoff")
        object.__setattr__(self, "_points", points)

    def read(self, *, decision_time: datetime) -> tuple[SnapshotPoint, ...]:
        if _utc(decision_time) < self.as_of:
            raise NotAvailable("snapshot is newer than the decision")
        return self._points

    def _manifest(self) -> bytes:
        return _encode(
            [
                "synthetic-close-snapshot-v1",
                self.dataset_version,
                _time_text(self.as_of),
                [[*point.row._record(), point.source_batch_id] for point in self._points],
            ]
        )

    @property
    def snapshot_id(self) -> str:
        return _digest(self._manifest())

    @classmethod
    def _from_manifest(cls, manifest: bytes) -> SyntheticSnapshot:
        format_id, version, as_of, rows = json.loads(manifest)
        if format_id != "synthetic-close-snapshot-v1":
            raise ValueError("unsupported snapshot format")
        points = tuple(
            SnapshotPoint(
                CloseRevision(
                    PointKey(symbol, datetime.fromisoformat(event)),
                    datetime.fromisoformat(available),
                    datetime.fromisoformat(ingested),
                    close,
                ),
                batch_id,
            )
            for symbol, event, available, ingested, close, batch_id in rows
        )
        result = cls(version, datetime.fromisoformat(as_of), points)
        if result._manifest() != manifest:
            raise ValueError("noncanonical snapshot manifest")
        return result


class SyntheticCloseVersion:
    """Historical, exact-key access to one fixed collection of synthetic revisions."""

    def __init__(self, *, dataset_version: int, batches: Iterable[SyntheticBatch]) -> None:
        _check_version(dataset_version)
        self._version = dataset_version
        self._index: dict[PointKey, dict[datetime, tuple[CloseRevision, str]]] = {}
        for batch in batches:
            batch_id = batch.batch_id
            for row in batch.rows:
                versions = self._index.setdefault(row.key, {})
                earlier = versions.get(row.available_at)
                if earlier is None:
                    versions[row.available_at] = (row, batch_id)
                elif earlier[0] != row:
                    raise ValueError("conflicting revisions with the same publication time")
                else:
                    versions[row.available_at] = (row, min(batch_id, earlier[1]))

    def as_of(self, key: PointKey, *, decision_time: datetime) -> SnapshotPoint:
        decision = _utc(decision_time)
        if key.event_time > decision:
            raise NotAvailable("event is newer than the decision")
        revisions = self._index.get(key)
        if revisions is None:
            raise MissingPoint("no fixture observation")
        publication = max((time for time in revisions if time <= decision), default=None)
        if publication is None:
            raise NotAvailable("no revision was available at the decision")
        row, batch_id = revisions[publication]
        return SnapshotPoint(row, batch_id)

    def freeze(self, keys: Iterable[PointKey], *, as_of: datetime) -> SyntheticSnapshot:
        cutoff = _utc(as_of)
        requested = tuple(keys)
        if not requested or len(set(requested)) != len(requested):
            raise ValueError("a nonempty set of distinct required keys is needed")
        points = tuple(self.as_of(key, decision_time=cutoff) for key in requested)
        return SyntheticSnapshot(self._version, cutoff, points)
