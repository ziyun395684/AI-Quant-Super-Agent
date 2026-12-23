"""Durable, idempotent task wake-up consumer for the synthetic scheduler."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from sqlalchemy import create_engine, select

from poc.events.store import Event, OutboxStore, inbox, offsets, outbox
from poc.scheduler.task_journal import SyntheticTaskJournal


class WakeupRejected(ValueError):
    """A task event cannot be converted into a durable wake-up."""


class SyntheticTaskWakeups:
    READY_STATES = frozenset({"ready", "retry_wait"})

    def __init__(self, database: Path, consumer: str = "m04-task-wakeup"):
        if not consumer or len(consumer) > 128:
            raise WakeupRejected("valid consumer identity required")
        self.database = str(database)
        self.consumer = consumer
        self.engine = create_engine(f"sqlite+pysqlite:///{self.database}")
        self.journal = SyntheticTaskJournal(self.engine)
        self.journal.initialize()
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS m04_task_wakeups (event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, state TEXT NOT NULL, available_at TEXT NOT NULL, lease_owner TEXT, lease_until TEXT, attempts INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'READY', acknowledged_by TEXT, acknowledged_at TEXT, journal_bound INTEGER NOT NULL DEFAULT 0)"
            )
            columns = {
                row[1]
                for row in conn.exec_driver_sql("PRAGMA table_info(m04_task_wakeups)").fetchall()
            }
            for name, definition in (
                ("status", "TEXT NOT NULL DEFAULT 'READY'"),
                ("acknowledged_by", "TEXT"),
                ("acknowledged_at", "TEXT"),
                ("journal_bound", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    conn.exec_driver_sql(
                        f"ALTER TABLE m04_task_wakeups ADD COLUMN {name} {definition}"
                    )
            if "journal_bound" not in columns:
                conn.exec_driver_sql(
                    "UPDATE m04_task_wakeups SET journal_bound=1 WHERE event_id IN (SELECT event_id FROM aqs_outbox_events WHERE aggregate_id LIKE 'synthetic-task:%')"
                )

            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS m04_wakeup_scan ON m04_task_wakeups(status,available_at,event_id)"
            )

    def consume(self, event: Event) -> bool:
        if not isinstance(event, Event) or not event.event_type.startswith("synthetic.task."):
            raise WakeupRejected("synthetic task event required")
        payload = event.payload
        task_id, state = payload.get("task_id"), payload.get("state")
        if (
            not isinstance(task_id, str)
            or not task_id
            or state
            not in {"ready", "retry_wait", "running", "paused", "succeeded", "failed", "cancelled"}
        ):
            raise WakeupRejected("invalid task event payload")
        schema = payload.get("schema_version", 1)
        delay = payload.get("delay_seconds", 0)
        if (
            type(schema) is not int
            or schema not in (1, 2)
            or type(delay) is not int
            or not 0 <= delay <= 86400
        ):
            raise WakeupRejected("invalid wake-up delay")
        if schema == 2 and "delay_seconds" not in payload:
            raise WakeupRejected("missing wake-up delay")
        if schema == 1 and (state == "retry_wait" or delay != 0):
            raise WakeupRejected("legacy retry event requires explicit migration")
        if schema == 2 and state == "retry_wait" and delay == 0:
            raise WakeupRejected("retry requires positive delay")

        def handler(conn, accepted):
            conn.exec_driver_sql(
                "UPDATE m04_task_wakeups SET status='SUPERSEDED',lease_owner=NULL,lease_until=NULL WHERE task_id=? AND status='READY'",
                (task_id,),
            )
            if state not in self.READY_STATES:
                return
            conn.exec_driver_sql(
                "INSERT INTO m04_task_wakeups(event_id,task_id,state,available_at,journal_bound) VALUES(?,?,?,?,?)",
                (
                    accepted.event_id,
                    task_id,
                    state,
                    (
                        (
                            accepted.created_at.replace(tzinfo=UTC)
                            if accepted.created_at.tzinfo is None
                            else accepted.created_at.astimezone(UTC)
                        )
                        + timedelta(seconds=delay)
                    ).isoformat(timespec="microseconds"),
                    int(accepted.aggregate_id.startswith("synthetic-task:")),
                ),
            )

        with self.engine.begin() as conn:
            return OutboxStore.consume_once(conn, self.consumer, event, handler)

    def claim(
        self, owner: str, *, now: datetime, lease_seconds: int = 30, limit: int = 32
    ) -> tuple[dict, ...]:
        if (
            not owner
            or not isinstance(now, datetime)
            or now.utcoffset() is None
            or type(lease_seconds) is not int
            or lease_seconds < 1
            or type(limit) is not int
            or not 1 <= limit <= 256
        ):
            raise WakeupRejected("invalid wake-up lease request")
        now = now.astimezone(UTC)
        until = now + timedelta(seconds=lease_seconds)
        with self.engine.begin() as conn:
            rows = conn.exec_driver_sql(
                "SELECT event_id,task_id,state,attempts,journal_bound FROM m04_task_wakeups WHERE status='READY' AND available_at<=? AND (lease_until IS NULL OR lease_until<=?) ORDER BY available_at,event_id",
                (now.isoformat(timespec="microseconds"), now.isoformat(timespec="microseconds")),
            ).mappings()
            claimed = []
            for row in rows:
                if len(claimed) >= limit:
                    break
                if row["journal_bound"]:
                    status = self.journal.dependency_status(row["task_id"])
                    if status == "BLOCKED":
                        conn.exec_driver_sql(
                            "UPDATE m04_task_wakeups SET status='BLOCKED',lease_owner=NULL,lease_until=NULL WHERE event_id=? AND status='READY' AND attempts=?",
                            (row["event_id"], row["attempts"]),
                        )
                    if status != "READY":
                        continue
                result = conn.exec_driver_sql(
                    "UPDATE m04_task_wakeups SET lease_owner=?,lease_until=?,attempts=attempts+1 WHERE event_id=? AND status='READY' AND attempts=? AND available_at<=? AND (lease_until IS NULL OR lease_until<=?)",
                    (
                        owner,
                        until.isoformat(timespec="microseconds"),
                        row["event_id"],
                        row["attempts"],
                        now.isoformat(timespec="microseconds"),
                        now.isoformat(timespec="microseconds"),
                    ),
                )
                if result.rowcount == 1:
                    claimed.append(
                        {
                            **dict(row),
                            "lease_owner": owner,
                            "lease_until": until,
                            "attempts": row["attempts"] + 1,
                        }
                    )
            return tuple(claimed)

    def acknowledge(self, event_id: str, owner: str, *, now: datetime, generation: int) -> bool:
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise WakeupRejected("timezone-aware acknowledgement time required")
        if type(generation) is not int or generation < 1:
            raise WakeupRejected("positive lease generation required")
        timestamp = now.astimezone(UTC).isoformat(timespec="microseconds")
        with self.engine.begin() as conn:
            row = conn.exec_driver_sql(
                "SELECT status,acknowledged_by,attempts FROM m04_task_wakeups WHERE event_id=?",
                (event_id,),
            ).first()
            if row is not None and row[0] == "ACKED" and row[1] == owner and row[2] == generation:
                return False
            result = conn.exec_driver_sql(
                "UPDATE m04_task_wakeups SET status='ACKED',acknowledged_by=?,acknowledged_at=?,lease_owner=NULL,lease_until=NULL WHERE event_id=? AND status='READY' AND lease_owner=? AND attempts=? AND lease_until>?",
                (owner, timestamp, event_id, owner, generation, timestamp),
            )
            if result.rowcount != 1:
                raise WakeupRejected("wake-up lease lost or expired")
            return True

    def close(self):
        self.engine.dispose()


class MissionWakeups:
    """The retained outbox is the queue. Only the next authorized window is eligible."""

    consumer = "m04-mission-worker-v1"

    @staticmethod
    def _event(mid, version, window, due):
        identity = sha256(f"{mid}:{version}:{window}:{due}".encode()).hexdigest()
        return Event(
            identity,
            "mission-data:" + mid,
            version,
            "mission.window.available",
            {"window": window, "due": due},
            datetime.fromtimestamp(due, UTC),
        )

    @classmethod
    def read(cls, conn, mid, version, window):
        row = conn.execute(
            select(outbox).where(
                outbox.c.aggregate_id == "mission-data:" + mid,
                outbox.c.aggregate_version == version,
            )
        ).first()
        if row is None:
            return None
        due = row.payload.get("due")
        if type(due) is not int:
            raise WakeupRejected("invalid mission event time")
        event = cls._event(mid, version, window, due)
        if (
            row.event_id != event.event_id
            or row.event_type != event.event_type
            or row.payload != event.payload
            or row.created_at.replace(tzinfo=UTC) != event.created_at
        ):
            raise WakeupRejected("event disagrees with authorized window")
        return event

    @classmethod
    def publish(cls, conn, mid, version, window, due):
        # Out-of-order notifications stay durable; never synthesize a missing predecessor.
        event = cls._event(mid, version, window, due)
        OutboxStore.append(conn, event)
        if cls.read(conn, mid, version, window) != event:
            raise WakeupRejected("missing mission event")

    @classmethod
    def check_delivery(cls, conn, event, *, confirmed):
        receipt = conn.execute(
            select(inbox.c.event_id).where(
                inbox.c.consumer == cls.consumer, inbox.c.event_id == event.event_id
            )
        ).scalar_one_or_none()
        position = conn.execute(
            select(offsets.c.last_version).where(
                offsets.c.consumer == cls.consumer, offsets.c.aggregate_id == event.aggregate_id
            )
        ).scalar_one_or_none()
        expected = event.aggregate_version if confirmed else event.aggregate_version - 1
        if (receipt is not None) != confirmed or (position or 0) != expected:
            raise WakeupRejected("inconsistent mission delivery")

    @classmethod
    def complete(cls, conn, event, record):
        # The caller commits the archive reference, task transition and Inbox
        # in a single transaction. A delivery can be acknowledged only afterwards.
        if not OutboxStore.consume_once(conn, cls.consumer, event, record):
            raise WakeupRejected("mission event already consumed")
        cls.check_delivery(conn, event, confirmed=True)
