"""Local owner-only, one-use T18 host. No public endpoint and no operator-defined messages."""

import json
import os
import sys
import traceback
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import URL, create_engine

from poc.budget.ledger import BudgetLedger
from poc.dashboard import model_access as access
from poc.dashboard.workspace_library import Library
from poc.model_gateway.t18_gateway import Gateway
from poc.model_gateway.x02_channel import open_channel
from poc.model_gateway.x02_host import USAGE_BASIS, ProbeTarget
from poc.research import t18_comparison as comparison
from poc.research import t18_history as history
from poc.research import t18_protocol as p
from poc.research.mission_service import MissionService
from poc.research.t18_mission import (
    CALLS,
    CAP,
    FIRST_BOUND,
    ID,
    LIFE,
    PREVIOUS_BOUND,
    PREVIOUS_ID,
    SECOND_BOUND,
    SECOND_ID,
    StockExperiment,
    feedback,
    mission,
    verify_windows,
)
from poc.security.application import SingleServiceControlApplication
from poc.security.approval import BoundApprovalLedger
from poc.security.authz import Principal, Role, ServerAuthorizer
from poc.security.control import SafetyControl
from poc.security.recovery import CheckEvidence, RecoveryCheck, RecoveryEvidence
from scripts import t12_operator as op
from scripts import t18_access, t18_restore

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "artifacts/v33/T18/run-261225-2245"
SECOND = EVIDENCE.parent / "run-261225-2222"
SECOND_RECORD = "4cd69729ce63ee54ce0e18ea585c5e54ad94bb18af5ddd3da49c667175e5958a"
LAST = EVIDENCE.parent / "run-261225-2150"
LAST_RECORD = "118bedb1860ca466e5bf705cc36f74a76442ea2671b76dfc14f118f2ad4c4d2a"
PRIOR = ROOT / "artifacts/v33/T12/real-261225-2142/readback.json"
FILES = (
    "scripts/t18_stock.py",
    "scripts/t18_access.py",
    "scripts/t18_restore.py",
    "scripts/t12_workspace_precheck.py",
    "poc/research/t18_mission.py",
    "poc/research/t18_history.py",
    "poc/research/t18_protocol.py",
    "poc/research/t18_comparison.py",
    "poc/model_gateway/t18_gateway.py",
    "poc/research/mission_service.py",
    "poc/research/strategy_runtime.py",
    "poc/research/strategy_spec_v2.py",
    "poc/research/autonomous_mission.py",
    "poc/research/opportunity_probe.py",
    "poc/model_gateway/call_gate.py",
    "poc/model_gateway/x02_channel.py",
    "poc/model_gateway/x02_host.py",
    "poc/model_gateway/flash_billing.py",
    "poc/dashboard/model_access.py",
    "scripts/t12_operator.py",
)
SERVICE = "t18-stock"
DATA = Path("D:/操盘/_bt/data")


def now():
    return datetime.now(UTC)


def sources():
    return {s: p.digest((ROOT / s).read_bytes()) for s in FILES}


def installed(root, owner):
    with op.ws._reader(
        root / "accounts.sqlite3", {"workspace_account", "workspace_activation"}
    ) as db:
        return op.ws._owner(db) == owner


def prior():
    raw = PRIOR.read_bytes()
    record = json.loads(raw)
    facts = json.loads(record["output"])
    result = facts["result"]
    p.require(
        record["status"] == 0
        and facts["model"] == p.MODEL
        and result["outcome"] == "VALID_ROLE"
        and result["control"] == "STOPPED"
        and result["input_tokens"] > 0
        and result["output_tokens"] > 0,
        "X01",
    )
    return p.digest(raw)


def check_previous(terminal, approval, *, second=False):
    events = terminal["events"]
    p.require(
        terminal["approval"] == approval
        and terminal["state"] == ("INCOMPLETE_NO_OP" if second else "NO_OP")
        and terminal["complete"] is False
        and terminal["control"] == "STOPPED"
        and terminal["audit"] is True
        and [(e["role"], e["attempt"]) for e in events]
        == [("A00", 1), ("A02", 1)] + ([("A02", 2)] if second else [])
        and all(
            e["state"] == "SETTLED"
            and e["round"] == 1
            and type(e["attempt"]) is int
            and e["diagnostic"] == "RECORDED"
            and e["bound_fen"] == 3
            and type(e["estimated_micro_fen"]) is int
            and 0 < e["estimated_micro_fen"] <= e["budget_minor"] * 1000000 <= 3000000
            for e in events
        )
        and sum(e["bound_fen"] for e in events)
        == (SECOND_BOUND - FIRST_BOUND if second else FIRST_BOUND),
        "prior exposure",
    )
    return sum(e["estimated_micro_fen"] for e in events)


