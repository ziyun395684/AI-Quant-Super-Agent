"""T23 bounded DAG and typed custody tests for the offline Mission service."""

from dataclasses import replace

import pytest

from poc.scheduler import agent_dispatcher as dispatcher
from poc.scheduler import discussion, task_requests
from poc.scheduler.agent_roster import AgentId, WorkType, route_task

DIGEST = "c" * 64
OTHER = "a" * 64


def graph():
    return dispatcher.mission_graph("CANDIDATE")


def envelope(status="PASS", **detail):
    return {"status": status, "ref": DIGEST, "detail": detail or {"sample": True}}


def bind(name="select"):
    node = next(n for n in graph() if n.name == name)
    return {
        "node": node,
        "mission": "synthetic-01",
        "round_no": 1,
        "inputs": dict.fromkeys(node.dependencies, DIGEST),
    }


@pytest.mark.parametrize("mode", ["CANDIDATE", "EXPLORATION"])
def test_v33_t23_graph_contract(mode):
    nodes = dispatcher.mission_graph(mode)
    dispatcher.validate_graph(mode, nodes)
    labels = "pool scan select hypothesis split build evaluate risk"
    if mode == "CANDIDATE":
        labels += " audit replay"
        assert {n.owner for n in nodes} == set(AgentId)
    assert [n.name for n in nodes] == (labels + " archive decide").split()
    for i, node in enumerate(nodes):
        assert node.dependencies == ((nodes[i - 1].name,) if i else ())
        assert (
            node.required_tools
            and route_task(node.name, node.work_type, required_tools=node.required_tools).agent_id
            is node.owner
        )
        assert node.resource_limit > 0 and node.lease_seconds > 0
        assert node.on_failure == ("TERMINATE" if node.name in ("archive", "decide") else "archive")


@pytest.mark.parametrize(
    "fields",
    [
        {"dependencies": ("audit",)},  # self
        {"dependencies": ("replay",)},  # back edge
        {"dependencies": ("build",)},  # skip risk
        {"owner": AgentId.A05},
        {"owner": "A06"},
        {"work_type": WorkType.BACKTEST},
        {"required_tools": frozenset({"risk.evaluate"})},
        {"required_tools": frozenset()},
        {"resource_limit": True},
        {"resource_limit": -1},
        {"lease_seconds": 0},
        {"on_failure": "replay"},
    ],
)
def test_v33_t23_rejects_role_or_edge_drift(fields):
    nodes = graph()
    bad = replace(nodes[8], **fields)
    with pytest.raises(ValueError):
        dispatcher.validate_graph("CANDIDATE", (*nodes[:8], bad, *nodes[9:]))
    with pytest.raises(ValueError):
        task_requests.make_handoff(
            **(bind("audit") | {"node": bad}), payload=envelope(source="CONTRACT_FIXTURE")
        )


def test_v33_t23_fixed_profile_has_no_missing_or_duplicate_gates():
    nodes = graph()
    for bad in (
        nodes[:-1],
        (*nodes[:8], *nodes[10:]),
        (*nodes, nodes[-1]),
        dispatcher.mission_graph("EXPLORATION"),
    ):
        with pytest.raises(ValueError):
            dispatcher.validate_graph("CANDIDATE", bad)
    with pytest.raises(ValueError):
        dispatcher.mission_graph("REAL")


def test_v33_t23_round_trip_and_boundaries():
    ctx = bind()
    payload = envelope()
    a = task_requests.make_handoff(**ctx, payload=payload)
    b = task_requests.validate_handoff(a.as_dict(), **ctx)
    payload["detail"]["sample"] = False
    saved = b.as_dict()
    saved["payload"]["detail"]["sample"] = False
    assert b == a and b.as_dict()["payload"] == envelope()
    assert len(a.digest) == 64
    for change in (
        {"mission": "next"},
        {"round_no": 2},
        {"round_no": True},
        {"inputs": {"scan": OTHER}},
        {"node": dispatcher.mission_graph("EXPLORATION")[2]},
    ):
        with pytest.raises(ValueError):
            task_requests.validate_handoff(a, **(ctx | change))
    for corrupt in (
        {"inputs": {}},
        {"owner": "A01"},
        {"round_no": True},
        {"digest": OTHER},
        {"payload": envelope("REJECT")},
        {"extra": None},
    ):
        with pytest.raises(ValueError):
            task_requests.validate_handoff(a.as_dict() | corrupt, **ctx)


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "PASS"},
        {"status": "PASS", "ref": DIGEST, "detail": {}},
        envelope() | {"ref": "NO_REF"},
        envelope() | {"allow_real": True},
        envelope("FAKE"),
        envelope(value=float("nan")),
        envelope(x={1: True}),
        envelope(x=(1, 2)),
        envelope(x="s" * 65537),
    ],
)
def test_v33_t23_invalid_payload(payload):
    with pytest.raises(ValueError):
        task_requests.make_handoff(**bind(), payload=payload)


@pytest.mark.parametrize("name", ["audit", "replay"])
def test_v33_t23_no_fake_live_executor(name):
    for status, source in (
        ("PASS", "CONTRACT_FIXTURE"),
        ("REJECT", "CONTRACT_FIXTURE"),
        ("MISSING", "MISSING"),
    ):
        task_requests.make_handoff(**bind(name), payload=envelope(status, source=source))
    for payload in (
        envelope(),
        envelope(source="LIVE"),
        envelope("MISSING", source="CONTRACT_FIXTURE"),
    ):
        with pytest.raises(ValueError):
            task_requests.make_handoff(**bind(name), payload=payload)


def test_v33_t23_requires_direct_predecessor_except_failure_archive():
    ctx = bind("archive")
    failure = ctx | {"inputs": {"risk": DIGEST}}
    task_requests.make_handoff(**failure, payload=envelope(failure=True))
    task_requests.make_handoff(**ctx, payload=envelope(failure=False))
    with pytest.raises(ValueError):
        task_requests.make_handoff(**failure, payload=envelope(failure=False))
    for wrong in ({"decide": DIGEST}, {"risk": "bad"}, {}, {"risk": DIGEST, "select": OTHER}):
        with pytest.raises(ValueError):
            task_requests.make_handoff(**(ctx | {"inputs": wrong}), payload=envelope(failure=True))
    with pytest.raises(ValueError):
        task_requests.make_handoff(**(bind() | {"inputs": {"pool": DIGEST}}), payload=envelope())


def test_v33_t23_dissent_requires_effect_and_evidence():
    objection = {"owner": "A07", "evidence": DIGEST, "reason": "RISK_LIMIT"}

    def decide(*claims, action="REPLICATE"):
        return discussion.resolve_dissent(action=action, evidence=(DIGEST,), objections=claims)

    assert not decide()["changed"]
    assert decide(objection)["action"] == "STOP" and decide(objection)["changed"]
    assert not decide(objection, action="STOP")["changed"]
    for invalid in (
        (objection, objection),
        (objection | {"reason": " "},),
        (objection | {"evidence": OTHER},),
        (objection | {"owner": "A09"},),
    ):
        with pytest.raises(ValueError):
            decide(*invalid)
