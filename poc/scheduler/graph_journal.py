"""Single-host, one-round LAB state and delivery journal.

Authorization and publication are separate fenced writes so a stop can revoke a lease.
A separately committed dispatch marker never permits an interrupted handler to be resent.
External effects are not atomic with this file. Recover to failure, not inferred success.
"""

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, fields
from hashlib import sha256
from pathlib import Path

from poc.scheduler.mission_graph import make_handoff, mission_graph, validate_handoff
from poc.scheduler.task_state import LeaseRef, Task, TaskState, TransitionDenied

_active_dispatch = ContextVar("active_graph_dispatch", default=None)


class GraphStopped(RuntimeError):
    """The trusted application detected a stop before releasing a result."""


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(obj):
    return sha256(_encode(obj).encode()).hexdigest()


def _time(now, minimum=0):
    if type(now) is not int or now < minimum:
        raise TransitionDenied("invalid or regressing clock")


def _task(s):
    node = s["nodes"][s["current"]]
    data = {field.name: node[field.name] for field in fields(Task)}
    data["state"] = TaskState(data["state"])
    if data["lease"]:
        data["lease"] = LeaseRef(**data["lease"])
    return Task(**data)


def _put(s, task, terminal_reason=None):
    node = s["nodes"][s["current"]]
    node.update(asdict(task), terminal_reason=terminal_reason, attempt=task.attempts)
    if task.lease:
        node.update(
            lease_generation=task.lease.generation,
            deadline=task.expires_at,
            fence=_digest(asdict(task.lease)),
        )


def _inputs(s, node):
    if node.name == "archive" and s["failure_input"]:
        return s["failure_input"]
    return {k: s["outputs"][k]["digest"] for k in node.dependencies}


def _build_refusal(s):
    """A scheduler admission refusal, never a handoff from an executed build."""
    pool = s["outputs"].get("pool")
    if not pool or pool["payload"]["status"] != "REJECT":
        return None
    detail = pool["payload"]["detail"]
    if not (
        detail.get("reason") == "BUDGET_EXHAUSTED"
        and detail.get("phase") == "PREFLIGHT"
        and detail.get("target") == "build"
        and detail.get("executed") is False
    ):
        return None
    build = s["nodes"]["build"]
    if build["dispatched"] or build["attempts"] or build["state"] != TaskState.CANCELLED:
        raise TransitionDenied("budget refusal conflicts with build state")
    admission = {
        "schema": "MissionAdmission.v1",
        "mission": s["mission"],
        "round_no": s["round_no"],
        "mode": s["mode"],
        "node": "build",
        "inputs": {"pool": pool["digest"]},
        "payload": pool["payload"],
    }
    return {**admission, "digest": _digest(admission)}


def _node(s):
    return next(n for n in mission_graph(s["mode"]) if n.name == s["current"])


def _fail(s, now, reason, outcome="ERROR"):
    """Terminalize every unreachable branch and schedule at most one failure sink."""
    name = s["current"]
    task = _task(s)
    if (
        name == "archive"
        and not s["nodes"][name]["dispatched"]
        and task.attempts < task.max_attempts
    ):
        # Approval can expire after the last business result, before A09 ran.
        # Revoke any claim, preserve the first refusal and allow only failure custody.
        if task.state != TaskState.PAUSED:
            task = task.pause(revision=task.revision, now=now)
        _put(s, task.resume(revision=task.revision, now=now))
        s["status"] = "RUNNING"
        if s["nodes"]["decide"]["state"] == TaskState.READY:
            s["current"] = "decide"
            pending = _task(s)
            _put(s, pending.cancel(revision=pending.revision, now=now), "UPSTREAM_FAILED")
            s["current"] = name
        if not s["reason"]:
            (parent,) = _node(s).dependencies
            s["reason"] = reason
            s["outcome"] = outcome
            s["failure_input"] = {
                parent: _digest([s["mission"], s["binding"], parent, reason, now])
            }
        return
    _put(s, _task(s).reject(now=now), reason)
    s["reason"] = s["reason"] or reason
    s["outcome"] = s["outcome"] or outcome
    target = _node(s).on_failure
    if target == "archive":
        ref = s["outputs"].get(name, {}).get("digest") or _digest(
            [s["mission"], name, reason, s["nodes"][name]]
        )
        s["failure_input"] = {name: ref}
    for key, row in s["nodes"].items():
        if row["state"] == "ready" and key != target:
            s["current"] = key
            _put(s, _task(s).cancel(revision=row["revision"], now=now), "UPSTREAM_FAILED")
    s["current"] = None if target == "TERMINATE" else target
    s["status"] = "FAILED" if s["current"] is None else "RUNNING"


