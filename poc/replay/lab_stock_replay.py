"""Trusted host LAB stock replay. No broker, new trial, approval or G7-A authority."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from poc.data.synthetic_ohlcv import FrozenOHLCVStore
from poc.replay.stock_checkpoint import Checkpoint, Lease, initialize, verify_prefix
from poc.replay.stock_events import apply_day, compare, project_day, window
from poc.replay.stock_execution import verify_execution
from poc.replay.stock_gate import StockGate
from poc.replay.stock_plan import load_plan
from poc.replay.synthetic_runtime import SyntheticReplayRuntime
from poc.research.lab_strategy import encode, target_units
from poc.scheduler.task_journal import SyntheticTaskJournal


def _now():
    return datetime.now(UTC)


class StockReplay:
    """One independent account per task, fenced by both the live control and a lease."""

    def __init__(self, journal, store, replay_database, task_id, *, mission_check=None):
        self.source = Path(journal.engine.url.database).resolve()
        self.db = Path(replay_database).resolve()
        self.store = store
        self.task = task_id
        self._separate()
        self.plan = self._read()
        self.run_id = "SYNTH-STOCK-" + self.plan.digest[:36].upper()
        self.account_id = "SYNTH-ACCOUNT-" + self.plan.digest[:36].upper()
        self.gate = StockGate(journal.engine, self.db, mission_check=mission_check)
        self.runtime = SyntheticReplayRuntime(self.db)

    def _separate(self):
        paths = (self.source, self.store.path)
        if self.source.samefile(self.store.path) or (
            self.db.exists() and any(self.db.samefile(p) for p in paths)
        ):
            raise ValueError("separate replay database required")

    def _read(self, *, completed=None):
        return load_plan(self.source, self.store, self.db.parent, self.task, completed=completed)

    def close(self):
        self.gate.close()

    def _account(self, conn, events, fills):
        self.runtime.verify_stock(
            conn, self.run_id, self.account_id, self.plan.rules.initial, self.plan.snapshots, fills
        )

        verify_execution(conn, self.account_id, self.plan, events)

    def _verify(self, conn, cp):
        events, fills = verify_prefix(conn, cp, self.plan, target_units)
        self._account(conn, events, fills)
        return events, fills

    def claim(self, *, ttl=timedelta(seconds=60), fencing_token=None):
        if type(ttl) is not timedelta or not timedelta(0) < ttl <= timedelta(minutes=5):
            raise ValueError("bounded positive lease duration required")
        self._separate()
        fence = self.gate.fence() if fencing_token is None else fencing_token
        with self.gate.transaction(fence) as tx:
            if self._read() != self.plan:
                raise ValueError("stock replay version changed")
            conn = tx.conn
            initialize(conn)
            cp = Checkpoint.read(conn, self.task, self.plan.digest)
            if cp is None:
                self.runtime.freeze_stock(
                    conn, self.run_id, self.account_id, self.plan.rules.initial, self.plan.snapshots
                )
                cp = Checkpoint(
                    self.task, self.plan.digest, 0, self.plan.digest, None, None, fence, None
                )
            if (
                cp.fence > fence
                or cp.owner
                and cp.fence == fence
                and _now() < datetime.fromisoformat(cp.expires)
            ):
                raise ValueError("stock replay lease already held or stale control")
            self._verify(conn, cp)
            lease = Lease(self.task, uuid4().hex, fence, _now() + ttl)
            cp.owner, cp.fence, cp.expires = lease.owner, fence, lease.expires_at.isoformat()
            cp.save(conn)
        return lease

    @contextmanager
    def _active(self, lease):
        if type(lease) is not Lease:
            raise TypeError("stock replay lease required")
        self._separate()
        with self.gate.transaction(lease.fence) as tx:
            cp = Checkpoint.read(tx.conn, self.task, self.plan.digest)
            if cp is None:
                raise ValueError("missing replay checkpoint")
            cp.authorize(lease, _now())
            yield tx, cp
            cp.authorize(lease, _now())

    def release(self, lease):
        self._separate()
        with self.gate.transaction(lease.fence) as tx:
            cp = Checkpoint.read(tx.conn, self.task, self.plan.digest)
            if cp is None:
                raise ValueError("missing replay checkpoint")
            cp.authorize(lease, _now())
            cp.owner = cp.expires = None
            cp.save(tx.conn)

    def step(self, lease, sequence):
        """Atomically deliver one frozen close. Redelivery checks all receipts."""
        with self._active(lease) as (tx, cp):
            if (
                type(sequence) is not int
                or not 1 <= sequence <= len(self.plan.snapshots)
                or sequence > cp.sequence + 1
            ):
                raise ValueError("invalid replay sequence or gap")
            events, fills = self._verify(tx.conn, cp)
            if sequence <= cp.sequence:
                return False
            if self._read() != self.plan:
                raise ValueError("stock replay version changed")
            snapshots = self.plan.snapshots
            item = snapshots[sequence - 1]
            last = events[-1] if events else None
            previous = snapshots[sequence - 2].bar if last else None
            event, fill = project_day(
                self.plan.rules,
                sequence,
                previous,
                item,
                last,
                target_units,
                final=sequence == len(snapshots),
            )
            apply_day(tx, self.runtime, self.run_id, self.account_id, item, last, event, fill)
            self._account(tx.conn, [*events, event], [*fills, fill])
            cp.append(tx.conn, event)
        return True

    def finish(self, lease):
        with self._active(lease) as (tx, cp):
            if cp.sequence != len(self.plan.snapshots):
                raise ValueError("stock replay incomplete")
            events, _ = self._verify(tx.conn, cp)
            actual = window(events, self.plan.rules.initial)
            expected = self._read(completed=self.plan)
            comparison = compare(actual, expected)
            payload = encode(
                dict(
                    **self.plan.header,
                    window=actual,
                    events=events,
                    comparison=comparison,
                    run_id=self.run_id,
                    account_id=self.account_id,
                    status="RECONCILED",
                    g7a="NOT_RUN",
                    admission="INELIGIBLE",
                )
            )
            digest = sha256(payload).hexdigest()
            if cp.published is None:
                tx.conn.execute(
                    "INSERT INTO lab_stock_replays VALUES(?,?,?)", (self.task, digest, payload)
                )
                cp.published = digest
                cp.save(tx.conn)
            elif cp.published != digest:
                raise ValueError("replay persisted evidence mismatch")
        return {"digest": digest, "replay": json.loads(payload)}


def replay_stock_fixture(
    journal: SyntheticTaskJournal,
    store: FrozenOHLCVStore,
    replay_database: Path,
    task_id: str,
    *,
    expected_identity: tuple[str, str, str, str] | None = None,
) -> dict:
    """Resume the last verified close. A failed worker must expire or be fenced out."""
    replay = StockReplay(journal, store, replay_database, task_id)
    try:
        header = replay.plan.header
        if expected_identity is not None and expected_identity != tuple(
            header[field]
            for field in ("protocol_id", "parameters_ref", "strategy_digest", "backtest_digest")
        ):
            raise ValueError("replay frozen identity mismatch")
        lease = replay.claim()
        cursor = replay.runtime.clock.cursor(replay.run_id)
        for sequence in range(cursor.sequence + 1, len(replay.plan.snapshots) + 1):
            replay.step(lease, sequence)
        result = replay.finish(lease)
        replay.release(lease)
        return result
    finally:
        replay.close()