def _previous(root, owner, *, second):
    # Neither of these historical records is authorization for new dispatch.
    raw = ((SECOND if second else LAST) / "result.json").read_bytes()
    p.require(p.digest(raw) == (SECOND_RECORD if second else LAST_RECORD), "prior evidence")
    record = json.loads(raw)
    study = SECOND_ID if second else PREVIOUS_ID
    folder = root.parent / study
    op.ws._root(folder)
    plan = op.ui.read_user(folder / "plan.dpapi")
    terminal = op.ui.read_user(folder / "terminal.dpapi")
    ref = record["real"]["approval"]
    cost = check_previous(terminal, ref, second=second)
    if second:
        p.require(
            record["real"]["rounds"][0]["results"]["A02"] == "INVALID_ROLE_JSON"
            and record["state"] == "BLOCKED",
            "not an engineering failure",
        )
    p.require(
        plan["owner"] == p.digest(owner)
        and p.digest(plan) == ref
        and plan["spec"]["mission_id"] == study
        and cost == record["real"]["tokens"]["estimated_micro_fen"]
        and not any(
            (folder / (name + ".dpapi")).exists()
            for name in ("r1-A05", "r1-frozen", "r2-opportunities", "round-2")
        ),
        "prior scope",
    )
    with op.ws._reader(root / "library.sqlite3", {"model_usage", "personal_model_holds"}) as db:
        for event in terminal["events"]:
            usage = db.execute(
                """SELECT u.estimatedMicroFen,h.fen FROM model_usage u JOIN personal_model_holds h
                   ON u.eventId=h.run AND u.ownerId=h.owner WHERE u.ownerId=? AND u.eventId=?
                   AND u.task='T18' AND u.source='CONTROLLED_HOST' AND u.model=? AND u.role=?""",
                (owner, event["intent"][:32], p.MODEL, event["role"]),
            ).fetchone()
            p.require(usage == (event["estimated_micro_fen"], event["bound_fen"]), "prior usage")
    return plan, ref, cost, [e["intent"][:32] for e in terminal["events"]]


def _initial_carry(root, owner):
    first, ref, old, ids = _previous(root, owner, second=False)
    second, ref2, new, ids2 = _previous(root, owner, second=True)
    p.require(
        first["history"] == second["history"]
        and ref != ref2
        and second["carry"]["approval"] == ref
        and second["carry"]["estimated_micro_fen"] == old
        and len(set(ids + ids2)) == 5,
        "prior chain",
    )
    return {
        "approval": ref2,
        "first_approval": ref,
        "estimated_micro_fen": old + new,
        "calls": 5,
        "previous_bound_fen": SECOND_BOUND,
        "new_limit_fen": 500 - SECOND_BOUND,
        "cumulative_limit_fen": 500,
        "history": p.digest(second["history"]),
    }


def previous_run(root, owner, origin):
    old = _initial_carry(root, owner)
    reuse, decisions = t18_restore.recover(root, owner, origin, old, DATA)
    carried = {
        **old,
        "second_approval": old["approval"],
        "approval": reuse["source"],
        "estimated_micro_fen": old["estimated_micro_fen"] + reuse["cost"],
        "calls": old["calls"] + len(reuse["events"]),
        "previous_bound_fen": PREVIOUS_BOUND,
        "new_limit_fen": CAP,
    }
    return carried, reuse, decisions


def review():
    raw = (EVIDENCE / "review.json").read_bytes()
    audit = json.loads(raw)
    p.require(
        audit["status"] == "PASS"
        and audit["sha256"] == sources()
        and audit["reviewer"] != "operator",
        "audit",
    )
    return p.digest(raw)


