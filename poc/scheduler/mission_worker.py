"""Durable, event-driven, single-dispatch host for isolated MOCK stock Missions."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select

from poc.events.store import Event, OutboxStore, outbox
from poc.scheduler.task_journal import Action, Command, mission_wakeup_id
from poc.scheduler.task_recovery import SyntheticTaskRecovery
from poc.scheduler.task_state import LeaseRef, Priority, TaskState
from poc.scheduler.task_wakeup import MissionWakeups, WakeupRejected
from poc.security.authz import Action as Permission
from poc.security.control import OperationBlocked, operation_mode

_TERMINAL = {"COMPLETED", "STOPPED", "FAILED"}


class WorkerRejected(ValueError):
    """Unsafe or conflicting local Mission request."""


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**53 - 1:
        raise WorkerRejected("bounded integer required")
    return value


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class WorkerPolicy:
    approved_until: int
    priority: int = 4
    request_limit: int = 80
    compute_limit: int = 16
    rejection_limit: int = 2
    repeat_limit: int = 4
    no_information_limit: int = 2

    def __post_init__(self):
        for name, value in asdict(self).items():
            _number(value, 0 if name in {"request_limit", "compute_limit"} else 1)
        if self.priority not in (4, 5, 6):
            raise WorkerRejected("research priorities only")


@dataclass(frozen=True)
class _Ticket:
    mission: str
    version: int
    epoch: int
    lease: LeaseRef


@dataclass(frozen=True)
class DispatchLease:
    """Native execution rechecks the scheduler ticket in each action transaction."""

    worker: MissionWorker
    ticket: _Ticket

    def __call__(self, conn, identity):
        if identity != self.ticket.mission:
            raise WorkerRejected("foreign mission")
        self.worker._check(conn, self.ticket, "DISPATCHED")


def _binding(spec, scope):
    files = []
    for symbol in scope.symbols:
        path = scope.root / f"{symbol}.csv"
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise WorkerRejected("private synthetic source required")
        files.append(sha256(path.read_bytes()).hexdigest())
    return _digest([spec.digest, scope.identity, files])


class MissionWorker:
    """Host-side control. A worker lease is never an approval or a safety fence."""

    def __init__(self, service, projects, *, clock=None, lease_seconds=120):
        if (
            not projects
            or os.getenv("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
            or os.getenv("LAB_OFFLINE", "1") != "1"
        ):
            raise WorkerRejected("offline host required")
        self.clock = clock if clock is not None else lambda: int(time.time())
        self.ttl = _number(lease_seconds, 1)
        self.owner = uuid4().hex
        self.epoch = None
        self.service = service
        self.projects = {s.mission_id: (s, h) for s, h in projects}
        self.journal = projects[0][1].journal
        self.engine = self.journal.engine
        self.control = projects[0][1].control
        if (
            len(self.projects) != len(projects)
            or len({h.pool_ref for _, h in projects}) != len(projects)
            or self.engine.dialect.name != "sqlite"
            or any(
                h.journal is not self.journal
                or h.control is not self.control
                or s.model_source != "MOCK"
                or s.market != "STOCK"
                or s.data_kind != "SYNTHETIC"
                or s.limits.cost_minor
                or s.allow_real_transport
                or s.allow_blind
                or s.allow_live_orders
                or h.graph is not None
                or h.search_enabled(s.limits)
                or service._resolve(s) is not h
                for s, h in projects
            )
        ):
            raise WorkerRejected("isolated MOCK stock registry required")
        self.recovery = SyntheticTaskRecovery(self.journal)
        with self._write() as conn:
            conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS m04_worker_session(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), owner TEXT, generation INTEGER NOT NULL,
                expires INTEGER NOT NULL, observed INTEGER NOT NULL)""")
            conn.exec_driver_sql("INSERT OR IGNORE INTO m04_worker_session VALUES(1,NULL,0,0,0)")
            conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS m04_worker_projects(
                mission TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)""")

    @contextmanager
    def _write(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            yield conn

    def _now(self):
        return _number(self.clock())

    def _load(self, conn, mid):
        if mid not in self.projects:
            raise WorkerRejected("unknown mission")
        row = conn.exec_driver_sql(
            "SELECT revision,body FROM m04_worker_projects WHERE mission=?", (mid,)
        ).first()
        if not row:
            raise WorkerRejected("unregistered mission")
        doc = json.loads(row.body)
        receipt = conn.execute(
            select(outbox.c.payload)
            .where(
                outbox.c.aggregate_id == "mission-worker:" + mid,
            )
            .order_by(outbox.c.aggregate_version.desc())
            .limit(1)
        ).scalar()
        if (
            doc["mission"] != mid
            or doc["revision"] != row.revision
            or not receipt
            or receipt["digest"] != _digest(doc)
        ):
            raise WorkerRejected("inconsistent mission journal")
        return doc

    def _save(self, conn, doc, now):
        prior = doc["revision"]
        doc["revision"] += 1
        mid = doc["mission"]
        args = (doc["revision"], json.dumps(doc, sort_keys=True), mid)
        if prior:
            result = conn.exec_driver_sql(
                "UPDATE m04_worker_projects SET revision=?,body=? WHERE mission=? AND revision=?",
                (*args, prior),
            )
        else:
            result = conn.exec_driver_sql(
                "INSERT INTO m04_worker_projects(revision,body,mission) VALUES(?,?,?)", args
            )
        if result.rowcount != 1:
            raise WorkerRejected("lost mission transition")
        payload = {
            k: doc[k]
            for k in (
                "state",
                "reason",
                "mission",
                "rounds",
                "archive",
                "pending",
                "requests",
                "phase",
                "fence",
            )
        }
        payload["digest"] = _digest(doc)
        OutboxStore.append(
            conn,
            Event(
                uuid4().hex,
                "mission-worker:" + mid,
                prior + 1,
                "mission.transition",
                payload,
                datetime.fromtimestamp(now, UTC),
            ),
        )
        if self._load(conn, mid) != doc:
            raise WorkerRejected("mission transition missing")

    def register(self, mid, policy, *, controlled=False):
        self.service._require(Permission.APPROVE_AUTHORIZATION)
        now = self._now()
        if (
            mid not in self.projects
            or type(policy) is not WorkerPolicy
            or policy.approved_until <= now
        ):
            raise WorkerRejected("current project approval required")
        spec, scope = self.projects[mid]
        if spec.mode != "AUTONOMOUS" and controlled is not True:
            raise WorkerRejected("interactive mode requires bound worker commands")
        binding = _binding(spec, scope)

        def authorize(conn, identity):
            if self.epoch is not None:
                self._owned(conn, self._now())
            if identity != mid or not now <= self._now() < policy.approved_until:
                raise WorkerRejected("invalid registration")
            if conn.exec_driver_sql(
                "SELECT 1 FROM m04_worker_projects WHERE mission=?", (mid,)
            ).first():
                raise WorkerRejected("mission already registered")

        def register(conn, plan, row):
            windows = [_digest([binding, window]) for window in plan["plan"]["windows"]]
            if len(windows) != spec.limits.rounds or len(set(windows)) != len(windows):
                raise WorkerRejected("independent authorized windows required")
            doc = {
                "mission": mid,
                "policy": asdict(policy),
                "binding": binding,
                "windows": windows,
                "revision": 0,
                "state": "WAITING",
                "reason": "WAIT_NEW_DATA",
                "fence": row.fence,
                "mode": row.mode_revision,
                "started": now,
                "deadline": now + spec.limits.wall_seconds,
                "rounds": 0,
                "requests": 0,
                "compute": 0,
                "reserve_compute": 1,
                "archive": None,
                "pending": None,
                "phase": None,
                "age": 0,
                "rejections": 0,
                "repeats": 0,
                "no_info": 0,
                "material": None,
                "successful": 0,
            }
            if controlled:
                doc["console"] = {
                    "instance": uuid4().hex,
                    "mode": spec.mode,
                    "grants": {},
                    "proposal": None,
                    "pausing": False,
                }
            self._save(conn, doc, now)

        self.service.for_worker(authorize).reserve_worker(spec, register)

    def status(self, mid):
        self.service._require(Permission.VIEW_AUTHORIZED_PROGRESS)
        with self.engine.connect() as conn:
            doc = self._load(conn, mid)
            return {
                **doc,
                "remaining_compute": min(
                    doc["policy"]["compute_limit"], self.projects[mid][0].limits.max_compute_runs
                )
                - doc["compute"],
                "remaining_seconds": max(0, doc["deadline"] - self._now()),
                "remaining_requests": doc["policy"]["request_limit"] - doc["requests"],
            }

    def _limit(self, conn, d, now):
        try:
            self.control.assert_allowed(conn, d["fence"])
        except OperationBlocked:
            return "STOPPED", "GLOBAL_STOP"
        mode = conn.execute(
            select(operation_mode).where(operation_mode.c.singleton_id == "global")
        ).one()
        interactive = d.get("console")
        if (
            mode.revision != d["mode"]
            or mode.scope != "global"
            or mode.mode != self.projects[d["mission"]][0].mode
            or mode.mode != (interactive["mode"] if interactive else "AUTONOMOUS")
        ):
            return "STOPPED", "MODE_CHANGED"
        if now < d["started"]:
            return "PAUSED", "CLOCK_REGRESSED"
        if now >= d["deadline"]:
            return "COMPLETED", "TIME_LIMIT"
        policy = d["policy"]
        if now >= policy["approved_until"]:
            return "PAUSED", "APPROVAL_EXPIRED"
        if interactive:
            grant = interactive["grants"].get(str(d["rounds"] + 1))
            if grant and now >= grant["until"]:
                return "PAUSED", "APPROVAL_EXPIRED"
            if interactive["proposal"] and now >= interactive["proposal"]["until"]:
                return "STOPPED", "PROPOSAL_EXPIRED"
        spec, scope = self.projects[d["mission"]]
        if d["rounds"] >= spec.limits.rounds:
            return "COMPLETED", "ROUND_LIMIT"
        if d["requests"] + min(5, spec.limits.model_calls_per_round) > policy["request_limit"]:
            return "COMPLETED", "REQUEST_LIMIT"
        if d["compute"] + d["reserve_compute"] > min(
            policy["compute_limit"], spec.limits.max_compute_runs
        ):
            return "COMPLETED", "COMPUTE_LIMIT"
        try:
            if _binding(spec, scope) != d["binding"]:
                return "PAUSED", "SOURCE_CHANGED"
        except (OSError, WorkerRejected):
            return "PAUSED", "SOURCE_UNAVAILABLE"
        return None

    def signal(self, mid, version, *, due=None):
        self.service._require(Permission.ASSIGN_RESEARCH_TASK)
        now = self._now()
        with self._write() as conn:
            d = self._load(conn, mid)
            if self.epoch is not None:
                self._owned(conn, now)
            if "console" in d:
                raise WorkerRejected("explicit bound console command required")
            if _number(version, 1) > len(d["windows"]):
                raise WorkerRejected("unauthorized version")
            window = d["windows"][version - 1]
            prior = MissionWakeups.read(conn, mid, version, window)
            if prior:
                if due is not None and _number(due) != prior.payload["due"]:
                    raise WorkerRejected("conflicting due time")
                return False
            due = now if due is None else _number(due)
            limit = self._limit(conn, d, now)
            if (
                d["state"] in _TERMINAL
                or (limit and limit[1] not in ("REQUEST_LIMIT", "COMPUTE_LIMIT"))
                or not now <= due < d["deadline"]
            ):
                raise WorkerRejected("unauthorized wake-up")
            MissionWakeups.publish(conn, mid, version, window, due)
            return True

    def _interrupt(self, conn, d, now, state, reason):
        if d["state"] in _TERMINAL:
            return
        if d["pending"]:
            tag = sha256(d["mission"].encode()).hexdigest()[:10]
            self.recovery.isolate_mission(
                conn,
                d["pending"],
                f"v33-{tag}-r{d['rounds'] + 1}-",
                now=now,
                terminal=state in _TERMINAL,
            )
        if (d["state"], d["reason"]) != (state, reason):
            d.update(state=state, reason=reason)
            self._save(conn, d, now)

    def stop(self, mid):
        self.service._require(Permission.EMERGENCY_STOP)
        with self._write() as conn:
            self._interrupt(conn, self._load(conn, mid), self._now(), "STOPPED", "OPERATOR_STOP")

    @staticmethod
    def _session(conn):
        return conn.exec_driver_sql("SELECT * FROM m04_worker_session WHERE singleton=1").one()

    def _require_full_registry(self, conn):
        # The session covers the entire journal. Compare under BEGIN IMMEDIATE,
        # including on release, since another project can register after entry.
        registered = set(conn.exec_driver_sql("SELECT mission FROM m04_worker_projects").scalars())
        if registered != self.projects.keys():
            raise WorkerRejected("incomplete worker registry")

    def _owned(self, conn, now):
        session = self._session(conn)
        if (
            self.epoch is None
            or session.owner != self.owner
            or session.generation != self.epoch
            or not session.observed <= now < session.expires
        ):
            raise WorkerRejected("lost worker lease")

    def _enter(self, conn, now, docs):
        session = self._session(conn)
        if self.epoch is not None:
            self._owned(conn, now)
        else:
            if session.owner and now < session.expires or now < session.observed:
                raise WorkerRejected("worker already active or clock regressed")
            if session.owner:
                for d in docs:
                    self._interrupt(conn, d, now, "PAUSED", "RESTART_REVIEW")
            self.epoch = session.generation + 1
        conn.exec_driver_sql(
            "UPDATE m04_worker_session SET owner=?,generation=?,expires=?,observed=? WHERE singleton=1",
            (self.owner, self.epoch, now + self.ttl, now),
        )

    def release(self, *, completed_batch=False):
        with self._write() as conn:
            session = self._session(conn)
            if session.owner != self.owner or self.epoch != session.generation:
                return
            self._require_full_registry(conn)
            now = self._now()
            for mid in self.projects:
                doc = self._load(conn, mid)
                # A clean interactive batch can leave an operator pause or wait for
                # another approval intact. Never skip review for a pending dispatch,
                # outstanding grant, crashed lease, or an autonomous CLI session.
                if (
                    completed_batch is True
                    and "console" in doc
                    and doc["state"] in ("PAUSED", "WAITING")
                    and not self._has_pending(doc)
                    and (
                        doc["state"] == "PAUSED"
                        or str(doc["rounds"] + 1) not in doc["console"]["grants"]
                    )
                ):
                    self._owned(conn, now)
                    continue
                self._interrupt(conn, doc, now, "PAUSED", "RESTART_REVIEW")
            conn.exec_driver_sql(
                "UPDATE m04_worker_session SET owner=NULL,expires=0 WHERE singleton=1"
            )

    def _event(self, conn, d):
        event = MissionWakeups.read(conn, d["mission"], d["rounds"] + 1, d["windows"][d["rounds"]])
        if event:
            if "console" in d:
                grant = d["console"]["grants"].get(str(d["rounds"] + 1))
                if not grant or grant["event"] != event.event_id:
                    raise WorkerRejected("unapproved console window")
            MissionWakeups.check_delivery(conn, event, confirmed=False)
        return event

    @staticmethod
    def _has_pending(d):
        if d["pending"] is not None:
            return True
        if d["phase"] is not None or "reclaim" in d:
            raise WorkerRejected("dispatch evidence without a pending wake-up")
        return False

    @staticmethod
    def _reclaim_digest(task, event, ready_revision):
        # Bind the approval to this exact READY revision and unconsumed event.
        # A subsequent PAUSE is the only journal transition allowed in the gap.
        return _digest(
            [task.task_id, ready_revision, task.attempts, task.max_attempts, event.event_id]
        )

    def _check_reclaim(self, d, task, event):
        paused = d["state"] == "PAUSED"
        expected = TaskState.PAUSED if paused else TaskState.READY
        ready_revision = task.revision - int(paused)
        if (
            d["phase"] != "AWAITING_RECLAIM"
            or d["pending"] != task.task_id
            or event is None
            or task.state != expected
            or task.lease is not None
            or task.expires_at is not None
            or task.result is not None
            or not 0 < task.attempts < task.max_attempts
            or d.get("reclaim") != self._reclaim_digest(task, event, ready_revision)
        ):
            raise WorkerRejected("unverified pending recovery")

    def claim(self):
        self.service._require(Permission.ASSIGN_RESEARCH_TASK)
        with self._write() as conn:
            now = self._now()
            self._require_full_registry(conn)
            docs = [self._load(conn, mid) for mid in self.projects]
            self._enter(conn, now, docs)
            ready = []
            for d in docs:
                if d["state"] in _TERMINAL:
                    continue
                limit = self._limit(conn, d, now)
                if limit:
                    self._interrupt(conn, d, now, *limit)
                    continue
                if d["state"] == "RUNNING":
                    raise WorkerRejected("unfinished claim")
                if d["state"] == "PAUSED":
                    continue
                try:
                    event = self._event(conn, d)
                except WakeupRejected:
                    self._interrupt(conn, d, now, "PAUSED", "WAKEUP_MISMATCH")
                    continue
                if event and event.payload["due"] <= now:
                    ready.append(d)
            if not ready:
                return None
            # Two missed turns outweigh every allowed research priority.
            ready.sort(
                key=lambda d: (d["policy"]["priority"] - 2 * d["age"], -d["age"], d["mission"])
            )
            d = ready[0]
            for other in ready[1:]:
                other["age"] += 1
                self._save(conn, other, now)
            mid = d["mission"]
            number = d["rounds"] + 1
            key = mission_wakeup_id(mid, number)
            if self._has_pending(d):
                task = self.journal.load(key, connection=conn)
                self._check_reclaim(d, task, self._event(conn, d))
                del d["reclaim"]
            else:
                task = self.journal.create(
                    key,
                    max_attempts=2,
                    lease_duration=self.ttl,
                    retry_delay=1,
                    now=now,
                    priority=Priority(d["policy"]["priority"]),
                    dedupe_key=key,
                    connection=conn,
                )
                # create() can return an unfinished duplicate. Only the pending
                # path can authorize a further claim on a previously used task.
                if task.task_id != key or task.revision != 0 or task.attempts != 0:
                    raise WorkerRejected("unexpected prior wake-up")
            active = self.journal.transition(
                key,
                Command(Action.CLAIM, task.revision, now, worker_id=self.owner),
                connection=conn,
            )
            d.update(age=0, pending=key, state="RUNNING", phase="CLAIMED", reason="DISPATCH")
            self._save(conn, d, now)
            return _Ticket(mid, number, self.epoch, active.lease)

    def _check(self, conn, ticket, phase):
        now = self._now()
        self._owned(conn, now)
        d = self._load(conn, ticket.mission)
        if (
            ticket.epoch != self.epoch
            or d["state"] != "RUNNING"
            or d["phase"] != phase
            or d["pending"] != ticket.lease.task_id
            or d["rounds"] + 1 != ticket.version
            or self._limit(conn, d, now)
        ):
            raise WorkerRejected("inactive dispatch")
        task = self.journal.load(d["pending"], connection=conn)
        if task.lease != ticket.lease or task.state != TaskState.RUNNING or now >= task.expires_at:
            raise WorkerRejected("expired task generation")
        event = self._event(conn, d)
        if not event or event.payload["due"] > now:
            raise WorkerRejected("wake-up evidence changed")
        return d, task, event

    def dispatch(self, ticket):
        mid = ticket.mission
        with self._write() as conn:
            d, _, _ = self._check(conn, ticket, "CLAIMED")
            d.update(phase="DISPATCHED", reason="RECONCILE_BEFORE_RETRY")
            self._save(conn, d, self._now())

        guarded = self.service.for_worker(DispatchLease(self, ticket))
        if ticket.version == 1:
            guarded.start(self.projects[mid][0])
        return guarded.tick(mid)

    def _reconcile_calls(self, mid, archives):
        """Compare actual reservations with the frozen requests, even when no reply was accepted."""
        from poc.model_gateway.research_roles_v2 import (
            RoleRequestV2,
            messages_for,
            read_role_calls,
            reservation_refusal,
            role_reservation,
        )
        from poc.model_gateway.role_router import messages_digest
        from poc.scheduler.agent_roster import AgentId

        # The scheduler holds the journal write lock throughout reconciliation.
        rows = {r["call_id"]: r for r in read_role_calls(self.control, mid)}
        limits = self.projects[mid][0].limits
        fields = (
            "round_no",
            "task_id",
            "role",
            "model_source",
            "request_digest",
            "status",
            "response_digest",
            "input_tokens",
            "output_tokens",
            "cost_minor",
            "call_ref",
        )
        for item in archives:
            archive = item["archive"]
            reserved = 0
            submitted = 0
            for index, call in enumerate(archive["role_calls"]):
                request = RoleRequestV2(
                    mid,
                    archive["round_no"],
                    call["task_id"],
                    call["call_id"],
                    AgentId(call["role"]),
                    tuple(call["refs"]),
                    call["context"],
                )
                messages = messages_for(request)
                prompt = messages_digest(messages)
                _, units = role_reservation(messages)
                reserved += units
                row = rows.pop(request.call_id, None)
                if (
                    call["request_digest"] != request.digest
                    or call["status"] not in {"SETTLED", "REJECTED"}
                    or call["model_source"] != "MOCK"
                    or call["cost_minor"] != 0
                ):
                    raise WorkerRejected("inconsistent frozen request")
                # A rejected receipt deliberately has no accepted model or response.
                # Reservation metadata is independently reproducible from the request.
                if call["status"] == "REJECTED":
                    if any(
                        call[field] is not None
                        for field in (
                            "model",
                            "prompt_digest",
                            "call_ref",
                            "response_digest",
                            "input_tokens",
                            "output_tokens",
                            "decision",
                        )
                    ):
                        raise WorkerRejected("unexpected rejected response")
                elif call["model"] != "aqs-mock-v2" or call["prompt_digest"] != prompt:
                    raise WorkerRejected("inconsistent settled model")
                if reservation_refusal(limits, index, reserved):
                    # This limit is tested before reservation. Never invent a ledger entry.
                    if (
                        row is not None
                        or call["status"] != "REJECTED"
                        or call["error_code"] != "BUDGET_EXHAUSTED"
                        or call["raw"] is not None
                        or archive["reason"] != "BUDGET_EXHAUSTED"
                        or index + 1 != len(archive["role_calls"])
                    ):
                        raise WorkerRejected("inconsistent budget refusal")
                    continue
                if (
                    not row
                    or row["model"] != "aqs-mock-v2"
                    or row["prompt_digest"] != prompt
                    or row["reserved_units"] != units
                    or call["error_code"] == "BUDGET_EXHAUSTED"
                    or any(row[field] != call[field] for field in fields)
                ):
                    raise WorkerRejected("unsettled or conflicting request")
                submitted += 1
        if rows:
            raise WorkerRejected("extra request")
        return submitted

    def _finish(self, conn, d, task, event, report, now):
        n = d["rounds"] + 1
        mid = d["mission"]
        archives = report["archives"]
        if (
            report["mission_id"] != mid
            or report["state"] in {"BLOCKED", "PAUSED"}
            or event is None
            or event.payload["due"] > now
            or len(archives) != n
            or archives[-1]["archive"]["previous_archive_digest"] != d["archive"]
            or report["usage"]["cost_minor"] != 0
        ):
            raise WorkerRejected("unresolved round evidence")
        submitted = self._reconcile_calls(mid, archives)
        archive = archives[-1]["archive"]
        status = archive["terminal_status"]
        calls = report["usage"]["model_calls"]
        policy = d["policy"]
        compute = int(archive["evaluation"] is not None) + 2 * int(
            archive["revision_probe"] is not None
        )
        if (
            archive["mission_id"] != mid
            or archive["round_no"] != n
            or _digest([d["binding"], archive["window"]]) != d["windows"][n - 1]
            or compute > d["reserve_compute"]
            or calls != d["requests"] + submitted
            or calls > policy["request_limit"]
        ):
            raise WorkerRejected("usage disagrees with reservation")
        material = _digest(
            [
                archive.get("hypothesis"),
                (archive.get("strategy") or {}).get("spec"),
                archive["reason"],
            ]
        )
        d.update(
            rounds=n,
            requests=calls,
            archive=archives[-1]["digest"],
            successful=d["successful"] + int(status == "BACKTESTED"),
            compute=d["compute"] + compute,
            reserve_compute=3 if archive["reason"] == "BACKTEST_LOSS" else 1,
            repeats=d["repeats"] + 1 if material == d["material"] else 0,
            material=material,
            rejections=d["rejections"] + 1 if status == "FAILED" else 0,
            no_info=d["no_info"] + 1 if status == "NO_OP" else 0,
        )
        terminal = self._limit(conn, d, now)
        if report["state"] in {"STOPPED", "FAILED"}:
            terminal = (report["state"], report["reason"] or status)
        elif archive["reason"] == "A00_PAUSE":
            terminal = ("PAUSED", "A00_PAUSE")
        elif d["rejections"] >= policy["rejection_limit"]:
            terminal = ("FAILED", "REJECTION_LIMIT")
        elif d["no_info"] >= policy["no_information_limit"]:
            terminal = ("PAUSED", "NO_INFORMATION_LIMIT")
        elif d["repeats"] >= policy["repeat_limit"]:
            terminal = ("PAUSED", "REPEAT_LIMIT")
        elif report["state"] == "COMPLETED" and not terminal:
            terminal = ("COMPLETED", "RESEARCH_COMPLETED")
        if d.get("console", {}).get("pausing"):
            d["console"]["pausing"] = False
            terminal = terminal or ("PAUSED", "OPERATOR_PAUSE")
        d["state"], d["reason"] = terminal or ("WAITING", "WAIT_NEW_DATA")
        d.update(phase=None, pending=None)

        def confirmed(tx, accepted):
            # Delivery success describes disposition of a window, even if
            # the underlying scientific conclusion was NO_OP or negative.
            if task.state == TaskState.PAUSED:
                # The validated archive exists already. Confirm it and the event
                # atomically without issuing another lease or spending an attempt.
                self._save(tx, d, now)
                self.journal._confirm_archived_wakeup(
                    tx,
                    task,
                    event=accepted,
                    consumer=MissionWakeups.consumer,
                    now=now,
                    digest=d["archive"],
                )
                return
            self.journal.transition(
                task.task_id,
                Command(Action.SUCCEED, task.revision, now, lease=task.lease, digest=d["archive"]),
                connection=tx,
            )
            self._save(tx, d, now)

        MissionWakeups.complete(conn, event, confirmed)

    def commit(self, ticket):
        with self.engine.connect() as conn:
            self._check(conn, ticket, "DISPATCHED")
        report = self.service.archive(ticket.mission)
        with self._write() as conn:
            d, task, event = self._check(conn, ticket, "DISPATCHED")
            self._finish(conn, d, task, event, report, self._now())

    def resume(self, mid):
        self.service._require(Permission.APPROVE_AUTHORIZATION)
        with self._write() as conn:
            now = self._now()
            d = self._load(conn, mid)
            if self.epoch is not None:
                self._owned(conn, now)
            self._require_full_registry(conn)
            if d["state"] != "PAUSED" or self._limit(conn, d, now):
                raise WorkerRejected("project not eligible for recovery")
            if self._has_pending(d):
                key = mission_wakeup_id(mid, d["rounds"] + 1)
                if d["pending"] != key:
                    raise WorkerRejected("unrelated pending wake-up")
                task = self.journal.load(key, connection=conn)
                if task.state != TaskState.PAUSED:
                    raise WorkerRejected("expected a paused wake-up")
                if d["phase"] == "DISPATCHED":
                    report = self.service.archive(mid)
                    now = self._now()
                    if self.epoch is not None:
                        self._owned(conn, now)
                    if self._limit(conn, d, now):
                        raise WorkerRejected("project no longer eligible for confirmation")
                    self._finish(conn, d, task, self._event(conn, d), report, now)
                    return
                if not 0 < task.attempts < task.max_attempts:
                    raise WorkerRejected("recovery exhausted")
                event = self._event(conn, d)
                if not event or event.payload["due"] > now:
                    raise WorkerRejected("missing or premature pending event")
                if d["phase"] == "AWAITING_RECLAIM":
                    self._check_reclaim(d, task, event)
                elif d["phase"] != "CLAIMED" or "reclaim" in d:
                    raise WorkerRejected("unknown dispatch phase")
                ready = self.journal.transition(
                    task.task_id, Command(Action.RESUME, task.revision, now), connection=conn
                )
                if ready.state != TaskState.READY:
                    raise WorkerRejected("wake-up not ready for reclaim")
                d.update(
                    phase="AWAITING_RECLAIM",
                    reclaim=self._reclaim_digest(ready, event, ready.revision),
                )
            d.update(state="WAITING", reason="MANUAL_RESUME")
            self._save(conn, d, now)

    def tick(self):
        ticket = self.claim()
        if not ticket:
            return {"executed": False, "mission": None}
        try:
            self.dispatch(ticket)
            self.commit(ticket)
        except Exception:
            with self._write() as conn:
                session = self._session(conn)
                if session.owner == self.owner and session.generation == ticket.epoch:
                    d = self._load(conn, ticket.mission)
                    now = self._now()
                    limit = self._limit(conn, d, now)
                    self._interrupt(conn, d, now, *(limit or ("PAUSED", "UNRESOLVED_ACTION")))
            raise
        return {"executed": True, "mission": ticket.mission, "version": ticket.version}
