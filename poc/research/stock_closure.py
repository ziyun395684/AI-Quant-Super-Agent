"""Terminal stock evidence projected alongside, never into, the T07 LAB archive."""

import json
from contextlib import contextmanager
from datetime import UTC
from time import time

from sqlalchemy import inspect

from poc.research.lab_strategy import encode
from poc.research.mission_service import _ModeBoundControl
from poc.research.stock_gate_evidence import (
    _replay_db,
    _source,
    audit_evidence,
    candidate_evidence,
    digest,
    replay_evidence,
    review_lock,
)
from poc.research.stock_graph import _reject, _result
from poc.scheduler.graph_journal import GraphJournal, GraphStopped
from poc.scheduler.mission_graph import mission_graph
from poc.scheduler.task_state import TaskState
from poc.security.control import OperationBlocked

_TERMINAL = {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED}


def _clock():
    return int(time())


def _runnable(service, spec, scope, row, conn):
    current = service._row(conn, spec.mission_id)
    if current is None or current.reason or current.paused or current.busy:
        raise ValueError("stock mission unavailable")
    service._match(current, spec, scope)
    if any(
        getattr(current, key) != getattr(row, key) for key in ("started", "fence", "mode_revision")
    ):
        raise ValueError("stock mission authority changed")


@contextmanager
def _authority(service, spec, scope, row):
    runner = service._runner(spec, scope, row)
    with runner._authority() as conn:
        _runnable(service, spec, scope, row, conn)
        yield conn


def _authorized(service, spec, scope, row):
    with _authority(service, spec, scope, row):
        pass


def _bound(service, spec):
    scope = service._resolve(spec)
    service._provision(scope, spec)
    if (
        service._pipeline != "LAB_V1"
        or not scope.evaluation_config
        or not scope.memory_database
        or scope.graph is not None
    ):
        raise ValueError("isolated LAB stock evaluation host required")
    source = _source(scope)
    paths = [
        source,
        scope.memory_database,
        scope.store.path,
        scope.evaluation_config,
        source.with_name("stock-audit.db"),
    ]
    for i in (1, 2):
        paths.extend((_graph_path(scope, i), _replay_db(scope, i)))
    if len({p.resolve() for p in paths}) != len(paths) or any(
        p.is_symlink() or p.exists() and p.stat().st_nlink != 1 for p in paths
    ):
        raise ValueError("stock stores must be isolated")
    return scope


def _checked(service, mission):
    result = service.archive(mission)
    if result["state"] in ("BLOCKED", "PAUSED", "STOPPED"):
        raise ValueError(result["reason"])
    return result


def _seal(service, spec, scope, row, number):
    """Stop at a round boundary before allowing T07 to start another window."""
    mission = spec.mission_id
    _authorized(service, spec, scope, row)
    runner = service._runner(spec, scope, row)
    target = runner if number == 1 else runner._second
    for _ in range(9):
        result = _checked(service, mission)
        if len(result["archives"]) >= number:
            break
        if result["state"] in ("BACKTESTED", "FAILED", "NO_OP", "CANCELLED"):
            if number == 1 or result["archives"] and result["state"] != "BACKTESTED":
                target._archive_terminal()
                break
            # T07 reports the first terminal until the second selection exists.
            with scope.journal.engine.connect() as conn:
                if conn.exec_driver_sql(
                    "SELECT 1 FROM aqs_lab_selection WHERE mission=?", (f"r2:{mission}",)
                ).first():
                    target._archive_terminal()
                    break
        service._tick(mission, stock=True)
    raw = _checked(service, mission)
    if len(raw["archives"]) != number:
        raise ValueError("unexpected stock archive boundary")
    return raw["archives"][-1]


def _graph_path(scope, number):
    return _source(scope).with_name(f"stock-graph-{number}.db")


