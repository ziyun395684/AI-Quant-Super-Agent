"""Atomic four-level budget reservation and settlement primitives (local PoC)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError, OperationalError

metadata = MetaData()
TIERS = ("global_monthly", "global_daily", "project", "task")
accounts = Table(
    "aqs_budget_accounts",
    metadata,
    Column("tier", String(24), primary_key=True),
    Column("scope_key", String(128), primary_key=True),
    Column("limit_cents", BigInteger, nullable=False),
    Column("spent_cents", BigInteger, nullable=False),
    Column("reserved_cents", BigInteger, nullable=False),
    Column("version", Integer, nullable=False),
)
reservations = Table(
    "aqs_budget_reservations",
    metadata,
    Column("reservation_id", String(32), primary_key=True),
    Column("idempotency_key", String(128), nullable=False, unique=True),
    Column("request_hash", String(64), nullable=False),
    Column("amount_cents", BigInteger, nullable=False),
    Column("scope_keys", Text, nullable=False),
    Column("status", String(16), nullable=False),
    Column("settled_cents", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("settled_at", DateTime(timezone=True), nullable=True),
)
ledger = Table(
    "aqs_budget_ledger",
    metadata,
    Column("entry_id", String(32), primary_key=True),
    Column("reservation_id", String(32), nullable=False),
    Column("tier", String(24), nullable=False),
    Column("scope_key", String(128), nullable=False),
    Column("action", String(16), nullable=False),
    Column("amount_cents", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
circuits = Table(
    "aqs_budget_circuits",
    metadata,
    Column("tier", String(24), primary_key=True),
    Column("scope_key", String(128), primary_key=True),
    Column("opened_at", DateTime(timezone=True), nullable=False),
)


class BudgetError(RuntimeError):
    pass


class BudgetNotConfigured(BudgetError):
    pass


class BudgetExceeded(BudgetError):
    pass


class IdempotencyConflict(BudgetError):
    pass


class InvalidSettlement(BudgetError):
    pass


WARN_PERCENT = 75
RESTRICT_PERCENT = 90
BudgetState = Literal["OK", "WARNING", "RESTRICTED", "EXHAUSTED"]


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    amount_cents: int
    status: str
    settled_cents: int
    scope_keys: dict[str, str]


@dataclass(frozen=True)
class BudgetUsage:
    """Advisory view used to warn at 75% and restrict low-priority work at 90%."""

    state: BudgetState
    used_cents: int
    percent: int


def usage_of(limit_cents: int, spent_cents: int, reserved_cents: int) -> BudgetUsage:
    used = spent_cents + reserved_cents
    if limit_cents <= 0:
        return BudgetUsage("EXHAUSTED", used, 100)
    if used >= limit_cents:
        return BudgetUsage("EXHAUSTED", used, 100)
    percent = used * 100 // limit_cents
    if used * 100 >= limit_cents * RESTRICT_PERCENT:
        return BudgetUsage("RESTRICTED", used, percent)
    if used * 100 >= limit_cents * WARN_PERCENT:
        return BudgetUsage("WARNING", used, percent)
    return BudgetUsage("OK", used, percent)


class BudgetLedger:
    """Use one database transaction and a canonical tier lock order for every write."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def initialize(self) -> None:
        metadata.create_all(self.engine)

    def configure(self, tier: str, scope_key: str, limit_cents: int) -> None:
        if tier not in TIERS or not scope_key or len(scope_key) > 128:
            raise ValueError("invalid budget tier or scope key")
        if type(limit_cents) is not int or limit_cents < 0:
            raise ValueError("limit_cents must be a non-negative integer")
        with self.engine.begin() as conn:
            row = conn.execute(
                select(accounts)
                .where(accounts.c.tier == tier, accounts.c.scope_key == scope_key)
                .with_for_update()
            ).first()
            if row is None:
                conn.execute(
                    insert(accounts).values(
                        tier=tier,
                        scope_key=scope_key,
                        limit_cents=limit_cents,
                        spent_cents=0,
                        reserved_cents=0,
                        version=0,
                    )
                )
            else:
                current = row._mapping
                if limit_cents < current["spent_cents"] + current["reserved_cents"]:
                    raise BudgetExceeded("new limit cannot be below spent plus reserved")
                conn.execute(
                    update(accounts)
                    .where(accounts.c.tier == tier, accounts.c.scope_key == scope_key)
                    .values(limit_cents=limit_cents, version=accounts.c.version + 1)
                )
                # Raising the limit above current consumption is the human-approved
                # top-up that closes a budget circuit; an equal limit leaves no headroom.
                if limit_cents > current["spent_cents"] + current["reserved_cents"]:
                    conn.execute(
                        circuits.delete().where(
                            circuits.c.tier == tier, circuits.c.scope_key == scope_key
                        )
                    )

    @staticmethod
    def _normalize(
        idempotency_key: str, amount_cents: int, scope_keys: dict[str, str]
    ) -> tuple[str, str]:
        if (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > 128
        ):
            raise ValueError("idempotency_key must be non-empty and at most 128 characters")
        if type(amount_cents) is not int or amount_cents <= 0:
            raise ValueError("amount_cents must be a positive integer")
        if set(scope_keys) != set(TIERS) or any(
            not isinstance(value, str) or not value.strip() or len(value) > 128
            for value in scope_keys.values()
        ):
            raise ValueError("all four explicit budget scope keys are required")
        canonical = json.dumps(
            {"amount_cents": amount_cents, "scope_keys": scope_keys},
            sort_keys=True,
            separators=(",", ":"),
        )
        return canonical, hashlib.sha256(canonical.encode()).hexdigest()

    @staticmethod
    def _reservation(row: object) -> Reservation:
        m = row._mapping
        return Reservation(
            m["reservation_id"],
            m["amount_cents"],
            m["status"],
            m["settled_cents"],
            json.loads(m["scope_keys"]),
        )

    @staticmethod
    def _open_circuit(conn: object, tier: str, key: str, now: datetime) -> None:
        existing = conn.execute(
            select(circuits).where(circuits.c.tier == tier, circuits.c.scope_key == key)
        ).first()
        if existing is None:
            conn.execute(insert(circuits).values(tier=tier, scope_key=key, opened_at=now))

    def circuit(self, tier: str, scope_key: str) -> datetime | None:
        """Return when the circuit opened for an exhausted level, if still open."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(circuits).where(circuits.c.tier == tier, circuits.c.scope_key == scope_key)
            ).first()
        return None if row is None else row._mapping["opened_at"]

    def reserve(
        self,
        idempotency_key: str,
        amount_cents: int,
        scope_keys: dict[str, str],
        *,
        low_priority: bool = False,
    ) -> Reservation:
        if isinstance(idempotency_key, str):
            idempotency_key = idempotency_key.strip()
        scope_keys = dict(scope_keys)
        _, digest = self._normalize(idempotency_key, amount_cents, scope_keys)
        # MySQL error 1213 means the server rolled back the deadlock victim.
        # Retry only that known outcome, with the same request and a fresh transaction.
        for _ in range(2):
            try:
                return self._reserve_once(
                    idempotency_key, amount_cents, scope_keys, digest, low_priority
                )
            except OperationalError as exc:
                if (
                    self.engine.dialect.name != "mysql"
                    or exc.connection_invalidated
                    or exc.orig.args[:1] != (1213,)
                ):
                    raise
        return self._reserve_once(idempotency_key, amount_cents, scope_keys, digest, low_priority)

    def _reserve_once(
        self,
        idempotency_key: str,
        amount_cents: int,
        scope_keys: dict[str, str],
        digest: str,
        low_priority: bool = False,
    ) -> Reservation:
        try:
            with self.engine.begin() as conn:
                return self.reserve_in_transaction(
                    conn, idempotency_key, amount_cents, scope_keys, low_priority=low_priority
                )
        except IntegrityError:
            # Concurrent retry may win the unique idempotency key while this tx waits.
            with self.engine.connect() as conn:
                prior = conn.execute(
                    select(reservations).where(reservations.c.idempotency_key == idempotency_key)
                ).first()
            if prior is None:
                raise
            if prior._mapping["request_hash"] != digest:
                raise IdempotencyConflict("idempotency key was used with different content")
            return self._reservation(prior)

    def _require_transaction(self, conn: Connection) -> None:
        if conn.engine is not self.engine or not conn.in_transaction():
            raise BudgetError("budget effect requires an active transaction on its authority")
        if conn.dialect.detect_autocommit_setting(conn.connection.dbapi_connection):
            raise BudgetError("budget authority requires non-autocommit transactions")

    def reserve_in_transaction(
        self,
        conn: Connection,
        idempotency_key: str,
        amount_cents: int,
        scope_keys: dict[str, str],
        *,
        low_priority: bool = False,
    ) -> Reservation:
        """Use caller-owned authority transaction; caller must serialize SQLite writes."""
        self._require_transaction(conn)
        idempotency_key = idempotency_key.strip()
        _, digest = self._normalize(idempotency_key, amount_cents, scope_keys)
        rid = uuid4().hex
        prior = conn.execute(
            select(reservations).where(reservations.c.idempotency_key == idempotency_key)
        ).first()
        if prior is not None:
            if prior._mapping["request_hash"] != digest:
                raise IdempotencyConflict("idempotency key was used with different content")
            return self._reservation(prior)
        locked = []
        for tier in TIERS:
            row = conn.execute(
                select(accounts)
                .where(accounts.c.tier == tier, accounts.c.scope_key == scope_keys[tier])
                .with_for_update()
            ).first()
            if row is None:
                raise BudgetNotConfigured(f"budget account is not configured: {tier}")
            locked.append(row._mapping)
        if low_priority and any(
            usage_of(r["limit_cents"], r["spent_cents"], r["reserved_cents"]).state == "RESTRICTED"
            for r in locked
        ):
            raise BudgetExceeded("budget is restricted to high-priority work")
        open_circuits = [
            tier
            for tier in TIERS
            if conn.execute(
                select(circuits).where(
                    circuits.c.tier == tier,
                    circuits.c.scope_key == scope_keys[tier],
                )
            ).first()
            is not None
        ]
        if open_circuits:
            raise BudgetExceeded(
                "budget circuit is open; increase the limit first: " + ", ".join(open_circuits)
            )
        if any(
            r["limit_cents"] - r["spent_cents"] - r["reserved_cents"] < amount_cents for r in locked
        ):
            raise BudgetExceeded("one or more budget levels have insufficient balance")
        now = datetime.now(UTC)
        conn.execute(
            insert(reservations).values(
                reservation_id=rid,
                idempotency_key=idempotency_key.strip(),
                request_hash=digest,
                amount_cents=amount_cents,
                scope_keys=json.dumps(scope_keys, sort_keys=True, separators=(",", ":")),
                status="RESERVED",
                settled_cents=0,
                created_at=now,
                settled_at=None,
            )
        )
        for tier in TIERS:
            key = scope_keys[tier]
            conn.execute(
                update(accounts)
                .where(accounts.c.tier == tier, accounts.c.scope_key == key)
                .values(
                    reserved_cents=accounts.c.reserved_cents + amount_cents,
                    version=accounts.c.version + 1,
                )
            )
            conn.execute(
                insert(ledger).values(
                    entry_id=uuid4().hex,
                    reservation_id=rid,
                    tier=tier,
                    scope_key=key,
                    action="RESERVE",
                    amount_cents=amount_cents,
                    created_at=now,
                )
            )
        row = conn.execute(select(reservations).where(reservations.c.reservation_id == rid)).one()
        return self._reservation(row)

    def mark_unknown(self, reservation_id: str) -> Reservation:
        with self.engine.begin() as conn:
            return self.mark_unknown_in_transaction(conn, reservation_id)

    def mark_unknown_in_transaction(self, conn: Connection, reservation_id: str) -> Reservation:
        self._require_transaction(conn)
        row = conn.execute(
            select(reservations)
            .where(reservations.c.reservation_id == reservation_id)
            .with_for_update()
        ).first()
        if row is None:
            raise InvalidSettlement("reservation not found")
        if row._mapping["status"] == "SETTLED":
            raise InvalidSettlement("settled reservation cannot become unknown")
        if row._mapping["status"] == "UNKNOWN":
            return self._reservation(row)
        keys = json.loads(row._mapping["scope_keys"])
        now = datetime.now(UTC)
        for tier in TIERS:
            conn.execute(
                insert(ledger).values(
                    entry_id=uuid4().hex,
                    reservation_id=reservation_id,
                    tier=tier,
                    scope_key=keys[tier],
                    action="UNKNOWN",
                    amount_cents=row._mapping["amount_cents"],
                    created_at=now,
                )
            )
        conn.execute(
            update(reservations)
            .where(reservations.c.reservation_id == reservation_id)
            .values(status="UNKNOWN")
        )
        result = conn.execute(
            select(reservations).where(reservations.c.reservation_id == reservation_id)
        ).one()
        return self._reservation(result)

    def settle(self, reservation_id: str, actual_cents: int) -> Reservation:
        with self.engine.begin() as conn:
            return self.settle_in_transaction(conn, reservation_id, actual_cents)

    def settle_in_transaction(
        self, conn: Connection, reservation_id: str, actual_cents: int
    ) -> Reservation:
        self._require_transaction(conn)
        if type(actual_cents) is not int or actual_cents < 0:
            raise ValueError("actual_cents must be a non-negative integer")
        row = conn.execute(
            select(reservations)
            .where(reservations.c.reservation_id == reservation_id)
            .with_for_update()
        ).first()
        if row is None:
            raise InvalidSettlement("reservation not found")
        m = row._mapping
        if m["status"] == "SETTLED":
            if m["settled_cents"] != actual_cents:
                raise IdempotencyConflict("reservation already settled with a different amount")
            return self._reservation(row)
        if actual_cents > m["amount_cents"]:
            raise InvalidSettlement("confirmed cost exceeds reserved amount")
        keys = json.loads(m["scope_keys"])
        locked = []
        for tier in TIERS:
            account = conn.execute(
                select(accounts)
                .where(accounts.c.tier == tier, accounts.c.scope_key == keys[tier])
                .with_for_update()
            ).first()
            if account is None:
                raise BudgetNotConfigured(f"budget account is missing: {tier}")
            locked.append((tier, keys[tier]))
        now = datetime.now(UTC)
        for tier, key in locked:
            conn.execute(
                update(accounts)
                .where(accounts.c.tier == tier, accounts.c.scope_key == key)
                .values(
                    reserved_cents=accounts.c.reserved_cents - m["amount_cents"],
                    spent_cents=accounts.c.spent_cents + actual_cents,
                    version=accounts.c.version + 1,
                )
            )
            conn.execute(
                insert(ledger).values(
                    entry_id=uuid4().hex,
                    reservation_id=reservation_id,
                    tier=tier,
                    scope_key=key,
                    action="SETTLE",
                    amount_cents=actual_cents,
                    created_at=now,
                )
            )
            consumed = conn.execute(
                select(
                    accounts.c.limit_cents, accounts.c.spent_cents, accounts.c.reserved_cents
                ).where(accounts.c.tier == tier, accounts.c.scope_key == key)
            ).one()
            if (
                usage_of(
                    consumed._mapping["limit_cents"],
                    consumed._mapping["spent_cents"],
                    consumed._mapping["reserved_cents"],
                ).state
                == "EXHAUSTED"
            ):
                self._open_circuit(conn, tier, key, now)
        conn.execute(
            update(reservations)
            .where(reservations.c.reservation_id == reservation_id)
            .values(status="SETTLED", settled_cents=actual_cents, settled_at=now)
        )
        result = conn.execute(
            select(reservations).where(reservations.c.reservation_id == reservation_id)
        ).one()
        return self._reservation(result)

    def account(self, tier: str, scope_key: str) -> dict[str, int]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(accounts).where(accounts.c.tier == tier, accounts.c.scope_key == scope_key)
            ).first()
        if row is None:
            raise BudgetNotConfigured(f"budget account is not configured: {tier}")
        m = row._mapping
        return {name: m[name] for name in ("limit_cents", "spent_cents", "reserved_cents")}

    def usage(self, tier: str, scope_key: str) -> BudgetUsage:
        m = self.account(tier, scope_key)
        return usage_of(m["limit_cents"], m["spent_cents"], m["reserved_cents"])

    def attribution(self, tier: str, *, since: datetime, until: datetime) -> dict[str, int]:
        """Confirmed cost per scope key in a time window, for research attribution."""
        if tier not in TIERS:
            raise ValueError("invalid budget tier")
        if since > until:
            raise ValueError("since must not be after until")
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(ledger.c.scope_key, func.sum(ledger.c.amount_cents))
                .where(
                    ledger.c.tier == tier,
                    ledger.c.action == "SETTLE",
                    ledger.c.created_at >= since,
                    ledger.c.created_at <= until,
                )
                .group_by(ledger.c.scope_key)
            ).all()
        return {row[0]: int(row[1]) for row in rows}
