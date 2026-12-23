"""Market-specific host checks and bounded T23 dispatch for offline delivery research."""

import os
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, time
from pathlib import Path
from time import time as clock

from poc.audit.futures_account import digest, same
from poc.backtest.futures_experiment import FuturesTrialLedger, _prepare
from poc.data.futures_panel import FuturesPanel
from poc.data.local_daily import SHANGHAI
from poc.research.futures_evidence import EvidenceGraph
from poc.research.mission_service import _TABLE, MissionServiceError, _ModeBoundControl
from poc.scheduler.graph_journal import GraphJournal
from poc.scheduler.mission_graph import mission_graph

_ROUTE = mission_graph("CANDIDATE")


@dataclass(frozen=True, slots=True)
class FuturesHost:
    product: str
    panels: tuple[FuturesPanel, ...]
    approved: tuple[str, ...]

    @classmethod
    def freeze(cls, product, panels):
        return cls(product, panels, tuple(digest(asdict(p)) for p in panels))

    @property
    def identity(self):
        return digest(["LAB_DELIVERY_MISSION_V1", self.product, self.approved])

    def validate(self, scope, spec):
        if (
            os.getenv("LAB_OFFLINE", "1") != "1"
            or os.getenv("AQS_PROFILE", "LAB_OFFLINE") != "LAB_OFFLINE"
            or spec.market != "FUTURES"
            or not re.fullmatch(r"SYN_[A-Z]+", self.product)
            or scope.symbols != (self.product,)
            or type(self.panels) is not tuple
            or scope.store is not None
            or scope.snapshot_path is not None
            or scope.mock is not None
            or scope.v2_mock is not None
            or scope.v2_role_configs is not None
            or scope.v2_permit is not None
            or scope.memory_database
            or scope.reviewed_memory
            or scope.graph
            or scope.evaluation_config
            or scope.explore
            or scope.v2_call_gate
            or not scope.calendar
            or any(t.utcoffset() is None or t > datetime.now(UTC) for t in scope.calendar)
        ):
            raise MissionServiceError("isolated offline synthetic futures scope required")
        if self.panels and len(self.panels) != spec.limits.rounds:
            raise MissionServiceError("missing development window")
        if self != FuturesHost.freeze(self.product, self.panels):
            raise MissionServiceError("unapproved delivery version")
        sessions = []
        terms = {}
        for panel in self.panels:
            market = _prepare(panel)
            if (
                market.root != self.product
                or len(market.dates) != 19
                or (sessions and market.dates[0] <= sessions[-1].date())
            ):
                raise MissionServiceError("invalid delivery history or overlapping windows")
            for d in panel.deliveries:
                if terms.setdefault(d.spec.contract, d) != d:
                    raise MissionServiceError("delivery specification changed")
            sessions.extend(datetime.combine(d, time(15), SHANGHAI) for d in market.dates)
        if sessions and tuple(sessions) != scope.calendar:
            raise MissionServiceError("unregistered sessions")

    def provision(self, scope, spec):
        self.validate(scope, spec)
        root = scope.root
        if (
            not root
            or not root.is_dir()
            or root.absolute() != root.resolve()
            or not scope.journal
            or not scope.control
            or scope.journal.engine is not scope.control.engine
            or scope.journal.engine.dialect.name != "sqlite"
            or Path(scope.journal.engine.url.database or "") != root / "tasks.db"
            or not (root / "tasks.db").is_file()
        ):
            raise MissionServiceError("unregistered delivery control domain")
        for p in [root / "tasks.db", *root.glob("futures-*.db")]:
            if p.is_symlink() or not p.is_file() or p.stat().st_nlink != 1:
                raise MissionServiceError("untrusted delivery database")
        if any(root.glob("futures-*.db")):
            # A matching Mission name or an approved panel does not establish
            # ownership of artifacts brought in before the control binding.
            with closing(
                sqlite3.connect((root / "tasks.db").as_uri() + "?mode=ro", uri=True)
            ) as db:
                if not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_TABLE,)
                ).fetchone() or db.execute(
                    f"SELECT digest,scope FROM {_TABLE} WHERE mission=?", (spec.mission_id,)
                ).fetchall() != [(spec.digest, scope.identity)]:
                    raise MissionServiceError("unbound delivery artifacts")
        path = root / "futures-trials.db"
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                if not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='trial_protocols'"
                ).fetchone():
                    raise MissionServiceError("not a futures ledger")
                protocols = FuturesTrialLedger._protocols(db)
                if not protocols or any(
                    m != spec.mission_id or body["data_digest"] not in self.approved
                    for m, body in protocols.values()
                ):
                    raise MissionServiceError("foreign or empty ledger")
                windows = set()
                for key, (_, manifest) in protocols.items():
                    number = self.approved.index(manifest["data_digest"]) + 1
                    graph = root / f"futures-graph-{number}.db"
                    if number in windows or not graph.is_file():
                        raise MissionServiceError("unregistered delivery window")
                    windows.add(number)
                    state = EvidenceGraph(graph).read(spec.mission_id)
                    receipt = state["outputs"].get("build")
                    if (
                        state["round_no"] != number
                        or not state["nodes"]["build"]["dispatched"]
                        or (receipt and receipt["payload"]["detail"]["protocol_id"] != key)
                    ):
                        raise MissionServiceError("unbound delivery registration")

    def plan(self, service, spec, offset):
        limits = spec.limits
        if (
            service._pipeline != "LAB_V1"
            or service._worker_guard is not None
            or offset
            or spec.mode != "AUTONOMOUS"
            or spec.model_source != "MOCK"
            or spec.data_kind != "SYNTHETIC"
            or spec.allow_blind
            or spec.allow_real_transport
            or spec.allow_live_orders
            or len(spec.mission_id) > 48
            or limits.cost_minor != 0
            or limits.concurrency != 1
            or limits.rounds > 2
            or limits.candidate_count < 2
            or limits.strategy_trials_per_round < 2
            or limits.max_compute_runs < 5 * limits.rounds
            or limits.wall_seconds < 60 * limits.rounds
        ):
            return service._output(spec, "BLOCKED", "UNSUPPORTED_DELIVERY_SCOPE_OR_LIMITS")
        result = service._output(spec, "PLANNED")
        result.update(
            market="FUTURES",
            plan={
                "product": self.product,
                "windows": len(self.panels),
                "compute_runs_upper": 5 * len(self.panels),
                "trial_limit": 2 * len(self.panels),
                "model_calls": 0,
                "cost_minor": 0,
                "source": "SYNTHETIC",
            },
        )
        return result


