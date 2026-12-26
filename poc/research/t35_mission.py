"""Short owner-controlled stock mission. Logical audit roles have no admission authority."""

from dataclasses import replace
from datetime import UTC, datetime
from time import perf_counter_ns, sleep, time

from poc.model_gateway.t18_gateway import Gateway
from poc.research import t18_comparison as comparison
from poc.research import t18_mission as old
from poc.research import t18_protocol as p
from poc.research import t35_audit as audit
from poc.research import t35_history as data
from poc.research.stock_graph import _reject, _result
from poc.scheduler.graph_journal import GraphJournal
from poc.scheduler.mission_graph import mission_graph
from poc.security.authz import Role

ID = "t35-stock-261225-2331"
CAP = 60
TASKS = {node.name: node.owner.value for node in mission_graph("CANDIDATE")}


def clock():
    return int(time())


def mission(size):
    spec = old.mission(size)
    return replace(
        spec,
        mission_id=ID,
        pool_ref="t35-pre-t18",
        limits=replace(spec.limits, cost_minor=CAP, wall_seconds=1200),
    )


class EnhancedGateway(Gateway):
    task = "T35"
    mission_id = ID

    def _expected(self):
        n, role, attempt, _rows, _category = self.slot
        p.require(
            self.next < 6
            and (n, role) == (1 + self.next // 3, p.ROLES[self.next % 3])
            and attempt in (1, 2)
            and self.graph is not None,
            "slot",
        )
        self.graph.require_dispatch(ID, now=clock())
        return super()._expected()


def suspend(graph, host, mission_id=ID):
    start = perf_counter_ns()
    before = len(host.events)
    prior = graph.read(mission_id)
    p.require(prior["current"] == "build" and prior["status"] == "RUNNING", "point")
    paused = graph.pause(mission_id, now=clock())
    p.require(
        paused["status"] == "PAUSED" and graph.claim(mission_id, now=clock()) is None, "paused"
    )
    host.save("paused", paused)
    # Reopen the durable checkpoint without a worker lease.
    sleep(1)
    fresh = GraphJournal(graph.path, clock=clock)
    p.require(fresh.read(mission_id) == paused and len(host.events) == before, "checkpoint")
    host.check()
    resumed = fresh.resume(mission_id, now=clock())
    p.require(
        resumed["status"] == "RUNNING"
        and resumed["current"] == prior["current"]
        and resumed["outputs"] == prior["outputs"]
        and resumed["version"] > paused["version"],
        "resume",
    )
    host.save(
        "resumed", {"state": resumed, "elapsed_ns": perf_counter_ns() - start, "requests": before}
    )
    return fresh


def reread(host, serial, context):
    r = host.station.read
    frozen = r(serial + "-frozen")
    out = r(serial + "-A05")
    p.require(
        p.digest(frozen) == context["protocol"] and out["digest"] == context["result"], "custody"
    )
    return frozen, out


def verify_archive(host, serial, context):
    frozen, out = reread(host, serial, context)
    review = audit.audit(frozen, out)
    p.require(review["evidence"] == host.station.read(serial + "-risk"), "review")
    return review


def replay(host, serial, context):
    frozen, out = reread(host, serial, context)
    checked = data.evaluate(
        host.data_root,
        host.manifest["history"],
        frozen["round"],
        frozen["selected"],
        frozen["spec"],
    )
    p.require(checked == out, "replay")
    return {
        "protocol": p.digest(frozen),
        "result": checked["digest"],
        "status": "MATCHED",
        "account": p.digest(checked["equity"]),
        "orders": p.digest(checked["trades"]),
    }


class EnhancedExperiment:
    def __init__(self, host):
        p.require(type(host) is EnhancedGateway, "gateway")
        self.host = host

    def start(self, spec, principal):
        g = self.host
        history = g.manifest["history"]
        old.verify_windows(history["windows"])
        p.require(
            principal.role == Role.HUMAN_ADMIN
            and principal.subject_id == g.owner
            and spec == mission(history["pool_size"])
            and spec.to_dict() == history["mission"],
            "authority",
        )
        g.check()
        cards = []
        for n in (1, 2):
            g.check()
            row = self._round(n, cards[-1] if cards else None)
            g.check()
            g.save("round-" + str(n), row)
            g.check()
            cards.append(row)
            if row["state"] != "EVALUATED":
                break
        return {
            "complete": len(cards) == 2
            and all(
                r["state"] == "EVALUATED" and r["days"] >= 60 and r["fills"] > 0 for r in cards
            ),
            "cards": cards,
        }

    def _round(self, n, parent):
        g = self.host
        s = g.station
        history = g.manifest["history"]
        win = history["windows"][n - 1]
        category = parent["feedback"] if parent else "FIRST"
        prefix = f"r{n}"
        slot = {
            "round": n,
            "approval": g.approval,
            "mission": ID,
            "previous": p.digest(parent) if parent else None,
            "received": category,
            "window": win,
            "snapshot": history["snapshot"],
        }
        graph = GraphJournal(s.folder / (prefix + "-graph.db"), clock=clock)
        state = graph.register(
            ID,
            mode="CANDIDATE",
            round_no=n,
            now=clock(),
            approval_until=int(s.window.deadline.timestamp()),
            binding=p.digest(slot),
        )
        decisions = {}
        context = {**slot, "decisions": decisions}
        pool = []
        errors = []

        def handler(name, inputs, reason):
            try:
                g.check()
                graph.require_dispatch(ID, now=clock())
                result = perform(name, reason)
                g.check()
                graph.require_dispatch(ID, now=clock())
                return result
            except Exception as exc:
                errors.append(exc)
                raise

        def perform(name, reason):
            if name == "pool":
                p.require(history == s._history(), "source")
                return _result({"snapshot": slot["snapshot"], "window": win})
            if name == "scan":
                pool.extend(data.candidates(g.data_root, history, n))
                context["pool"] = p.digest(pool)
                g.save(prefix + "-opportunities", {**slot, "candidates": pool})
                return _result({"pool": context["pool"], "count": len(pool)})
            if name in ("select", "hypothesis", "build"):
                role = {"select": "A00", "hypothesis": "A02", "build": "A04"}[name]
                rows = comparison.inputs(role, pool, decisions.get("A00"))
                d = g.decide(n, role, rows, category, decisions.get("A02"))
                decisions[role] = d
                if d.get("stop"):
                    context.update(
                        state=d.get("failure", d["stop"]),
                        stopped_by=role,
                        stop_reason=d.get("reason"),
                    )
                    return _reject(
                        context["state"], status="NO_OP" if d["stop"] == "NO_OP" else "ERROR"
                    )
                if role == "A00":
                    context["selected"] = d["selected"]
                if role == "A02":
                    context["training_comparison"] = comparison.profile(rows, d)
                if role == "A04":
                    h, spec = p.compile_proposal(decisions["A02"], d)
                    if parent:
                        window, members = data.window(g.data_root, history, n)
                        bars = data.training(members[context["selected"]], window)
                        probe = old.am.revision_probe(
                            parent["spec"],
                            parent["hypothesis"],
                            spec,
                            h,
                            bars,
                            old.am.search_scope(),
                        )
                        g.save(prefix + "-revision", probe)
                        context["revision"] = p.digest(probe)
                        if not probe["changed"]:
                            context["state"] = "INERT_REVISION"
                            return _reject(context["state"])
                    context.update(
                        hypothesis=h,
                        spec=spec,
                        spec_digest=old.compile_strategy_spec(spec).digest,
                        parent_spec=parent["spec_digest"] if parent else None,
                        calls=g.events_for(n),
                        frozen_at=datetime.now(UTC).isoformat(),
                        attempt=prefix + "-oos-1",
                        trial_cap=1,
                    )
                    g.save(prefix + "-frozen", context)
                    context["protocol"] = p.digest(context)
                return _result(
                    {"role": role, "decision": p.digest(d), "subject": context["selected"]}
                )
            if name == "split":
                old.verify_windows(history["windows"])
                return _result({"window": win, "trial_cap": 1, "metrics": "net-vs-hold"})
            if name == "evaluate":
                frozen = s.read(prefix + "-frozen")
                p.require(p.digest(frozen) == context["protocol"], "seal")
                g.save(
                    prefix + "-start",
                    {"protocol": context["protocol"], "attempt": context["attempt"]},
                )
                out = data.evaluate(g.data_root, history, n, context["selected"], frozen["spec"])
                g.save(prefix + "-A05", out)
                context.update(
                    result=out["digest"],
                    feedback=old.feedback(out),
                    days=len(out["equity"]),
                    fills=len(out["trades"]),
                    **{
                        k: out[k]
                        for k in ("cost_fen", "return_bps", "drawdown_bps", "benchmark_bps")
                    },
                )
                return _result({"protocol": context["protocol"], "account": out["digest"]})
            if name == "risk":
                review = audit.reconcile(reread(g, prefix, context)[1])
                g.save(prefix + "-risk", review)
                context["risk"] = review["risk"]
                context["risk_reasons"] = review["reasons"]
                if review["risk"] != "PASS":
                    return _reject("RISK_OR_SAMPLE", evidence=p.digest(review))
                return _result({"evidence": p.digest(review)})
            if name in ("audit", "replay"):
                checked = (
                    verify_archive(g, prefix, context)
                    if name == "audit"
                    else replay(g, prefix, context)
                )
                g.save(prefix + "-" + name, checked)
                context[name] = checked["status"]
                return _result(
                    {
                        "candidate": context["protocol"],
                        "authority": False,
                        "source": "LAB_NONBLIND",
                        "executor": TASKS[name],
                        "evidence": p.digest(checked),
                    }
                )
            if name == "archive":
                context["calls"] = g.events_for(n)
                context["terminal_reason"] = reason
                context["qualification"] = "NOT_RUN"
                context["action"] = "STOP" if reason or n == 2 else "NEW_WINDOW_ONLY"
                g.save(prefix + "-archive", context)
                return _result({"failure": bool(reason), "archive": p.digest(context)})
            p.require(name == "decide" and not reason, "stage")
            return _result({"decision": context["action"], "registration": False})

        for _ in TASKS:
            if state["status"] != "RUNNING":
                break
            if n == 1 and state["current"] == "build":
                graph = suspend(graph, g)
            g.graph = graph
            state = graph.step(ID, now=clock(), handler=handler)
            if errors:
                raise errors[0]
        g.graph = None
        g.save(prefix + "-terminal", state)
        p.require(
            state == graph.read(ID)
            and state["current"] is None
            and state["status"] in ("COMPLETED", "FAILED")
            and s.read(prefix + "-archive") == context
            and state["outputs"]["archive"]["payload"]["detail"]["archive"] == p.digest(context),
            "end",
        )
        if "result" not in context:
            p.require(context.get("state") and state["reason"] == context["state"], "stop")
        elif state["reason"]:
            # This is retrospective failure accounting. Never dispatch disallowed
            # candidate nodes, mark the rejected strategy eligible or publish it.
            p.require(
                state["reason"] == "RISK_OR_SAMPLE"
                and context["risk"] == "REJECT"
                and all(not state["nodes"][k]["dispatched"] for k in ("audit", "replay")),
                "reject",
            )
            g.check()
            checked = verify_archive(g, prefix, context)
            g.check()
            matched = replay(g, prefix, context)
            g.check()
            g.save(prefix + "-failure-check", {"audit": checked, "replay": matched})
            g.check()
            context.update(
                audit=checked["status"], replay=matched["status"], review_scope="FAILURE_ONLY"
            )
        else:
            p.require(context["audit"] == "PASS" and context["replay"] == "MATCHED", "gates")
            context["review_scope"] = "NONBLIND"
        g.check()
        if "result" in context:
            context["state"] = "EVALUATED"
        return {**context, "graph": p.digest(state)}
