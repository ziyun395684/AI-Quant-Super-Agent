import pytest

from poc.scheduler.agent_roster import (
    AgentId, ROLES, RoutingRejected, WorkType, can_access_blind_data,
    can_approve_research, route_task, validate_roles,
)


def test_exact_ten_agent_roster_matches_product_roles():
    validate_roles()
    assert set(ROLES) == set(AgentId)
    assert len(ROLES) == 10


@pytest.mark.parametrize("work_type,expected", [
    (WorkType.ORCHESTRATION, AgentId.A00),
    (WorkType.OPPORTUNITY_SCAN, AgentId.A01),
    (WorkType.HYPOTHESIS, AgentId.A02),
    (WorkType.DATA_RESEARCH, AgentId.A03),
    (WorkType.STRATEGY_IMPLEMENTATION, AgentId.A04),
    (WorkType.BACKTEST, AgentId.A05),
    (WorkType.INDEPENDENT_AUDIT, AgentId.A06),
    (WorkType.RISK_REVIEW, AgentId.A07),
    (WorkType.HISTORICAL_REPLAY, AgentId.A08),
    (WorkType.ASSET_KNOWLEDGE, AgentId.A09),
])
def test_work_types_route_to_their_single_default_owner(work_type, expected):
    assert route_task("task-1", work_type).agent_id is expected


def test_role_tool_allowlist_is_enforced():
    with pytest.raises(RoutingRejected, match="allowlist"):
        route_task("task-1", WorkType.STRATEGY_IMPLEMENTATION,
                   required_tools=frozenset({"broker.live_order"}))


def test_no_agent_reads_raw_blind_data_and_only_a06_reviews():
    assert not can_access_blind_data(AgentId.A06)
    assert can_approve_research(AgentId.A06)
    for agent in AgentId:
        if agent is not AgentId.A06:
            assert not can_access_blind_data(agent)
            assert not can_approve_research(agent)


def test_no_agent_can_change_permissions():
    assert all(not role.can_change_permissions for role in ROLES.values())


def test_mutable_or_untyped_tool_requests_are_rejected():
    with pytest.raises(RoutingRejected):
        route_task("task-1", WorkType.DATA_RESEARCH, required_tools={"filesystem.write"})
    with pytest.raises(RoutingRejected):
        route_task("task-1", "DATA_RESEARCH")


def test_invalid_task_identity_is_rejected():
    with pytest.raises(RoutingRejected):
        route_task("", WorkType.BACKTEST)


def test_role_mapping_cannot_be_modified():
    with pytest.raises(TypeError):
        ROLES[AgentId.A00] = ROLES[AgentId.A06]