def _regime(host, number):
    # The delivery date changes. Product and actual per-lot trading terms must agree.
    spec = asdict(host.panels[number - 1].deliveries[-1].spec)
    spec.pop("contract")
    return digest([host.product, "DELIVERY_NEXT_CLOSE_1D", spec])


def _incomparable(host, rounds):
    # Only a requested transfer requires comparable per-lot economics.
    # The first archive and its original decision remain immutable.
    return (
        len(rounds) == 1
        and rounds[0]["decision"] == "CHANGE_HYPOTHESIS"
        and rounds[0]["memory"] is not None
        and _regime(host, 1) != _regime(host, 2)
    )


def _index(spec, scope, number, archive):
    host = scope.futures
    facts = {
        "market": "FUTURES",
        "mission": spec.mission_id,
        "round": number,
        "product": host.product,
        "regime": _regime(host, number),
        "license": "LAB_OFFLINE_OWN_PREVIOUS",
        "scope": scope.identity,
        "spec": spec.digest,
        "producer": "A09",
        "end": host.panels[number - 1].calendar[-1].day.isoformat(),
        "archive": archive,
    }
    return {**facts, "ref": digest(facts)}


def read_lesson(index, spec, scope, number, load):
    """Do not fetch even the prior failure body until the index is authorized."""
    host = scope.futures
    if (
        type(index) is not dict
        or number != 2
        or spec.market != "FUTURES"
        or spec.memory_mode != "VALIDATED_PLUS_OWN_PREVIOUS"
        or spec.data_kind != "SYNTHETIC"
        or host is None
        or len(host.panels) != 2
        or type(index.get("archive")) is not str
        or not re.fullmatch(r"[a-f0-9]{64}", index["archive"])
        or digest(index) != digest(_index(spec, scope, number - 1, index["archive"]))
        or index["regime"] != _regime(host, number)
        or index["end"] >= host.panels[number - 1].calendar[0].day.isoformat()
    ):
        raise MissionServiceError("unauthorized or incomparable experience")
    path = scope.root / "futures-graph-1.db"
    if not path.is_file():
        raise MissionServiceError("missing source for experience")
    record = EvidenceGraph(path).read(spec.mission_id)["outputs"]["archive"]
    if record["digest"] != index["archive"] or record["payload"]["status"] != "PASS":
        raise MissionServiceError("unbound experience")
    entry = load()
    same(entry["archive"], record["payload"]["detail"])
    if (
        entry["digest"] != index["archive"]
        or entry["archive"]["reason"] != "ROLL_COST_EROSION"
        or entry["archive"]["decision"] != "CHANGE_HYPOTHESIS"
        or entry["archive"]["mission"] != spec.mission_id
        or entry["archive"]["market"] != "FUTURES"
        or entry["archive"]["round_no"] != number - 1
        or not entry["archive"]["failure"]
    ):
        raise MissionServiceError("wrong failure evidence")
    return {"ref": index["ref"], "reason": entry["archive"]["reason"]}