def _facts(service, spec, scope, row, entry):
    a = entry["archive"]
    number = a["round_no"]
    train, oos = service._windows(spec, scope, row.offset)[number - 1]
    window = {
        key: [d.astimezone(UTC).isoformat() for d in days]
        for key, days in (("train", train), ("oos", oos))
    }
    with scope.journal.engine.connect() as conn:
        calls = [
            dict(r)
            for r in conn.exec_driver_sql(
                "SELECT * FROM aqs_lab_model_calls WHERE mission=? AND round_no=? ORDER BY rowid",
                (spec.mission_id, number),
            ).mappings()
        ]
        selection = json.loads(
            conn.exec_driver_sql(
                "SELECT evidence FROM aqs_lab_selection WHERE mission=?",
                (spec.mission_id if number == 1 else f"r2:{spec.mission_id}",),
            ).scalar_one()
        )
    if (
        a["format"] != "LAB_ARCHIVE_V1"
        or a["selection"]
        not in [
            [r["call_id"], r["response_digest"], r["prompt_digest"]]
            for r in calls
            if r["role"] == "A00" and r["status"] == "ACCEPTED"
        ]
        or any(
            not any(
                r["role"] == "A04"
                and r["call_id"] == attempt["call_id"]
                and r["response_digest"] == attempt["response_digest"]
                for r in calls
            )
            for attempt in a["strategy_attempts"]
        )
        or a["terminal_status"] != "BACKTESTED"
        or any(a[k] != "NOT_RUN" for k in ("audit", "replay", "g6"))
        or a["admission"] != "INELIGIBLE"
        or len(calls) > spec.limits.model_calls_per_round
        or sum(r["reserved_units"] for r in calls) > spec.limits.tokens_per_round
        or not {"A00", "A01", "A02", "A04"}
        <= {r["role"] for r in calls if r["status"] == "ACCEPTED"}
    ):
        raise ValueError("incomplete stock source or model budget")
    return {
        "schema": "StockProjection.v1",
        "mission_id": spec.mission_id,
        "round_no": number,
        "spec": spec.digest,
        "scope": scope.identity,
        "archive_digest": entry["digest"],
        "previous_archive_digest": a["previous_archive_digest"],
        "window": window,
        "calls": calls,
        "selection_digest": digest(selection),
        "method": a["method"],
        "keys": a["keys"],
        "admission": "INELIGIBLE",
        "g6": "NOT_RUN",
    }


def _decision(facts, candidate, audit, reason, limit):
    if reason:
        if (
            candidate
            and candidate["fee_erosion"]
            and reason == "FEE_EROSION"
            and facts["round_no"] < limit
        ):
            return {
                "action": "CHANGE_METHOD",
                "reason": reason,
                "prior_method": facts["method"],
                "on": "NEW_AUTHORIZED_WINDOW_ONLY",
                "gross_return": candidate["gross_return"],
                "net_return": candidate["net_return"],
            }
        return {"action": "STOP", "reason": reason}
    return {"action": "WAIT_NEW_DATA", "reason": "G6_NOT_RUN"}


def _receipt(name, facts, evidence, reason, limit):
    c, a = evidence["candidate"], evidence["audit"]
    if name in ("pool", "scan", "select", "hypothesis", "split", "build"):
        role = {"scan": "A01", "select": "A00", "hypothesis": "A02", "build": "A04"}.get(name)
        return _result(
            {
                "source": "LAB_ARCHIVE_V1",
                "binding": digest(facts),
                "stage": name,
                "calls": [row["call_id"] for row in facts["calls"] if row["role"] == role],
            }
        )
    if name == "evaluate":
        return _result({"candidate": digest(c), "ledger": c["backtest_digest"]})
    if name == "risk":
        detail = {"candidate": digest(c), "risk": c["risk"], "evaluable": c["evaluable"]}
        if c["fee_erosion"]:
            return _reject("FEE_EROSION", **detail)
        if c["risk"]["status"] != "PASS" or not c["evaluable"]:
            return _reject("RISK_OR_SAMPLE", **detail)
        return _result(detail)
    if name in ("audit", "replay"):
        detail = {
            "source": "LAB_NONBLIND",
            "authority": False,
            "candidate": digest(c),
            "executor": "A06" if name == "audit" else "A08",
            "evidence": digest(evidence[name]),
        }
        if name == "audit" and a["decision"] == "REJECT":
            return _reject(a["reason"] or "AUDIT_REJECTED", **detail)
        return _result(detail)
    decision = _decision(facts, c, a, reason, limit)
    if name == "archive":
        return _result(
            {
                "failure": bool(reason),
                "binding": digest(facts),
                "evidence": digest(evidence),
                "decision": decision,
            }
        )
    return _result(decision)


