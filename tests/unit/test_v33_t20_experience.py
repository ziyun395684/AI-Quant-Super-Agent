"""T20. Only reviewed facts from consumed evidence may alter an A00 decision."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from poc.research import autonomous_mission as mission
from poc.research.mission_service import MissionService

from . import test_v33_opportunities as lab


def prepare(tmp_path, name, path, *, shift=0, **options):
    original, spec, host = lab.build(tmp_path, name, **options)
    days = tuple(day + timedelta(days=shift) for day in host.calendar)
    if shift:
        prices = host.root / "000001.csv"
        lines = prices.read_text(encoding="utf8").splitlines()
        prices.write_text(
            "\n".join(
                [lines[0]]
                + [
                    f"{d.date()},{row.split(',', 1)[1]}"
                    for d, row in zip(days, lines[1:], strict=True)
                ]
            )
            + "\n",
            encoding="utf8",
        )
    h = replace(host, reviewed_memory=path, calendar=days)
    svc = MissionService((h,), original._authorizer, "local-fixture", pipeline="AUTONOMOUS_V2")
    return svc, spec


def run_case(tmp_path, name, path, *, shift=0, **options):
    svc, spec = prepare(tmp_path, name, path, shift=shift, **options)
    result = svc.run(spec)
    (row,) = result["archives"]
    assert svc.archive(spec.mission_id)["archives"] == [row]
    a = row["archive"]
    assert mission.replay_frozen_round(a)["digest"] == a["replay"]["digest"]
    return a, row["digest"], svc, spec


def test_v33_t20_review_is_the_only_causal_change(tmp_path):
    db = tmp_path / "lessons.db"
    a, digest, svc, spec = run_case(tmp_path, "source", db)
    assert a["disposition"]["disposition"] == "KEEP"
    from poc.memory.local_research_memory import record_round_memory
    from poc.memory.synthetic_store import ReviewedMemory

    memory = ReviewedMemory(db)
    key = record_round_memory(memory, a, digest)
    assert key == record_round_memory(ReviewedMemory(db), a, digest)
    assert svc.run(spec)["archives"][0]["digest"] == digest
    baseline, *_ = run_case(tmp_path, "pending", db, shift=40)
    memory.approve(key, reviewer="A06", now=datetime.now(UTC))
    old, *_ = run_case(tmp_path, "old", db)
    changed, *_ = run_case(tmp_path, "learned", db, shift=40)
    off, *_ = run_case(tmp_path, "disabled", None, shift=40)
    assert baseline["decision"]["action"] == old["decision"]["action"] == "NEW_TOPIC"
    assert off["decision"] == baseline["decision"]
    assert changed["opportunity"] == baseline["opportunity"]
    assert changed["decision"]["action"] == "REPLICATE"
    assert changed["decision"]["memory_refs"] == [key]
    context = changed["role_calls"][1]["context"]
    (summary,) = context["reviewed_memory"]
    assert summary["source"] == digest and summary["memory_id"] == key
    assert summary["cause"] == "SUCCESS" and summary["retest"] and summary["counterexample"]
    assert off["exploration"]["stats"]["tokens"] and off["audit"] and off["lineage"]
    bad = deepcopy(changed)
    bad["role_calls"][1]["context"]["reviewed_memory"][0]["source"] = "0" * 64
    lab.reject(bad)


def test_v33_t20_technical_failure_cannot_teach_a_market_rule(tmp_path):
    def outage(*_):
        raise TimeoutError

    db = tmp_path / "fault.db"
    a, digest, *_ = run_case(tmp_path, "fail", db, mock=outage)
    assert a["terminal_status"] == "FAILED"
    from poc.memory.local_research_memory import record_round_memory
    from poc.memory.synthetic_store import ReviewedMemory

    memory = ReviewedMemory(db)
    key = record_round_memory(memory, a, digest)
    with pytest.raises(ValueError):
        memory.approve(key, reviewer="A06", now=datetime.now(UTC))
    unaffected, *_ = run_case(tmp_path, "clean", db, shift=40)
    assert unaffected["decision"]["memory_refs"] == []
    with pytest.raises(ValueError):
        record_round_memory(memory, a, "0" * 64)


def test_v33_t20_a00_cannot_use_a_future_or_rebound_summary(tmp_path):
    from poc.memory.local_research_memory import record_round_memory
    from poc.memory.synthetic_store import ReviewedMemory
    from poc.model_gateway.research_roles_v2 import validate_decision
    from poc.scheduler.agent_roster import AgentId

    db = tmp_path / "reviewed.db"
    a, digest, *_ = run_case(tmp_path, "reviewed", db)
    memory = ReviewedMemory(db)
    key = record_round_memory(memory, a, digest)
    memory.approve(key, now=datetime.now(UTC))
    second, *_ = run_case(tmp_path, "fresh", db, shift=40)
    call = second["role_calls"][1]
    for field, value in (
        ("end", "2099-01-01T00:00:00+00:00"),
        ("source", "0" * 64),
        ("cause", "INFRASTRUCTURE"),
    ):
        ctx = deepcopy(call["context"])
        ctx["reviewed_memory"][0][field] = value
        with pytest.raises(ValueError):
            validate_decision(AgentId.A00, call["decision"], tuple(call["refs"]), ctx)


def test_v33_t20_correction_blocks_derived_task_and_next_mission(tmp_path):
    from poc.memory.synthetic_store import ReviewedMemory
    from poc.research.opportunity_search import scope_key
    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    db = tmp_path / "ancestors.db"
    memory = ReviewedMemory(db)
    queue = ResearchQueue(db, memory)
    _, origin, *_ = run_case(tmp_path, "first", db)
    first = "KM" + origin[:30].upper()
    memory.approve(first, now=datetime.now(UTC))
    a, digest, *_ = run_case(tmp_path, "derived", db, shift=40)
    assert a["decision"]["memory_refs"] == [first]
    derived = "KM" + digest[:30].upper()
    memory.approve(derived, now=datetime.now(UTC))
    queue.enqueue(
        task_id="second",
        candidate_id="descendant",
        memory_ids=(derived,),
        scope=scope_key(a["pool_ref"], a["execution_ref"], a["evaluation_scope_ref"]),
        research_at=datetime.fromisoformat(a["window"]["oos"][-1]) + timedelta(days=1),
        now=datetime.now(UTC),
    )
    queue.claim("second", now=datetime.now(UTC))
    queue.invalidate_source(origin, reason="CORRECTION", now=datetime.now(UTC))
    assert queue.state("second") == "BLOCKED" and queue.candidate_state("descendant") == "BLOCKED"
    with pytest.raises(ValueError):
        queue.execute("second", now=datetime.now(UTC), action=lambda: pytest.fail("executed"))
    third, *_ = run_case(tmp_path, "after", db, shift=80)
    assert not third["decision"]["memory_refs"]


def test_v33_t20_revoked_parent_prevents_next_round(tmp_path):
    from poc.memory.synthetic_store import ReviewedMemory

    db = tmp_path / "rounds.db"
    memory = ReviewedMemory(db)
    _, origin, *_ = run_case(tmp_path, "first", db)
    key = "KM" + origin[:30].upper()
    memory.approve(key, now=datetime.now(UTC))
    service, spec = prepare(tmp_path, "continuation", db, shift=40, rounds=2)
    service.start(spec)
    first = service.tick(spec.mission_id)
    assert first["state"] == "RUNNING" and first["usage"]["calls"] == 5
    memory.invalidate(key, reason="REVOKED", now=datetime.now(UTC))
    for result in (
        service.status(spec.mission_id),
        service.tick(spec.mission_id),
        service.run(spec),
    ):
        assert result["state"] == "BLOCKED" and result["reason"] == "MEMORY_DEPENDENCY_INVALID"
        assert len(result["round_refs"]) == 1 and result["usage"]["calls"] == 5


@pytest.mark.parametrize("timing", ["before", "after"])
def test_v33_t20_unreviewed_direct_parent_correction(tmp_path, timing):
    from poc.memory.synthetic_store import ReviewedMemory
    from poc.research.synthetic_invalidation_bridge import ResearchQueue

    db = tmp_path / "direct.db"
    memory = ReviewedMemory(db)
    service, spec = prepare(tmp_path, "pair", db, rounds=2)
    service.start(spec)
    first = service.tick(spec.mission_id)
    assert first["state"] == "RUNNING"
    origin = service.archive(spec.mission_id)["archives"][0]["digest"]
    queue = ResearchQueue(db, memory)
    if timing == "before":
        queue.invalidate_source(origin, reason="CORRECTION", now=datetime.now(UTC))
        service.tick(spec.mission_id)
        res = service.archive(spec.mission_id)
        assert len(res["archives"]) == 1 and res["state"] == "BLOCKED"
        assert res["usage"]["calls"] == first["usage"]["calls"]
    else:
        service.tick(spec.mission_id)
        res = service.archive(spec.mission_id)
        assert len(res["archives"]) == 2 and res["state"] == "COMPLETED"
        key = "KM" + res["archives"][1]["digest"][:30].upper()
        queue.invalidate_source(origin, reason="CORRECTION", now=datetime.now(UTC))
        with pytest.raises(ValueError):
            memory.approve(key, now=datetime.now(UTC))


@pytest.mark.parametrize(
    "fault,reason,cause,consumed",
    [
        ("decline", "A09_REJECTED", "A09_REJECTED", True),
        ("timeout", "ROLE_REJECTED", "INFRASTRUCTURE", True),
        ("risk", "RISK_REJECTED", "RISK_REJECTED", True),
        ("empty", "NO_OPPORTUNITY", "NO_OPPORTUNITY", False),
        ("strategy", "STRATEGY_REJECTED", "STRATEGY_REJECTED", False),
    ],
)
def test_v33_t20_f07_archive_cause_and_private_evidence(
    tmp_path, monkeypatch, fault, reason, cause, consumed
):
    import json
    import sqlite3
    from contextlib import closing

    from poc.memory.local_research_memory import record_round_memory
    from poc.memory.synthetic_store import MemoryRejected, ReviewedMemory

    def respond(req, messages):
        response = lab._v2_mock(req, messages)
        if req.role.value == "A09":
            if fault == "timeout":
                raise TimeoutError("synthetic A09 timeout")
            if fault == "decline":
                return replace(response, summary=response.summary.replace("KEEP", "REJECT"))
        if req.role.value == "A04" and fault == "strategy":
            body = json.loads(response.summary)
            body["entry"][1][1] = ["unexplained", ["field", "close"]]
            return replace(response, summary=lab.e2e._raw(body))
        return response

    db = tmp_path / "reviewed.db"
    svc, spec = prepare(tmp_path, fault, db, mock=respond)
    if fault == "empty":
        prices = svc._scopes[0].root / "000001.csv"
        prices.rename(prices.with_suffix(".excluded"))
    if fault == "risk":
        policy = mission.assess_policy_risk
        monkeypatch.setattr(mission, "assess_policy_risk", lambda *a, **kw: policy(None))

    (row,) = svc.run(spec)["archives"]
    archive, source = row["archive"], row["digest"]
    assert archive["reason"] == reason
    assert bool(archive["evaluation"]) is consumed
    if fault == "decline":
        assert archive["disposition"]["disposition"] == "REJECT"
        assert archive["role_calls"][-1]["status"] == "SETTLED"
    if fault == "timeout":
        assert archive["disposition"] is None
        assert archive["role_calls"][-1]["status"] == "REJECTED"
    if fault == "risk":
        assert archive["risk"]["status"] == "REJECT"
    assert mission.replay_frozen_round(archive)["digest"] == archive["replay"]["digest"]
    assert svc.run(spec)["archives"] == [row]
    memory = ReviewedMemory(db)
    key = record_round_memory(memory, archive, source)
    with closing(sqlite3.connect(db)) as conn:
        (record,) = conn.execute(
            "SELECT content FROM synthetic_memories WHERE source_digest=?", (source,)
        ).fetchall()
    data = json.loads(record[0])
    assert data["memory_id"] == key and data["source"] == source
    assert data["cause"] == cause
    assert data["consumed_oos"] is consumed and not data["readers"]
    now = datetime.now(UTC)
    with pytest.raises(MemoryRejected):
        memory.approve(key, now=now)
    query = {
        "scope": data["scope"],
        "research_at": datetime.fromisoformat(data["end"]) + timedelta(days=1),
        "now": now,
    }
    assert memory.private_fact(key, actor="A09", source=source, **query)["cause"] == cause
    assert not memory.search(actor="A00", topic=data["topic"], **query)
