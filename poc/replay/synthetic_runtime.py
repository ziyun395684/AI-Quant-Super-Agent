"""Atomic synthetic replay coordinator: clock tick and account effects share one SQLite txn.

This fixture runtime is deliberately local-only. It has no network or broker routes.
"""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from poc.replay.synthetic_ledger import (
    LedgerConflict, LedgerRejected, SyntheticAccountLedger, _money,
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
            "fill": None if fill is None else {
                "run_id": fill.run_id, "ordinal": fill.ordinal, "instrument": fill.instrument,
                "side": fill.side, "quantity": fill.quantity_lots, "price": str(fill.fill_price),
                "fee": str(fill.fee), "event_time": fill.event_time.isoformat(),
                "bar_digest": fill.bar_digest,
            },
        }
        payload_digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            version, plan, consumed, _ = SyntheticReplayClock._read(conn, run_id)
            if sequence > len(plan) or plan[sequence - 1][0] != snapshot_id:
                raise ReplayRuntimeConflict("tick does not match frozen replay plan")
            receipt = conn.execute(
                "SELECT snapshot_id, payload_digest FROM synthetic_replay_effects "
                "WHERE run_id=? AND sequence=?", (run_id, sequence)
            ).fetchone()
            if sequence <= consumed:
                if receipt == (snapshot_id, payload_digest):
                    conn.rollback()
                    return False
                raise ReplayRuntimeConflict("replay tick was already applied with different effects")
            if sequence != consumed + 1:
                raise ReplayRuntimeConflict("replay tick gap")
            snapshot = self.clock._snapshots.get(snapshot_id)
            if (
                snapshot.dataset_version != version
                or snapshot.as_of.isoformat(timespec="microseconds") != plan[sequence - 1][1]
            ):
                raise ReplayRuntimeConflict("snapshot metadata differs from frozen replay plan")
            account = conn.execute("SELECT 1 FROM synthetic_accounts WHERE account_id=?", (account_id,)).fetchone()
            if account is None:
                raise LedgerRejected("account does not exist")
            binding = conn.execute(
                "SELECT account_id, fill_run_id FROM synthetic_replay_account_binding WHERE run_id=?", (run_id,)
            ).fetchone()
            if binding is None:
                if consumed:
                    raise ReplayRuntimeConflict("legacy replay requires explicit binding migration")
                if conn.execute("SELECT 1 FROM synthetic_replay_account_binding WHERE account_id=?", (account_id,)).fetchone():
                    raise ReplayRuntimeConflict("account already bound to another replay")
                conn.execute("INSERT INTO synthetic_replay_account_binding(run_id, account_id) VALUES(?, ?)", (run_id, account_id))
                binding = (account_id, None)
            if binding[0] != account_id:
                raise ReplayRuntimeConflict("replay account binding mismatch")
            if fill is not None:
                if fill.event_time.utcoffset() is None or fill.event_time > snapshot.as_of:
                    raise ReplayRuntimeConflict("fill time exceeds replay snapshot")
                if binding[1] is not None and binding[1] != fill.run_id:
                    raise ReplayRuntimeConflict("fill run binding mismatch")
                if binding[1] is None:
                    if conn.execute("SELECT 1 FROM synthetic_replay_account_binding WHERE fill_run_id=?", (fill.run_id,)).fetchone():
                        raise ReplayRuntimeConflict("fill run already bound to another replay")
                    conn.execute("UPDATE synthetic_replay_account_binding SET fill_run_id=? WHERE run_id=?", (fill.run_id, run_id))
                if conn.execute("SELECT 1 FROM synthetic_replay_order_effects WHERE (run_id=? AND ordinal=?) OR fill_id=?",
                                (run_id, fill.ordinal, fill.fill_id)).fetchone():
                    raise ReplayRuntimeConflict("order already filled in replay")
                self._apply_fill(conn, account_id, fill)
                conn.execute("INSERT INTO synthetic_replay_order_effects VALUES(?, ?, ?)", (run_id, fill.ordinal, fill.fill_id))
            conn.execute(
                "INSERT INTO synthetic_replay_effects(run_id, sequence, snapshot_id, payload_digest) "
                "VALUES(?, ?, ?, ?)", (run_id, sequence, snapshot_id, payload_digest)
            )
            conn.execute(
                "UPDATE synthetic_replay_clock SET consumed=? WHERE run_id=?",
                (sequence, run_id),
            )
            conn.commit()
        return True

    @staticmethod
    def _apply_fill(conn: sqlite3.Connection, account_id: str, fill: SyntheticFill) -> None:
        if not isinstance(account_id, str) or not account_id.startswith("SYNTH-"):
            raise LedgerRejected("synthetic account identifier required")
        if len(fill.fill_id) != 64 or any(ch not in "0123456789abcdef" for ch in fill.fill_id):
            raise LedgerRejected("invalid fill identity")
        qty = fill.quantity_lots
        if type(qty) is not int or qty <= 0 or fill.side not in ("BUY", "SELL"):
            raise LedgerRejected("invalid fill quantity or side")
        price, fee = _money(fill.fill_price, "fill_price"), _money(fill.fee, "fee")
        if price <= 0 or fee < 0:
            raise LedgerRejected("invalid fill price or fee")
        payload = json.dumps({
            "account_id": account_id, "run_id": fill.run_id, "ordinal": fill.ordinal,
            "instrument": fill.instrument, "side": fill.side, "quantity": qty,
            "price": str(price), "fee": str(fee), "event_time": fill.event_time.isoformat(),
            "bar_digest": fill.bar_digest,
        }, sort_keys=True, separators=(",", ":"))
        prior = conn.execute(
            "SELECT account_id, payload FROM synthetic_fills WHERE fill_id=?", (fill.fill_id,)
        ).fetchone()
        if prior is not None:
            if prior == (account_id, payload):
                return
            raise LedgerConflict("fill identity was previously used with different content")
        account = conn.execute(
            "SELECT cash, realized_pnl FROM synthetic_accounts WHERE account_id=?", (account_id,)
        ).fetchone()
        if account is None:
            raise LedgerRejected("account does not exist")
        notional = _money(price * qty, "notional")
        cash_delta = _money(-notional - fee if fill.side == "BUY" else notional - fee, "cash_delta")
        position = conn.execute(
            "SELECT quantity, average_cost FROM synthetic_positions WHERE account_id=? AND instrument=?",
            (account_id, fill.instrument),
        ).fetchone()
        old_qty, old_avg = (0, Decimal("0")) if position is None else (position[0], _money(position[1], "average_cost"))
        realized_delta = Decimal("0")
        cash = _money(account[0], "cash")
        if fill.side == "BUY":
            if cash + cash_delta < 0:
                raise LedgerRejected("insufficient synthetic cash")
            new_qty = old_qty + qty
            new_avg = _money((old_avg * old_qty + price * qty) / new_qty, "average_cost")
        else:
            if old_qty < qty:
                raise LedgerRejected("sell quantity exceeds available long position")
            new_qty = old_qty - qty
            realized_delta = _money((price - old_avg) * qty - fee, "realized_delta")
            new_avg = old_avg if new_qty else Decimal("0")
        new_cash = _money(cash + cash_delta, "cash")
        new_realized = _money(_money(account[1], "realized_pnl") + realized_delta, "realized_pnl")
        conn.execute(
            "INSERT INTO synthetic_fills(fill_id, account_id, payload) VALUES(?, ?, ?)",
            (fill.fill_id, account_id, payload),
        )
        conn.execute(
            "UPDATE synthetic_accounts SET cash=?, realized_pnl=? WHERE account_id=?",
            (str(new_cash), str(new_realized), account_id),
        )
        conn.execute(
            "INSERT INTO synthetic_positions(account_id, instrument, quantity, average_cost) "
            "VALUES(?, ?, ?, ?) ON CONFLICT(account_id, instrument) DO UPDATE SET "
            "quantity=excluded.quantity, average_cost=excluded.average_cost",
            (account_id, fill.instrument, new_qty, str(new_avg)),
        )
        conn.execute(
            "INSERT INTO synthetic_ledger_entries(fill_id, account_id, instrument, side, "
            "quantity, price, fee, cash_delta, realized_delta) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (fill.fill_id, account_id, fill.instrument, fill.side, qty, str(price),
             str(fee), str(cash_delta), str(realized_delta)),
        )
