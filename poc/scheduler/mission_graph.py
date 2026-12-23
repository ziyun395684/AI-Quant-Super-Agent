"""Closed LAB Mission routes and typed handoffs. No executor grants or approvals."""

import json
import re
from dataclasses import dataclass
from hashlib import sha256

from poc.scheduler.agent_roster import AgentId, WorkType, route_task


@dataclass(frozen=True, slots=True)
class Node:
    mode: str
    name: str
    owner: AgentId
    work_type: WorkType
    dependencies: tuple[str, ...]
    required_tools: frozenset[str]
    on_failure: str
    # One bounded dispatch. Actual model and computation budgets remain in their ledgers.
    resource_limit: int = 1
    lease_seconds: int = 60


_STAGES = (
    ("pool", WorkType.DATA_RESEARCH, "data.read.authorized"),
    ("scan", WorkType.OPPORTUNITY_SCAN, "research.opportunity.write"),
    ("select", WorkType.ORCHESTRATION, "task.plan"),
    ("hypothesis", WorkType.HYPOTHESIS, "research.protocol.write"),
    ("split", WorkType.DATA_RESEARCH, "data.quality.write"),
    ("build", WorkType.STRATEGY_IMPLEMENTATION, "sandbox.test"),
    ("evaluate", WorkType.BACKTEST, "backtest.run.synthetic"),
    ("risk", WorkType.RISK_REVIEW, "risk.evaluate"),
    ("audit", WorkType.INDEPENDENT_AUDIT, "audit.read.evidence"),
    ("replay", WorkType.HISTORICAL_REPLAY, "replay.run.synthetic"),
    ("archive", WorkType.ASSET_KNOWLEDGE, "asset.archive"),
    ("decide", WorkType.ORCHESTRATION, "report.write"),
)


def mission_graph(mode: str) -> tuple[Node, ...]:
    """Only the two reviewed non-blind routes are executable, in this order."""
    if type(mode) is not str or mode not in ("EXPLORATION", "CANDIDATE"):
        raise ValueError("unknown Mission graph profile")
    result: list[Node] = []
    for name, work, tool in _STAGES:
        if mode == "EXPLORATION" and name in ("audit", "replay"):
            continue
        assignment = route_task(name, work, required_tools=frozenset({tool}))
        result.append(
            Node(
                mode,
                name,
                assignment.agent_id,
                work,
                (result[-1].name,) if result else (),
                assignment.required_tools,
                "TERMINATE" if name in ("archive", "decide") else "archive",
            )
        )
    return tuple(result)


def _matches(node: Node, expected: Node) -> bool:
    # Enum equality alone accepts strings. Likewise True == 1 and set == frozenset.
    return (
        type(node) is Node
        and type(node.name) is str
        and type(node.mode) is str
        and node.owner is expected.owner
        and node.work_type is expected.work_type
        and type(node.required_tools) is frozenset
        and all(type(tool) is str for tool in node.required_tools)
        and type(node.on_failure) is str
        and type(node.dependencies) is tuple
        and all(type(edge) is str for edge in node.dependencies)
        and type(node.resource_limit) is int
        and type(node.lease_seconds) is int
        and node == expected
    )


def validate_graph(mode: str, nodes: tuple[Node, ...]) -> None:
    """Require the exact topologically ordered profile, including tools and failure edges."""
    expected = mission_graph(mode)
    if (
        type(nodes) is not tuple
        or len(nodes) != len(expected)
        or any(not _matches(node, want) for node, want in zip(nodes, expected, strict=True))
    ):
        raise ValueError("Mission graph does not match the approved route")


@dataclass(frozen=True, slots=True)
class Handoff:
    """Canonical immutable bytes. Always revalidate against the journal before use."""

    _body: bytes

    @property
    def digest(self) -> str:
        return sha256(self._body).hexdigest()

    def as_dict(self) -> dict:
        return {**json.loads(self._body), "digest": self.digest}

    @property
    def payload(self) -> dict:
        return self.as_dict()["payload"]


def _hex(value: object) -> bool:
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


