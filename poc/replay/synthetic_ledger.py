"""Persistent synthetic replay cash/position ledger.

This is an isolated research fixture ledger. It is not an exchange account,
margin engine, broker adapter, or real-money trading interface.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path


class LedgerRejected(ValueError):
    """An account operation violates the synthetic ledger contract."""


class LedgerConflict(LedgerRejected):
    """A duplicate identity carries different immutable content."""


def _money(value: Decimal | str | int, field: str) -> Decimal:
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise LedgerRejected(f"{field} must be a finite decimal") from exc
    if not result.is_finite():
        raise LedgerRejected(f"{field} must be a finite decimal")
    return result.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_EVEN)


def _account_id(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"SYNTH-[A-Z0-9-]{1,48}", value) is None:
        raise LedgerRejected("synthetic account identifier required")


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    account_id: str
    initial_cash: Decimal
    cash: Decimal
    realized_pnl: Decimal
    positions: tuple[tuple[str, int, Decimal], ...]
    ledger_entries: int


@dataclass(frozen=True, slots=True)
class AccountValuation:
    account_id: str
    cash: Decimal
    market_value: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    net_pnl: Decimal
    reconciliation_residual: Decimal


class SyntheticAccountLedger:
    """SQLite-backed deterministic cash/equity position ledger for synthetic fills.

    BUY consumes cash; SELL requires an existing long position. Positions use
    weighted-average cost. The same fill_id can only be applied once with the
    same account and payload. All account/position/fill/ledger mutations commit
    in one BEGIN IMMEDIATE transaction.
    """

    def __init__(self, database: Path) -> None:
        self._database = str(database)
        with closing(self._connect()) as conn, conn:
            self._initialize(conn)

    @staticmethod
    def _initialize(conn: sqlite3.Connection) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS synthetic_accounts ("
            "account_id TEXT PRIMARY KEY, initial_cash TEXT NOT NULL, "
            "cash TEXT NOT NULL, realized_pnl TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS synthetic_positions ("
            "account_id TEXT NOT NULL, instrument TEXT NOT NULL, "
            "quantity INTEGER NOT NULL CHECK(quantity >= 0), average_cost TEXT NOT NULL, "
            "PRIMARY KEY(account_id, instrument), "
            "FOREIGN KEY(account_id) REFERENCES synthetic_accounts(account_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS synthetic_fills ("
            "fill_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, payload TEXT NOT NULL, "
            "FOREIGN KEY(account_id) REFERENCES synthetic_accounts(account_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS synthetic_ledger_entries ("
            "sequence INTEGER PRIMARY KEY AUTOINCREMENT, fill_id TEXT NOT NULL UNIQUE, "
            "account_id TEXT NOT NULL, instrument TEXT NOT NULL, side TEXT NOT NULL, "
            "quantity INTEGER NOT NULL, price TEXT NOT NULL, fee TEXT NOT NULL, "
            "cash_delta TEXT NOT NULL, realized_delta TEXT NOT NULL, "
            "FOREIGN KEY(fill_id) REFERENCES synthetic_fills(fill_id), "
            "FOREIGN KEY(account_id) REFERENCES synthetic_accounts(account_id))"
        )

        conn.execute(
            "CREATE TABLE IF NOT EXISTS synthetic_account_cost_policy ("
            "account_id TEXT PRIMARY KEY, policy TEXT NOT NULL)"
        )

    @staticmethod
    def _new_stock_account(conn: sqlite3.Connection, account_id: str, initial_cash: int) -> None:
        # These balances are integer ticks. Ordinary fills denominated in currency
        # must never enter a replay account, even before its first fill.
        _account_id(account_id)
        if type(initial_cash) is not int or initial_cash <= 0:
            raise LedgerRejected("positive initial cash in ticks required")
        cash = str(_money(initial_cash, "initial_cash"))
        conn.execute(
            "INSERT INTO synthetic_accounts VALUES(?, ?, ?, '0.00000000')",
            (account_id, cash, cash),
        )
        conn.execute(
            "INSERT INTO synthetic_account_cost_policy VALUES(?, 'STOCK_TICKS_NET_V2')",
            (account_id,),
        )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._database, timeout=10, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def create_account(self, account_id: str, initial_cash: Decimal | str | int) -> AccountSnapshot:
        _account_id(account_id)
        cash = _money(initial_cash, "initial_cash")
        if cash <= 0:
            raise LedgerRejected("initial cash must be positive")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO synthetic_accounts(account_id, initial_cash, cash, realized_pnl) "
                "VALUES(?, ?, ?, ?) ON CONFLICT(account_id) DO NOTHING",
                (account_id, str(cash), str(cash), "0.00000000"),
            )
            row = conn.execute(
                "SELECT initial_cash FROM synthetic_accounts WHERE account_id=?", (account_id,)
            ).fetchone()
            if row is None or row[0] != str(cash):
                conn.rollback()
                raise LedgerConflict("account already exists with different initial cash")
            if not conn.execute("SELECT 1 FROM synthetic_fills WHERE account_id=?", (account_id,)).fetchone():
                conn.execute("INSERT INTO synthetic_account_cost_policy VALUES(?, 'NET_V2') ON CONFLICT(account_id) DO NOTHING", (account_id,))
            conn.commit()
        return self.snapshot(account_id)

    def apply_fill(self, account_id: str, fill) -> bool:
        """Apply one synthetic fill in an owned transaction."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            result = self._apply_fill(conn, account_id, fill)
            conn.commit()
            return result

    @staticmethod
    def _apply_fill(
        conn: sqlite3.Connection, account_id: str, fill, *, stock_ticks: bool = False
    ) -> bool:
        """Shared accounting implementation; caller owns transaction."""
        _account_id(account_id)
        from poc.replay.synthetic_matching import SyntheticFill

        if type(fill) is not SyntheticFill:
            raise LedgerRejected("only a validated synthetic fill can enter the ledger")
        if not re.fullmatch(r"[0-9a-f]{64}", fill.fill_id):
            raise LedgerRejected("invalid fill identity")
        qty = fill.quantity_lots
        if type(qty) is not int or qty <= 0 or fill.side not in ("BUY", "SELL"):
            raise LedgerRejected("invalid fill quantity or side")
        price, fee = _money(fill.fill_price, "fill_price"), _money(fill.fee, "fee")
        if price <= 0 or fee < 0:
            raise LedgerRejected("fill price must be positive and fee nonnegative")
        payload_obj = {
            "account_id": account_id, "run_id": fill.run_id, "ordinal": fill.ordinal,
            "instrument": fill.instrument, "side": fill.side, "quantity": qty,
            "price": str(price), "fee": str(fee), "event_time": fill.event_time.isoformat(),
            "bar_digest": fill.bar_digest,
        }
        payload = json.dumps(payload_obj, sort_keys=True, separators=(",", ":"))
        notional = _money(price * qty, "notional")
        cash_delta = _money(-notional - fee if fill.side == "BUY" else notional - fee, "cash_delta")
        account = conn.execute(
            "SELECT cash, realized_pnl FROM synthetic_accounts WHERE account_id=?",
            (account_id,),
        ).fetchone()
        if account is None:
            raise LedgerRejected("account does not exist")
        policy = conn.execute(
            "SELECT policy FROM synthetic_account_cost_policy WHERE account_id=?", (account_id,)
        ).fetchone()
        if policy != ("STOCK_TICKS_NET_V2" if stock_ticks else "NET_V2",):
            raise LedgerRejected("legacy account requires explicit accounting migration")
        prior = conn.execute(
            "SELECT account_id, payload FROM synthetic_fills WHERE fill_id=?",
            (fill.fill_id,),
        ).fetchone()
        if prior is not None:
            if prior == (account_id, payload):
                return False
            raise LedgerConflict("fill identity was previously used with different content")
        cash = _money(account[0], "cash")
        position = conn.execute(
            "SELECT quantity, average_cost FROM synthetic_positions "
            "WHERE account_id=? AND instrument=?",
            (account_id, fill.instrument),
        ).fetchone()
        old_qty, old_avg = (0, Decimal(0)) if position is None else (position[0], _money(position[1], "average_cost"))
        realized_delta = Decimal(0)
        if fill.side == "BUY":
            if cash + cash_delta < 0:
                raise LedgerRejected("insufficient synthetic cash")
            new_qty = old_qty + qty
            new_avg = _money((old_avg * old_qty + price * qty + fee) / new_qty, "average_cost")
        else:
            if old_qty < qty:
                raise LedgerRejected("sell quantity exceeds available long position")
            new_qty = old_qty - qty
            realized_delta = _money((price - old_avg) * qty - fee, "realized_delta")
            new_avg = old_avg if new_qty else Decimal(0)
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
        return True

    def snapshot(self, account_id: str) -> AccountSnapshot:
        _account_id(account_id)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            account = conn.execute(
                "SELECT initial_cash, cash, realized_pnl FROM synthetic_accounts WHERE account_id=?",
                (account_id,),
            ).fetchone()
            if account is None:
                raise LedgerRejected("account does not exist")
            positions = tuple(
                (instrument, quantity, _money(avg, "average_cost"))
                for instrument, quantity, avg in conn.execute(
                    "SELECT instrument, quantity, average_cost FROM synthetic_positions "
                    "WHERE account_id=? ORDER BY instrument", (account_id,)
                )
            )
            count = conn.execute(
                "SELECT COUNT(*) FROM synthetic_ledger_entries WHERE account_id=?", (account_id,)
            ).fetchone()[0]
        return AccountSnapshot(
            account_id, _money(account[0], "initial_cash"), _money(account[1], "cash"),
            _money(account[2], "realized_pnl"), positions, count,
        )

    def value(self, account_id: str, marks: dict[str, Decimal | str | int]) -> AccountValuation:
        """Value a consistent account snapshot using explicit synthetic marks.

        Marks are supplied by the fixture caller, not an authoritative PIT feed.
        """
        snapshot = self.snapshot(account_id)
        active = {instrument: (qty, avg) for instrument, qty, avg in snapshot.positions if qty}
        if type(marks) is not dict or set(marks) != set(active):
            raise LedgerRejected("marks must cover exactly the open positions")
        market_value = Decimal(0)
        cost = Decimal(0)
        for instrument, (qty, avg) in active.items():
            mark = _money(marks[instrument], "mark")
            if mark <= 0:
                raise LedgerRejected("mark must be positive")
            market_value += mark * qty
            cost += avg * qty
        market_value = _money(market_value, "market_value")
        equity = _money(snapshot.cash + market_value, "equity")
        unrealized = _money(market_value - cost, "unrealized")
        net = _money(equity - snapshot.initial_cash, "net_pnl")
        residual = _money(net - snapshot.realized_pnl - unrealized, "residual")
        return AccountValuation(account_id, snapshot.cash, market_value, equity,
                                snapshot.realized_pnl, unrealized, net, residual)
