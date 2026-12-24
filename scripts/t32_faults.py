"""T32. Native MissionWorker failures on a private zero-cost synthetic fixture.

The supervisor owns a single temporary loopback receiver. Only a registered
child runs the workload. A second worker can account, but cannot send.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

from sqlalchemy.exc import OperationalError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.budget.ledger import BudgetLedger
from poc.model_gateway.call_gate import (
    CallGate,
    CallPolicy,
    CallRejected,
    CallRequest,
    PriceQuote,
    TransportReceipt,
)
from poc.model_gateway.offline import Fixture, Outcome, Usage
from poc.model_gateway.research_roles_v2 import RoleRequestV2
from poc.research.mission_service import MissionService
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.mission_worker import DispatchLease, MissionWorker, WorkerPolicy, WorkerRejected
from poc.security.approval import BoundApprovalLedger
from scripts.mission_worker_host import _ACTOR, _authorizer, _workspace, prepare, stop_workspace
from scripts.run_autonomous_research import _v2_mock
from scripts.t32_observe import admit, append, require, resources

FULL = ("archived", "stale", "locked", "duplicate")
CASES = ("before", "reserved", "sent", "volatile", "inbox", "settled", "stop", *FULL)
LEASE = 15
HOST = "127.0.0.1"


def verify_outcome(case, row):
    require(case in CASES, "unknown case")
    full = case in FULL
    states = {
        "before": [],
        "reserved": ["CANCELLED"],
        "sent": ["UNKNOWN"],
        "volatile": ["UNKNOWN"],
        "inbox": ["SETTLED"],
        "settled": ["SETTLED"],
        "stop": ["CANCELLED"],
    }
    sends = 5 if full else int(case in ("sent", "volatile", "inbox", "settled"))
    status = "STOPPED" if case in ("sent", "volatile", "stop") else "PAUSED"
    require(row["state"] == ("WAITING" if full else status), "unsafe recovery")
    require(row["gate"] == states.get(case, ["SETTLED"] * 5), "intent disposition")
    require(row["permits"] == row["sends"] == sends, "send/permit mismatch")
    require(row["archives"] == row["acks"] == int(full), "incorrect publication")
    require(row["duplicates"] == row["cost"] == row["reserved"] == 0, "unexpected effect")


def digest(value):
    return sha256(value).hexdigest()


def log(base, action, **data):
    append(base / "events.jsonl", action=action, **data)


def rows(path):
    return [json.loads(s) for s in path.read_text().splitlines()]


class SyntheticReceiver(BaseHTTPRequestHandler):
    """No user-selected target, provider, credentials or persistent request body."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.client_address[0] != HOST or self.path != self.server.route:
            self.send_error(403)
            return
        size = int(self.headers["Content-Length"])
        require(0 < size <= 65536, "fixture input")
        body = self.rfile.read(size)
        doc = json.loads(body)
        doc["role"] = AgentId(doc["role"])
        doc["refs"] = tuple(doc["refs"])
        request = RoleRequestV2(**doc)
        require(request.mission_id == "alpha" and request.round_no == 1, "wrong scope")
        key = self.headers["X-Intent"]
        require(re.fullmatch("[a-f0-9]{64}", key), "intent identity")
        response = _v2_mock(request, ()).summary.encode()
        lost = self.server.base.name == "sent"
        log(
            self.server.base,
            "receive",
            key=key,
            payload=digest(body),
            reply=None if lost else digest(response),
            role=request.role.value,
        )
        if lost:
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


@contextmanager
def endpoint(base):
    with HTTPServer((HOST, 0), SyntheticReceiver) as server:
        server.route = "/" + uuid4().hex
        server.base = base
        thread = Thread(target=server.serve_forever, args=(0.2,))
        thread.start()
        try:
            log(base, "loopback", address=HOST, port=server.server_port)
            yield server.server_port, server.route
        finally:
            server.shutdown()
            thread.join()


def scopes(now):
    return {
        "global_monthly": now.strftime("%Y-%m"),
        "global_daily": now.date().isoformat(),
        "project": "alpha",
        "task": "round-1",
    }


