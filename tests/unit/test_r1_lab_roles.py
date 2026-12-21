from dataclasses import replace

import pytest
from sqlalchemy import create_engine, text

from poc.model_gateway.lab_roles import LabModelRequest, LabRoleGateway
from poc.model_gateway.offline import Denied, Fixture, InvalidOutput, Outcome, Usage
from poc.scheduler.agent_roster import AgentId
from poc.security.control import OperationBlocked, SafetyControl


@pytest.fixture
def lab(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'lab-model.db'}")
    control = SafetyControl(engine, services=("scheduler",), local_fixture=True)
    control.initialize()
    control.acknowledge_stopped(service_id="scheduler", fencing_token=0)
    running = control.recover(actor="test", reason="isolated lab", human_confirmed=True)

    def gateway(mock=None):
        return LabRoleGateway(control, fence=running.fencing_token, mission_id="m1", mock=mock)

    try:
        yield control, gateway
    finally:
        engine.dispose()


def request_for(role=AgentId.A00, **changes):
    return replace(LabModelRequest("call-1", "m1", 1, "task-1", role, ("r1",)), **changes)


def reply(raw, usage=None):
    return Fixture(Outcome.RESPONSE, "review", raw, usage if usage is not None else Usage(3, 5))


def test_roles_route_distinct_prompts_and_persist_only_metadata(lab):
    control, gateway = lab
    fixtures = {
        AgentId.A00: '{"decision":"SELECT","ref":"r1"}',
        AgentId.A01: '{"ref":"r1"}',
        AgentId.A02: '{"ref":"r1","method":"REVERSION"}',
        AgentId.A04: '{"operator":"MOMENTUM","window":2}',
        AgentId.A09: '{"ref":"r1","disposition":"REJECT"}',
    }
    prompts = []

    def mock(request, messages):
        prompts.append(messages[0].content)
        return reply(fixtures[request.role])

    service = gateway(mock)
    replies = [service.invoke(request_for(role, call_id=role.value)) for role in fixtures]
    assert len(set(prompts)) == len({item.prompt_digest for item in replies}) == 5
    assert replies[3].decision == {"operator": "MOMENTUM", "window": 2}
    assert all(item.request.source == "MOCK" and item.model_id == "lab-mock-v1" for item in replies)
    with control.engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM aqs_lab_model_calls")).mappings().all()
    assert {row["response_digest"] for row in rows} == {item.response_digest for item in replies}
    assert all(row["status"] == "ACCEPTED" and row["output_tokens"] == 5 for row in rows)
    assert not any(raw in repr(rows) for raw in fixtures.values())


@pytest.mark.parametrize(
    ("role", "value"),
    [
        (AgentId.A00, '{"decision":"SELECT","ref":"invented"}'),
        (AgentId.A00, '{"decision":"NO_OP","ref":null,"command":"x"}'),
        (AgentId.A01, '{"ref":"r1","ref":"r1"}'),
        (AgentId.A02, '{"ref":"r1","method":[]}'),
        (AgentId.A04, '{"operator":"MOMENTUM","window":true}'),
        (AgentId.A04, '{"operator":"MOMENTUM","window":61}'),
        (AgentId.A04, '{"operator":"MOMENTUM","window":12}'),
        (AgentId.A09, '{"ref":"r1","disposition":"PROMOTE"}'),
        (AgentId.A09, "not-json"),
        (AgentId.A01, '"' + "x" * 512 + '"'),
    ],
)
def test_malformed_response_is_not_replayed(lab, role, value):
    _, gateway = lab
    request = request_for(role)
    with pytest.raises(InvalidOutput):
        gateway(lambda *_: reply(value)).invoke(request)
    with pytest.raises(Denied, match="already reserved"):
        gateway(lambda *_: pytest.fail("replayed failed call")).invoke(request)


def test_noop_is_allowed_with_empty_candidates(lab):
    _, gateway = lab
    result = gateway(lambda *_: reply('{"decision":"NO_OP","ref":null}')).invoke(
        request_for(refs=())
    )
    assert result.decision == {"decision": "NO_OP", "ref": None}


def test_no_real_network_for_zero_budget_unconfigured_mock_or_stop(lab, monkeypatch):
    control, gateway = lab
    sent = []
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kw: sent.append(args))
    monkeypatch.setattr("socket.create_connection", lambda *args, **kw: sent.append(args))
    mock = lambda *_: pytest.fail("mock must not be called")
    with pytest.raises(Denied):
        gateway(mock).invoke(request_for(source="REAL"))
    with pytest.raises(Denied):
        gateway().invoke(request_for())
    control.stop(actor="test", reason="test stop")
    with pytest.raises(OperationBlocked):
        gateway(mock).invoke(request_for())
    with pytest.raises(Denied):
        gateway(mock).invoke(request_for(source="REAL"))
    assert sent == []


def test_stop_during_mock_withholds_response(lab):
    control, gateway = lab

    def mock(*_):
        control.stop(actor="test", reason="stop before publishing")
        return reply('{"ref":"r1"}')

    with pytest.raises(OperationBlocked):
        gateway(mock).invoke(request_for(AgentId.A01))
    with control.engine.connect() as conn:
        assert (
            conn.execute(text("SELECT status FROM aqs_lab_model_calls")).scalar_one() == "RESERVED"
        )


def test_quotas_survive_new_gateway_and_round_ceiling(lab):
    _, gateway = lab

    def mock(*_):
        return reply('{"decision":"NO_OP","ref":null}')

    for call in range(12):
        gateway(mock).invoke(request_for(call_id=f"call-{call}", refs=()))
    with pytest.raises(Denied, match="quota"):
        gateway(mock).invoke(request_for(call_id="call-12", refs=()))
    assert (
        gateway(mock).invoke(request_for(call_id="next", round_no=2)).decision["decision"]
        == "NO_OP"
    )
    with pytest.raises(Denied):
        gateway(mock).invoke(request_for(call_id="call-13", round_no=4))


def test_long_input_reserves_units_independently_of_call_count(lab):
    _, gateway = lab
    mock = gateway(lambda *_: reply('{"decision":"NO_OP","ref":null}'))
    refs = ("a" * 64, "b" * 64, "c" * 64)
    for call in range(10):
        mock.invoke(request_for(call_id=f"call-{call}", refs=refs))
    with pytest.raises(Denied, match="quota"):
        mock.invoke(request_for(call_id="call-10", refs=refs))


def test_timeout_and_usage_overflow_are_rejected(lab, monkeypatch):
    _, gateway = lab
    valid = '{"ref":"r1"}'
    with pytest.raises(InvalidOutput):
        gateway(lambda *_: reply(valid, Usage(3, 513))).invoke(request_for(AgentId.A01))
    time = iter((1, 4))
    monkeypatch.setattr("poc.model_gateway.lab_roles.monotonic", lambda: next(time))
    with pytest.raises(InvalidOutput):
        gateway(lambda *_: reply(valid)).invoke(request_for(AgentId.A01, call_id="late"))
