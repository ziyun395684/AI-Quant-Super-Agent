"""Role-routed model invocation: per-role config, key handling, errors and audit."""

from __future__ import annotations

import io
import json
import sqlite3
import urllib.error
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import (
    RoleCallFailed,
    RoleCallRejected,
    RoleMessage,
    RoleModelRouter,
    messages_digest,
)
from poc.security.model_secret_store import LocalModelSecretStore

_FIXTURE_PREFIX = "sk"
SECRET_A = f"{_FIXTURE_PREFIX}-fixture-role-router-aaaa-1111"
SECRET_B = f"{_FIXTURE_PREFIX}-fixture-role-router-bbbb-2222"
NOW = datetime(2026, 12, 16, 2, 0, tzinfo=UTC)


class _Transport:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
    ) -> tuple[int, bytes]:
        self.calls.append(
            {"url": url, "payload": payload, "headers": dict(headers), "timeout": timeout}
        )
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _service(tmp_path: Path) -> RoleModelConfigService:
    store = LocalModelSecretStore(tmp_path / "secrets")
    return RoleModelConfigService(tmp_path / "config.sqlite3", store)


def _configure(
    service: RoleModelConfigService,
    agent_id: str,
    *,
    base_url: str = "https://api.example.com/v1",
    model: str = "model-a",
    provider: str = "openai_compatible",
    api_key: str | None = SECRET_A,
    enabled: bool = True,
    temperature: float = 0.3,
    max_tokens: int = 256,
    timeout_seconds: float = 5.0,
) -> None:
    service.update_role(
        agent_id,
        provider=provider,
        base_url=base_url,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        enabled=enabled,
        api_key=api_key,
    )


def _body(content: str = "reply text", *, usage: Any = None) -> bytes:
    payload: dict[str, Any] = {"choices": [{"message": {"content": content}}]}
    if usage is not None:
        payload["usage"] = usage
    return json.dumps(payload).encode("utf-8")


def _audits(service: RoleModelConfigService) -> list[sqlite3.Row]:
    with closing(sqlite3.connect(service.database)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT agent_id, action, actor, detail_json, created_at "
            "FROM role_model_config_audits ORDER BY audit_id"
        ).fetchall()


def _messages() -> list[RoleMessage]:
    return [
        RoleMessage("system", "你是研究助手。"),
        RoleMessage("user", "请给出一个候选假设。"),
    ]


@pytest.mark.parametrize(
    "provider,base_url,key",
    [
        ("openai_compatible", "https://api.example.com/v1", SECRET_A),
        ("ollama", "http://127.0.0.1:11434/v1", None),
    ],
)
def test_v33_t08_default_router_closed(tmp_path, monkeypatch, provider, base_url, key):
    service = _service(tmp_path)
    _configure(service, "A02", provider=provider, base_url=base_url, api_key=key)
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        pytest.fail("legacy router attempted real transport")

    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    monkeypatch.setattr(service.secrets, "get", forbidden)
    router = RoleModelRouter(service)
    with pytest.raises(RoleCallRejected, match="call_gate"):
        router.invoke("A02", _messages())
    with pytest.raises(RoleCallRejected, match="call_gate"):
        router.preflight("A02")
    assert not calls