def gate_for(worker, policy, send, *, initialize=False, gate_type=CallGate):
    approvals = BoundApprovalLedger(
        worker.engine,
        _authorizer(),
        verify_execution_start=lambda *_: False,
        verify_execution_result=lambda *_: False,
    )
    budget = BudgetLedger(worker.engine)
    gate = gate_type(worker.control, approvals, budget, policy=policy, transport=send)
    if initialize:
        budget.initialize()
        approvals.initialize()
        for tier, key in scopes(datetime.now(UTC)).items():
            budget.configure(tier, key, 0)
        gate.initialize()
    return gate


def crash(base, point):
    require(point == base.name, "wrong injection")
    log(base, "cut", point=point, **resources(base))
    os._exit(74)


class InboxCut(CallGate):
    def _settle(self, conn, row):
        require(row["state"] == "ACKNOWLEDGED" and row["receipt"], "no durable receipt")
        crash(self.base, "inbox")


class FixtureChannel:
    def __init__(self, base, address):
        self.base = base
        self.case = base.name
        self.address = address
        self.response = None

    def bind(self, worker):
        self.worker = worker
        gate_type = InboxCut if self.case == "inbox" else CallGate
        self.gate = gate_for(worker, self.policy, self.send, initialize=True, gate_type=gate_type)
        self.gate.base = self.base

    def policy(self, conn, req):
        DispatchLease(self.worker, self.ticket)(conn, "alpha")
        # Bind the grant to the actual role reservation and current worker fence.
        row = conn.exec_driver_sql(
            "SELECT role, request_digest, status FROM aqs_v33_role_calls "
            "WHERE mission='alpha' AND round_no=1 AND call_id=?",
            (req.stage,),
        ).one()
        if row != (req.role, self.request.digest, "RESERVED") or req != self.grant:
            raise CallRejected("not the active role")
        return CallPolicy(
            self.grant.authorization_digest,
            PriceQuote("zero", 0, 0, 0),
            True,
            self.worker.owner,
            5,
            400000,
        )

    def send(self, req, raw):
        port, path = self.address
        with closing(HTTPConnection(HOST, port, timeout=1.5)) as http:
            http.request("POST", path, body=raw, headers={"X-Intent": req.intent_key})
            try:
                reply = http.getresponse()
            except RemoteDisconnected:
                if self.case == "sent":
                    crash(self.base, "sent")
                raise
            require(reply.status == 200, "loopback response")
            self.response = reply.read(65537)
            require(0 < len(self.response) <= 65536, "response bound")
        log(self.base, "response", key=req.intent_key, reply=digest(self.response))
        if self.case == "volatile":
            crash(self.base, "volatile")
        return TransportReceipt(0, 8, 8, digest(self.response))

    def __call__(self, request, messages):
        self.request = request
        raw = json.dumps(
            {
                "mission_id": request.mission_id,
                "round_no": request.round_no,
                "task_id": request.task_id,
                "call_id": request.call_id,
                "role": request.role.value,
                "refs": request.refs,
                "context": dict(request.context),
            },
            sort_keys=True,
        ).encode()
        now = datetime.now(UTC)
        req = self.grant = CallRequest(
            "alpha",
            "1",
            request.call_id,
            request.role.value,
            1,
            _ACTOR,
            "loopback",
            "aqs-mock-v2",
            "synthetic",
            digest(raw),
            tuple(sorted(scopes(now).items())),
            "local",
            "zero",
            self.worker.control.snapshot().fencing_token,
            self.worker.owner,
            now + timedelta(minutes=2),
            None,
            65536,
            8192,
        )
        # Private input is separate from all receipts and telemetry.
        with (self.base / "private" / req.intent_key).open("xb") as file:
            file.write(raw)
        if self.case == "before":
            crash(self.base, "before")
        require(self.gate.reserve(req, raw).state == "RESERVED", "not reserved")
        if self.case == "reserved":
            crash(self.base, "reserved")
        if self.case == "stop":
            log(self.base, "stop_requested", control=stop_workspace(self.base / "work"))
        result = self.gate.dispatch(req, raw)
        if self.case == "stop":
            require(result.state == "CANCELLED", "stop missed")
            crash(self.base, "stop")
        require(
            result.state == "SETTLED" and result.receipt.response_digest == digest(self.response),
            "unsettled response",
        )
        if self.case == "settled":
            crash(self.base, "settled")
        return Fixture(Outcome.RESPONSE, "v33-review", self.response.decode(), Usage(8, 8))


