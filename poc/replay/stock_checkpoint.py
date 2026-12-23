"""Durable checkpoint over the sealed task, typed intent history and account effects."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from poc.replay.stock_events import project_day
from poc.research.lab_strategy import encode


@dataclass(frozen=True)
class Lease:
    task_id: str
    owner: str
    fence: int
    expires_at: datetime


def initialize(conn):
    for schema in (
        (
            "lab_stock_checkpoint(task_id TEXT PRIMARY KEY, version TEXT NOT NULL, sequence INTEGER NOT NULL, "
            "head TEXT NOT NULL, published TEXT, owner TEXT, fence INTEGER NOT NULL, expires TEXT, digest TEXT NOT NULL)"
        ),
        (
            "lab_stock_events(task_id TEXT NOT NULL, sequence INTEGER NOT NULL, payload BLOB NOT NULL, "
            "fence INTEGER NOT NULL, PRIMARY KEY(task_id,sequence))"
        ),
        "lab_stock_replays(task_id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL)",
    ):
        conn.execute("CREATE TABLE IF NOT EXISTS " + schema)


@dataclass
class Checkpoint:
    task_id: str
    version: str
    sequence: int
    head: str
    published: str | None
    owner: str | None
    fence: int
    expires: str | None

    @classmethod
    def read(cls, conn, task_id, version):
        row = conn.execute(
            "SELECT task_id,version,sequence,head,published,owner,fence,expires,digest "
            "FROM lab_stock_checkpoint WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        if sha256(encode(row[:-1])).hexdigest() != row[-1] or row[1] != version:
            raise ValueError("stock checkpoint identity or digest mismatch")
        return cls(*row[:-1])

    def save(self, conn):
        values = (
            self.task_id,
            self.version,
            self.sequence,
            self.head,
            self.published,
            self.owner,
            self.fence,
            self.expires,
        )
        conn.execute(
            "INSERT INTO lab_stock_checkpoint VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET sequence=excluded.sequence,head=excluded.head,"
            "published=excluded.published,owner=excluded.owner,fence=excluded.fence,"
            "expires=excluded.expires,digest=excluded.digest",
            (*values, sha256(encode(values)).hexdigest()),
        )

    def authorize(self, lease, now):
        if (
            type(lease) is not Lease
            or lease.task_id != self.task_id
            or lease.owner != self.owner
            or self.fence != lease.fence
            or self.expires != lease.expires_at.isoformat()
            or now >= lease.expires_at
        ):
            raise ValueError("stock replay lease stale or expired")

    def append(self, conn, event):
        self.sequence += 1
        self.head = _chain(self.head, event, self.fence)
        conn.execute(
            "INSERT INTO lab_stock_events VALUES(?,?,?,?)",
            (self.task_id, self.sequence, encode(event), self.fence),
        )
        self.save(conn)


def _chain(head, event, fence):
    return sha256(encode([head, event, fence])).hexdigest()


def verify_prefix(conn, checkpoint, plan, decide):
    rows = conn.execute(
        "SELECT sequence,payload,fence FROM lab_stock_events WHERE task_id=? ORDER BY sequence",
        (checkpoint.task_id,),
    ).fetchall()
    if checkpoint.sequence != len(rows) or len(rows) > len(plan.snapshots):
        raise ValueError("stock checkpoint length mismatch")
    events = []
    fills = []
    orders = []
    states = []
    head = plan.digest
    previous = last = None
    # At most 24 closes. Re-derive the bounded prefix without submitting intents,
    # invoking a model or rerunning a research trial.
    for i, (sequence, payload, fence) in enumerate(rows, 1):
        item = plan.snapshots[i - 1]
        event, fill = project_day(
            plan.rules, i, previous, item, last, decide, final=i == len(plan.snapshots)
        )
        if i != sequence or encode(event) != payload or not 0 < fence <= checkpoint.fence:
            raise ValueError("stock checkpoint event mismatch")
        head = _chain(head, event, fence)
        if last and last["pending"]:
            states[-1] = (
                i - 1,
                "MATCHED" if fill else "REJECTED",
                event["fill_id"],
                event["rejection"],
                fence,
            )
        pending = event["pending"]
        if pending:
            orders.append(
                (
                    i,
                    pending["instrument"],
                    pending["side"],
                    pending["quantity_lots"],
                    pending["limit_ticks"],
                    fence,
                )
            )
            states.append((i, "RECORDED", None, None, fence))
        events.append(event)
        fills.append(fill)
        last, previous = event, item.bar
    order_key = (plan.rules.order_run,)
    if (
        head != checkpoint.head
        or conn.execute(
            "SELECT ordinal,instrument,side,quantity_lots,limit_ticks,created_fence "
            "FROM m02_synthetic_order_intent WHERE run_id=? ORDER BY ordinal",
            order_key,
        ).fetchall()
        != orders
        or conn.execute(
            "SELECT ordinal,status,evidence_digest,reason_code,updated_fence "
            "FROM m02_synthetic_order_state WHERE run_id=? ORDER BY ordinal",
            order_key,
        ).fetchall()
        != states
    ):
        raise ValueError("stock checkpoint order or event chain mismatch")
    stored = conn.execute(
        "SELECT digest,payload FROM lab_stock_replays WHERE task_id=?", (checkpoint.task_id,)
    ).fetchone()
    if (
        (stored is not None) != (checkpoint.published is not None)
        or stored is not None
        and (
            len(rows) != len(plan.snapshots)
            or stored[0] != checkpoint.published
            or sha256(stored[1]).hexdigest() != stored[0]
        )
    ):
        raise ValueError("replay persisted evidence mismatch")
    return events, fills