def _dispatch(service, spec, scope, row, entry, facts):
    number = facts["round_no"]
    mission = spec.mission_id
    graph = GraphJournal(_graph_path(scope, number), clock=_clock)
    state = graph.register(
        mission,
        mode="CANDIDATE",
        round_no=number,
        now=_clock(),
        approval_until=int(row.started + spec.limits.wall_seconds),
        binding=digest(facts),
    )
    evidence = {"candidate": None, "audit": None, "replay": None}
    errors = []

    def guard():
        graph.require_dispatch(mission, now=_clock())
        return _authority(service, spec, scope, row)

    control = _ModeBoundControl(
        scope.control, row.mode_revision, started=row.started, wall_seconds=spec.limits.wall_seconds
    )

    def replay_authority(conn):
        # Reuse StockGate's locked source connection. A second BEGIN IMMEDIATE
        # here would block behind our own transaction.
        graph.require_dispatch(mission, now=_clock())
        control.assert_allowed(conn, row.fence)
        _runnable(service, spec, scope, row, conn)

    def check():
        with guard():
            pass
        receipt = audit_evidence(
            scope, entry, evidence["candidate"], review_id=evidence["audit"]["review_id"]
        )
        if receipt != evidence["audit"]:
            raise ValueError("stock audit changed")

    def handler(name, inputs, reason):
        graph.require_dispatch(mission, now=_clock())
        if name in ("archive", "decide"):
            # The complete dispatch, including delivery, is under authority below.
            return _receipt(name, facts, evidence, reason, spec.limits.rounds)
        try:
            _authorized(service, spec, scope, row)
            if name == "evaluate":
                evidence["candidate"] = candidate_evidence(scope, entry, facts["window"])
            if name == "audit":
                evidence["audit"] = audit_evidence(scope, entry, evidence["candidate"], guard=guard)
            if name == "replay":
                audit = audit_evidence(
                    scope, entry, evidence["candidate"], review_id=evidence["audit"]["review_id"]
                )
                if audit != evidence["audit"]:
                    raise ValueError("audit changed before replay")
                _authorized(service, spec, scope, row)
                evidence["replay"] = replay_evidence(
                    scope,
                    number,
                    evidence["candidate"],
                    audit,
                    execute=True,
                    fence=row.fence,
                    check=check,
                    mission_check=replay_authority,
                )
            _authorized(service, spec, scope, row)
            return _receipt(name, facts, evidence, reason, spec.limits.rounds)
        except Exception as exc:
            errors.append(exc)
            try:
                _authorized(service, spec, scope, row)
            except (OperationBlocked, ValueError) as stopped:
                raise GraphStopped("stock host stopped") from stopped
            raise

    for _ in mission_graph("CANDIDATE"):
        if not state["current"] or state["status"] != "RUNNING":
            break
        try:
            if state["current"] in ("archive", "decide"):
                # A revoked success is never eligible for custody. A failed
                # dispatch may still record a failure, without publishing.
                live = None if state["reason"] else evidence["audit"]
                with review_lock(scope, live), _authority(service, spec, scope, row):
                    state = graph.step(mission, now=_clock(), handler=handler)
            else:
                with _authority(service, spec, scope, row):
                    lease = graph.claim(mission, now=_clock())
                if not lease:
                    raise ValueError("stock dispatch unavailable")
                state = graph.execute(mission, lease, now=_clock(), handler=handler)
        except (OperationBlocked, ValueError):
            graph.stop(mission, now=_clock())
            raise
    if errors:
        raise errors[0]
    return _project(spec, facts, evidence, graph.read(mission))


def _project(spec, facts, evidence, state):
    reason = None
    if (
        state["binding"] != digest(facts)
        or state["current"]
        or state["round_no"] != facts["round_no"]
    ):
        raise ValueError("inconsistent stock graph")
    expected = set()
    for node in mission_graph("CANDIDATE"):
        name = node.name
        row = state["nodes"][name]
        if row["owner"] != node.owner.value:
            raise ValueError("wrong role")
        if reason and name != "archive":
            if row["attempt"] or row["state"] != "cancelled":
                raise ValueError("dispatch past refusal")
            continue
        expected.add(name)
        payload = _receipt(name, facts, evidence, reason, spec.limits.rounds)
        ok = payload["status"] == "PASS"
        if (
            row["attempt"] != 1
            or row["state"] != ("succeeded" if ok else "failed")
            or digest(state["outputs"][name]["payload"]) != digest(payload)
        ):
            raise ValueError(f"invalid stock receipt for {name}")
        if not ok:
            reason = payload["detail"]["reason"]
    if (
        state["reason"] != reason
        or state["status"] != ("FAILED" if reason else "COMPLETED")
        or set(state["outputs"]) != expected
        or any((evidence[k] is not None) != (k in expected) for k in ("audit", "replay"))
    ):
        raise ValueError("unexpected stock terminal")
    return {
        **facts,
        **evidence,
        "status": state["status"],
        "nodes": state["nodes"],
        "reason": reason,
        "graph_digest": digest(state),
        "decision": state["outputs"]["archive"]["payload"]["detail"]["decision"],
    }


def _stored(scope, mission):
    with scope.journal.engine.connect() as conn:
        if not inspect(conn).has_table("aqs_stock_runs"):
            return None
        return conn.exec_driver_sql(
            "SELECT * FROM aqs_stock_runs WHERE mission=?", (mission,)
        ).first()