def _now():
    return int(clock())


def _round(spec, scope, number, prior, *, reading):
    from poc.research.futures_round import DeliveryRound

    lesson = None
    if prior and prior["memory"]:
        lesson = read_lesson(prior["memory"], spec, scope, number, lambda: prior["entry"])
    return DeliveryRound(
        spec, scope, number, prior["archive_digest"] if prior else None, lesson, reading=reading
    )


def _interrupted(state):
    return next(
        (
            k
            for k, task in state["nodes"].items()
            if task["state"] == "failed"
            and task["dispatched"]
            and (k not in state["outputs"] or state["outputs"][k]["payload"]["status"] == "ERROR")
        ),
        None,
    )


def _restore(run, state, graph):
    if (
        state["binding"] != run.binding
        or state["round_no"] != run.number
        or state["mode"] != "CANDIDATE"
    ):
        raise MissionServiceError("unbound delivery graph")
    reason = None
    interrupted = _interrupted(state)
    for node in _ROUTE:
        key = node.name
        task = state["nodes"][key]
        if task["owner"] != node.owner.value or task["attempt"] > task["max_attempts"]:
            raise MissionServiceError("invalid delivery role or attempt")
        if key not in state["outputs"]:
            if task["state"] == "succeeded":
                raise MissionServiceError("missing delivery handoff")
            continue
        observed = state["outputs"][key]["payload"]
        if key == "archive":
            if reason and reason != state["reason"]:
                raise MissionServiceError("conflicting delivery failure")
            if interrupted == "archive":
                # T23 itself signs the emergency custody receipt, never run A09 twice.
                copy = {**state, "outputs": dict(state["outputs"])}
                graph._recover_archive(copy)
                same(state["outputs"][key], copy["outputs"][key])
                run.details[key] = observed["detail"]
                continue
            if interrupted != "decide":
                reason = state["reason"]
                if interrupted:
                    run.incident = run.interruption(interrupted)
        expected = run.payload(key, reason)
        same(observed, expected)
        run.details[key] = observed["detail"]
        if observed["status"] != "PASS":
            reason = observed["detail"]["reason"]
    # A09 may have committed while the final decision is still pending.
    if state["current"] not in (None, "decide"):
        return None
    expected_states = ("RUNNING",) if state["current"] == "decide" else ("COMPLETED", "FAILED")
    if "archive" not in run.details or state["status"] not in expected_states:
        raise MissionServiceError("unconfirmed terminal custody")
    archive = run.details["archive"]
    ref = state["outputs"]["archive"]["digest"]
    index = (
        _index(run.spec, run.scope, run.number, ref)
        if not interrupted and reason == "ROLL_COST_EROSION"
        else None
    )
    incident = run.interruption(interrupted) if interrupted else None
    return {
        "round_no": run.number,
        "status": state["status"],
        "reason": state["reason"],
        "previous_archive": run.previous,
        "archive_digest": ref,
        "entry": {"digest": ref, "archive": archive},
        "nodes": state["nodes"],
        "handoffs": {k: v["digest"] for k, v in state["outputs"].items()},
        "window": run.details.get("split"),
        "hypothesis": run.details.get("hypothesis"),
        "evaluation": run.details.get("evaluate"),
        "risk": run.details.get("risk"),
        "audit": run.details.get("audit"),
        "replay": run.details.get("replay"),
        "decision": "STOP" if interrupted else archive["decision"],
        "interruption": incident,
        "memory": index,
    }


def _walk(spec, scope, row, *, create=False):
    rounds = []
    count = 0
    for n in range(1, spec.limits.rounds + 1):
        path = scope.root / f"futures-graph-{n}.db"
        if not path.exists():
            if row.ticks > count:
                raise MissionServiceError("missing delivery graph")
            if not create:
                break
        run = _round(spec, scope, n, rounds[-1] if rounds else None, reading=not create)
        if create:
            graph = GraphJournal(path, clock=_now)
            state = graph.register(
                spec.mission_id,
                mode="CANDIDATE",
                round_no=n,
                now=_now(),
                approval_until=int(row.started + spec.limits.wall_seconds),
                binding=run.binding,
            )
        else:
            graph = EvidenceGraph(path)
            state = graph.read(spec.mission_id)
        count += len(state["outputs"])
        complete = _restore(run, state, graph)
        if state["current"] is not None:
            if complete and not create:
                rounds.append(complete)
            if row.ticks > count:
                raise MissionServiceError("lost delivery progress")
            return rounds, (run, graph, state, count)
        rounds.append(complete)
        if complete["decision"] == "STOP" or _incomparable(scope.futures, rounds):
            break
    if row.ticks > count:
        raise MissionServiceError("lost delivery custody")
    return rounds, None


