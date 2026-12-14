"""Atomic synthetic replay coordinator: clock tick and account effects share one SQLite txn.

This fixture runtime is deliberately local-only. It has no network or broker routes.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from poc.replay.synthetic_ledger import (
    LedgerRejected,
    SyntheticAccountLedger,
)
from poc.replay.synthetic_matching import SyntheticFill
from poc.replay.synthetic_replay_clock import ReplayConflict, SyntheticReplayClock


class ReplayRuntimeConflict(ReplayConflict):
    """Replay tick redelivery or input conflicts with its durable receipt."""


class SyntheticReplayRuntime:
    """Commit a replay cursor advance and optional fill/account effects atomically."""

    def __init__(self, database: Path) -> None:
        self._database = str(database)
        self.clock = SyntheticReplayClock(database)
        self.ledger = SyntheticAccountLedger(database)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_replay_effects ("
                "run_id TEXT NOT NULL, sequence INTEGER NOT NULL, snapshot_id TEXT NOT NULL, "
                "payload_digest TEXT NOT NULL, PRIMARY KEY(run_id, sequence))"
            )

            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_replay_account_binding ("
                "run_id TEXT PRIMARY KEY, account_id TEXT NOT NULL UNIQUE, fill_run_id TEXT UNIQUE)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS synthetic_replay_order_effects ("
                "run_id TEXT NOT NULL, ordinal INTEGER NOT NULL, fill_id TEXT NOT NULL UNIQUE, "
                "PRIMARY KEY(run_id, ordinal))"
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def advance_tick(
        self,
        run_id: str,
        sequence: int,
        snapshot_id: str,
        *,
        account_id: str,
        fill: SyntheticFill | None = None,
    ) -> bool:
        """Atomically advance one frozen tick and apply its optional fill.

        An exact retry returns False. Reusing a tick with a different fill is rejected.
        Any failure rolls back the cursor, effect receipt and account ledger together.
        """
        if type(sequence) is not int or sequence < 1:
            raise ReplayRuntimeConflict("positive replay sequence required")
        if fill is not None and type(fill) is not SyntheticFill:
            raise LedgerRejected("only a validated synthetic fill is accepted")
        payload = {
            "account_id": account_id,
            "fill_id": None if fill is None else fill.fill_id,
            "fill": None
            if fill is None
            else {
                "run_id": fill.run_id,
                "ordinal": fill.ordinal,
                "instrument": fill.instrument,
                "side": fill.side,
                "quantity": fill.quantity_lots,
                "price": str(fill.fill_price),
                "fee": str(fill.fee),
                "event_time": fill.event_time.isoformat(),
                "bar_digest": fill.bar_digest,
            },
        }
        payload_digest = sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            version, plan, consumed, _ = SyntheticReplayClock._read(conn, run_id)
            if sequence > len(plan) or plan[sequence - 1][0] != snapshot_id:
                raise ReplayRuntimeConflict("tick does not match frozen replay plan")
            self._verify_receipts(conn, run_id, plan, consumed)
            receipt = conn.execute(
                "SELECT snapshot_id, payload_digest FROM synthetic_replay_effects "
                "WHERE run_id=? AND sequence=?",
                (run_id, sequence),
            ).fetchone()
            if sequence <= consumed:
                if receipt == (snapshot_id, payload_digest):
                    conn.rollback()
                    return False
                raise ReplayRuntimeConflict(
                    "replay tick was already applied with different effects"
                )
            if sequence != consumed + 1:
                raise ReplayRuntimeConflict("replay tick gap")
            snapshot = self.clock._snapshots.get(snapshot_id)
            if (
                snapshot.dataset_version != version
                or snapshot.as_of.isoformat(timespec="microseconds") != plan[sequence - 1][1]
            ):
                raise ReplayRuntimeConflict("snapshot metadata differs from frozen replay plan")
            account = conn.execute(
                "SELECT 1 FROM synthetic_accounts WHERE account_id=?", (account_id,)
            ).fetchone()
            if account is None:
                raise LedgerRejected("account does not exist")
            binding = conn.execute(
                "SELECT account_id, fill_run_id FROM synthetic_replay_account_binding WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if binding is None:
                if consumed:
                    raise ReplayRuntimeConflict("legacy replay requires explicit binding migration")
                if conn.execute(
                    "SELECT 1 FROM synthetic_replay_account_binding WHERE account_id=?",
                    (account_id,),
                ).fetchone():
                    raise ReplayRuntimeConflict("account already bound to another replay")
                conn.execute(
                    "INSERT INTO synthetic_replay_account_binding(run_id, account_id) VALUES(?, ?)",
                    (run_id, account_id),
                )
                binding = (account_id, None)
            if binding[0] != account_id:
                raise ReplayRuntimeConflict("replay account binding mismatch")
            if fill is not None:
                if fill.event_time.utcoffset() is None or fill.event_time > snapshot.as_of:
                    raise ReplayRuntimeConflict("fill time exceeds replay snapshot")
                visible = {
                    point.row.key.symbol.replace("SYNTH-", "SYN_", 1)
                    for point in snapshot.read(decision_time=snapshot.as_of)
                }
                if fill.instrument not in visible:
                    raise ReplayRuntimeConflict(
                        "frozen snapshot lacks market data for the filled instrument"
                    )
                if binding[1] is not None and binding[1] != fill.run_id:
                    raise ReplayRuntimeConflict("fill run binding mismatch")
                if binding[1] is None:
                    if conn.execute(
                        "SELECT 1 FROM synthetic_replay_account_binding WHERE fill_run_id=?",
                        (fill.run_id,),
                    ).fetchone():
                        raise ReplayRuntimeConflict("fill run already bound to another replay")
                    conn.execute(
                        "UPDATE synthetic_replay_account_binding SET fill_run_id=? WHERE run_id=?",
                        (fill.run_id, run_id),
                    )
                if conn.execute(
                    "SELECT 1 FROM synthetic_replay_order_effects WHERE (run_id=? AND ordinal=?) OR fill_id=?",
                    (run_id, fill.ordinal, fill.fill_id),
                ).fetchone():
                    raise ReplayRuntimeConflict("order already filled in replay")
                self._apply_fill(conn, account_id, fill)
                conn.execute(
                    "INSERT INTO synthetic_replay_order_effects VALUES(?, ?, ?)",
                    (run_id, fill.ordinal, fill.fill_id),
                )
            conn.execute(
                "INSERT INTO synthetic_replay_effects(run_id, sequence, snapshot_id, payload_digest) "
                "VALUES(?, ?, ?, ?)",
                (run_id, sequence, snapshot_id, payload_digest),
            )
            conn.execute(
                "UPDATE synthetic_replay_clock SET consumed=? WHERE run_id=?",
                (sequence, run_id),
            )
            conn.commit()
        return True

    def completion_digest(self, run_id: str, *, account_id: str) -> str:
        """Digest a fully consumed replay run and its ledger effects for G7-A evidence.

        Raises while any frozen tick is unapplied, so an incomplete run cannot be cited.
        """
        with closing(self._connect()) as conn:
            version, plan, consumed, plan_digest = SyntheticReplayClock._read(conn, run_id)
            if not plan:
                raise ReplayRuntimeConflict("replay run has no frozen plan")
            if consumed != len(plan):
                raise ReplayRuntimeConflict("replay run is not complete")
            binding = conn.execute(
                "SELECT account_id, fill_run_id FROM synthetic_replay_account_binding WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if binding is None or binding[0] != account_id:
                raise ReplayRuntimeConflict("replay account binding mismatch")
            receipts = conn.execute(
                "SELECT sequence, snapshot_id, payload_digest FROM synthetic_replay_effects "
                "WHERE run_id=? ORDER BY sequence",
                (run_id,),
            ).fetchall()
            if len(receipts) != len(plan) or [row[0] for row in receipts] != list(
                range(1, len(plan) + 1)
            ):
                raise ReplayRuntimeConflict("replay receipt coverage mismatch")
            account = self.ledger.snapshot(account_id)
        payload = {
            "run_id": run_id,
            "plan_digest": plan_digest,
            "version": version,
            "receipts": [list(row) for row in receipts],
            "account": {
                "cash": str(account.cash),
                "realized_pnl": str(account.realized_pnl),
                "positions": [
                    [instrument, quantity, str(cost)]
                    for instrument, quantity, cost in account.positions
                ],
                "ledger_entries": account.ledger_entries,
            },
        }
        return sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @staticmethod
    def _verify_receipts(conn: sqlite3.Connection, run_id: str, plan, consumed: int) -> None:
        rows = conn.execute(
            "SELECT sequence, snapshot_id, payload_digest FROM synthetic_replay_effects "
            "WHERE run_id=? ORDER BY sequence",
            (run_id,),
        ).fetchall()
        if len(rows) != consumed or consumed > len(plan):
            raise ReplayRuntimeConflict("replay receipt coverage mismatch")
        for expected, (sequence, snapshot_id, digest) in enumerate(rows, 1):
            if (
                sequence != expected
                or snapshot_id != plan[expected - 1][0]
                or not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
            ):
                raise ReplayRuntimeConflict("replay receipt integrity mismatch")

    @staticmethod
    def _apply_fill(conn: sqlite3.Connection, account_id: str, fill: SyntheticFill) -> None:
        if not SyntheticAccountLedger._apply_fill(conn, account_id, fill):
            raise ReplayRuntimeConflict("fill already exists outside this tick")
