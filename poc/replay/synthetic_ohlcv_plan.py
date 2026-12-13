"""Frozen synthetic OHLCV matching plan; no account mutation or live execution."""
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.data.synthetic_pit import _encode
from poc.replay.synthetic_matching import SyntheticLimitOrder, match_limit_order


class FrozenMatchingPlan:
    def __init__(self, database: Path):
        self.database = database
        self.store = FrozenOHLCVStore(database)
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS synthetic_ohlcv_plan (run_id TEXT PRIMARY KEY, body BLOB NOT NULL, digest TEXT NOT NULL)")

    def freeze(self, run_id: str, entries: tuple[tuple[str, datetime], ...], *, fee_rate: Decimal) -> str:
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise ValueError("invalid matching run")
        if type(entries) is not tuple or not 1 <= len(entries) <= 256:
            raise ValueError("bounded immutable plan required")
        if not isinstance(fee_rate, Decimal) or not fee_rate.is_finite() or fee_rate < 0:
            raise ValueError("invalid fee rate")
        rows = []
        prior = None
        version = None
        seen = set()
        for key, cutoff in entries:
            item = self.store.get(key, decision_time=cutoff)
            if cutoff != item.as_of:
                raise ValueError("cutoff must equal frozen snapshot time")
            identity = (item.bar.instrument, item.bar.event_time)
            if identity in seen or (prior is not None and cutoff <= prior):
                raise ValueError("duplicate bar or nonincreasing cutoff")
            if version is not None and item.dataset_version != version:
                raise ValueError("mixed dataset versions")
            seen.add(identity)
            prior, version = cutoff, item.dataset_version
            rows.append([key, item.as_of.isoformat()])
        body = _encode(["synthetic-match-plan-v1", run_id, version, str(fee_rate), rows])
        digest = sha256(body).hexdigest()
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute("INSERT INTO synthetic_ohlcv_plan VALUES (?, ?, ?) ON CONFLICT(run_id) DO NOTHING", (run_id, body, digest))
            if conn.execute("SELECT body,digest FROM synthetic_ohlcv_plan WHERE run_id=?", (run_id,)).fetchone() != (body, digest):
                raise ValueError("matching plan already frozen differently")
        return digest

    def match(self, run_id: str, sequence: int, order: SyntheticLimitOrder):
        with closing(sqlite3.connect(self.database)) as conn:
            row = conn.execute("SELECT body,digest FROM synthetic_ohlcv_plan WHERE run_id=?", (run_id,)).fetchone()
        if row is None or type(row[0]) is not bytes or sha256(row[0]).hexdigest() != row[1]:
            raise ValueError("matching plan missing or corrupt")
        fmt, bound_run, version, fee, entries = json.loads(row[0])
        if fmt != "synthetic-match-plan-v1" or bound_run != run_id or order.run_id != run_id:
            raise ValueError("matching run mismatch")
        if type(sequence) is not int or not 1 <= sequence <= len(entries):
            raise ValueError("invalid matching sequence")
        key, cutoff = entries[sequence-1]
        decision = datetime.fromisoformat(cutoff)
        item = self.store.get(key, decision_time=decision)
        if item.dataset_version != version or item.as_of != decision:
            raise ValueError("frozen snapshot metadata mismatch")
        return match_limit_order(order, item.bar, replay_time=decision,
                                 tick_size=item.tick_size, fee_rate=Decimal(fee))
