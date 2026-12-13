"""Redis Streams transport for the MySQL-authoritative Outbox."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

import redis
from sqlalchemy.engine import Engine

from .store import Event, OutboxStore, VersionGap

class RedisStreamRelay:
    def __init__(self, store: OutboxStore, client: redis.Redis,
                 stream: str = "aqs:domain-events", group: str = "aqs-workers",
                 max_publish_attempts: int = 8):
        if max_publish_attempts < 1:
            raise ValueError("max_publish_attempts must be positive")
        self.store, self.client, self.stream, self.group = store, client, stream, group
        self.max_publish_attempts = max_publish_attempts

    def ensure_group(self) -> None:
        try:
            self.client.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def publish_batch(self, owner: str, limit: int = 100) -> int:
        """At-least-once publish; a crash before MySQL mark may append a duplicate."""
        events=self.store.claim(owner,limit,max_attempts=self.max_publish_attempts)
        sent=0
        for row in events:
            try:
                stream_id=self.client.xadd(self.stream,self._stream_fields(row))
                self.store.mark_published(row["event_id"],owner,stream_id)
                sent+=1
            except (redis.RedisError, OSError) as exc:
                # The stream append may have succeeded. Retrying can duplicate delivery;
                # Inbox idempotency is deliberately responsible for safe redelivery.
                self.store.retry_later(row["event_id"],owner,type(exc).__name__,
                                       min(300,2**min(row["attempts"],8)),
                                       max_attempts=self.max_publish_attempts)
        return sent

    @staticmethod
    def _stream_fields(row: dict) -> dict:
        return {
            "event_id":row["event_id"], "aggregate_id":row["aggregate_id"],
            "aggregate_version":str(row["aggregate_version"]),
            "event_type":row["event_type"],
            "payload":json.dumps(row["payload"],sort_keys=True,separators=(",",":")),
            "created_at":row["created_at"].isoformat(),
        }

    def rebuild_from_authority(self) -> int:
        """Recreate a lost stream from retained MySQL events; only use after loss."""
        count=0
        for row in self.store.authoritative_events():
            self.client.xadd(self.stream,self._stream_fields(row))
            count+=1
        return count

    def consume_once(self, engine: Engine, consumer: str,
                     handler: Callable) -> int:
        """Read one batch; ACK only after Inbox + side effects commit in MySQL."""
        self.ensure_group()
        records=self.client.xreadgroup(self.group,consumer,{self.stream:">"},count=100,block=1)
        return self._apply_entries(engine, consumer, handler,
                                   records[0][1] if records else [])

    def consume_pending_once(self, engine: Engine, consumer: str,
                             handler: Callable, min_idle_ms: int = 30_000,
                             count: int = 100) -> int:
        """Claim stale pending entries, apply Inbox+effect, then ACK after commit."""
        entries = self.reclaim_pending(consumer, min_idle_ms=min_idle_ms, count=count)
        return self._apply_entries(engine, consumer, handler, entries)

    @staticmethod
    def _decode_event(fields: dict) -> Event:
        event_id=fields["event_id"]
        aggregate_id=fields["aggregate_id"]
        event_type=fields["event_type"]
        version=int(fields["aggregate_version"])
        payload=json.loads(fields["payload"])
        created_at=datetime.fromisoformat(fields["created_at"])
        if not all(isinstance(value,str) and value for value in (event_id,aggregate_id,event_type)):
            raise ValueError("empty event identity")
        if version < 1 or not isinstance(payload,dict):
            raise ValueError("invalid event version or payload")
        return Event(event_id,aggregate_id,version,event_type,payload,created_at)

    def _apply_entries(self, engine: Engine, consumer: str, handler: Callable,
                       entries: list[tuple[str, dict]]) -> int:
        acked=0
        for stream_id, fields in entries:
            try:
                event=self._decode_event(fields)
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                with engine.begin() as conn:
                    OutboxStore.quarantine_message(conn,consumer,stream_id,fields,
                                                   f"{type(exc).__name__}: invalid event envelope")
                # Quarantine is durable before ACK; a crash in between is idempotent by stream ID.
                acked+=self.client.xack(self.stream,self.group,stream_id)
                continue
            try:
                with engine.begin() as conn:
                    OutboxStore.consume_once(conn,consumer,event,handler)
            except VersionGap as gap:
                missing=self.store.authoritative_version(gap.aggregate_id,gap.expected)
                if missing is not None:
                    # Restore the predecessor from the MySQL authority. The current
                    # message remains pending and will be reclaimed after this event.
                    self.client.xadd(self.stream,self._stream_fields(missing))
                continue
            # A crash after commit but before XACK replays; Inbox makes it a no-op.
            acked+=self.client.xack(self.stream,self.group,stream_id)
        return acked

    def reclaim_pending(self, consumer: str, min_idle_ms: int = 30_000,
                        count: int = 100) -> list[tuple[str,dict]]:
        """Claim stale pending deliveries; caller can process them before new records."""
        self.ensure_group()
        _, messages, _ = self.client.xautoclaim(
            self.stream,self.group,consumer,min_idle_time=min_idle_ms,
            start_id="0-0",count=count,
        )
        return messages
