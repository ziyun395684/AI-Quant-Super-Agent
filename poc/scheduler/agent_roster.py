"""Deterministic ten-agent identity and task-routing policy for the synthetic runtime.

This module assigns work to declared roles. It does not invoke models, execute tools,
grant permissions, or start autonomous worker processes.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping


class AgentId(StrEnum):
    A00 = "A00"
    A01 = "A01"
    A02 = "A02"
    A03 = "A03"
    A04 = "A04"
    A05 = "A05"
    A06 = "A06"
    A07 = "A07"
    A08 = "A08"
    A09 = "A09"


class WorkType(StrEnum):
    ORCHESTRATION = "ORCHESTRATION"
    OPPORTUNITY_SCAN = "OPPORTUNITY_SCAN"
    HYPOTHESIS = "HYPOTHESIS"
    DATA_RESEARCH = "DATA_RESEARCH"
    STRATEGY_IMPLEMENTATION = "STRATEGY_IMPLEMENTATION"
    BACKTEST = "BACKTEST"
    INDEPENDENT_AUDIT = "INDEPENDENT_AUDIT"
    RISK_REVIEW = "RISK_REVIEW"
    HISTORICAL_REPLAY = "HISTORICAL_REPLAY"
    ASSET_KNOWLEDGE = "ASSET_KNOWLEDGE"


class RoutingRejected(ValueError):
    """The requested work cannot be assigned under the declared role policy."""


@dataclass(frozen=True, slots=True)
class AgentRole:
    agent_id: AgentId
    name: str
    responsibility: str
    work_types: frozenset[WorkType]
    tool_allowlist: frozenset[str]
    can_approve_research: bool = False
    can_read_blind_data: bool = False
    can_change_permissions: bool = False


ROLES: Mapping[AgentId, AgentRole] = MappingProxyType({
    AgentId.A00: AgentRole(AgentId.A00, "Super Agent", "global planning and coordination",
        frozenset({WorkType.ORCHESTRATION}), frozenset({"task.read", "task.plan", "agent.assign", "report.write"})),
    AgentId.A01: AgentRole(AgentId.A01, "Market Scout", "opportunity discovery from authorized historical data",
        frozenset({WorkType.OPPORTUNITY_SCAN}), frozenset({"data.read.authorized", "research.opportunity.write"})),
    AgentId.A02: AgentRole(AgentId.A02, "Research Agent", "testable research hypotheses and protocols",
        frozenset({WorkType.HYPOTHESIS}), frozenset({"memory.read.shared", "research.protocol.write"})),
    AgentId.A03: AgentRole(AgentId.A03, "Data Research Agent", "data quality and point-in-time features",
        frozenset({WorkType.DATA_RESEARCH}), frozenset({"data.read.authorized", "data.quality.write", "feature.compute"})),
    AgentId.A04: AgentRole(AgentId.A04, "Strategy Developer", "strategy code and isolated tests",
        frozenset({WorkType.STRATEGY_IMPLEMENTATION}), frozenset({"code.write.branch", "sandbox.test"})),
    AgentId.A05: AgentRole(AgentId.A05, "Backtest Research Agent", "backtest execution and evaluation",
        frozenset({WorkType.BACKTEST}), frozenset({"backtest.run.synthetic", "evaluation.read"})),
    AgentId.A06: AgentRole(AgentId.A06, "Independent Auditor", "independent evidence and blind-data audit",
        frozenset({WorkType.INDEPENDENT_AUDIT}), frozenset({"audit.read.evidence", "audit.review.write"}),
        can_approve_research=True),
    AgentId.A07: AgentRole(AgentId.A07, "Risk Manager", "risk analysis and hard-stop recommendations",
        frozenset({WorkType.RISK_REVIEW}), frozenset({"risk.evaluate", "risk.veto.write"})),
    AgentId.A08: AgentRole(AgentId.A08, "Historical Replay Agent", "deterministic historical replay",
        frozenset({WorkType.HISTORICAL_REPLAY}), frozenset({"replay.run.synthetic", "replay.evidence.write"})),
    AgentId.A09: AgentRole(AgentId.A09, "Asset Knowledge Agent", "strategy asset lifecycle and knowledge",
        frozenset({WorkType.ASSET_KNOWLEDGE}), frozenset({"asset.read", "asset.archive", "memory.write.pending"})),
})


@dataclass(frozen=True, slots=True)
class Assignment:
    task_id: str
    work_type: WorkType
    agent_id: AgentId
    required_tools: frozenset[str]


def validate_roles() -> None:
    if set(ROLES) != set(AgentId):
        raise RoutingRejected("the ten-agent roster must be complete")
    seen: set[WorkType] = set()
    for agent_id, role in ROLES.items():
        if role.agent_id is not agent_id or not role.name or not role.responsibility:
            raise RoutingRejected("agent identity and role metadata mismatch")
        if seen & role.work_types:
            raise RoutingRejected("work type has multiple default owners")
        seen.update(role.work_types)
        if role.can_change_permissions:
            raise RoutingRejected("no agent may change its own or another agent's permissions")
        if role.can_read_blind_data:
            raise RoutingRejected("raw blind data is restricted to isolated execution, not agents")
        if agent_id is not AgentId.A06 and role.can_approve_research:
            raise RoutingRejected("independent research approval is restricted to A06")
    if seen != set(WorkType):
        raise RoutingRejected("every work type must have exactly one default owner")


def route_task(task_id: str, work_type: WorkType, *, required_tools: frozenset[str] = frozenset()) -> Assignment:
    validate_roles()
    if not isinstance(task_id, str) or not task_id or len(task_id) > 64:
        raise RoutingRejected("valid task ID required")
    if type(work_type) is not WorkType or type(required_tools) is not frozenset:
        raise RoutingRejected("typed work type and immutable tool set required")
    owner = next((role for role in ROLES.values() if work_type in role.work_types), None)
    if owner is None:
        raise RoutingRejected("no agent owns this work type")
    if not required_tools <= owner.tool_allowlist:
        raise RoutingRejected("requested tools exceed the role allowlist")
    return Assignment(task_id, work_type, owner.agent_id, required_tools)


def can_access_blind_data(agent_id: AgentId) -> bool:
    if type(agent_id) is not AgentId:
        raise RoutingRejected("typed agent identity required")
    return ROLES[agent_id].can_read_blind_data


def can_approve_research(agent_id: AgentId) -> bool:
    if type(agent_id) is not AgentId:
        raise RoutingRejected("typed agent identity required")
    return ROLES[agent_id].can_approve_research
