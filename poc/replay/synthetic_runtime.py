"""Atomic synthetic replay coordinator: clock tick and account effects share one SQLite txn.

This fixture runtime is deliberately local-only. It has no network or broker routes.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from poc.data.synthetic_ohlcv import FrozenOHLCV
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
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            applied = self._advance(conn, run_id, sequence, snapshot_id, account_id, fill)
            conn.commit()
            return applied

    def _stock_connection(self, conn: sqlite3.Connection) -> None:
        if not conn.in_transaction or not Path(self._database).samefile(
            conn.execute("PRAGMA database_list").fetchone()[2]
        ):
            raise ReplayRuntimeConflict("stock replay requires a local transaction")

    def freeze_stock(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        account_id: str,
        initial_cash: int,
        snapshots: tuple[FrozenOHLCV, ...],
    ) -> str:
        """Initialize once. Caller owns BEGIN IMMEDIATE and checkpoint commit/rollback."""
        self._stock_connection(conn)
        payload, digest = self.clock._stock_plan(run_id, snapshots)
        if conn.execute(
            "SELECT 1 FROM synthetic_replay_clock WHERE run_id=? "
            "UNION ALL SELECT 1 FROM synthetic_accounts WHERE account_id=? "
            "UNION ALL SELECT 1 FROM synthetic_replay_account_binding "
            "WHERE run_id=? OR account_id=?",
            (run_id, account_id, run_id, account_id),
        ).fetchone():
            raise ReplayRuntimeConflict("stock replay requires a fresh plan and account")
        self.ledger._new_stock_account(conn, account_id, initial_cash)
        conn.execute(
            "INSERT INTO synthetic_replay_clock VALUES(?, ?, ?, 0)", (run_id, payload, digest)
        )
        conn.execute(
            "INSERT INTO synthetic_replay_account_binding VALUES(?, ?, NULL)",
            (run_id, account_id),
        )
        return digest

    @staticmethod
    def _stock_fill(sequence: int, snapshot: FrozenOHLCV, fill: SyntheticFill | None) -> None:
        if type(sequence) is not int or sequence < 1 or type(snapshot) is not FrozenOHLCV:
            raise ReplayRuntimeConflict("stock replay tick required")
        if fill is None:
            return
        bar = snapshot.bar
        if (
            type(fill) is not SyntheticFill
            or type(fill.run_id) is not str
            or not re.fullmatch("[0-9a-f]{32}", fill.run_id)
            or type(fill.ordinal) is not int
            or sequence < 2
            or fill.ordinal != sequence - 1
            or fill.instrument != bar.instrument
            or fill.event_time != bar.event_time
            or fill.bar_digest != snapshot.snapshot_id
            or not bar.volume_lots
            or type(fill.fill_price) is not Decimal
            or not fill.fill_price.is_finite()
            or fill.fill_price != bar.close / snapshot.tick_size
            or type(fill.fee) is not Decimal
            or not fill.fee.is_finite()
            or fill.fee < 0
            or fill.fee != fill.fee.to_integral_value()
        ):
            raise ReplayRuntimeConflict("fill does not match the frozen next close")

    def advance_stock(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        sequence: int,
        snapshot: FrozenOHLCV,
        *,
        account_id: str,
        fill: SyntheticFill | None = None,
    ) -> bool:
        """Join the host transaction so a failure rolls back both effects and checkpoint."""
        self._stock_connection(conn)
        self._stock_fill(sequence, snapshot, fill)
        return self._advance(
            conn, run_id, sequence, snapshot.snapshot_id, account_id, fill, stock=snapshot
        )

    def verify_stock(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        account_id: str,
        initial_cash: int,
        snapshots: tuple[FrozenOHLCV, ...],
        fills: list[SyntheticFill | None],
    ) -> None:
        """Compare every persisted projection with an isolated replay of the sealed prefix."""
        self._stock_connection(conn)
        plan, digest = self.clock._stock_plan(run_id, snapshots)
        if len(fills) > len(snapshots) or self.clock._row(conn, run_id) != (
            plan,
            digest,
            len(fills),
        ):
            raise ReplayRuntimeConflict("stock checkpoint clock mismatch")
        expected_effects = []
        expected_orders = []
        fill_run = None
        with closing(sqlite3.connect(":memory:")) as check:
            self.ledger._initialize(check)
            self.ledger._new_stock_account(check, account_id, initial_cash)
            for sequence, fill in enumerate(fills, 1):
                snapshot = snapshots[sequence - 1]
                self._stock_fill(sequence, snapshot, fill)
                expected_effects.append(
                    (sequence, snapshot.snapshot_id, self._effect_digest(account_id, fill))
                )
                if fill is None:
                    continue
                if fill_run is not None and fill_run != fill.run_id:
                    raise ReplayRuntimeConflict("stock checkpoint has multiple fill runs")
                fill_run = fill.run_id
                expected_orders.append((fill.ordinal, fill.fill_id))
                self._apply_fill(check, account_id, fill, stock_ticks=True)
            self._verify_stock_ledger(conn, check, account_id)
        if (
            conn.execute(
                "SELECT account_id, fill_run_id FROM synthetic_replay_account_binding "
                "WHERE run_id=?",
                (run_id,),
            ).fetchone()
            != (account_id, fill_run)
            or conn.execute(
                "SELECT sequence, snapshot_id, payload_digest FROM synthetic_replay_effects "
                "WHERE run_id=? ORDER BY sequence",
                (run_id,),
            ).fetchall()
            != expected_effects
            or conn.execute(
                "SELECT ordinal, fill_id FROM synthetic_replay_order_effects "
                "WHERE run_id=? ORDER BY ordinal",
                (run_id,),
            ).fetchall()
            != expected_orders
        ):
            raise ReplayRuntimeConflict("stock replay receipts or account binding mismatch")

    @staticmethod
    def _verify_stock_ledger(conn, check, account_id):
        # Entry sequence numbers are shared across accounts. Compare in sequence
        # order, retaining every entry's fill identity and net accounting fields.
        for query in (
            "SELECT initial_cash, cash, realized_pnl FROM synthetic_accounts WHERE account_id=?",
            "SELECT policy FROM synthetic_account_cost_policy WHERE account_id=?",
            (
                "SELECT instrument, quantity, average_cost FROM synthetic_positions "
                "WHERE account_id=? ORDER BY instrument"
            ),
            "SELECT fill_id, payload FROM synthetic_fills WHERE account_id=? ORDER BY fill_id",
            (
                "SELECT fill_id, instrument, side, quantity, price, fee, cash_delta, realized_delta "
                "FROM synthetic_ledger_entries WHERE account_id=? ORDER BY sequence"
            ),
        ):
            expected = check.execute(query, (account_id,)).fetchall()
            if conn.execute(query, (account_id,)).fetchall() != expected:
                raise ReplayRuntimeConflict("stock ledger checkpoint mismatch")

    @staticmethod
    def _effect_digest(account_id: str, fill: SyntheticFill | None) -> str:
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
        return sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def _advance(
        self, conn, run_id, sequence, snapshot_id, account_id, fill, *, stock=None
    ) -> bool:
        payload_digest = self._effect_digest(account_id, fill)
        version, plan, consumed, _ = SyntheticReplayClock._read(
            conn, run_id, stock=stock is not None
        )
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
                return False
            raise ReplayRuntimeConflict("replay tick was already applied with different effects")
        if sequence != consumed + 1:
            raise ReplayRuntimeConflict("replay tick gap")
        if stock is None:
            snapshot = self.clock._snapshots.get(snapshot_id)
            if (
                snapshot.dataset_version != version
                or snapshot.as_of.isoformat(timespec="microseconds") != plan[sequence - 1][1]
            ):
                raise ReplayRuntimeConflict("snapshot metadata differs from frozen replay plan")
        elif (
            stock.dataset_version != version
            or stock.bar.event_time.isoformat(timespec="microseconds") != plan[sequence - 1][1]
        ):
            raise ReplayRuntimeConflict("stock bar differs from frozen plan")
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
            if consumed or stock is not None:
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
            if stock is None:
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
            if (
                binding[1] is None
                and conn.execute(
                    "SELECT 1 FROM synthetic_replay_account_binding WHERE fill_run_id=?",
                    (fill.run_id,),
                ).fetchone()
            ):
                raise ReplayRuntimeConflict("fill run already bound to another replay")
            if conn.execute(
                "SELECT 1 FROM synthetic_replay_order_effects WHERE (run_id=? AND ordinal=?) OR fill_id=?",
                (run_id, fill.ordinal, fill.fill_id),
            ).fetchone():
                raise ReplayRuntimeConflict("order already filled in replay")
            self._apply_fill(conn, account_id, fill, stock_ticks=stock is not None)
            if binding[1] is None:
                conn.execute(
                    "UPDATE synthetic_replay_account_binding SET fill_run_id=? WHERE run_id=?",
                    (fill.run_id, run_id),
                )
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
    def _apply_fill(
        conn: sqlite3.Connection, account_id: str, fill: SyntheticFill, *, stock_ticks=False
    ) -> None:
        if not SyntheticAccountLedger._apply_fill(conn, account_id, fill, stock_ticks=stock_ticks):
            raise ReplayRuntimeConflict("fill already exists outside this tick")