def _step(graph, state, run):
    mission = run.spec.mission_id
    node = state["nodes"][state["current"]]
    if node["state"] in ("running", "paused"):
        # A crash occurred after a claim or dispatch. The T23 journal routes
        # already dispatched work to failure custody without resending it.
        if node["state"] == "running":
            graph.pause(mission, now=_now())
        state = graph.resume(mission, now=_now())
        if not state["current"]:
            return state

    def deliver(name, inputs, reason):
        graph.require_dispatch(mission, now=_now())
        if name == "archive" and (failed := _interrupted(state)):
            run.incident = run.interruption(failed)
        return run.payload(name, reason, write=True)

    return graph.step(mission, now=_now(), handler=deliver)


def advance(service, spec, scope, row, *, single=False):
    service._provision(scope, spec)
    engine = scope.journal.engine
    for _ in range(1 if single else len(_ROUTE) * spec.limits.rounds):
        # Serialize a single bounded local node against pause and independent
        # control. T23 persists dispatch before any effect in another store.
        with engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            current = service._row(conn, spec.mission_id)
            service._assert_dispatch_owner(current)
            service._match(current, spec, scope)
            if current.paused or current.busy or current.reason or current.started != row.started:
                raise MissionServiceError("delivery mission unavailable")
            guard = _ModeBoundControl(
                scope.control,
                row.mode_revision,
                started=row.started,
                wall_seconds=spec.limits.wall_seconds,
            )
            guard.assert_allowed(conn, row.fence)
            _, pending = _walk(spec, scope, current, create=True)
            if not pending:
                return
            run, graph, state, count = pending
            updated = _step(graph, state, run)
            guard.assert_allowed(conn, row.fence)
            delivered = len(updated["outputs"]) - len(state["outputs"])
            if delivered:
                changed = conn.exec_driver_sql(
                    f"UPDATE {_TABLE} SET ticks=? WHERE mission=?",
                    (count + delivered, spec.mission_id),
                )
                if changed.rowcount != 1:
                    raise MissionServiceError("delivery checkpoint missing")


def report(service, spec, scope, row):
    from poc.research import mission_service

    service._provision(scope, spec)
    with scope.journal.engine.connect() as conn:
        current = service._row(conn, spec.mission_id)
        service._match(current, spec, scope)
        rounds, pending = _walk(spec, scope, current)
    result = service._output(spec, "READY")
    if _incomparable(scope.futures, rounds):
        result.update(state="STOPPED", reason="INCOMPARABLE_DELIVERY_TERMS")
    elif not pending and rounds and rounds[-1]["decision"] == "STOP":
        reason = rounds[-1]["reason"]
        result.update(
            state="STOPPED" if reason == "NO_DATA" else rounds[-1]["status"], reason=reason or ""
        )
    elif pending or rounds:
        result["state"] = "RUNNING"
    result.update(
        market="FUTURES",
        rounds=rounds,
        archives=[x["entry"] for x in rounds],
        round_refs=[x["archive_digest"] for x in rounds],
        evidence_index=[x["handoffs"] for x in rounds],
        memory_index=[x["memory"] for x in rounds if x["memory"]],
    )
    charges = [x["evaluation"] or x["interruption"] for x in rounds]
    if pending:
        active, _, _, _ = pending
        if active.number > len(rounds):
            charges.append(active.details.get("evaluate") or active.interruption("evaluate"))
    result["usage"].update(
        dispatch_ticks=current.ticks,
        model_calls=0,
        **{
            k: sum(item[k] for item in charges if item)
            for k in ("statistical_trials", "compute_runs")
        },
    )
    if any(x["replay"] for x in rounds):
        result["gate_states"]["G7"] = "RECONCILED_NONBLIND"
    # Control gates govern execution. Read access has already been authorized
    # and must retain the verified history and charges, even during shutdown.
    control = scope.control.snapshot()
    if (
        control.status != "RUNNING"
        or control.fencing_token != row.fence
        or scope.control.operation_mode().revision != row.mode_revision
    ):
        result.update(state="BLOCKED", reason="INDEPENDENT_CONTROL_CHANGED")
    elif not row.started <= mission_service.time() < row.started + spec.limits.wall_seconds:
        result.update(state="BLOCKED", reason="MISSION_DEADLINE")
    elif current.reason or current.busy:
        result.update(state="BLOCKED", reason=current.reason or "INTERRUPTED_OR_ACTIVE_TICK")
    elif current.paused:
        result.update(state="PAUSED", reason="OPERATOR_PAUSE")
    return result
