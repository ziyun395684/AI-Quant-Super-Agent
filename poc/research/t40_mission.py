"""Single owner, fixed local history, no blind access, fixed anonymous payloads."""

import json
from dataclasses import replace
from datetime import UTC, datetime

from poc.model_gateway.t18_gateway import Gateway
from poc.research import t18_comparison as comparison
from poc.research import t18_mission as base
from poc.research import t18_protocol as p
from poc.research import t40_history as h
from poc.research.stock_graph import _reject, _result
from poc.research.t35_mission import TASKS, clock, suspend
from poc.research.t40_history import validate
from poc.scheduler.graph_journal import GraphJournal
from poc.security.authz import Action, Role

ID = "t40-futures-261226-0840"
CAP = 60
TASK = {"select": "A00", "hypothesis": "A02", "build": "A04"}
COMMON = (
    "匿名期货日线探索。仅有五个训练日分档，trend是首日前结算到末收盘方向，volume为前后各两日成交变化，"
    "volatility为收盘相对前结算的平均绝对变动水平。禁止猜测身份或虚构差异。各档相同可明确说明同档并按编号破同分。"
    "在另外五日检验，每日收盘相对前结算的变化超过阈值时顺势或反向持有一手，否则空仓。"
    "下个收盘成交，有成本，可换月，末日清仓。基准是同对象零阈值顺势。"
    "feedback是前轮样本外类别，FIRST无，LOSS亏损，NO_FILL无成交，LEAD领先基准，LAG落后，FLAT持平。"
    "有反馈时据此修订并说明依据。研究可以失败。只返回一个严格JSON对象，字段不增不减，文字用4到100字中文。"
)
PROMPTS = {
    "A00": p.PROMPTS["A00"] + comparison.STOP,
    "A02": comparison.COMPARE.replace("七个字段", "四个字段")
    + "style填字符串FOLLOW顺势或FADE反转，mechanism写机制，prediction写相对固定基准的预测，falsifier写证伪标准。",
    "A04": "独立选择执行过滤，不决定方向。只填threshold_bps为0到30的整数（基点），rationale说明阈值依据。"
    + comparison.STOP,
}


def mission():
    spec = base.mission(2)
    return replace(
        spec,
        mission_id=ID,
        market="FUTURES",
        pool_ref="t37-delivery",
        calendar_ref="t37-shfe",
        execution_ref="exchange-next-close",
        evaluation_ref="fixed-follow-and-cash",
        limits=replace(spec.limits, cost_minor=CAP, wall_seconds=1200),
    )


def envelope(role, rows, feedback, repair):
    p.require(role in p.ROLES and len(rows) == (1 if role == "A04" else 2), "role")
    body = json.loads(p.envelope("A00" if role == "A02" else role, rows, feedback, repair))
    p.require(all(r["id"] in h.IDS for r in rows), "unregistered id")
    body["messages"][0]["content"] = (
        COMMON + PROMPTS[role] + ("检查字段和类型，上次结构不合规。" if repair else "")
    )
    raw = p.canon(body)
    p.require(len(raw) <= p.INPUT - 1024, "length")
    return raw