def budget_state(root, owner, origin, active=None):
    import sqlite3

    with op.ws._reader(
        root / "library.sqlite3", {"personal_model_access", "personal_model_holds", "model_usage"}
    ) as db:
        db.row_factory = sqlite3.Row
        row = access._row(db, owner)
        p.require(
            row["state"] == "INSTALLED" and row["binding"] and row["origin"] == origin, "account"
        )
        balance = access._balance(
            db, owner, row["monthFen"], access._month(), functional=True, active_run=active
        )
        if active:
            hold = db.execute(
                "SELECT fen FROM personal_model_holds WHERE owner=? AND run=? AND month=? AND version=?",
                (owner, active, access._month(), row["version"]),
            ).fetchone()
            p.require(hold and balance["usedFen"] + balance["heldFen"] <= row["monthFen"], "hold")
            balance["active"] = hold[0]
    return row["version"], balance


def build_plan(root, owner, start, peer):
    op._memory()
    meta = op.ws.account_binding(root, owner)
    origin = op.c.origin_digest(meta)
    p.require(installed(root, owner) and meta["model"] == p.MODEL, "binding")
    version, balance = budget_state(root, owner, origin)
    carried, reuse, decisions = previous_run(root, owner, origin)
    with op.ws._reader(root / "library.sqlite3", {"model_usage"}) as db:
        totals = db.execute(
            """SELECT count(*),sum(estimatedMicroFen) FROM model_usage
            WHERE ownerId=? AND task='T18' AND source='CONTROLLED_HOST'""",
            (owner,),
        ).fetchone()
    p.require(totals == (carried["calls"], carried["estimated_micro_fen"]), "unregistered exposure")
    window = replace(
        op.tariff(start), ceiling_fen=CAP, functional=True, deadline=start + timedelta(seconds=LIFE)
    )
    rates = window.rates
    max_fen = (CALLS // 2) * rates.amount(0, p.INPUT, p.OUTPUT)
    p.require(
        window.starts <= now() < window.deadline <= window.tariff_end
        and op.tariff(now()).rates == rates
        and max_fen <= min(CAP, balance["remainingFen"])
        and max_fen + carried["previous_bound_fen"] <= 500,
        "cost",
    )
    service = access.model_service(root, {"id": owner})
    target = ProbeTarget.register_flash(
        service,
        revision=meta["revision"],
        peer=peer,
        source="CONTROLLED_HOST",
        rates=rates,
        basis=USAGE_BASIS,
        verification_tokens=p.OUTPUT,
    )
    p.require(target.model == p.MODEL and target.key_generation and target.timeout <= 30, "target")
    target.verify_config(service)
    data = history.prepare(DATA)
    verify_windows(data["windows"])
    p.require(p.digest(data) == carried["history"], "unchanged unconsumed windows")
    spec = mission(data["pool_size"])
    plan = {
        "schema": "T18.4",
        "reuse": reuse,
        "restored": decisions,
        "syntax": "compact typed expressions or v2 arrays, no inference; compare peer counts locally",
        "carry": carried,
        "comparison": "A02 receives selected id first, then all other anonymous bins in stable order, no raw model text",
        "no_op": "explanation required, incomplete refusal terminates without another request",
        "history": data,
        "spec": spec.to_dict(),
        "prior": prior(),
        "host": sources(),
        "origin": origin,
        "owner": p.digest(owner),
        "account_version": version,
        "peer": peer,
        "start": start.isoformat(),
        "end": window.deadline.isoformat(),
        "price": asdict(rates),
        "max_fen": max_fen,
        "route": "api.deepseek.com",
        "model": p.MODEL,
        "roles": list(p.ROLES),
        "purpose": "anonymous-stock-study",
        "fields": ["id", "trend", "volume", "volatility", "feedback"],
        "attempts": "sealed round 1 decisions, round 2 only for calls, one evaluation per window, one syntax repair per role, never retry dispatch",
        "stop": "two rounds, NO_OP, inert revision, owner stop, budget, deadline, risk or unknown",
        "probes": "fixed 2 directions x prior open/close, round 2 same-window parent comparison",
        "tariff": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
    }
    return plan, service, target, window, balance


class Station:
    data_root = DATA
    market_data = history
    task = "T18"
    mission_id = ID
    service_id = SERVICE
    market_name = "stock"
    cap = CAP
    gateway_type = Gateway

    def _prepare(self, start, peer):
        return build_plan(self.root, self.owner, start, peer)

    def _review(self):
        return review()

    def _sources(self):
        return sources()

    def _history(self):
        return history.prepare(DATA)

    def __init__(self, root, owner, folder, approval):
        self.root, self.owner, self.folder, self.approval = root, owner, folder, approval
        frozen = self.read("plan")
        self.manifest, self.service, self.target, self.window, self.balance = self._prepare(
            datetime.fromisoformat(frozen["start"]), frozen["peer"]
        )
        self.manifest["review"] = self._review()
        p.require(p.digest(frozen) == approval == p.digest(self.manifest), "preregistration")
        self.origin = self.manifest["origin"]
        self.library = Library(root / "library.sqlite3")
        self.scopes = (
            ("global_daily", now().date().isoformat()),
            ("global_monthly", access._month()),
            ("project", self.mission_id),
            ("task", self.task),
        )
        self.gateway = None
        self.claimed = False
        self.authorizer = ServerAuthorizer(self.authenticate)
        self.credential = os.urandom(32).hex()

    def authenticate(self, value):
        if (
            value == self.credential
            and t18_access.can_inspect(self.root, self.owner)
            and installed(self.root, self.owner)
        ):
            return Principal(self.owner, Role.HUMAN_ADMIN, p.digest(self.credential))
        return None

    def save(self, name, obj):
        op.ui.private_write(self.folder / (name + ".dpapi"), obj)

    def read(self, name):
        return op.ui.read_user(self.folder / (name + ".dpapi"))

    def active(self):
        return (
            self.claimed
            and self.window.starts <= now() < self.window.deadline
            and not (self.folder / "STOP").exists()
            and t18_access.can_inspect(self.root, self.owner)
        )

    def check(self):
        op._memory()
        p.require(
            self.active()
            and self.authenticate(self.credential)
            and self.manifest["host"] == self._sources()
            and self.approval == p.digest(self.read("plan"))
            and self.approval == p.digest(self.manifest)
            and access._origin(self.root, self.owner) == self.origin
            and op.tariff(now()).rates == self.window.rates,
            "control",
        )

    def verify_hold(self, event, fen):
        version, funds = budget_state(self.root, self.owner, self.origin, event)
        p.require(version == self.manifest["account_version"] and funds["active"] == fen, "hold")

    def verify_input(self, n, role, rows, category):
        plan = self.manifest["history"]
        expected = self.market_data.candidates(self.data_root, plan, n)
        if role != "A00":
            pick = p.validate("A00", self.read(f"r{n}-A00"), expected)
            chosen = [row for row in expected if row["id"] == pick["selected"]]
            others = [row for row in expected if row["id"] != pick["selected"]]
            expected = chosen + others if role == "A02" else chosen
        if n == 2:
            first = self.read("r1-A05")
            card = self.read("round-1")
            p.require(first["digest"] == card["result"] and card["state"] == "EVALUATED", "prior")
            correct = feedback(first)
        else:
            correct = "FIRST"
        p.require(rows == expected and category == correct, "approved summary")

    def recovery(self, fence):
        self.check()
        snap = self.control.snapshot()
        p.require(
            snap.fencing_token == fence
            and snap.status == "STOPPED"
            and self.control.verify_audit_chain()
            and not self.control.pending_stop_services()
            and self.gateway is None,
            "control health",
        )
        data = self._history()
        p.require(data == self.manifest["history"] and history._CONFIG.initial_units == 0, "data")
        self.target.verify_config(self.service)
        version, balance = budget_state(self.root, self.owner, self.origin)
        p.require(
            version == self.manifest["account_version"]
            and balance["remainingFen"] >= self.manifest["max_fen"]
            and self._review() == self.manifest["review"]
            and prior() == self.manifest["prior"],
            "audit",
        )
        facts = {
            "root_cause": {"initial_stop": snap.reason, "fresh": self.read("claim")},
            "control_health": [snap.status, fence],
            "data_integrity": data["snapshot"],
            "budget_resources": [balance, op._memory()],
            "checkpoint_code": self._sources(),
            "sim_account": data["execution"],
            "authz_sandbox": [self.origin, self.approval],
            "independent_audit": self.manifest["review"],
        }
        self.save("checks", facts)
        t = now()
        return RecoveryEvidence(
            fence,
            tuple(
                CheckEvidence(c, True, p.digest(facts[c.value]), t, t + timedelta(minutes=2))
                for c in RecoveryCheck
            ),
        )

    def _experiment(self):
        runner = MissionService(
            (),
            self.authorizer,
            self.credential,
            "AUTONOMOUS_V2",
            stock_experiment=StockExperiment(self.gateway),
        )
        result = runner.start(mission(self.manifest["history"]["pool_size"]))
        self.save("result", result)
        return {"complete": result["complete"], "state": result["cards"][-1]["state"]}

    def run(self):
        self.save("claim", {"approval": self.approval, "at": now().isoformat()})
        self.claimed = True
        db = self.folder / "authority.sqlite3"
        p.require(not db.exists(), "fresh")
        engine = create_engine(URL.create("sqlite", database=str(db)))
        control = self.control = SafetyControl(engine, services=(self.service_id,))
        control.initialize()
        app = SingleServiceControlApplication(
            control,
            self.authorizer,
            service_id=self.service_id,
            verify_idle=lambda: self.gateway is None or not self.gateway.busy,
            recovery_evidence=self.recovery,
        )
        app.confirm_single_service_stopped(
            self.credential, fencing_token=control.snapshot().fencing_token
        )
        ledger = BudgetLedger(engine)
        ledger.initialize()
        for tier, key in self.scopes:
            ledger.configure(tier, key, self.cap)
        approvals = BoundApprovalLedger(
            engine,
            self.authorizer,
            verify_execution_start=lambda *_: False,
            verify_execution_result=lambda *_: False,
        )
        approvals.initialize()
        report = {"state": "PARTIAL", "approval": self.approval, "complete": False}
        try:
            snap = app.recover_global_run(
                self.credential,
                reason=f"{self.task} owner authorized one {self.market_name} experiment",
                confirmed=True,
            )
            self.gateway = self.gateway_type(self, control, approvals, ledger, snap.fencing_token)
            report.update(self._experiment())
        finally:
            self.claimed = False
            if control.snapshot().status != "STOPPED":
                stop = app.request_emergency_stop(self.credential, reason=self.task + " terminal")
                app.confirm_single_service_stopped(
                    self.credential, fencing_token=stop.fencing_token
                )
            report.update(
                control=control.snapshot().status,
                audit=control.verify_audit_chain(),
                events=self.gateway.events if self.gateway else [],
                diagnostic=self.gateway.diagnostic if self.gateway else "START",
                budgets=[asdict(ledger.usage(t, k)) for t, k in self.scopes],
            )
            self.save("terminal", report)
            engine.dispose()
            print(json.dumps(report), flush=True)
        return report["complete"] and report["control"] == "STOPPED" and report["audit"]


def main():
    root = op._read_home()
    folder = root.parent / ID
    args = sys.argv[1:]
    if args == ["stop"]:
        op.ws._root(folder)
        (folder / "STOP").touch(exist_ok=True)
        return True
    op._memory()
    with t18_access.registered(root) as owner:
        if args[0] in ("plan", "check"):
            plan, _, target, _, balance = build_plan(root, owner, now(), op.handshake.resolve()[0])
            with closing(open_channel(target, target.timeout)) as channel:
                target.verify_channel(channel)
            for n in (1, 2):
                pool = history.candidates(DATA, plan["history"], n)
                comparison.envelope("A00", pool, "FIRST")
                comparison.envelope("A02", pool, "FIRST")
            if args[0] == "plan":
                plan["review"] = review()
                folder.mkdir()
                op.ws._root(folder)
                op.ui.private_write(folder / "plan.dpapi", plan)
            print(
                json.dumps(
                    {
                        "action": args[0],
                        "windows": plan["history"]["windows"],
                        "balance": balance,
                        "max_fen": plan["max_fen"],
                        "carry": plan["carry"],
                        "model": plan["model"],
                        "rates": plan["price"],
                        "start": plan["start"],
                        "end": plan["end"],
                        "approval": p.digest(plan),
                        "free_kib": op._memory(),
                        "calls": 0,
                    }
                )
            )
            return True
        op.ws._root(folder)
        return Station(root, owner, folder, args[1]).run()


if __name__ == "__main__":
    try:
        ok = main()
    except Exception as error:  # noqa: BLE001 - never print private exception text
        print(
            json.dumps(
                {
                    "state": "BLOCKED",
                    "error": type(error).__name__,
                    "where": [
                        [Path(f.filename).name, f.name, f.lineno]
                        for f in traceback.extract_tb(error.__traceback__)[-8:]
                    ],
                }
            )
        )
        ok = False
    raise SystemExit(0 if ok else 1)
