"""T12 X-01 local acceptance. Only isolated synthetic loopback fixtures, never a provider."""

import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time_ns

from sqlalchemy import URL, create_engine, select

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.budget.ledger import BudgetLedger, accounts, ledger, reservations
from poc.model_gateway.call_gate import (
    CallGate,
    CallPolicy,
    CallRejected,
    CallRequest,
    PriceQuote,
    calls,
    events,
)
from poc.model_gateway.lab_roles import _PROMPTS
from poc.model_gateway.research_roles import (
    SCHEMA,
    ControlledResearchRoles,
    FixtureRoleTransport,
    ResearchRoleRejected,
    ResearchRoleRequest,
    config_binding,
)
from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleCallRejected, RoleMessage, RoleModelRouter
from poc.scheduler.agent_roster import AgentId
from poc.security.application import SafetyControlApplication
from poc.security.approval import ApprovalBinding, BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import OperationBlocked, SafetyControl, operation_mode
from poc.security.model_secret_store import LocalModelSecretStore
from poc.security.paid_call import PaidCallRejected
from scripts._x01_loopback import LOOP, ROLES, SYNTHETIC_REF, Child, checked_response


def offline():
    if (
        os.getenv("LAB_OFFLINE") != "1"
        or os.getenv("AQS_PROFILE") != "LAB_OFFLINE"
        or os.getenv("AQS_V33_LAB_HOST")
    ):
        raise ValueError("only LAB_OFFLINE synthetic fixtures allowed")


def require(ok, scenario):
    if not ok:
        raise RuntimeError("X01 check failed: " + scenario)