def run_stock(service, spec):
    scope = _bound(service, spec)
    mission = spec.mission_id
    if _stored(scope, mission):
        _, _, row = service._load(mission)
        service._match(row, spec, scope)
        return stock_report(service, mission)
    if any(p.exists() for i in (1, 2) for p in (_graph_path(scope, i), _replay_db(scope, i))):
        raise ValueError("stock workspace already consumed")
    service.start(spec)
    _, _, row = service._load(mission)
    with _authority(service, spec, scope, row) as conn:
        conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS aqs_stock_runs(
              mission TEXT PRIMARY KEY, receipt TEXT)""")
        conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS aqs_stock_projections(
              mission TEXT, round_no INTEGER,digest TEXT,payload BLOB,PRIMARY KEY(mission,round_no))""")
        conn.exec_driver_sql("INSERT INTO aqs_stock_runs(mission) VALUES(?)", (mission,))
    receipts = []
    for number in range(1, spec.limits.rounds + 1):
        entry = _seal(service, spec, scope, row, number)
        facts = _facts(service, spec, scope, row, entry)
        projected = _dispatch(service, spec, scope, row, entry, facts)
        last = projected["decision"]["action"] != "CHANGE_METHOD"
        receipts.append(digest(projected))
        with review_lock(scope, projected["audit"]), _authority(service, spec, scope, row) as conn:
            conn.exec_driver_sql(
                "INSERT INTO aqs_stock_projections VALUES(?,?,?,?)",
                (mission, number, receipts[-1], encode(projected)),
            )
            if last:
                conn.exec_driver_sql(
                    "UPDATE aqs_stock_runs SET receipt=? WHERE mission=?",
                    (digest(receipts), mission),
                )
        if last:
            break
    return stock_report(service, mission)


def stock_report(service, mission):
    spec, scope, row = service._load(mission)
    _bound(service, spec)
    saved = _stored(scope, mission)
    if not saved or not saved.receipt:
        raise ValueError("missing or interrupted stock closure")
    raw = _checked(service, mission)
    tasks = scope.journal.list_tasks()
    if not tasks or any(task.state not in _TERMINAL for task in tasks):
        raise ValueError("unfinished LAB tasks")
    with scope.journal.engine.connect() as conn:
        stored = conn.exec_driver_sql(
            "SELECT * FROM aqs_stock_projections WHERE mission=? ORDER BY round_no", (mission,)
        ).all()
    if (
        not stored
        or len(stored) != len(raw["archives"])
        or digest([item.digest for item in stored]) != saved.receipt
    ):
        raise ValueError("stock projection inventory mismatch")
    rounds = []
    for item, entry in zip(stored, raw["archives"], strict=True):
        facts = _facts(service, spec, scope, row, entry)
        number = facts["round_no"]
        path = _graph_path(scope, number)
        if not path.is_file() or item.round_no != number:
            raise ValueError("missing stock graph")
        state = GraphJournal(path).read(mission)
        candidate = candidate_evidence(scope, entry, facts["window"])
        evidence = {"candidate": candidate, "audit": None, "replay": None}
        if "audit" in state["outputs"]:
            review_id = json.loads(item.payload)["audit"]["review_id"]
            if not review_id:
                raise ValueError("missing audit identity")
            evidence["audit"] = audit_evidence(scope, entry, candidate, review_id=review_id)
        if "replay" in state["outputs"]:
            evidence["replay"] = replay_evidence(
                scope, number, candidate, evidence["audit"], execute=False
            )
        elif _replay_db(scope, number).exists():
            raise ValueError("unexpected replay")
        with review_lock(scope, evidence["audit"]):
            projected = _project(spec, facts, evidence, state)
        if encode(projected) != item.payload or digest(projected) != item.digest:
            raise ValueError("stock projection differs from original evidence")
        if rounds:
            prev = rounds[-1]
            if (
                prev["decision"]["action"] != "CHANGE_METHOD"
                or facts["method"] == prev["method"]
                or facts["window"]["train"][0] <= prev["window"]["oos"][-1]
                or candidate["code_digest"] == prev["candidate"]["code_digest"]
                or candidate["protocol_id"] == prev["candidate"]["protocol_id"]
            ):
                raise ValueError("invalid fee feedback")
        rounds.append(projected)
    if (
        rounds[-1]["decision"]["action"] == "CHANGE_METHOD"
        or sum(len(r["calls"]) for r in rounds) != raw["usage"]["model_calls"]
    ):
        raise ValueError("incomplete stock history")
    return {
        "schema": "StockClosure.v1",
        "scope": "LAB_OFFLINE",
        "mission_id": mission,
        "usage": raw["usage"],
        "assets_admitted": 0,
        "rounds": rounds,
    }
