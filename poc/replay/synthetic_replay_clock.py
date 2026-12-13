"""Durable virtual clock over frozen synthetic M05 snapshots."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore


class ReplayConflict(ValueError):
    """A replay input disagrees with its frozen plan or current progress."""


@dataclass(frozen=True, slots=True)
class ReplayCursor:
    sequence: int
    virtual_time: datetime | None
    snapshot_id: str | None


def _validate_run_id(run_id: str) -> None:
    if type(run_id) is not str or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", run_id) is None:
        raise ValueError("invalid synthetic replay identifier")


class SyntheticReplayClock:
    def __init__(self, database: Path) -> None:
        self._database = database
        self._snapshots = SyntheticSnapshotStore(database)
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_replay_clock ("
                "run_id TEXT PRIMARY KEY NOT NULL, plan BLOB NOT NULL, "
                "plan_digest TEXT NOT NULL, consumed INTEGER NOT NULL CHECK (consumed >= 0))"
            )

    def freeze(self, run_id: str, snapshot_ids: tuple[str, ...]) -> str:
        _validate_run_id(run_id)
        if type(snapshot_ids) is not tuple or not 1 <= len(snapshot_ids) <= 256:
            raise ValueError("one to 256 synthetic replay snapshots required")
        if any(type(snapshot_id) is not str for snapshot_id in snapshot_ids):
            raise ValueError("synthetic replay snapshots must be content IDs")
        if len(set(snapshot_ids)) != len(snapshot_ids):
            raise ReplayConflict("duplicate snapshot in replay plan")
        plan = []
        prior_time = None
        version = None
        for snapshot_id in snapshot_ids:
            snapshot = self._snapshots.get(snapshot_id)
            if prior_time is not None and snapshot.as_of < prior_time:
                raise ReplayConflict("virtual clock cannot move backward")
            if version is not None and snapshot.dataset_version != version:
                raise ReplayConflict("replay plan must use a single data version")
            snapshot.read(decision_time=snapshot.as_of)
            prior_time, version = snapshot.as_of, snapshot.dataset_version
            plan.append((snapshot_id, prior_time.isoformat(timespec="microseconds")))
        payload = json.dumps([version, plan], separators=(",", ":")).encode("ascii")
        digest = sha256(payload).hexdigest()
        with closing(sqlite3.connect(self._database)) as conn, conn:
            conn.execute(
                "INSERT INTO synthetic_replay_clock (run_id, plan, plan_digest, consumed) "
                "VALUES (?, ?, ?, 0) ON CONFLICT (run_id) DO NOTHING",
                (run_id, payload, digest),
            )
            if self._row(conn, run_id)[:2] != (payload, digest):
                raise ReplayConflict("replay plan was already frozen with different inputs")
        return digest

    def cursor(self, run_id: str) -> ReplayCursor:
        _validate_run_id(run_id)
        with closing(sqlite3.connect(self._database)) as conn:
            _, plan, consumed, _ = self._read(conn, run_id)
        if not consumed:
            return ReplayCursor(0, None, None)
        snapshot, instant = plan[consumed - 1]
        return ReplayCursor(consumed, datetime.fromisoformat(instant), snapshot)

    def completed_plan_digest(self, run_id: str, snapshot_ids: tuple[str, ...]) -> str:
        """Verify that the exact ordered snapshot plan was completely consumed."""
        _validate_run_id(run_id)
        with closing(sqlite3.connect(self._database)) as conn:
            _, plan, consumed, digest = self._read(conn, run_id)
        if consumed != len(plan) or snapshot_ids != tuple(item[0] for item in plan):
            raise ReplayConflict("replay did not complete the requested snapshot plan")
        for snapshot_id in snapshot_ids:
            self._snapshots.get(snapshot_id)
        return digest

    def advance(self, run_id: str, sequence: int, snapshot_id: str) -> bool:
        """Commit one tick. Return false for an exact redelivery of an accepted tick."""
        _validate_run_id(run_id)
        if type(sequence) is not int or sequence < 1 or type(snapshot_id) is not str:
            raise ReplayConflict("invalid replay delivery")
        with closing(sqlite3.connect(self._database)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            version, plan, consumed, _ = self._read(conn, run_id)
            if sequence > len(plan) or plan[sequence - 1][0] != snapshot_id:
                raise ReplayConflict("delivery does not match the frozen replay plan")
            if sequence <= consumed:
                return False
            if sequence != consumed + 1:
                raise ReplayConflict("gap in replay delivery")
            snapshot = self._snapshots.get(snapshot_id)
            if (
                snapshot.dataset_version != version
                or snapshot.as_of.isoformat(timespec="microseconds") != plan[sequence - 1][1]
            ):
                raise ReplayConflict("frozen replay snapshot metadata differs")
            conn.execute(
                "UPDATE synthetic_replay_clock SET consumed = ? WHERE run_id = ?",
                (sequence, run_id),
            )
        return True

    @staticmethod
    def _row(conn: sqlite3.Connection, run_id: str) -> tuple[bytes, str, int]:
        row = conn.execute(
            "SELECT plan, plan_digest, consumed FROM synthetic_replay_clock WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise ReplayConflict("replay plan is not registered")
        return row

    @classmethod
    def _read(cls, conn: sqlite3.Connection, run_id: str) -> tuple[int, list, int, str]:
        payload, digest, consumed = cls._row(conn, run_id)
        if type(payload) is not bytes or sha256(payload).hexdigest() != digest:
            raise ReplayConflict("frozen replay plan failed integrity check")
        version, plan = json.loads(payload)
        if type(consumed) is not int or not 0 <= consumed <= len(plan):
            raise ReplayConflict("invalid replay cursor")
        return version, plan, consumed, digest