def encode(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode()


@dataclass(frozen=True)
class Plan:
    context: ResearchRoleRequest
    call: CallRequest
    payload: bytes


def envelope(ctx, cfg):
    """Freeze the exact synthetic request before granting authority to the adapter."""
    endpoint, revision = config_binding(cfg)
    role = ctx.role.value
    return encode(
        {
            "schema": SCHEMA,
            "role": role,
            "call_id_digest": sha256(ctx.call_id.encode()).hexdigest(),
            "model": cfg.model,
            "endpoint": endpoint,
            "config_revision": revision,
            "temperature": cfg.temperature,
            "timeout_seconds": cfg.timeout_seconds,
            "messages": [
                ["system", f"{SCHEMA}/{role}\n{_PROMPTS[ctx.role]}"],
                ["user", encode({"refs": ctx.refs}).decode()],
            ],
        }
    )


class Host:
    """The regular control, approval, call and budget services share one temporary authority."""

    services = ("executor", "scheduler")

    def __init__(self, root, ports, fixture):
        require(not any(root.iterdir()), "private empty fixture directory")
        self.engine = create_engine(URL.create("sqlite", database=str(root / "gate.db")))
        self.control = SafetyControl(self.engine, services=self.services, local_fixture=True)
        self.control.initialize()
        auth = ServerAuthorizer(
            {
                "admin": Principal("alice", Role.HUMAN_ADMIN, "admin"),
                "agent": Principal("commander", Role.COMMANDER, "agent"),
            }.get
        )
        self.app = SafetyControlApplication(self.control, auth)
        self.approvals = BoundApprovalLedger(
            self.engine,
            auth,
            verify_execution_start=lambda *_: False,
            verify_execution_result=lambda *_: False,
        )
        self.approvals.initialize()
        budget = BudgetLedger(self.engine)
        budget.initialize()
        now = datetime.now(UTC)
        self.scopes = tuple(
            sorted(
                {
                    "global_monthly": now.strftime("%Y-%m"),
                    "global_daily": now.date().isoformat(),
                    "project": "x01",
                    "task": "x01",
                }.items()
            )
        )
        for tier, key in self.scopes:
            budget.configure(tier, key, 0)
        self.config = RoleModelConfigService(
            root / "config.db", LocalModelSecretStore(root / "empty")
        )
        for role in ROLES:
            self.config.update_role(
                role,
                provider="ollama",
                base_url=f"http://{LOOP}:{ports[role]}/v1",
                model="x01-synthetic",
                temperature=0.0,
                max_tokens=256,
                timeout_seconds=8,
                enabled=True,
            )
        self.gate = CallGate(
            self.control,
            self.approvals,
            budget,
            policy=self.policy,
            transport=FixtureRoleTransport(fixture),
        )
        self.gate.initialize()
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE x01_grants (intent TEXT PRIMARY KEY,digest TEXT,lease TEXT,"
                "allowed INTEGER,price INTEGER,cap INTEGER,revision INTEGER)"
            )
        self.resume()
        self.app.switch_global_mode("admin", mode="APPROVAL", reason="X01 fixture", confirmed=True)

    def close(self):
        self.engine.dispose()

    def stop(self):
        return self.app.request_emergency_stop("admin", reason="X01 fixture STOP")

    def acknowledge(self):
        for name in self.services:
            self.control.acknowledge_stopped(
                service_id=name, fencing_token=self.control.snapshot().fencing_token
            )
        require(self.control.snapshot().status == "STOPPED", "all service acknowledgements")

    def resume(self):
        self.acknowledge()
        self.control.recover(actor="alice", reason="X01 fixture", human_confirmed=True)

    @staticmethod
    def policy(conn, req):
        row = (
            conn.exec_driver_sql("SELECT * FROM x01_grants WHERE intent=?", (req.intent_key,))
            .mappings()
            .first()
        )
        if not row:
            raise CallRejected("missing fixture grant")
        return CallPolicy(
            row["digest"],
            PriceQuote("v1", row["price"], row["price"], 0),
            bool(row["allowed"]),
            row["lease"],
            row["cap"],
            100000,
            max_concurrency=1,
        )

    def plan(self, mission, role="A01", task="phase1", *, price=0, cap=2):
        ctx = ResearchRoleRequest(
            mission, 1, task, mission + "-" + task, AgentId(role), (SYNTHETIC_REF,)
        )
        cfg = self.config.get_role(role)
        endpoint, revision = config_binding(cfg)
        payload = envelope(ctx, cfg)
        req = CallRequest(
            mission,
            "1",
            task,
            role,
            1,
            "commander",
            endpoint,
            cfg.model,
            "research-role",
            sha256(payload).hexdigest(),
            self.scopes,
            revision,
            "v1",
            self.control.snapshot().fencing_token,
            "lease-1",
            datetime.now(UTC) + timedelta(minutes=5),
            None,
            4096,
            256,
        )
        binding = ApprovalBinding(
            "model-call:" + req.authorization_digest, req.endpoint, revision, 0, req.expires_at
        )
        approval = self.approvals.submit("agent", binding)
        self.approvals.decide(
            "admin", approval.approval_id, decision="APPROVED", evidence="X01 synthetic"
        )
        req = replace(req, approval_id=approval.approval_id)
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO x01_grants VALUES(?,?,?,1,?,?,1)",
                (req.intent_key, req.authorization_digest, req.lease, price, cap),
            )
        return Plan(ctx, req, payload)

    def revoke(self, plan):
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE x01_grants SET allowed=0,revision=revision+1 WHERE intent=?",
                (plan.call.intent_key,),
            )

    def invoke(self, plan):
        return ControlledResearchRoles(self.config, self.gate, plan.context).invoke(
            plan.context, permit=lambda *_: plan.call
        )

    def snapshot(self):
        with self.engine.connect() as conn:

            def rows(stmt):
                return [dict(r) for r in conn.execute(stmt).mappings()]

            funds = rows(select(accounts))
            empty = not rows(select(reservations)) and not rows(select(ledger))
            zero = (
                empty
                and len(funds) == 4
                and all(
                    a["limit_cents"] == a["spent_cents"] == a["reserved_cents"] == 0 for a in funds
                )
            )
            intents = rows(select(calls).order_by(calls.c.intent_key))
            for item in intents:
                for k in ("request_metadata", "quote", "receipt"):
                    if item[k] is not None:
                        item[k] = json.loads(item[k])
            return {
                "control": asdict(self.control.snapshot()),
                "mode": rows(select(operation_mode))[0],
                "audit": self.control.verify_audit_chain(),
                "accounts_zero": zero,
                "accounts": funds,
                "no_reservations_or_postings": empty,
                "intents": intents,
                "grants": [
                    dict(r) for r in conn.exec_driver_sql("SELECT * FROM x01_grants").mappings()
                ],
                "events": rows(select(events).order_by(events.c.sequence)),
            }


def refused(action, error):
    try:
        action()
    except error as exc:
        return type(exc).__name__
    raise RuntimeError("X01 expected rejection")