def _expired(s, now):
    if not s["reason"] and now >= s["approval_until"]:
        return "APPROVAL_EXPIRED"
    if now >= _task(s).expires_at:
        return "LEASE_EXPIRED"
    return None


def _halt(s, now):
    task = _task(s)
    if task.state != TaskState.PAUSED:
        _put(s, task.pause(revision=task.revision, now=now))
    s["status"] = "STOPPED"


def _success(s, now, lease, digest):
    task = _task(s)
    _put(s, task.succeed(lease, digest, revision=task.revision, now=now), "DELIVERED")
    names = [n.name for n in mission_graph(s["mode"])]
    pos = names.index(s["current"]) + 1
    if s["reason"] or pos == len(names):
        s["current"] = None
        s["status"] = "FAILED" if s["reason"] else "COMPLETED"
        s["outcome"] = s["outcome"] or "PASS"
    else:
        s["current"] = names[pos]


class GraphJournal:
    """The host provides a trusted monotonic seconds clock and an isolated SQLite file."""

    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], int] | None = None,
        archive_usage: Callable[[str], dict] | None = None,
    ):
        self._clock = clock
        self._archive_usage = archive_usage
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS graph_runs(
                    mission TEXT PRIMARY KEY, snapshot TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS graph_outbox(
                    mission TEXT NOT NULL, version INTEGER NOT NULL,
                    event_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(mission,version)
                );
                CREATE TABLE IF NOT EXISTS graph_seen(
                    mission TEXT NOT NULL, version INTEGER NOT NULL,
                    event_id TEXT UNIQUE NOT NULL, PRIMARY KEY(mission,version)
                );
            """)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _recover_archive(self, s):
        """Record interrupted custody from durable evidence, without running A09 again."""
        node = next(n for n in mission_graph(s["mode"]) if n.name == "archive")
        row = s["nodes"]["archive"]
        inputs = row["inputs"]
        if inputs != _inputs(s, node):
            raise TransitionDenied("archive dispatch inputs changed")
        detail = {
            "failure": True,
            "reason": s["reason"],
            "interruption": row["terminal_reason"],
            "inputs": inputs,
            "mode": s["mode"],
            "promotion_allowed": False,
            "disposition": "REJECT",
        }
        evaluation = s["outputs"].get("evaluate")
        if evaluation:
            detail["evaluation_ref"] = evaluation["digest"]
            facts = evaluation["payload"]["detail"]
            for field in ("candidate", "protocol_id", "compute_runs", "statistical_trials"):
                if field in facts:
                    detail[field] = facts[field]
        if self._archive_usage:
            usage = self._archive_usage(s["mission"])
            if detail.keys() & usage.keys():
                raise TransitionDenied("conflicting usage evidence")
            detail.update(usage)
        s["outputs"]["archive"] = make_handoff(
            mission=s["mission"],
            round_no=s["round_no"],
            node=node,
            inputs=inputs,
            payload={"status": "ERROR", "detail": detail, "ref": _digest(detail)},
        ).as_dict()

    def _save(self, db, s, now, kind):
        # Publish failure, its receipt and the outbox version in the same transaction.
        # A suspended dispatch stays fenced until explicitly recovered.
        if (
            s["status"] == "FAILED"
            and s["nodes"]["archive"]["dispatched"]
            and "archive" not in s["outputs"]
        ):
            self._recover_archive(s)
        s["version"] += 1
        s["updated_at"] = now
        event = {
            "aggregate_id": s["mission"],
            "aggregate_version": s["version"],
            "at": now,
            "kind": kind,
            "status": s["status"],
            "current": s["current"],
            "snapshot_digest": _digest(s),
        }
        key = _digest(event)
        db.execute(
            "INSERT INTO graph_runs VALUES (?,?) ON CONFLICT(mission) DO UPDATE SET snapshot=excluded.snapshot",
            (s["mission"], _encode(s)),
        )
        db.execute(
            "INSERT INTO graph_outbox VALUES (?,?,?,?)",
            (s["mission"], s["version"], key, _encode(event)),
        )

    @staticmethod
    def _events(db, mission):
        history = []
        for seq, key, raw in db.execute(
            "SELECT version,event_id,body FROM graph_outbox WHERE mission=? ORDER BY version",
            (mission,),
        ):
            event = json.loads(raw)
            if (
                seq != len(history) + 1
                or event["aggregate_version"] != seq
                or event["aggregate_id"] != mission
                or key != _digest(event)
            ):
                raise TransitionDenied("event sequence or identity mismatch")
            history.append({**event, "event_id": key})
        return history

    def _read(self, db, mission, now=None):
        row = db.execute("SELECT snapshot FROM graph_runs WHERE mission=?", (mission,)).fetchone()
        events = self._events(db, mission)
        if not row or not events:
            raise TransitionDenied("unknown or incomplete registration")
        s = json.loads(row[0])
        if (
            _digest(s) != events[-1]["snapshot_digest"]
            or s["mission"] != mission
            or len(events) != s["version"]
        ):
            raise TransitionDenied("snapshot does not match authoritative outbox")
        if now is not None:
            _time(now, s["updated_at"])
        for node in mission_graph(s["mode"]):
            item = s["outputs"].get(node.name)
            if node.name == "build" and (denial := _build_refusal(s)) is not None:
                if _encode(item) != _encode(denial):
                    raise TransitionDenied("missing or inconsistent admission refusal")
            elif item is not None:
                validate_handoff(
                    item,
                    mission=mission,
                    round_no=s["round_no"],
                    node=node,
                    inputs=_inputs(s, node),
                )
        return s

    def register(self, mission, *, mode, round_no=1, now, approval_until, binding):
        _time(now)
        _time(approval_until)
        if (
            type(mission) is not str
            or not re.fullmatch("[A-Za-z0-9_.:-]{1,64}", mission)
            or type(round_no) is not int
            or round_no < 1
            or type(binding) is not str
            or not re.fullmatch("[0-9a-f]{64}", binding)
        ):
            raise TransitionDenied("invalid graph identity")
        graph = mission_graph(mode)
        spec = {
            "mission": mission,
            "mode": mode,
            "round_no": round_no,
            "binding": binding,
            "approval_until": approval_until,
        }
        with self._db() as db:
            if db.execute("SELECT 1 FROM graph_runs WHERE mission=?", (mission,)).fetchone():
                s = self._read(db, mission)
                if any(s[key] != value for key, value in spec.items()):
                    raise TransitionDenied("registration conflict")
                return s
            s = {
                **spec,
                "status": "RUNNING",
                "reason": None,
                "outcome": None,
                "version": 0,
                "nodes": {},
                "current": graph[0].name,
                "outputs": {},
                "failure_input": None,
            }
            for node in graph:
                key = _digest([spec, node.name])
                # Claim generations may be revoked before dispatch. The handler still gets one shot.
                task = Task.new(
                    key, max_attempts=16, lease_duration=node.lease_seconds, retry_delay=1, now=now
                )
                s["nodes"][node.name] = {
                    **asdict(task),
                    "mission": mission,
                    "round_no": round_no,
                    "owner": node.owner.value,
                    "work_type": node.work_type.value,
                    "contract_version": "MissionHandoff.v1",
                    "resource_limit": node.resource_limit,
                    "inputs": {},
                    "attempt": 0,
                    "terminal_reason": None,
                    "idempotency_key": key,
                    "fence": None,
                    "lease_generation": 0,
                    "deadline": None,
                    "dispatched": False,
                }
            self._save(db, s, now, "REGISTER")
            return s

    def read(self, mission):
        with self._db() as db:
            return self._read(db, mission)

    def events(self, mission):
        with self._db() as db:
            return self._events(db, mission)

    def consume(self, mission, event):
        """Fill any missing versions from the authority before advancing this consumer."""
        with self._db() as db:
            s = self._read(db, mission)
            history = self._events(db, mission)
            if (
                type(event) is not dict
                or type(event.get("aggregate_version")) is not int
                or type(event.get("at")) is not int
                or event not in history
            ):
                raise TransitionDenied("forged or unknown event")
            if s["status"] == "STOPPED":
                return 0
            seen = list(
                db.execute(
                    "SELECT version,event_id FROM graph_seen WHERE mission=? ORDER BY version",
                    (mission,),
                )
            )
            if seen != [(e["aggregate_version"], e["event_id"]) for e in history[: len(seen)]]:
                raise TransitionDenied("consumer cursor inconsistent")
            pending = history[len(seen) : event["aggregate_version"]]
            db.executemany(
                "INSERT INTO graph_seen VALUES(?,?,?)",
                [(mission, e["aggregate_version"], e["event_id"]) for e in pending],
            )
            return len(pending)

    def claim(self, mission, *, now):
        with self._db() as db:
            s = self._read(db, mission, now)
            if s["status"] != "RUNNING":
                return None
            node = _node(s)
            task = _task(s)
            if not s["reason"] and now >= s["approval_until"]:
                _fail(s, now, "APPROVAL_EXPIRED")
            elif task.state == TaskState.RUNNING:
                if now < task.expires_at:
                    return None
                _fail(s, now, "LEASE_EXPIRED")
            elif task.state != TaskState.READY or task.attempts >= task.max_attempts:
                _fail(s, now, "UNCLAIMABLE")
            else:
                task = task.claim(node.owner.value, revision=task.revision, now=now)
                _put(s, task)
                s["nodes"][node.name]["inputs"] = _inputs(s, node)
                self._save(db, s, now, "CLAIM")
                return task.lease
            self._save(db, s, now, "BLOCK")
            return None

    @staticmethod
    def _check(s, lease, now):
        if s["status"] != "RUNNING" or (not s["reason"] and now >= s["approval_until"]):
            raise TransitionDenied("not authorized to execute")
        _task(s).check_lease(lease, now=now)

    def _execution_time(self, now):
        _time(now)
        if self._clock is None:
            return now
        sample = self._clock()
        _time(sample)
        return max(sample, now)

    def require_dispatch(self, mission, *, now):
        """Recheck the originating lease at each nested side-effect boundary."""
        claim = _active_dispatch.get()
        if claim is None or claim[0] is not self or claim[1] != mission:
            raise TransitionDenied("missing originating dispatch")
        _, _, version, name, lease = claim
        with self._db() as db:
            s = self._read(db, mission, now)
            if s["version"] != version or s["current"] != name:
                raise TransitionDenied("revoked dispatch")
            row = s["nodes"][name]
            if not row["dispatched"] or row["fence"] != _digest(asdict(lease)):
                raise TransitionDenied("dispatch fence mismatch")
            self._check(s, lease, self._execution_time(now))

    def execute(self, mission, lease, *, now, handler):
        with self._db() as db:
            s = self._read(db, mission, now)
            self._check(s, lease, now)
            row = s["nodes"][s["current"]]
            if row["dispatched"]:
                raise TransitionDenied("already dispatched")
            now = self._execution_time(now)
            block = _expired(s, now)
            if block:
                _fail(s, now, block)
                self._save(db, s, now, "BLOCK")
                return s
            row["dispatched"] = True
            self._save(db, s, now, "DISPATCH")
        node = _node(s)
        inputs = _inputs(s, node)
        stopped = False
        error = None
        try:
            token = _active_dispatch.set((self, mission, s["version"], node.name, lease))
            try:
                payload = handler(node.name, dict(inputs), s["reason"])
            finally:
                _active_dispatch.reset(token)
        except GraphStopped:
            stopped = True
        except (
            ArithmeticError,
            LookupError,
            RuntimeError,
            OSError,
            TypeError,
            ValueError,
            sqlite3.Error,
        ) as exc:
            error = "HANDLER_" + type(exc).__name__
        with self._db() as db:
            current = self._read(db, mission)
            if s["version"] != current["version"]:
                # Concurrent rejection, pause or emergency stop won. No old result writes.
                return current
            now = self._execution_time(now)
            block = _expired(s, now)
            if stopped:
                _halt(s, now)
            elif block or error:
                _fail(s, now, block or error)
            else:
                self._check(s, lease, now)
                self._deliver(s, node, inputs, payload, lease, now)
            self._save(db, s, now, "STOP" if s["status"] == "STOPPED" else "DELIVERY")
            return s

    @staticmethod
    def _deliver(s, node, inputs, payload, lease, now):
        try:
            receipt = make_handoff(
                mission=s["mission"],
                round_no=s["round_no"],
                node=node,
                inputs=inputs,
                payload=payload,
            )
            body = receipt.payload
            if (
                node.name == "archive"
                and body["status"] == "PASS"
                and body["detail"]["failure"] != bool(s["reason"])
            ):
                raise ValueError("mismatched archive branch")
            if body["status"] != "PASS":
                reason = body["detail"]["reason"]
                if type(reason) is not str or not reason.strip():
                    raise ValueError("missing refusal reason")
        except (ValueError, KeyError, TypeError):
            _fail(s, now, "INVALID_HANDOFF")
            return
        s["outputs"][node.name] = receipt.as_dict()
        if body["status"] == "PASS":
            _success(s, now, lease, receipt.digest)
        else:
            _fail(s, now, reason, body["status"])
            if node.name == "pool" and (denial := _build_refusal(s)) is not None:
                s["outputs"]["build"] = denial

    def step(self, mission, *, now, handler):
        lease = self.claim(mission, now=now)
        return (
            self.execute(mission, lease, now=now, handler=handler) if lease else self.read(mission)
        )

    def pause(self, mission, *, now):
        with self._db() as db:
            s = self._read(db, mission, now)
            if s["status"] == "RUNNING":
                task = _task(s)
                _put(s, task.pause(revision=task.revision, now=now))
                s["status"] = "PAUSED"
                self._save(db, s, now, "PAUSE")
            return s

    def stop(self, mission, *, now):
        with self._db() as db:
            s = self._read(db, mission, now)
            if s["status"] in ("RUNNING", "PAUSED"):
                _halt(s, now)
                self._save(db, s, now, "STOP")
            return s

    def resume(self, mission, *, now):
        with self._db() as db:
            s = self._read(db, mission, now)
            if s["status"] not in ("PAUSED", "STOPPED"):
                raise TransitionDenied("not suspended")
            task = _task(s)
            if s["status"] == "STOPPED":
                _fail(s, now, "EMERGENCY_STOP")
            elif s["nodes"][s["current"]]["dispatched"]:
                _fail(s, now, "DISPATCH_INTERRUPTED")
            elif task.attempts >= task.max_attempts:
                _fail(s, now, "UNCLAIMABLE")
            elif not s["reason"] and now >= s["approval_until"]:
                _fail(s, now, "APPROVAL_EXPIRED")
            else:
                _put(s, task.resume(revision=task.revision, now=now))
                s["status"] = "RUNNING"
            self._save(db, s, now, "RESUME")
            return s
