"""Atomic frozen-plan execution fixture. Not a protected order service."""
from contextlib import closing
from hashlib import sha256
import sqlite3
from pathlib import Path

from poc.data.synthetic_pit import _encode
from poc.replay.synthetic_ohlcv_plan import FrozenMatchingPlan
from poc.replay.synthetic_ledger import SyntheticAccountLedger, LedgerRejected
from poc.replay.synthetic_matching import SyntheticLimitOrder


class FrozenPlanExecution:
    def __init__(self, database: Path):
        self.database = database
        self.plan = FrozenMatchingPlan(database)
        self.ledger = SyntheticAccountLedger(database)
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS synthetic_plan_execution (run_id TEXT PRIMARY KEY, account_id TEXT UNIQUE NOT NULL, cursor INTEGER NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS synthetic_plan_receipts (run_id TEXT NOT NULL, sequence INTEGER NOT NULL, digest TEXT NOT NULL, ordinal INTEGER, fill_id TEXT UNIQUE, PRIMARY KEY(run_id,sequence))")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS synthetic_plan_filled_order ON synthetic_plan_receipts(run_id,ordinal) WHERE fill_id IS NOT NULL")

    def advance(self, run_id: str, sequence: int, account_id: str, order: SyntheticLimitOrder):
        if type(order) is not SyntheticLimitOrder:
            raise ValueError("typed order required")
        with closing(sqlite3.connect(self.database, isolation_level=None)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            fill = self.plan.match(run_id, sequence, order)
            digest = sha256(_encode([account_id, order.run_id, order.ordinal, order.instrument,
                order.side, order.quantity_lots, str(order.limit_price), order.submitted_at.isoformat(),
                None if fill is None else fill.fill_id])).hexdigest()
            row = conn.execute("SELECT account_id,cursor FROM synthetic_plan_execution WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                if sequence != 1:
                    raise ValueError("execution sequence gap")
                if not conn.execute("SELECT 1 FROM synthetic_accounts WHERE account_id=?", (account_id,)).fetchone():
                    raise LedgerRejected("account does not exist")
                if conn.execute("SELECT 1 FROM synthetic_fills WHERE account_id=?", (account_id,)).fetchone():
                    raise LedgerRejected("fresh account required")
                if conn.execute("SELECT 1 FROM synthetic_plan_execution WHERE account_id=?", (account_id,)).fetchone():
                    raise ValueError("account already bound")
                conn.execute("INSERT INTO synthetic_plan_execution VALUES(?,?,0)", (run_id,account_id))
                row = (account_id,0)
            if row[0] != account_id:
                raise ValueError("account binding mismatch")
            if sequence <= row[1]:
                prior = conn.execute("SELECT digest FROM synthetic_plan_receipts WHERE run_id=? AND sequence=?", (run_id,sequence)).fetchone()
                if prior != (digest,):
                    raise ValueError("conflicting execution retry")
                return False
            if sequence != row[1]+1:
                raise ValueError("execution sequence gap")
            if conn.execute("SELECT 1 FROM synthetic_plan_receipts WHERE run_id=? AND ordinal=? AND fill_id IS NOT NULL", (run_id,order.ordinal)).fetchone():
                raise ValueError("order already filled")
            if fill is not None and not self.ledger._apply_fill(conn,account_id,fill):
                raise ValueError("fill already applied")
            conn.execute("INSERT INTO synthetic_plan_receipts VALUES(?,?,?,?,?)", (run_id,sequence,digest,order.ordinal,None if fill is None else fill.fill_id))
            conn.execute("UPDATE synthetic_plan_execution SET cursor=? WHERE run_id=?", (sequence,run_id))
            conn.commit()
            return True
