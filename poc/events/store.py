"""Transactional Outbox and idempotent Inbox primitives for synthetic PoCs."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import (
    JSON, Column, DateTime, Integer, MetaData, String, Table, and_, create_engine,
    insert, or_, select, update,
)
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine

metadata = MetaData()
outbox = Table(
    "aqs_outbox_events", metadata,
    Column("event_id", String(64), primary_key=True),
    Column("aggregate_id", String(128), nullable=False),
    Column("aggregate_version", Integer, nullable=False),
    Column("event_type", String(128), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("available_at", DateTime(timezone=True), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("lease_owner", String(128)),
    Column("lease_until", DateTime(timezone=True)),
    Column("published_at", DateTime(timezone=True)),
    Column("stream_id", String(64)),
    Column("last_error", String(512)),
)
# Aggregate versions are unique per authority stream.
from sqlalchemy import UniqueConstraint
outbox.append_constraint(UniqueConstraint("aggregate_id", "aggregate_version", name="uq_aqs_outbox_aggregate_version"))
inbox = Table(
    "aqs_inbox_events", metadata,
    Column("consumer", String(128), primary_key=True),
    Column("event_id", String(64), primary_key=True),
    Column("processed_at", DateTime(timezone=True), nullable=False),
)
offsets = Table(
    "aqs_consumer_offsets", metadata,
    Column("consumer", String(128), primary_key=True),
    Column("aggregate_id", String(128), primary_key=True),
    Column("last_version", Integer, nullable=False),
)
dead_letters = Table(
    "aqs_outbox_dead_letters", metadata,
    Column("event_id", String(64), primary_key=True),
    Column("attempts", Integer, nullable=False),
    Column("reason", String(512), nullable=False),
    Column("failed_at", DateTime(timezone=True), nullable=False),
)
consumer_dead_letters = Table(
    "aqs_consumer_dead_letters", metadata,
    Column("consumer", String(128), primary_key=True),
    Column("stream_id", String(64), primary_key=True),
    Column("raw_message", JSON, nullable=False),
    Column("reason", String(512), nullable=False),
    Column("quarantined_at", DateTime(timezone=True), nullable=False),
)

@dataclass(frozen=True)
class Event:
    event_id: str
    aggregate_id: str
    aggregate_version: int
    event_type: str
    payload: dict
    created_at: datetime

class VersionGap(RuntimeError):
    """Raised when an aggregate event arrives before its predecessor."""
    def __init__(self, aggregate_id: str, expected: int, actual: int):
        self.aggregate_id, self.expected, self.actual = aggregate_id, expected, actual
        super().__init__(f"aggregate={aggregate_id} expected={expected} got={actual}")

class LostLease(RuntimeError):
    """Raised when a relay tries to acknowledge a lease it no longer owns."""

class OutboxStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    def initialize(self) -> None:
        metadata.create_all(self.engine)

    @staticmethod
    def append(conn: Connection, event: Event) -> None:
        """Append inside the caller's business transaction; caller owns commit/rollback."""
        if not event.event_id or not event.aggregate_id or event.aggregate_version < 1:
            raise ValueError("event identity and positive aggregate version are required")
        # MySQL DATETIME without fractional precision rounds values; flooring avoids
        # an event becoming briefly unavailable immediately after its transaction.
        created_at=event.created_at.replace(microsecond=0)
        conn.execute(insert(outbox).values(
            event_id=event.event_id, aggregate_id=event.aggregate_id,
            aggregate_version=event.aggregate_version, event_type=event.event_type,
            payload=event.payload, created_at=created_at,
            available_at=created_at, attempts=0,
        ))

    def authoritative_events(self) -> list[dict]:
        """Return retained MySQL events in aggregate order for a Redis rebuild."""
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(
                select(outbox).order_by(outbox.c.aggregate_id,
                                        outbox.c.aggregate_version,
                                        outbox.c.created_at,
                                        outbox.c.event_id)
            ).mappings().all()]

    def authoritative_version(self, aggregate_id: str, version: int) -> dict | None:
        """Look up a missing predecessor from the authoritative database."""
        with self.engine.connect() as conn:
            row=conn.execute(select(outbox).where(
                outbox.c.aggregate_id==aggregate_id,
                outbox.c.aggregate_version==version,
            )).mappings().first()
            return dict(row) if row else None

    def claim(self, owner: str, limit: int = 100, lease_seconds: int = 30,
              now: datetime | None = None, max_attempts: int = 8,
              event_id: str | None = None) -> list[dict]:
        if limit < 1 or lease_seconds < 1 or max_attempts < 1 or not owner:
            raise ValueError("owner, positive limit and lease are required")
        now = now or datetime.now(timezone.utc)
        lease_until = now + timedelta(seconds=lease_seconds)
        with self.engine.begin() as conn:
            conditions=[
                outbox.c.published_at.is_(None), outbox.c.available_at <= now,
                outbox.c.attempts < max_attempts,
                ~select(dead_letters.c.event_id).where(dead_letters.c.event_id == outbox.c.event_id).exists(),
                or_(outbox.c.lease_until.is_(None), outbox.c.lease_until <= now),
            ]
            if event_id is not None:
                conditions.append(outbox.c.event_id == event_id)
            rows = conn.execute(
                select(outbox).where(*conditions).order_by(outbox.c.created_at, outbox.c.event_id)
                .limit(limit).with_for_update(skip_locked=True)
            ).mappings().all()
            claimed=[]
            for row in rows:
                result=conn.execute(update(outbox).where(
                    outbox.c.event_id == row["event_id"], outbox.c.published_at.is_(None),
                    or_(outbox.c.lease_until.is_(None), outbox.c.lease_until <= now),
                ).values(lease_owner=owner, lease_until=lease_until, attempts=outbox.c.attempts + 1))
                if result.rowcount:
                    item=dict(row); item["lease_owner"]=owner; item["lease_until"]=lease_until
                    item["attempts"]=row["attempts"]+1; claimed.append(item)
            return claimed

    def mark_published(self, event_id: str, owner: str, stream_id: str,
                       now: datetime | None = None) -> None:
        now=now or datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            result=conn.execute(update(outbox).where(
                outbox.c.event_id == event_id, outbox.c.lease_owner == owner,
                outbox.c.published_at.is_(None), outbox.c.lease_until > now,
            ).values(published_at=now, stream_id=stream_id, lease_owner=None,
                     lease_until=None, last_error=None))
            if result.rowcount != 1:
                raise LostLease(event_id)

    def retry_later(self, event_id: str, owner: str, error: str,
                    delay_seconds: int = 1, now: datetime | None = None,
                    max_attempts: int = 8) -> bool:
        now=now or datetime.now(timezone.utc)
        available_at=(now+timedelta(seconds=max(1,delay_seconds))).replace(microsecond=0)
        with self.engine.begin() as conn:
            row=conn.execute(select(outbox.c.attempts).where(
                outbox.c.event_id == event_id, outbox.c.lease_owner == owner,
                outbox.c.published_at.is_(None),
            )).first()
            if row is None:
                raise LostLease(event_id)
            if row.attempts >= max_attempts:
                if conn.dialect.name == "sqlite":
                    stmt=sqlite_insert(dead_letters).values(
                        event_id=event_id, attempts=row.attempts, reason=error[:512], failed_at=now
                    ).on_conflict_do_nothing(index_elements=["event_id"])
                elif conn.dialect.name == "mysql":
                    stmt=mysql_insert(dead_letters).values(
                        event_id=event_id, attempts=row.attempts, reason=error[:512], failed_at=now
                    ).prefix_with("IGNORE")
                else:
                    stmt=insert(dead_letters).values(
                        event_id=event_id, attempts=row.attempts, reason=error[:512], failed_at=now
                    )
                conn.execute(stmt)
                conn.execute(update(outbox).where(outbox.c.event_id == event_id,
                    outbox.c.lease_owner == owner).values(lease_owner=None, lease_until=None,
                    last_error=error[:512]))
                return True
            result=conn.execute(update(outbox).where(
                outbox.c.event_id == event_id, outbox.c.lease_owner == owner,
                outbox.c.published_at.is_(None),
            ).values(available_at=available_at,
                     lease_owner=None, lease_until=None, last_error=error[:512]))
            if result.rowcount != 1:
                raise LostLease(event_id)
            return False

    @staticmethod
    def quarantine_message(conn: Connection, consumer: str, stream_id: str,
                           raw_message: dict, reason: str) -> None:
        """Durably quarantine a malformed stream entry before its ACK is sent."""
        values={"consumer":consumer,"stream_id":stream_id,"raw_message":raw_message,
                "reason":reason[:512],"quarantined_at":datetime.now(timezone.utc)}
        if conn.dialect.name == "sqlite":
            stmt=sqlite_insert(consumer_dead_letters).values(**values).on_conflict_do_nothing(
                index_elements=["consumer","stream_id"])
        elif conn.dialect.name == "mysql":
            stmt=mysql_insert(consumer_dead_letters).values(**values).prefix_with("IGNORE")
        else:
            stmt=insert(consumer_dead_letters).values(**values)
        conn.execute(stmt)

    @staticmethod
    def consume_once(conn: Connection, consumer: str, event: Event,
                     handler: Callable[[Connection, Event], None]) -> bool:
        """Insert Inbox, enforce aggregate sequence and apply effect in caller transaction."""
        now=datetime.now(timezone.utc)
        values={"consumer":consumer,"event_id":event.event_id,"processed_at":now}
        dialect=conn.dialect.name
        if dialect == "sqlite":
            stmt=sqlite_insert(inbox).values(**values).on_conflict_do_nothing(
                index_elements=["consumer","event_id"])
        elif dialect == "mysql":
            stmt=mysql_insert(inbox).values(**values).prefix_with("IGNORE")
        else:
            stmt=insert(inbox).values(**values)
        inserted=conn.execute(stmt)
        if inserted.rowcount == 0:
            return False
        current=conn.execute(select(offsets.c.last_version).where(
            offsets.c.consumer==consumer, offsets.c.aggregate_id==event.aggregate_id
        )).scalar_one_or_none()
        expected=1 if current is None else current+1
        if event.aggregate_version != expected:
            raise VersionGap(event.aggregate_id,expected,event.aggregate_version)
        handler(conn,event)
        if dialect == "sqlite":
            stmt=sqlite_insert(offsets).values(consumer=consumer,aggregate_id=event.aggregate_id,
                last_version=event.aggregate_version).on_conflict_do_update(
                index_elements=["consumer","aggregate_id"],set_={"last_version":event.aggregate_version})
        elif dialect == "mysql":
            stmt=mysql_insert(offsets).values(consumer=consumer,aggregate_id=event.aggregate_id,
                last_version=event.aggregate_version).on_duplicate_key_update(last_version=event.aggregate_version)
        else:
            conn.execute(update(offsets).where(offsets.c.consumer==consumer,
                offsets.c.aggregate_id==event.aggregate_id).values(last_version=event.aggregate_version))
            stmt=None
        if stmt is not None:
            conn.execute(stmt)
        return True