class FuturesGateway(Gateway):
    task = "T40"
    mission_id = ID
    graph = None

    @staticmethod
    def validate_decision(role, decision, pool, *, idea):
        return validate(role, decision, pool)

    def _expected(self):
        n, role, attempt, rows, feedback = self.slot
        p.require(
            self.next < 6
            and (n, role) == (1 + self.next // 3, p.ROLES[self.next % 3])
            and attempt in (1, 2)
            and self.graph is not None
            and "reuse" not in self.manifest,
            "slot",
        )
        self.graph.require_dispatch(ID, now=clock())
        self.station.verify_input(n, role, rows, feedback)
        req, _ = super()._expected()
        raw = envelope(role, rows, feedback, attempt == 2)
        return replace(
            req, stage="futures", purpose="anonymous-futures-study", message_digest=p.digest(raw)
        ), raw


def verify_input(station, n, role, rows, category):
    pool = h.pool(station.tape, n)
    pick = station.read(f"r{n}-A00") if role != "A00" else None
    expected = comparison.inputs(role, pool, pick)
    feedback = "FIRST"
    if n == 2:
        first = station.read("round-1")
        out = station.read("r1-A05")
        p.require(
            first["state"] == "EVALUATED"
            and first["replay"] == "MATCHED"
            and first["result"]
            == out["digest"]
            == p.digest({k: v for k, v in out.items() if k != "digest"})
            and first["approval"] == station.approval
            and first["round"] == 1
            and first["feedback"] == h.feedback(out),
            "first",
        )
        feedback = first["feedback"]
    p.require(p.canon(rows) == p.canon(expected) and category == feedback, "summary")


def audit(g, n, card):
    s = g.station
    frozen = s.read(f"r{n}-frozen")
    out = s.read(f"r{n}-A05")
    p.require(
        p.digest(frozen) == card["protocol"]
        and frozen["approval"] == g.approval
        and frozen["round"] == n
        and frozen["snapshot"] == h.SNAPSHOT
        and frozen["rule"] == h.compile_rule(frozen["decisions"], h.pool(s.tape, n))
        and s.read(f"r{n}-start") == {"protocol": card["protocol"], "trial": 1}
        and out["digest"] == card["result"],
        "custody",
    )
    return h.replay(s.tape, n, frozen["rule"], out)


def run_round(g, n, parent):
    s = g.station
    x = s.tape
    prefix = f"r{n}-"
    rows = h.pool(x, n)
    feedback = parent["feedback"] if parent else "FIRST"
    card = {
        "round": n,
        "approval": g.approval,
        "mission": ID,
        "previous": p.digest(parent) if parent else None,
        "received": feedback,
        "snapshot": h.SNAPSHOT,
        "window": h.windows(x)[n - 1],
        "trial_cap": 1,
        "qualification": "NOT_RUN",
    }
    graph = GraphJournal(s.folder / (prefix + "graph.db"), clock=clock)
    state = graph.register(
        ID,
        mode="CANDIDATE",
        round_no=n,
        now=clock(),
        binding=p.digest(card),
        approval_until=int(s.window.deadline.timestamp()),
    )
    picks = card["decisions"] = {}
    errors = []

    def perform(name, reason):
        if name == "pool":
            p.require(g.manifest["history"] == s.history(x), "scope")
            return _result({"snapshot": h.SNAPSHOT, "window": card["window"]})
        if name == "scan":
            g.save(prefix + "opportunities", {"candidates": rows, "binding": p.digest(card)})
            return _result({"pool": p.digest(rows), "count": len(rows)})
        if name in TASK:
            role = TASK[name]
            inputs = comparison.inputs(role, rows, picks.get("A00"))
            d = picks[role] = g.decide(n, role, inputs, feedback, picks.get("A02"))
            g.check()
            if "stop" in d:
                card.update(
                    state=d.get("failure", d["stop"]), stopped_by=role, reason=d.get("reason")
                )
                return _reject(card["state"], status="NO_OP" if d["stop"] == "NO_OP" else "ERROR")
            if role == "A02":
                card["comparison"] = comparison.profile(inputs, d)
            if role == "A04":
                rule = card["rule"] = h.compile_rule(picks, rows)
                if parent:
                    probe = h.revision(x, parent["rule"], rule)
                    g.save(prefix + "revision", probe)
                    g.check()
                    card["revision"] = probe
                    if not probe["changed"]:
                        card["state"] = "INERT_REVISION"
                        return _reject(card["state"])
                card.update(frozen_at=datetime.now(UTC).isoformat(), calls=g.events_for(n))
                g.save(prefix + "frozen", card)
                card["protocol"] = p.digest(card)
            return _result(
                {"role": role, "decision": p.digest(d), "subject": picks["A00"]["selected"]}
            )
        if name == "split":
            return _result({"window": card["window"], "gap": 2, "trial_cap": 1})
        if name == "evaluate":
            frozen = s.read(prefix + "frozen")
            p.require(p.digest(frozen) == card["protocol"], "seal")
            g.save(prefix + "start", {"protocol": card["protocol"], "trial": 1})
            out = h.evaluate(x, n, frozen["rule"])
            g.check()
            g.save(prefix + "A05", out)
            info = out["test"]["candidate"]
            card.update(
                result=out["digest"],
                feedback=h.feedback(out),
                test={k: v for k, v in info.items() if k != "ledger"},
                fixed_fen=out["test"]["fixed"]["net_fen"],
                excess_fen=out["test"]["excess_fen"],
            )
            return _result({"protocol": card["protocol"], "account": out["digest"]})
        if name == "risk":
            # Negative returns are evidence. They never grant access to a blind set.
            info = card["test"]
            reasons = []
            if not info["fills"]:
                reasons.append("NO_FILL")
            if info["net_fen"] <= 0:
                reasons.append("NONPOSITIVE")
            if card["excess_fen"] <= 0:
                reasons.append("NO_INCREMENT")
            card.update(risk="REJECT" if reasons else "PASS", risk_reasons=reasons)
            g.save(prefix + "risk", {"reasons": reasons, "result": card["result"]})
            return _reject("RISK_OR_SAMPLE") if reasons else _result({"result": card["result"]})
        if name in ("audit", "replay"):
            checked = audit(g, n, card)
            g.check()
            if name == "replay":
                p.require(s.read(prefix + "audit") == checked, "review")
            g.save(prefix + name, checked)
            card[name] = checked["status"]
            return _result(
                {
                    "candidate": card["protocol"],
                    "authority": False,
                    "source": "LAB_NONBLIND",
                    "executor": TASKS[name],
                    "evidence": p.digest(checked),
                }
            )
        if name == "archive":
            card.update(
                calls=g.events_for(n),
                terminal_reason=reason,
                action="STOP" if reason or n == 2 else "NEW_WINDOW_ONLY",
            )
            g.save(prefix + "archive", card)
            return _result({"failure": bool(reason), "archive": p.digest(card)})
        p.require(name == "decide" and not reason, "stage")
        return _result({"decision": card["action"], "registration": False})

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

    for _ in TASKS:
        if state["status"] != "RUNNING":
            break
        if n == 1 and state["current"] == "build":
            graph = suspend(graph, g, ID)
        g.graph = graph
        state = graph.step(ID, now=clock(), handler=handler)
        if errors:
            raise errors[0]
    g.graph = None
    g.save(prefix + "terminal", state)
    p.require(
        state == graph.read(ID)
        and state["current"] is None
        and state["status"] in ("COMPLETED", "FAILED")
        and s.read(prefix + "archive") == card
        and state["outputs"]["archive"]["payload"]["detail"]["archive"] == p.digest(card),
        "terminal",
    )
    if "result" not in card:
        p.require(card.get("state") and state["reason"] == card["state"], "stop")
    else:
        if state["reason"]:
            p.require(
                state["reason"] == "RISK_OR_SAMPLE"
                and card["risk"] == "REJECT"
                and not any(state["nodes"][k]["dispatched"] for k in ("audit", "replay")),
                "failure",
            )
            g.check()
            checked = audit(g, n, card)
            g.check()
            g.save(prefix + "failure-check", checked)
            card.update(replay=checked["status"], review_scope="FAILURE_ONLY")
        else:
            p.require(card["audit"] == card["replay"] == "MATCHED", "audit")
            card["review_scope"] = "NONBLIND"
        card.update(state="EVALUATED")
    return {**card, "graph": p.digest(state)}


def start(g):
    p.require(type(g) is FuturesGateway, "gateway")
    s = g.station
    for action in (
        Action.CREATE_RESEARCH_PROJECT,
        Action.ASSIGN_RESEARCH_TASK,
        Action.APPROVE_AUTHORIZATION,
    ):
        principal = s.authorizer.require(s.credential, action)
        p.require(
            principal.role == Role.HUMAN_ADMIN and principal.subject_id == g.owner, "authority"
        )
    g.check()
    p.require(
        s._history() == g.manifest["history"]
        and mission().to_dict() == g.manifest["history"]["mission"],
        "mission",
    )
    cards = []
    for n in (1, 2):
        g.check()
        card = run_round(g, n, cards[-1] if cards else None)
        g.check()
        g.save(f"round-{n}", card)
        g.check()
        cards.append(card)
        if card["state"] != "EVALUATED":
            break
    return {
        "complete": len(cards) == 2
        and all(
            c["state"] == "EVALUATED" and c["test"]["fills"] > 0 and c["replay"] == "MATCHED"
            for c in cards
        ),
        "cards": cards,
    }