def snapshot(base, label):
    events = rows(base / "events.jsonl")
    receives = [x for x in events if x["action"] == "receive"]

    def counts(table, key):
        return dict(db.execute(f"SELECT {key},COUNT(*) FROM {table} GROUP BY 1"))

    def scalar(sql):
        return db.execute(sql).fetchone()[0]

    with closing(sqlite3.connect((base / "work/tasks.db").as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        doc = json.loads(scalar("SELECT body FROM m04_worker_projects WHERE mission='alpha'"))
        costs = db.execute(
            "SELECT tier,limit_cents,spent_cents,reserved_cents FROM aqs_budget_accounts ORDER BY tier"
        ).fetchall()
        require(len(costs) == 4 and all(x[1:] == (0, 0, 0) for x in costs), "non-zero tier")
        require(
            not scalar("SELECT COUNT(*) FROM aqs_budget_reservations")
            and not scalar("SELECT COUNT(*) FROM aqs_budget_ledger"),
            "cash activity",
        )
        intents = db.execute(
            "SELECT intent_key,state,bound_minor,receipt,request_metadata FROM aqs_model_call_intent ORDER BY rowid"
        ).fetchall()
        transitions = {}
        for key, state in db.execute(
            "SELECT intent_key,state FROM aqs_model_call_events ORDER BY sequence"
        ):
            transitions.setdefault(key, []).append(state)
        keys = [r[0] for r in intents]
        require(set(keys) == set(transitions), "orphan event")
        for key, state, bound, receipt, meta in intents:
            states = transitions[key]
            require(
                bound == 0 and states[-1] == state and len(states) == len(set(states)),
                "intent journal",
            )
            deliveries = [x for x in receives if x["key"] == key]
            require(len(deliveries) == states.count("DISPATCH_INTENT"), "unmatched permit")
            if deliveries:
                item = json.loads(meta)
                require(
                    deliveries[0]["payload"] == item["message_digest"]
                    and deliveries[0]["role"] == item["role"],
                    "wrong delivery",
                )
            if receipt:
                value = json.loads(receipt)
                require(
                    value["actual_minor"] == 0
                    and value["response_digest"] == deliveries[0]["reply"],
                    "unbound receipt",
                )
        roles = counts("aqs_v33_role_calls", "status") if "aqs_v33_role_calls" in tables else {}
        tasks = counts("aqs_synthetic_task_journal", "json_extract(snapshot,'$.state')")
        evidence = (
            scalar("SELECT count(*) FROM synthetic_experiment_evidence")
            if "synthetic_experiment_evidence" in tables
            else 0
        )
        result = {
            "state": doc["state"],
            "reason": doc["reason"],
            "rounds": doc["rounds"],
            "pending": int(bool(doc["pending"])),
            "tasks": sum(tasks.values()),
            "task_states": tasks,
            "session": scalar("SELECT generation FROM m04_worker_session"),
            "archives": scalar("SELECT count(*) FROM aqs_lab_archives")
            if "aqs_lab_archives" in tables
            else 0,
            "archive_hashes": [r[0] for r in db.execute("SELECT digest FROM aqs_lab_archives")]
            if "aqs_lab_archives" in tables
            else [],
            "experiments": evidence,
            "receipts": sum(bool(x[3]) for x in intents),
            "roles": roles,
            "gate": [r[1] for r in intents],
            "events": transitions,
            "permits": sum(v.count("DISPATCH_INTENT") for v in transitions.values()),
            "sends": len(receives),
            "duplicates": len(receives) - len({x["key"] for x in receives}),
            "responses": sum(x["action"] == "response" for x in events),
            "cost": sum(x[2] for x in costs),
            "reserved": sum(x[3] for x in costs),
            "tiers": costs,
            "acks": scalar(
                "SELECT COUNT(*) FROM aqs_inbox_events WHERE consumer='m04-mission-worker-v1'"
            ),
            "windows": scalar(
                "SELECT COUNT(*) FROM aqs_outbox_events WHERE event_type='mission.window.available'"
            ),
            "revision": doc["revision"],
        }
        if roles:
            result["role_cost"] = scalar(
                "SELECT coalesce(sum(cost_minor),0) FROM aqs_v33_role_calls"
            )
            require(result["role_cost"] == 0, "role charges")
            if roles.get("SETTLED"):
                matched = scalar("""SELECT count(*) FROM aqs_v33_role_calls r JOIN aqs_model_call_intent i
                  ON json_extract(i.request_metadata,'$.stage')=r.call_id AND i.mission=r.mission
                  WHERE i.state='SETTLED' AND r.status='SETTLED' AND r.cost_minor=0
                  AND json_extract(i.receipt,'$.response_digest')=r.response_digest""")
                require(matched == roles["SETTLED"], "unmatched role")
    log(base, label, ledger=result, **resources(base))
    return result


def child(base, address, link):
    require(link.poll(20) and link.recv() == "registered", "unregistered process")
    channel = FixtureChannel(base, address)
    _, projects = prepare(base / "work", initialize=True)
    spec, scope = projects[0]
    scope = replace(scope, v2_mock=channel)
    service = MissionService((scope,), _authorizer(), _ACTOR, pipeline="AUTONOMOUS_V2")
    worker = MissionWorker(service, ((spec, scope),), lease_seconds=LEASE)
    worker.register("alpha", WorkerPolicy(approved_until=int(time.time()) + 300))
    channel.bind(worker)
    require(worker.signal("alpha", 1) and not worker.signal("alpha", 1), "duplicate wakeup")
    original = snapshot(base, "before")
    if base.name == "locked":
        with closing(sqlite3.connect(base / "work/tasks.db")) as blocker:
            blocker.execute("BEGIN EXCLUSIVE")
            try:
                worker.claim()
            except OperationalError as exc:
                require(
                    exc.orig.sqlite_errorcode == sqlite3.SQLITE_BUSY, "unexpected database failure"
                )
                log(base, "unavailable", error="SQLITE_BUSY")
            else:
                raise ValueError("unavailable database accepted")
            finally:
                blocker.rollback()
        require(snapshot(base, "available") == original, "busy side effects")
    admit(base, "claim")
    channel.ticket = worker.claim()
    require(channel.ticket is not None, "missing lease")
    start = time.monotonic()
    worker.dispatch(channel.ticket)
    log(base, "dispatch_complete", seconds=time.monotonic() - start)
    if base.name == "archived":
        crash(base, "archived")
    if base.name == "stale":
        link.send("wait")
        require(link.poll(60) and link.recv() == "late", "late owner not released")
        try:
            worker.commit(channel.ticket)
        except WorkerRejected as exc:
            require("lease" in str(exc), "unrelated stale failure")
            log(base, "late_rejected", generation=worker.epoch)
        else:
            raise ValueError("stale owner committed")
    else:
        worker.commit(channel.ticket)
        require(not worker.signal("alpha", 1) and not worker.tick()["executed"], "duplicate work")
        worker.release()
    worker.engine.dispose()


def restore_calls(base, worker):
    """Re-enter only recorded attempts. The recovery principal has no send authority."""

    def deny(*_):
        raise CallRejected("previous process has no current lease")

    def forbidden(*_):
        log(base, "forbidden_transport")
        raise RuntimeError("cannot send from recovery")

    gate = gate_for(worker, deny, forbidden)
    with worker.engine.connect() as conn:
        frozen = conn.exec_driver_sql(
            "SELECT intent_key,request_metadata FROM aqs_model_call_intent ORDER BY rowid"
        ).all()
    for key, metadata in frozen:
        item = json.loads(metadata)
        item["expires_at"] = datetime.fromisoformat(item["expires_at"])
        item["scopes"] = tuple(tuple(x) for x in item["scopes"])
        req = CallRequest(**item)
        require(
            req.intent_key == key and gate.recorded_result(req) is not None, "missing authority"
        )
        payload = (base / "private" / key).read_bytes()
        result = gate.dispatch(req, payload)
        require(gate.dispatch(req, payload) == result, "duplicate reconciliation")
        if result.state == "UNKNOWN":
            stop_workspace(base / "work")
    require(
        not any(r["action"] == "forbidden_transport" for r in rows(base / "events.jsonl")),
        "recovery attempted transport",
    )


def recover(base):
    with closing(sqlite3.connect((base / "work/tasks.db").as_uri() + "?mode=ro", uri=True)) as db:
        expiry = db.execute("SELECT expires FROM m04_worker_session").fetchone()[0]
    delay = max(0, expiry - time.time() + 0.2)
    require(delay <= LEASE + 1, "lease out of range")
    time.sleep(delay)
    service, projects = prepare(base / "work")
    worker = MissionWorker(service, projects, lease_seconds=LEASE)
    try:
        require(not worker.tick()["executed"], "automatic restart")
        review = snapshot(base, "takeover")
        require(
            review["state"] == ("STOPPED" if base.name == "stop" else "PAUSED"), "review bypassed"
        )
        restore_calls(base, worker)
        if base.name in FULL:
            worker.resume("alpha")
            require(not worker.signal("alpha", 1), "redelivery")
        require(not worker.tick()["executed"], "retry after restart")
        final = snapshot(base, "recovered")
        verify_outcome(base.name, final)
        require(
            not worker.tick()["executed"] and snapshot(base, "repeat") == final, "recovery drift"
        )
        return worker, final
    except BaseException:
        worker.engine.dispose()
        raise


def scenario(base):
    case = base.name
    base.mkdir(mode=0o700)
    (base / "private").mkdir(mode=0o700)
    admit(base, "start")
    ctx = multiprocessing.get_context("spawn")
    supervisor, channel = ctx.Pipe()
    with supervisor, channel, endpoint(base) as address:
        proc = ctx.Process(target=child, args=(base, address, channel))
        proc.start()
        worker = None
        try:
            log(base, "register", worker=proc.pid)
            supervisor.send("registered")
            if case == "stale":
                require(supervisor.poll(110) and supervisor.recv() == "wait", "missing first owner")
            else:
                proc.join(110)
                expected = 0 if case in ("locked", "duplicate") else 74
                require(proc.exitcode == expected, "unexpected child exit")
            cut = snapshot(base, "interrupted")
            before = next(
                x["ledger"] for x in rows(base / "events.jsonl") if x["action"] == "before"
            )
            require(
                not any(
                    before[k] for k in ("sends", "permits", "archives", "acks", "cost", "reserved")
                )
                and before["windows"] == 1,
                "initial state",
            )
            target = {
                "before": [],
                "reserved": ["RESERVED"],
                "sent": ["DISPATCH_INTENT"],
                "volatile": ["DISPATCH_INTENT"],
                "inbox": ["ACKNOWLEDGED"],
                "settled": ["SETTLED"],
                "stop": ["CANCELLED"],
            }
            require(cut["gate"] == target.get(case, ["SETTLED"] * 5), "missed fault point")
            require(cut["acks"] == int(case in ("locked", "duplicate")), "unexpected early ACK")
            require(cut["responses"] == cut["sends"] - int(case == "sent"), "response boundary")
            worker, final = recover(base)
            if case == "stale":
                supervisor.send("late")
                proc.join(20)
                require(proc.exitcode == 0 and snapshot(base, "after_late") == final, "late write")
            for key in (
                "tasks",
                "windows",
                "roles",
                "archive_hashes",
                "sends",
                "experiments",
                "responses",
            ):
                require(cut[key] == final[key], "unexpected repeat " + key)
            require(
                final["roles"] == ({"SETTLED": 5} if case in FULL else {"RESERVED": 1}),
                "role disposition",
            )
            require(final["windows"] == 1 and final["rounds"] == int(case in FULL), "bad wakeup")
            log(base, "verified", worker=proc.pid)
        finally:
            if proc.is_alive():
                proc.terminate()
                proc.join(15)
            log(base, "exit", worker=proc.pid, code=proc.exitcode)
            proc.close()
            if worker:
                worker.release()
                worker.engine.dispose()
    log(base, "closed")
    print(case, final["state"], final["gate"], final["sends"], final["acks"], flush=True)


def main(name, *cases):
    require(
        os.environ.get("AQS_PROFILE") == "LAB_OFFLINE"
        and os.environ.get("LAB_OFFLINE") == "1"
        and not os.environ.get("AQS_V33_LAB_HOST"),
        "offline only",
    )
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,55}", name), "private run ID")
    cases = cases or CASES
    require(len(set(cases)) == len(cases) and set(cases) <= set(CASES), "invalid cases")
    folder = _workspace(ROOT / "artifacts" / "v33" / "T32" / name / "faults")
    folder.mkdir(parents=True, exist_ok=False)
    for case in cases:
        scenario(folder / case)


if __name__ == "__main__":
    main(*sys.argv[1:])
