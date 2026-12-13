"""A trusted-host, SQLite-only journal for synthetic replay order intents.

No execution, routing, network API, or authorization is supplied here. Only the
host owning the authoritative control engine can wire this adapter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from sqlalchemy import BigInteger, Column, Integer, MetaData, String, Table, insert, select
from sqlalchemy.engine import Connection, Engine

_ORDER_METADATA = MetaData()
_ORDERS = Table(
    "m02_synthetic_order_intent",
    _ORDER_METADATA,
    Column("run_id", String(32), primary_key=True),
    Column("ordinal", Integer, primary_key=True),
    Column("instrument", String(24), nullable=False),
    Column("side", String(4), nullable=False),
    Column("quantity_lots", Integer, nullable=False),
    Column("limit_ticks", Integer, nullable=False),
    Column("created_fence", BigInteger, nullable=False),
)


class _LocalSafetyAuthority(Protocol):
    @property
    def engine(self) -> Engine: ...

    def assert_allowed(self, conn: Connection, fencing_token: int) -> None: ...


class SimulatedOrderConflict(ValueError):
    """A previous intent with the same replay identity has different contents."""


class SimulatedOrderUnavailable(RuntimeError):
    """A required physical authority transaction is unavailable."""


@dataclass(frozen=True, slots=True)
class SyntheticOrderIntent:
    run_id: str
    ordinal: int
    instrument: str
    side: Literal["BUY", "SELL"]
    quantity_lots: int
    limit_ticks: int

    def __post_init__(self) -> None:
        if (
            type(self.run_id) is not str
            or not re.fullmatch(r"[0-9a-f]{32}", self.run_id)
            or type(self.instrument) is not str
            or not re.fullmatch(r"SYN_[A-Z0-9_]{1,20}", self.instrument)
            or type(self.side) is not str
            or self.side not in ("BUY", "SELL")
            or any(
                type(number) is not int or not 0 < number <= 2**31 - 1
                for number in (self.ordinal, self.quantity_lots, self.limit_ticks)
            )
        ):
            raise ValueError("invalid synthetic order intent")


@dataclass(frozen=True, slots=True)
class OrderRecord:
    intent: SyntheticOrderIntent
    created_fence: int
    inserted: bool


class SimulatedOrderJournal:
    """Record synthetic intents, only on the local control authority's engine."""

    def __init__(self, authority: _LocalSafetyAuthority) -> None:
        engine = authority.engine
        if (engine.dialect.name, engine.dialect.driver) != ("sqlite", "pysqlite"):
            raise SimulatedOrderUnavailable("this slice requires a local SQLite authority")
        self._authority = authority
        self._engine = engine

    def initialize(self) -> None:
        """Explicit host-only setup for the isolated test database, not a migration."""
        _ORDER_METADATA.create_all(self._engine)

    def record(self, intent: SyntheticOrderIntent, *, fencing_token: int) -> OrderRecord:
        if type(intent) is not SyntheticOrderIntent:
            raise TypeError("only a validated synthetic order intent may be recorded")
        with self._engine.begin() as txn:
            # SQLAlchemy can have a logical transaction without sqlite3 having
            # started one. In that case, a read cannot fence a later independent insert.
            if not txn.connection.driver_connection.in_transaction:
                raise SimulatedOrderUnavailable("a physical authority transaction is required")
            self._authority.assert_allowed(txn, fencing_token)
            table = _ORDERS
            row = txn.execute(
                select(table).where(
                    table.c.run_id == intent.run_id, table.c.ordinal == intent.ordinal
                )
            ).one_or_none()
            payload = (intent.instrument, intent.side, intent.quantity_lots, intent.limit_ticks)
            if row is not None:
                if (row.instrument, row.side, row.quantity_lots, row.limit_ticks) != payload:
                    raise SimulatedOrderConflict("synthetic order intent differs from prior record")
                return OrderRecord(intent, row.created_fence, inserted=False)
            txn.execute(
                insert(table).values(
                    run_id=intent.run_id,
                    ordinal=intent.ordinal,
                    instrument=intent.instrument,
                    side=intent.side,
                    quantity_lots=intent.quantity_lots,
                    limit_ticks=intent.limit_ticks,
                    created_fence=fencing_token,
                )
            )
        return OrderRecord(intent, fencing_token, inserted=True)
