"""Content-addressed synthetic OHLCV observations; no market feed or live execution."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from contextlib import closing
from pathlib import Path
import json
import sqlite3

from poc.data.synthetic_pit import _utc, _digest, _encode, _check_digest
from poc.replay.synthetic_matching import SyntheticBar


@dataclass(frozen=True, slots=True)
class FrozenOHLCV:
    dataset_version: int
    as_of: datetime
    ingested_at: datetime
    bar: SyntheticBar
    tick_size: Decimal

    def __post_init__(self):
        object.__setattr__(self, "as_of", _utc(self.as_of))
        object.__setattr__(self, "ingested_at", _utc(self.ingested_at))
        if type(self.dataset_version) is not int or self.dataset_version < 1:
            raise ValueError("positive dataset version required")
        if type(self.bar) is not SyntheticBar:
            raise ValueError("typed synthetic bar required")
        if not self.bar.available_at <= self.ingested_at <= self.as_of:
            raise ValueError("OHLCV unavailable at cutoff")
        if not isinstance(self.tick_size, Decimal) or not self.tick_size.is_finite() or self.tick_size <= 0:
            raise ValueError("positive decimal tick required")
        if any(p % self.tick_size for p in (self.bar.open, self.bar.high, self.bar.low, self.bar.close)):
            raise ValueError("OHLCV price off tick")

    def manifest(self):
        b = self.bar
        return _encode(["synthetic-ohlcv-v1", self.dataset_version, self.as_of.isoformat(),
                        self.ingested_at.isoformat(), str(self.tick_size), b.instrument,
                        b.event_time.isoformat(), b.available_at.isoformat(),
                        str(b.open), str(b.high), str(b.low), str(b.close), b.volume_lots])

    @property
    def snapshot_id(self):
        return _digest(self.manifest())

    @classmethod
    def decode(cls, raw):
        fmt, version, cutoff, ingested, tick, symbol, event, available, o, h, l, c, v = json.loads(raw)
        if fmt != "synthetic-ohlcv-v1":
            raise ValueError("unknown OHLCV format")
        result = cls(version, datetime.fromisoformat(cutoff), datetime.fromisoformat(ingested),
                     SyntheticBar(symbol, datetime.fromisoformat(event), datetime.fromisoformat(available),
                                  Decimal(o), Decimal(h), Decimal(l), Decimal(c), v), Decimal(tick))
        if result.manifest() != raw:
            raise ValueError("noncanonical OHLCV manifest")
        return result


class FrozenOHLCVStore:
    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS synthetic_ohlcv (id TEXT PRIMARY KEY, manifest BLOB NOT NULL)")

    def save(self, snapshot: FrozenOHLCV):
        raw = snapshot.manifest()
        key = snapshot.snapshot_id
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO synthetic_ohlcv VALUES (?, ?) ON CONFLICT(id) DO NOTHING", (key, raw))
            if conn.execute("SELECT manifest FROM synthetic_ohlcv WHERE id=?", (key,)).fetchone() != (raw,):
                raise ValueError("OHLCV content conflict")
        return key

    def get(self, key: str, *, decision_time: datetime):
        _check_digest(key)
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute("SELECT manifest FROM synthetic_ohlcv WHERE id=?", (key,)).fetchone()
        if row is None or type(row[0]) is not bytes or _digest(row[0]) != key:
            raise ValueError("OHLCV missing or integrity failure")
        result = FrozenOHLCV.decode(row[0])
        if _utc(decision_time) < result.as_of:
            raise ValueError("OHLCV snapshot newer than decision")
        return result