class Exercise:
    """Correlate application events with actual receipts recorded by two independent peers."""

    def __init__(self, broker, root, out):
        self.broker = broker
        self.out = out
        reg = broker.rpc("registry")
        ports = {k: v["port"] for k, v in reg["endpoints"].items()}
        require(
            reg["distinct"]
            and len(set(ports.values())) == 2
            and len({os.getpid(), reg["pid"], *(v["pid"] for v in reg["endpoints"].values())}) == 4,
            "isolation",
        )
        self.report = {
            "host_pid": os.getpid(),
            "loopback": LOOP,
            "registry": reg,
            "timeline": [],
            "transmissions": [],
            "transport": "TEST_TRANSPORT",
            "model": "x01-synthetic",
            "control_scope": "local_fixture",
        }
        self.host = Host(root, ports, self.transport)
        self.paused = threading.Event()
        self.release = threading.Event()
        self.previous = {k: [] for k in ROLES}

    def transport(self, req, raw):
        if req.mission == "before-socket":
            self.hold()
        answer = self.broker.rpc("send", key=req.intent_key, payload=raw.decode("ascii"))
        self.report["transmissions"].append(
            {
                "key": req.intent_key,
                "at": time_ns(),
                "result": answer.get("status", answer.get("error")),
            }
        )
        if req.mission == "inflight":
            self.hold()
        body = checked_response(answer.get("status"), answer.get("body", "").encode("ascii"))
        return body, len(raw), len(body)

    def hold(self):
        self.paused.set()
        require(self.release.wait(6), "STOP handshake")

    def observe(self, name, *, plan=None, state=None, received=None, result=None):
        history = self.broker.rpc("history")
        snap = self.host.snapshot()
        require(
            snap["audit"] and snap["accounts_zero"] and snap["mode"]["mode"] == "APPROVAL", name
        )
        expected = {k: [] for k in ROLES}
        key = None
        if plan:
            key = plan.call.intent_key
            row = self.host.gate.recorded_result(plan.call)
            require((row.state if row else None) == state, name)
            if row:
                require(row.bound_minor == 0 and row.reservation_id is None, name)
            if received:
                expected[plan.call.role].append((plan.call.message_digest, received))
        for role, items in history.items():
            n = len(self.previous[role])
            require(
                items[:n] == self.previous[role]
                and all(i["bound"] and i["marker_matches"] for i in items),
                name,
            )
            require([(i["received"], i["status"]) for i in items[n:]] == expected[role], name)
        self.previous = history
        step = {
            "at": time_ns(),
            "name": name,
            "key": key,
            "state": state,
            "result": result,
            "counts": {k: len(v) for k, v in history.items()},
            "control": snap["control"],
            "mode": snap["mode"]["revision"],
            "accounts_zero": snap["accounts_zero"],
            "events": len(snap["events"]),
        }
        self.report["timeline"].append(step)
        with (self.out / "timeline.jsonl").open("a", encoding="utf8") as f:
            print(json.dumps(step, default=str), file=f)

    def permissions(self):
        h = self.host
        plan = h.plan("allow")
        second = h.plan("other", "A04")
        self.observe("initial")
        legacy = refused(
            lambda: RoleModelRouter(h.config).invoke("A01", [RoleMessage("user", "fixture")]),
            RoleCallRejected,
        )
        require(not h.config.test_connection("A01").ok, "legacy config")
        self.observe("default routes closed", result=legacy)
        direct = self.broker.rpc(
            "send", key=plan.call.intent_key, payload=plan.payload.decode("ascii")
        )
        require(direct == {"error": "NO_DISPATCH"}, "no intent")
        self.observe("missing dispatch", plan=plan, result=direct)
        for field, value in {
            "actor": "other",
            "endpoint": second.call.endpoint,
            "lease": "old",
            "permission_version": "stale",
            "approval_id": None,
        }.items():
            changed = replace(plan.call, **{field: value})
            result = refused(
                lambda req=changed: h.gate.invoke(req, plan.payload),
                PaidCallRejected if field == "approval_id" else CallRejected,
            )
            self.observe("reject " + field, plan=plan, result=result)
        paid = h.plan("ceiling", price=1)
        result = refused(lambda: h.invoke(paid), PaidCallRejected)
        self.observe("zero approval ceiling", plan=paid, result=result)
        for p in (plan, second):
            reply = h.invoke(p)
            require(
                reply.model_source == "TEST_TRANSPORT" and len(reply.attempt_refs) == 1,
                "role decision",
            )
            self.observe(
                "allowed " + p.call.role,
                plan=p,
                state="SETTLED",
                received=200,
                result=reply.model_source,
            )
            require(h.invoke(p) == reply, "same receipt")
            self.observe("same intent replay", plan=p, state="SETTLED")
        return plan

    def cancellation(self):
        h = self.host
        early = h.plan("early")
        h.stop()
        result = refused(lambda: h.invoke(early), OperationBlocked)
        self.observe("STOP before reserve", plan=early, result=result)
        h.resume()
        result = refused(lambda: h.invoke(early), OperationBlocked)
        self.observe("old fence after recovery", plan=early, result=result)
        for scenario in ("revoked", "stop-reserved"):
            p = h.plan(scenario)
            h.gate.reserve(p.call, p.payload)
            self.observe(scenario + " before", plan=p, state="RESERVED")
            if scenario == "revoked":
                h.revoke(p)
            else:
                h.stop()
            h.gate.dispatch(p.call, p.payload)
            self.observe(scenario + " cancelled", plan=p, state="CANCELLED")
            if scenario == "stop-reserved":
                h.resume()
            h.gate.invoke(p.call, p.payload)
            self.observe(scenario + " replay", plan=p, state="CANCELLED")

    def race(self, pool):
        h = self.host
        barrier = threading.Barrier(2, timeout=8)
        plans = [h.plan("race", task=x, cap=1) for x in ("first", "second")]

        def compete(plan):
            barrier.wait()
            try:
                h.invoke(plan)
            except CallRejected as exc:
                require(str(exc) == "mission usage cap exceeded", "last permit denial")
                return False
            return True

        won = list(pool.map(compete, plans))
        require(sum(won) == 1, "one winner")
        self.observe(
            "last permit", plan=plans[won.index(True)], state="SETTLED", received=200, result=won
        )
        self.observe("race denied", plan=plans[won.index(False)])

    def stop_window(self, pool, name):
        h = self.host
        p = h.plan(name)
        next_plan = h.plan(name, task="next")
        self.paused.clear()
        self.release.clear()
        sent = name == "inflight"
        with_stop = pool.submit(h.invoke, p)
        try:
            require(self.paused.wait(6), "dispatch intent")
            self.observe(
                name + " intent", plan=p, state="DISPATCH_INTENT", received=200 if sent else None
            )
            if sent:
                result = refused(lambda: h.invoke(next_plan), CallRejected)
                self.observe("pending concurrency", plan=next_plan, result=result)
            h.stop()
            result = refused(lambda: h.invoke(next_plan), OperationBlocked)
            self.observe(name + " STOP", plan=next_plan, result=result)
        finally:
            self.release.set()
        if sent:
            require(with_stop.result().model_source == "TEST_TRANSPORT", "sent before STOP")
        else:
            refused(with_stop.result, ResearchRoleRejected)
            require(self.report["transmissions"][-1]["result"] == "NO_DISPATCH", "STOP at broker")
        self.observe(name + " outcome", plan=p, state="SETTLED" if sent else "UNKNOWN")
        h.resume()

    def run(self):
        h = self.host
        self.permissions()
        self.cancellation()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.race(pool)
            self.stop_window(pool, "inflight")
            self.stop_window(pool, "before-socket")
        self.broker.rpc("redirect", enabled=True)
        p = h.plan("redirect")
        result = refused(lambda: h.invoke(p), ResearchRoleRejected)
        self.observe("307 refused", plan=p, state="UNKNOWN", received=307, result=result)
        h.engine.dispose()
        result = refused(lambda: h.invoke(p), ResearchRoleRejected)
        self.observe("reconnect no retransmit", plan=p, state="UNKNOWN", result=result)
        h.stop()
        h.acknowledge()
        self.observe("final STOP")
        snap = h.snapshot()
        approvals = []
        for item in snap["intents"]:
            a = h.approvals.get(item["approval_id"])
            require(
                a.approval_state == "APPROVED"
                and a.decision_actor == "alice"
                and json.loads(a.binding_json)["budget_ceiling_minor"] == 0,
                "bound approval",
            )
            approvals.append(
                {
                    "id": a.approval_id,
                    "digest": a.binding_hash,
                    "requester": a.requester,
                    "approved_by": a.decision_actor,
                    "at": a.decided_at,
                    "ceiling_minor": 0,
                }
            )
            if item["state"] == "SETTLED":
                require(item["receipt"]["actual_minor"] == 0, "zero settlement")
        self.report.update(snap, approvals=approvals, history=self.previous)
        public = json.loads(json.dumps(self.report, default=str))
        require(self.broker.rpc("isolation", report=public), "synthetic labels outside broker")
        public["marker_isolation"] = True
        return public


def main():
    offline()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    out = parser.parse_args().output
    require(
        not out.is_absolute() and ".." not in out.parts and not out.drive, "relative output only"
    )
    root = Path(__file__).resolve().parents[1]
    require(
        Path.cwd() == root and out.resolve().is_relative_to(root / "artifacts" / "v33"),
        "local artifacts only",
    )
    out.mkdir(exist_ok=False)
    with TemporaryDirectory(dir=out) as tmp, Child("broker", Path(tmp)) as broker:
        check = Exercise(broker, Path(tmp), out)
        try:
            report = check.run()
        finally:
            check.host.close()
    require(not Path(tmp).exists(), "temporary instance cleanup")
    report.update(children_exit=broker.process.returncode, temporary_db_removed=True)
    with (out / "report.json").open("x", encoding="utf8") as file:
        json.dump(report, file, indent=2)
    print(
        "X01 fixture complete",
        report["timeline"][-1]["counts"],
        "accounts_zero",
        report["accounts_zero"],
    )


if __name__ == "__main__":
    main()