def _json_value(value: object, depth: int = 0) -> bool:
    if depth > 24:
        return False
    if type(value) is dict:
        return all(type(key) is str and _json_value(v, depth + 1) for key, v in value.items())
    if type(value) is list:
        return all(_json_value(v, depth + 1) for v in value)
    return value is None or type(value) in (str, int, float, bool)


def _encode(value: object) -> bytes:
    if not _json_value(value):
        raise ValueError("expected JSON primitives only")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


_STATUSES = ("PASS", "REJECT", "MISSING", "NO_OP", "ERROR", "CANCELLED", "WAITING")


def _check_payload(node: Node, payload: dict) -> None:
    if (
        type(payload) is not dict
        or set(payload) != {"ref", "detail", "status"}
        or not _hex(payload["ref"])
        or payload["status"] not in _STATUSES
        or type(payload["detail"]) is not dict
        or not payload["detail"]
    ):
        raise ValueError("missing reference, status or result detail")
    detail, status = payload["detail"], payload["status"]
    if node.name in ("audit", "replay") and status in ("PASS", "REJECT", "MISSING"):
        source = "MISSING" if status == "MISSING" else "CONTRACT_FIXTURE"
        if status == "REJECT" and detail.get("reason") == "MEMORY_DEPENDENCY_INVALID":
            source = "NOT_EXECUTED"
        if detail.get("source") == "LAB_NONBLIND":
            # A successful dispatch is not admission. Require both immutable
            # bindings even on rejection. The stock host checks the actual bytes.
            if (
                status not in ("PASS", "REJECT")
                or detail.get("authority") is not False
                or not _hex(detail.get("candidate"))
                or not _hex(detail.get("evidence"))
                or detail.get("executor") != node.owner.value
            ):
                raise ValueError("invalid nonblind receipt")
            return
        if detail.get("source") != source:
            raise ValueError("invalid executor source")
    if node.name == "archive" and status == "PASS" and type(detail.get("failure")) is not bool:
        raise ValueError("archive must distinguish a failure from a successful path")


def make_handoff(
    *, mission: str, round_no: int, node: Node, inputs: dict[str, str], payload: dict
) -> Handoff:
    """Bind a receipt to the exact approved node and its immediate upstream artifacts."""
    if (
        type(mission) is not str
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", mission)
        or type(round_no) is not int
        or round_no < 1
        or type(node) is not Node
    ):
        raise ValueError("invalid Mission, round or node")
    route = mission_graph(node.mode)
    if not any(_matches(node, want) for want in route):
        raise ValueError("unknown node or invalid authority")
    _check_payload(node, payload)
    if type(inputs) is not dict or not all(_hex(v) for v in inputs.values()):
        raise ValueError("invalid input reference")
    if node.name == "archive" and payload["detail"].get("failure") is True:
        if len(inputs) != 1 or not set(inputs) <= {n.name for n in route[:-2]}:
            raise ValueError("failure archive requires exactly one known upstream failure")
    elif tuple(inputs) != node.dependencies:
        raise ValueError("not the declared direct predecessor")
    encoded = _encode(
        {
            "schema": "MissionHandoff.v1",
            "mission": mission,
            "round_no": round_no,
            "mode": node.mode,
            "node": node.name,
            "owner": node.owner.value,
            "work_type": node.work_type.value,
            "inputs": inputs,
            "payload": payload,
        }
    )
    if len(encoded) > 65536:
        raise ValueError("handoff exceeds the bounded summary size")
    return Handoff(encoded)


def validate_handoff(
    value: Handoff | dict, *, mission: str, round_no: int, node: Node, inputs: dict[str, str]
) -> Handoff:
    """Envelope hashes check integrity. Only the caller's journal supplies trusted inputs."""
    raw = value.as_dict() if type(value) is Handoff else value
    if type(raw) is not dict or "payload" not in raw:
        raise ValueError("invalid handoff envelope")
    expected = make_handoff(
        mission=mission, round_no=round_no, node=node, inputs=inputs, payload=raw["payload"]
    )
    if _encode(raw) != _encode(expected.as_dict()):
        raise ValueError("handoff binding or digest mismatch")
    return expected