def test_invoke_routes_to_role_config_and_reports_metadata(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", temperature=0.4, max_tokens=128)
    transport = _Transport(
        [(200, _body("候选假设正文", usage={"prompt_tokens": 12, "completion_tokens": 5}))]
    )
    router = RoleModelRouter(service, transport=transport, clock=lambda: NOW)
    messages = _messages()
    reply = router.invoke("A02", messages, actor="TEST-ACTOR")
    assert reply.agent_id == "A02"
    assert reply.provider == "openai_compatible"
    assert reply.model == "model-a"
    assert reply.content == "候选假设正文"
    assert reply.status_code == 200
    assert reply.latency_ms >= 0
    assert reply.prompt_digest == messages_digest(messages)
    assert reply.response_digest == sha256("候选假设正文".encode()).hexdigest()
    assert reply.input_tokens == 12
    assert reply.output_tokens == 5
    assert reply.called_at == NOW.isoformat()
    assert reply.to_payload()["promptDigest"] == reply.prompt_digest
    assert reply.model_source == reply.to_payload()["modelSource"] == "TEST_TRANSPORT"
    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call["url"] == "https://api.example.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == f"Bearer {SECRET_A}"
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["timeout"] == 5.0
    assert call["payload"] == {
        "model": "model-a",
        "messages": [
            {"role": "system", "content": "你是研究助手。"},
            {"role": "user", "content": "请给出一个候选假设。"},
        ],
        "temperature": 0.4,
        "max_tokens": 128,
        "stream": False,
    }
    rows = [row for row in _audits(service) if row["action"] == "invoked"]
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail_json"])
    assert rows[0]["agent_id"] == "A02"
    assert rows[0]["actor"] == "TEST-ACTOR"
    assert detail["ok"] is True
    assert detail["provider"] == "openai_compatible"
    assert detail["model"] == "model-a"
    assert detail["statusCode"] == 200
    assert detail["promptDigest"] == reply.prompt_digest
    assert detail["responseDigest"] == reply.response_digest
    assert detail["inputTokens"] == 12
    assert detail["outputTokens"] == 5
    raw = rows[0]["detail_json"] + service.database.read_bytes().decode("latin-1")
    assert SECRET_A not in raw
    assert "候选假设正文" not in rows[0]["detail_json"]
    assert "请给出一个候选假设" not in rows[0]["detail_json"]


def test_roles_route_to_independent_configs_and_keys(tmp_path):
    service = _service(tmp_path)
    _configure(
        service,
        "A02",
        base_url="https://research.example.com/v1",
        model="research-model",
        api_key=SECRET_A,
    )
    _configure(
        service,
        "A03",
        base_url="https://data.example.com/v1",
        model="data-model",
        provider="deepseek",
        api_key=SECRET_B,
    )
    transport = _Transport([(200, _body("reply-two")), (200, _body("reply-three"))])
    router = RoleModelRouter(service, transport=transport)
    first = router.invoke("A02", _messages())
    second = router.invoke("A03", _messages())
    assert (first.model, first.provider) == ("research-model", "openai_compatible")
    assert (second.model, second.provider) == ("data-model", "deepseek")
    assert transport.calls[0]["url"] == "https://research.example.com/v1/chat/completions"
    assert transport.calls[1]["url"] == "https://data.example.com/v1/chat/completions"
    assert transport.calls[0]["headers"]["Authorization"] == f"Bearer {SECRET_A}"
    assert transport.calls[1]["headers"]["Authorization"] == f"Bearer {SECRET_B}"
    assert transport.calls[0]["payload"]["model"] == "research-model"
    assert transport.calls[1]["payload"]["model"] == "data-model"


def test_conflicting_same_server_model_configs_do_not_leak(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", api_key=SECRET_A)
    _configure(service, "A06", model="model-b", api_key=SECRET_B)
    transport = _Transport([(200, _body("a")), (200, _body("b"))])
    router = RoleModelRouter(service, transport=transport)
    router.invoke("A02", _messages())
    router.invoke("A06", _messages())
    assert "Bearer " + SECRET_A not in json.dumps(transport.calls[1]["headers"])
    assert transport.calls[1]["payload"]["model"] == "model-b"


def test_preflight_and_pre_call_rejections(tmp_path):
    service = _service(tmp_path)
    router = RoleModelRouter(service, transport=_Transport([]))
    with pytest.raises(RoleCallRejected, match="unknown agent"):
        router.invoke("A99", _messages())
    with pytest.raises(RoleCallRejected, match="尚未配置"):
        router.invoke("A01", _messages())
    with pytest.raises(RoleCallRejected, match="尚未配置"):
        router.preflight("A01")

    _configure(service, "A02", enabled=False)
    with pytest.raises(RoleCallRejected, match="已停用"):
        router.invoke("A02", _messages())

    _configure(service, "A03", enabled=True)
    service.secrets.delete("role-model-A03")
    with pytest.raises(RoleCallRejected, match="缺少 API 密钥"):
        router.preflight("A03")

    _configure(service, "A04", enabled=True)
    (service.secrets.root / "role-model-A04.secret").write_bytes(b"corrupted")
    with pytest.raises(RoleCallRejected, match="不可读取"):
        router.invoke("A04", _messages())

    _configure(
        service,
        "A05",
        provider="ollama",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen2.5:7b",
        api_key=None,
        enabled=True,
    )
    config = router.preflight("A05")
    assert config.provider == "ollama"
    transport = _Transport([(200, _body("local reply"))])
    router_local = RoleModelRouter(service, transport=transport)
    reply = router_local.invoke("A05", _messages())
    assert reply.content == "local reply"
    assert "Authorization" not in transport.calls[0]["headers"]


@pytest.mark.parametrize(
    ("messages", "message"),
    [
        ([], "1-32"),
        ("not a list", "sequence"),
        ([{"role": "user", "content": "x"}], "RoleMessage"),
        ([RoleMessage("tool", "content")], "unsupported role"),
        ([RoleMessage("user", "   ")], "must not be empty"),
        ([RoleMessage("user", "hello\x00world")], "control characters"),
        ([RoleMessage("user", "x" * 32_001)], "too long"),
        ([RoleMessage("user", "ok")] * 33, "1-32"),
        ([RoleMessage("user", "a" * 30_000)] * 3, "total length"),
    ],
)
def test_message_validation_rejects_before_transport(tmp_path, messages, message):
    service = _service(tmp_path)
    _configure(service, "A02")
    transport = _Transport([])
    router = RoleModelRouter(service, transport=transport)
    with pytest.raises(RoleCallRejected, match=message):
        router.invoke("A02", messages)
    assert transport.calls == []


@pytest.mark.parametrize("actor", ["", "   ", "bad\nactor", "x" * 65, 12])
def test_actor_validation_rejects_before_transport(tmp_path, actor):
    service = _service(tmp_path)
    _configure(service, "A02")
    transport = _Transport([])
    router = RoleModelRouter(service, transport=transport)
    with pytest.raises(RoleCallRejected, match="actor"):
        router.invoke("A02", _messages(), actor=actor)
    assert transport.calls == []


def test_router_requires_config_service_instance(tmp_path):
    with pytest.raises(RoleCallRejected, match="RoleModelConfigService"):
        RoleModelRouter(object())  # type: ignore[arg-type]


def test_http_error_and_redirect_are_sanitized_and_audited(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02")
    error_body = json.dumps({"error": {"message": f"invalid api key {SECRET_A}"}}).encode("utf-8")
    http_error = urllib.error.HTTPError(
        "https://api.example.com/v1/chat/completions",
        500,
        "Server Error",
        {},
        io.BytesIO(error_body),
    )
    redirect_error = urllib.error.HTTPError(
        "https://api.example.com/v1/chat/completions",
        302,
        "Found",
        {},
        io.BytesIO(b""),
    )
    transport = _Transport(
        [
            http_error,
            redirect_error,
            (302, b""),
            (401, error_body),
        ]
    )
    router = RoleModelRouter(service, transport=transport)
    with pytest.raises(RoleCallFailed, match="HTTP 500") as first:
        router.invoke("A02", _messages())
    assert SECRET_A not in str(first.value)
    assert "***" in str(first.value)
    with pytest.raises(RoleCallFailed, match="重定向"):
        router.invoke("A02", _messages())
    with pytest.raises(RoleCallFailed, match="重定向"):
        router.invoke("A02", _messages())
    with pytest.raises(RoleCallFailed, match="HTTP 401") as fourth:
        router.invoke("A02", _messages())
    assert SECRET_A not in str(fourth.value)
    rows = [
        json.loads(row["detail_json"]) for row in _audits(service) if row["action"] == "invoked"
    ]
    assert [row["ok"] for row in rows] == [False, False, False, False]
    assert [row["reason"] for row in rows] == [
        "http_error",
        "redirect",
        "redirect",
        "http_error",
    ]
    assert [row["statusCode"] for row in rows] == [500, 302, 302, 401]
    assert all(SECRET_A not in json.dumps(row) for row in rows)


def test_timeout_url_and_os_errors_are_classified(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02")
    transport = _Transport(
        [
            TimeoutError("slow"),
            urllib.error.URLError(TimeoutError("slow")),
            urllib.error.URLError(f"refused {SECRET_A}"),
            OSError("network down"),
        ]
    )
    router = RoleModelRouter(service, transport=transport)
    with pytest.raises(RoleCallFailed, match="超时"):
        router.invoke("A02", _messages())
    with pytest.raises(RoleCallFailed, match="超时"):
        router.invoke("A02", _messages())
    with pytest.raises(RoleCallFailed, match="无法连接") as third:
        router.invoke("A02", _messages())
    assert SECRET_A not in str(third.value)
    with pytest.raises(RoleCallFailed, match="无法连接"):
        router.invoke("A02", _messages())
    rows = [
        json.loads(row["detail_json"]) for row in _audits(service) if row["action"] == "invoked"
    ]
    assert [row["reason"] for row in rows] == ["timeout", "timeout", "network", "network"]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"\xff\xfe",
        b"[]",
        b'{"choices": []}',
        b'{"choices": [{"message": {}}]}',
        b'{"choices": [{"message": {"content": "   "}}]}',
        json.dumps({"choices": [{"message": {"content": "x" * 32_001}}]}).encode(),
    ],
)
def test_invalid_response_bodies_fail_and_are_audited(tmp_path, body):
    service = _service(tmp_path)
    _configure(service, "A02")
    router = RoleModelRouter(service, transport=_Transport([(200, body)]))
    with pytest.raises(RoleCallFailed):
        router.invoke("A02", _messages())
    rows = [
        json.loads(row["detail_json"]) for row in _audits(service) if row["action"] == "invoked"
    ]
    assert rows[-1]["ok"] is False
    assert rows[-1]["reason"] == "invalid_response"
    assert rows[-1]["statusCode"] == 200


def test_usage_tokens_are_optional_and_strict(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02")
    transport = _Transport(
        [
            (200, _body("no usage")),
            (200, _body("bad usage", usage={"prompt_tokens": -1, "completion_tokens": 2})),
            (200, _body("bool usage", usage={"prompt_tokens": True, "completion_tokens": 2})),
            (200, _body("str usage", usage={"prompt_tokens": "3", "completion_tokens": "4"})),
        ]
    )
    router = RoleModelRouter(service, transport=transport)
    for _ in range(4):
        reply = router.invoke("A02", _messages())
        assert reply.input_tokens is None
        assert reply.output_tokens is None


def test_messages_digest_is_deterministic_and_sensitive():
    first = _messages()
    assert messages_digest(first) == messages_digest(_messages())
    assert messages_digest(first) != messages_digest(
        [RoleMessage("system", "你是研究助手。"), RoleMessage("user", "另一个问题")]
    )
    assert messages_digest(first) != messages_digest(
        [RoleMessage("user", "你是研究助手。"), RoleMessage("user", "请给出一个候选假设。")]
    )
    with pytest.raises(RoleCallRejected):
        messages_digest("bad")


@pytest.fixture
def v33_t09_host(tmp_path, monkeypatch):
    from dataclasses import replace
    from datetime import timedelta

    from sqlalchemy import create_engine

    from poc.budget.ledger import BudgetLedger
    from poc.model_gateway.call_gate import CallGate, CallPolicy, CallRequest, PriceQuote
    from poc.model_gateway.research_roles import (
        ControlledResearchRoles,
        FixtureRoleTransport,
        ResearchRoleRequest,
        config_binding,
    )
    from poc.scheduler.agent_roster import AgentId
    from poc.security.approval import BoundApprovalLedger
    from poc.security.authz import ServerAuthorizer
    from poc.security.control import SafetyControl

    service = _service(tmp_path)
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'gate.db'}")
    services = ("executor", "scheduler")
    control = SafetyControl(engine, services=services, local_fixture=True)
    control.initialize()
    approvals = BoundApprovalLedger(
        engine,
        ServerAuthorizer(lambda _: None),
        verify_execution_start=lambda *_: True,
        verify_execution_result=lambda *_: True,
    )
    approvals.initialize()
    budget = BudgetLedger(engine)
    budget.initialize()
    scopes = {"project": "project-a", "task": "task-a"}
    for name in services:
        control.acknowledge_stopped(service_id=name, fencing_token=control.snapshot().fencing_token)
    fence = control.recover(actor="alice", reason="fixture", human_confirmed=True).fencing_token
    control.set_operation_mode("AUTONOMOUS", actor="alice", reason="fixture", human_confirmed=True)
    now = datetime.now(UTC)
    scopes.update(global_monthly=now.strftime("%Y-%m"), global_daily=now.date().isoformat())
    for tier, key in scopes.items():
        budget.configure(tier, key, 100)

    def forbidden(*args, **kwargs):
        pytest.fail("actual HTTP or secret read attempted")

    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr(LocalModelSecretStore, "get", forbidden)

    def create(role, replies, *, configured=True):
        if configured:
            _configure(service, role)
        request = ResearchRoleRequest("m1", 1, "task-a", "call-a", AgentId(role), (_T09_REF,))
        sent, permits = [], {}

        def fixture(req, payload):
            sent.append((req, payload))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply, 4, 2

        transport = FixtureRoleTransport(fixture)

        def policy(conn, req):
            return CallPolicy(
                permits[req.attempt].authorization_digest,
                PriceQuote("v1", 0, 0, 0),
                True,
                "l1",
                2,
                10000,
            )

        gate = CallGate(control, approvals, budget, policy=policy, transport=transport)
        gate.initialize()
        adapter = ControlledResearchRoles(service, gate, request)

        def permit(attempt, digest):
            endpoint, version = config_binding(service.get_role(role))
            req = CallRequest(
                "m1",
                "1",
                "task-a",
                role,
                attempt,
                "commander",
                endpoint,
                "model-a",
                "research-role",
                digest,
                tuple(sorted(scopes.items())),
                version,
                "v1",
                fence,
                "l1",
                now + timedelta(minutes=10),
                None,
                4000,
                256,
            )
            permits[attempt] = req
            return req

        return adapter, request, permit, sent, transport, gate, replace

    return create


_T09_REF = sha256(b"authorized test reference").hexdigest()
_T09_VALID = [
    ("A00", b'{"decision":"SELECT","ref":"ref-1"}'),
    ("A01", b'{"ref":"ref-1"}'),
    ("A02", b'{"ref":"ref-1","method":"MOMENTUM"}'),
    ("A04", b'{"operator":"MOMENTUM","window":2}'),
    ("A09", b'{"ref":"ref-1","disposition":"KEEP"}'),
]


@pytest.mark.parametrize("role,valid", _T09_VALID)
@pytest.mark.parametrize(
    "case", ["valid", "extra", "unauthorized", "bad_json", "timeout", "unavailable"]
)
def test_v33_t09_five_roles(v33_t09_host, role, valid, case):
    from poc.model_gateway.research_roles import ResearchRoleRejected

    valid = valid.replace(b"ref-1", _T09_REF.encode())
    raw = valid
    if case == "extra":
        raw = valid[:-1] + b',"qualified":true}'
    elif case == "unauthorized":
        raw = (
            valid.replace(_T09_REF.encode(), b"not-approved")
            if role != "A04"
            else valid[:-1] + b',"ref":"not-approved"}'
        )
    elif case == "bad_json":
        raw = valid[:-1] + b",}"
    elif case == "timeout":
        raw = TimeoutError("secret must not appear")
    adapter, request, permit, sent, _, gate, _ = v33_t09_host(
        role, [raw, valid], configured=case != "unavailable"
    )
    if case in ("valid", "bad_json"):
        result = adapter.invoke(request, permit=permit)
        assert result.model_source == "TEST_TRANSPORT"
        assert result.decision == json.loads(valid)
        assert result.response_digest == sha256(valid).hexdigest()
        assert result.usage.input_tokens == 4 and result.usage.output_tokens == 2
        assert result.artifact_ref and result.prompt_digest and result.schema
        assert len(sent) == (2 if case == "bad_json" else 1)
        assert adapter.invoke(request, permit=permit) == result
        assert len(sent) == (2 if case == "bad_json" else 1)
    else:
        with pytest.raises((ResearchRoleRejected, RoleCallRejected)) as error:
            adapter.invoke(request, permit=permit)
        assert "secret must not appear" not in str(error.value)
        assert len(sent) == (0 if case == "unavailable" else 1)
    assert all(
        SECRET_A.encode() not in payload and b"not-approved" not in payload for _, payload in sent
    )
    with gate.engine.connect() as conn:
        metadata = conn.exec_driver_sql(
            "SELECT request_metadata, state FROM aqs_model_call_intent"
        ).all()
    assert len(metadata) == len(sent)
    assert SECRET_A not in str(metadata) and "secret must not appear" not in str(metadata)
    if case == "bad_json":
        assert len({req.intent_key for req, _ in sent}) == 2
        assert [req.attempt for req, _ in sent] == [1, 2]
        assert all(state == "SETTLED" for _, state in metadata)


@pytest.mark.parametrize("damage", ["missing", "tamper"])
def test_v33_t09_context_and_artifact_integrity(v33_t09_host, damage):
    from poc.model_gateway.research_roles import ControlledResearchRoles, ResearchRoleRejected

    role, raw = _T09_VALID[0]
    raw = raw.replace(b"ref-1", _T09_REF.encode())
    adapter, request, permit, sent, transport, gate, replace = v33_t09_host(role, [raw])
    with pytest.raises(ResearchRoleRejected):
        adapter.invoke(replace(request, refs=(SECRET_A,)), permit=permit)
    with pytest.raises(ResearchRoleRejected):
        ControlledResearchRoles(adapter._router.configs, gate, replace(request, refs=(SECRET_A,)))
    assert not sent
    adapter.invoke(request, permit=permit)
    if damage == "missing":
        transport._artifacts.clear()
    else:
        key = next(iter(transport._artifacts))
        transport._artifacts[key] = b'{"decision":"NO_OP","ref":null}'
    with pytest.raises(ResearchRoleRejected):
        adapter.invoke(request, permit=permit)
    assert len(sent) == 1


@pytest.mark.parametrize("raw", [b"", b'{"ref":"bad",}', b'{"ref":"bad","ref":"bad"}', b"not json"])
def test_v33_t09_no_unsafe_repair(v33_t09_host, raw):
    from poc.model_gateway.research_roles import ResearchRoleRejected

    adapter, request, permit, sent, *_ = v33_t09_host("A01", [raw])
    with pytest.raises(ResearchRoleRejected):
        adapter.invoke(request, permit=permit)
    assert len(sent) == 1


def test_v33_t09_repair_exhausted(v33_t09_host):
    from poc.model_gateway.research_roles import ResearchRoleRejected

    raw = b'{"ref":"' + _T09_REF.encode() + b'",}'
    adapter, request, permit, sent, *_ = v33_t09_host("A01", [raw, raw])
    with pytest.raises(ResearchRoleRejected, match="exhausted"):
        adapter.invoke(request, permit=permit)
    assert len(sent) == 2


def test_v33_t09_changed_config_rejects(v33_t09_host):
    from poc.model_gateway.research_roles import ResearchRoleRejected

    adapter, request, permit, sent, *_ = v33_t09_host("A01", [])

    def changed(attempt, digest):
        authorization = permit(attempt, digest)
        # Inject the concurrent persisted metadata change without touching secrets.
        with closing(sqlite3.connect(adapter._router.configs.database)) as conn:
            conn.execute(
                "UPDATE role_model_configs SET model='changed', revision=revision+1 WHERE agent_id='A01'"
            )
            conn.commit()
        return authorization

    with pytest.raises(ResearchRoleRejected, match="configuration"):
        adapter.invoke(request, permit=changed)
    assert not sent


def test_v33_t09_explicit_mock_and_deterministic_roles(v33_t09_host):
    from poc.model_gateway.lab_roles import LabModelRequest, LabRoleGateway
    from poc.model_gateway.offline import Denied, Fixture, Outcome, Usage
    from poc.model_gateway.research_roles import MockResearchRoles, ResearchRoleRejected
    from poc.scheduler.agent_roster import AgentId

    _, request, _, sent, _, gate, replace = v33_t09_host("A01", [])
    raw = b'{"ref":"' + _T09_REF.encode() + b'"}'
    gateway = LabRoleGateway(
        gate.control,
        fence=gate.control.snapshot().fencing_token,
        mission_id=request.mission_id,
        mock=lambda *_: Fixture(Outcome.RESPONSE, "mock", raw.decode(), Usage(4, 2)),
    )
    result = MockResearchRoles(gateway, request).invoke(request)
    assert result.model_source == "MOCK" and result.decision == json.loads(raw)
    assert result.artifact_ref.startswith("lab-call:") and not sent
    forged = LabModelRequest(
        "forged",
        request.mission_id,
        1,
        request.task_id,
        request.role,
        request.refs,
        source="TEST_TRANSPORT",
    )
    with pytest.raises(Denied):
        gateway.invoke(forged)
    for role in (AgentId.A03, AgentId.A05, AgentId.A06, AgentId.A07, AgentId.A08):
        with pytest.raises(ResearchRoleRejected):
            replace(request, role=role)


# X-01 offline guards. The live loopback run is separate from this suite.
@pytest.fixture
def v33_t12_host(tmp_path, monkeypatch):
    from scripts._x01_loopback import SYNTHETIC_REF
    from scripts.t12_x01_probe import Host

    def forbidden(*args, **kwargs):
        pytest.fail("offline guard tried socket or secret access")

    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setattr(LocalModelSecretStore, "get", forbidden)
    sends = []

    def fixture(request, payload):
        sends.append(request.intent_key)
        return json.dumps({"ref": SYNTHETIC_REF}).encode(), 10, 4

    host = Host(tmp_path, {"A01": 41001, "A04": 41004}, fixture)
    try:
        yield host, sends
    finally:
        host.close()


@pytest.mark.parametrize(
    "change",
    [
        "actor",
        "endpoint",
        "permission_version",
        "model",
        "lease",
        "purpose",
        "price_version",
        "approval_id",
    ],
)
def test_v33_t12_binding(v33_t12_host, change):
    from dataclasses import replace

    from poc.model_gateway.call_gate import CallRejected
    from poc.security.paid_call import PaidCallRejected

    host, sends = v33_t12_host
    plan = host.plan("guard")
    forged = replace(plan.call, **{change: None if change == "approval_id" else "unapproved"})
    with pytest.raises((CallRejected, PaidCallRejected)):
        host.gate.invoke(forged, plan.payload)
    assert not sends and host.gate.recorded_result(plan.call) is None
    assert host.snapshot()["accounts_zero"]


def test_v33_t12_settlement_and_replay(v33_t12_host):
    host, sends = v33_t12_host
    plan = host.plan("control")
    first = host.invoke(plan)
    assert first.model_source == "TEST_TRANSPORT" and host.invoke(plan) == first
    assert sends == [plan.call.intent_key]
    assert host.gate.recorded_result(plan.call).state == "SETTLED"
    assert host.snapshot()["accounts_zero"]


@pytest.mark.parametrize("change", ["stop", "revoked"])
def test_v33_t12_pre_dispatch(v33_t12_host, change):
    host, sends = v33_t12_host
    plan = host.plan("cancel")
    assert host.gate.reserve(plan.call, plan.payload).state == "RESERVED"
    if change == "stop":
        host.stop()
    else:
        host.revoke(plan)
    assert host.gate.dispatch(plan.call, plan.payload).state == "CANCELLED"
    assert not sends and host.snapshot()["accounts_zero"]


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308, 401, 500])
def test_v33_t12_no_redirects_or_http_retries(code):
    from scripts._x01_loopback import checked_response

    with pytest.raises(ValueError, match="refused"):
        checked_response(code, b"{}")


def test_v33_t12_isolated_fixture_requires_offline(monkeypatch):
    from scripts.t12_x01_probe import offline

    monkeypatch.setenv("LAB_OFFLINE", "0")
    with pytest.raises(ValueError):
        offline()
