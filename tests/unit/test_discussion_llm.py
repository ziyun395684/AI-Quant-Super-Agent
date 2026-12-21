"""Role-model-generated statements in local synthetic discussions."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

import pytest

from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleModelRouter, messages_digest
from poc.scheduler.agent_roster import AgentId
from poc.scheduler.discussion import DiscussionRejected, DiscussionStatus, SyntheticDiscussion
from poc.scheduler.discussion_llm import (
    DiscussionModelRejected,
    DiscussionModelStatement,
    build_discussion_messages,
    generate_statement_with_role_model,
    parse_llm_claim,
)
from poc.security.model_secret_store import LocalModelSecretStore

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 16, 3, 0, tzinfo=UTC)
_FIXTURE_PREFIX = "sk"
SECRET_A = f"{_FIXTURE_PREFIX}-fixture-discussion-a-1111"
SECRET_B = f"{_FIXTURE_PREFIX}-fixture-discussion-b-2222"
CLAIM_A = "建议先用本地日线样本检验动量条件是否具备预注册价值。"
CLAIM_B = "独立审计要求补充样本外区间与费用压力证据后再决定是否预注册。"
PARTICIPANTS = frozenset({AgentId.A02, AgentId.A06})


class _Transport:
    def __init__(self, responses: Any) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
    ) -> tuple[int, bytes]:
        self.calls.append(
            {"url": url, "payload": payload, "headers": dict(headers), "timeout": timeout}
        )
        model = payload["model"]
        item = (
            self.responses.get(model) if isinstance(self.responses, dict) else self.responses.pop(0)
        )
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, tuple):
            return item
        return (
            200,
            json.dumps({"choices": [{"message": {"content": item}}]}, ensure_ascii=False).encode(),
        )


def _service(tmp_path: Path) -> RoleModelConfigService:
    return RoleModelConfigService(
        tmp_path / "config.sqlite3", LocalModelSecretStore(tmp_path / "secrets")
    )


def _configure(
    service: RoleModelConfigService,
    agent_id: str,
    *,
    model: str,
    api_key: str,
    base_url: str = "https://api.example.com/v1",
    enabled: bool = True,
) -> None:
    service.update_role(
        agent_id,
        provider="openai_compatible",
        base_url=base_url,
        model=model,
        enabled=enabled,
        api_key=api_key,
    )


@pytest.fixture()
def discussion(tmp_path):
    store = SyntheticDiscussion(tmp_path / "discussion.sqlite3")
    yield store
    store.engine.dispose()


def _open(discussion: SyntheticDiscussion, *, participants=PARTICIPANTS, max_rounds=3) -> str:
    session = discussion.open_session(
        "本地日线动量假设是否值得预注册",
        "判断动量假设是否具备进入预注册流程的价值",
        "记录明确结论或保留分歧并形成任务草案",
        participants,
        max_rounds=max_rounds,
        now=NOW,
    )
    return str(session["session_id"])


def _claim_body(claim: str) -> str:
    return json.dumps({"claim": claim}, ensure_ascii=False)


def test_statement_is_generated_with_role_model_and_recorded(discussion, tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", api_key=SECRET_A)
    transport = _Transport({"model-a": _claim_body(CLAIM_A)})
    router = RoleModelRouter(service, transport=transport)
    session_id = _open(discussion)
    before = discussion.load(session_id)
    produced = generate_statement_with_role_model(
        discussion,
        session_id,
        AgentId.A02,
        router,
        evidence_refs=("local-csv:600000",),
        actor="TEST-ACTOR",
        now=NOW,
    )
    assert isinstance(produced, DiscussionModelStatement)
    assert produced.session_id == session_id
    assert produced.agent_id == "A02"
    assert produced.provider == "openai_compatible"
    assert produced.model == "model-a"
    assert produced.claim == CLAIM_A
    assert produced.round_no == 1
    assert produced.evidence_refs == ("local-csv:600000",)
    assert produced.prompt_digest == messages_digest(build_discussion_messages(before, AgentId.A02))
    assert produced.response_digest == sha256(_claim_body(CLAIM_A).encode("utf-8")).hexdigest()
    assert produced.latency_ms >= 0
    assert transport.calls[0]["payload"]["model"] == "model-a"
    assert transport.calls[0]["headers"]["Authorization"] == f"Bearer {SECRET_A}"
    system = transport.calls[0]["payload"]["messages"][0]["content"]
    assert "A02" in system
    assert "Research Agent" in system
    assert '{"claim": "..."}' in system
    assert "不得声称已运行回测" in system
    after = discussion.load(session_id)
    assert len(after["statements"]) == 1
    statement = after["statements"][0]
    assert statement["statement_id"] == produced.statement_id
    assert statement["agent_id"] == "A02"
    assert statement["claim"] == CLAIM_A
    assert statement["evidence_refs"] == ["local-csv:600000"]
    assert len(produced.signature) == 16
    closed = discussion.close_round(session_id, now=NOW)
    assert closed["status"] is DiscussionStatus.OPEN
    assert closed["round"] == 2


def test_participants_use_own_models_and_see_prior_statements(discussion, tmp_path):
    service = _service(tmp_path)
    _configure(
        service,
        "A02",
        model="research-model",
        api_key=SECRET_A,
        base_url="https://research.example.com/v1",
    )
    _configure(
        service,
        "A06",
        model="audit-model",
        api_key=SECRET_B,
        base_url="https://audit.example.com/v1",
    )
    transport = _Transport(
        {
            "research-model": _claim_body(CLAIM_A),
            "audit-model": _claim_body(CLAIM_B),
        }
    )
    router = RoleModelRouter(service, transport=transport)
    session_id = _open(discussion)
    first = generate_statement_with_role_model(
        discussion, session_id, AgentId.A02, router, evidence_refs=("local-csv:600000",), now=NOW
    )
    second = generate_statement_with_role_model(
        discussion, session_id, AgentId.A06, router, evidence_refs=("local-csv:600000",), now=NOW
    )
    assert first.claim == CLAIM_A
    assert second.claim == CLAIM_B
    assert [call["payload"]["model"] for call in transport.calls] == [
        "research-model",
        "audit-model",
    ]
    assert transport.calls[0]["url"] == "https://research.example.com/v1/chat/completions"
    assert transport.calls[1]["url"] == "https://audit.example.com/v1/chat/completions"
    assert transport.calls[0]["headers"]["Authorization"] == f"Bearer {SECRET_A}"
    assert transport.calls[1]["headers"]["Authorization"] == f"Bearer {SECRET_B}"
    second_user = transport.calls[1]["payload"]["messages"][1]["content"]
    assert CLAIM_A in second_user
    assert "第 1 轮" in second_user
    assert "A06" in transport.calls[1]["payload"]["messages"][0]["content"]
    assert "Independent Auditor" in transport.calls[1]["payload"]["messages"][0]["content"]
    session = discussion.load(session_id)
    assert [item["agent_id"] for item in session["statements"]] == ["A02", "A06"]
    closed = discussion.close_round(session_id, now=NOW)
    assert closed["status"] is DiscussionStatus.OPEN
    assert closed["round"] == 2


def test_fenced_claim_json_is_accepted(discussion, tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", api_key=SECRET_A)
    content = "```json\n" + _claim_body(CLAIM_A) + "\n```"
    router = RoleModelRouter(service, transport=_Transport({"model-a": content}))
    session_id = _open(discussion)
    produced = generate_statement_with_role_model(
        discussion, session_id, AgentId.A02, router, now=NOW
    )
    assert produced.claim == CLAIM_A


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "合法 JSON"),
        ("   ", "为空"),
        ("[]", "JSON 对象"),
        ('{"claim": "短"}', "长度"),
        ('{"claim": 123}', "字符串"),
        ('{"claim": "' + "长" * 2001 + '"}', "长度"),
        (json.dumps({"claim": "第一行\n第二行发言内容"}, ensure_ascii=False), "控制字符"),
        (json.dumps({"claim": "包含控制字符\x01的发言内容"}, ensure_ascii=False), "控制字符"),
        ('{"claim": "足够长的发言内容", "extra": 1}', '仅含 "claim"'),
        ('{"other": "足够长的发言内容"}', '仅含 "claim"'),
        ("```python\n" + _claim_body(CLAIM_A) + "\n```", "语言标记"),
        ("```json\n" + _claim_body(CLAIM_A), "不完整"),
    ],
)
def test_invalid_claim_output_is_rejected_without_recording(discussion, tmp_path, content, message):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", api_key=SECRET_A)
    router = RoleModelRouter(service, transport=_Transport({"model-a": content}))
    session_id = _open(discussion)
    with pytest.raises(DiscussionModelRejected, match=message):
        generate_statement_with_role_model(discussion, session_id, AgentId.A02, router, now=NOW)
    assert discussion.load(session_id)["statements"] == []


@pytest.mark.parametrize("content", [123, None, b"{}"])
def test_parse_llm_claim_requires_string(content):
    with pytest.raises(DiscussionModelRejected, match="字符串"):
        parse_llm_claim(content)


def test_call_failure_unconfigured_and_disabled_roles_are_rejected(discussion, tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", api_key=SECRET_A)
    session_id = _open(discussion)
    failure = _Transport({"model-a": (500, b'{"error": {"message": "down"}}'), "model-b": "x"})
    router = RoleModelRouter(service, transport=failure)
    with pytest.raises(DiscussionModelRejected, match="模型调用失败"):
        generate_statement_with_role_model(discussion, session_id, AgentId.A02, router, now=NOW)
    assert discussion.load(session_id)["statements"] == []

    unconfigured_router = RoleModelRouter(service, transport=_Transport({"model-a": "x"}))
    with pytest.raises(DiscussionModelRejected, match="角色模型不可用"):
        generate_statement_with_role_model(
            discussion, session_id, AgentId.A06, unconfigured_router, now=NOW
        )
    _configure(service, "A02", model="model-a", api_key=SECRET_A, enabled=False)
    with pytest.raises(DiscussionModelRejected, match="已停用"):
        generate_statement_with_role_model(discussion, session_id, AgentId.A02, router, now=NOW)


def test_closed_blocked_non_participant_and_bad_arguments_rejected_before_call(
    discussion, tmp_path
):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a", api_key=SECRET_A)
    _configure(service, "A06", model="model-b", api_key=SECRET_B)
    transport = _Transport({"model-a": _claim_body(CLAIM_A), "model-b": _claim_body(CLAIM_B)})
    router = RoleModelRouter(service, transport=transport)
    session_id = _open(discussion)
    with pytest.raises(DiscussionModelRejected, match="not a declared participant"):
        generate_statement_with_role_model(discussion, session_id, AgentId.A01, router, now=NOW)
    assert transport.calls == []

    blocked_id = _open(discussion, max_rounds=3)
    generate_statement_with_role_model(discussion, blocked_id, AgentId.A02, router, now=NOW)
    blocked = discussion.close_round(blocked_id, now=NOW)
    assert blocked["status"] is DiscussionStatus.BLOCKED
    calls_before = len(transport.calls)
    with pytest.raises(DiscussionModelRejected, match="not open"):
        generate_statement_with_role_model(discussion, blocked_id, AgentId.A06, router, now=NOW)
    assert len(transport.calls) == calls_before

    discussion.abandon(session_id, coordinator=AgentId.A00, reason="manual stop", now=NOW)
    with pytest.raises(DiscussionModelRejected, match="not open"):
        generate_statement_with_role_model(discussion, session_id, AgentId.A02, router, now=NOW)
    with pytest.raises(DiscussionRejected, match="unknown discussion session"):
        generate_statement_with_role_model(discussion, "discussion-missing", AgentId.A02, router)
    with pytest.raises(DiscussionModelRejected, match="typed AgentId"):
        generate_statement_with_role_model(
            discussion,
            session_id,
            "A02",
            router,
            now=NOW,  # type: ignore[arg-type]
        )
    with pytest.raises(DiscussionModelRejected, match="RoleModelRouter"):
        generate_statement_with_role_model(
            discussion,
            session_id,
            AgentId.A02,
            object(),
            now=NOW,  # type: ignore[arg-type]
        )
    with pytest.raises(DiscussionModelRejected, match="SyntheticDiscussion"):
        generate_statement_with_role_model(
            object(),
            session_id,
            AgentId.A02,
            router,
            now=NOW,  # type: ignore[arg-type]
        )
    with pytest.raises(DiscussionModelRejected, match="evidence_refs"):
        generate_statement_with_role_model(
            discussion,
            session_id,
            AgentId.A02,
            router,
            evidence_refs=("",),
            now=NOW,
        )


def test_build_messages_limits_history_and_truncates_claims():
    statements = [
        {
            "statement_id": f"s-{index}",
            "round": index + 1,
            "agent_id": "A02",
            "claim": f"claim-{index}-" + "长" * 400,
            "evidence_refs": ["ref-a"] if index % 2 == 0 else [],
        }
        for index in range(25)
    ]
    session = {
        "topic": "topic",
        "goal": "goal",
        "end_condition": "done",
        "round": 26,
        "max_rounds": 30,
        "participants": {"A06", "A02"},
        "statements": statements,
    }
    messages = build_discussion_messages(session, AgentId.A06)
    assert [message.role for message in messages] == ["system", "user"]
    user = messages[1].content
    assert "claim-0-" not in user
    assert "claim-4-" not in user
    assert "claim-5-" in user
    assert "claim-24-" in user
    assert "证据：ref-a" in user
    assert "证据：无" in user
    assert "A02, A06" in user
    assert "第 26 轮 / 最多 30 轮" in user
    assert "…" in user
    assert len(user) < 32_000
    with pytest.raises(DiscussionModelRejected, match="typed AgentId"):
        build_discussion_messages(session, "A02")  # type: ignore[arg-type]
    with pytest.raises(DiscussionModelRejected, match="discussion snapshot"):
        build_discussion_messages([], AgentId.A02)  # type: ignore[arg-type]


class _ModelServer:
    def __init__(self, contents: list[str]) -> None:
        self.contents = list(contents)
        self.requests: list[dict[str, Any]] = []
        state = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                state.requests.append(
                    {
                        "path": self.path,
                        "authorization": self.headers.get("Authorization"),
                        "body": json.loads(body),
                    }
                )
                content = state.contents.pop(0) if state.contents else "{}"
                encoded = json.dumps(
                    {"choices": [{"message": {"content": content}}]}, ensure_ascii=False
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, _format: str, *_args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_discussion.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_cli_runs_round_with_per_role_models(tmp_path):
    db = tmp_path / "discussion.sqlite3"
    with _ModelServer(
        [_claim_body(CLAIM_A), _claim_body(CLAIM_B), _claim_body(CLAIM_A), _claim_body(CLAIM_B)]
    ) as server:
        service = _service(tmp_path)
        _configure(
            service,
            "A02",
            model="model-a",
            api_key=SECRET_A,
            base_url=server.base_url,
        )
        _configure(
            service,
            "A06",
            model="model-b",
            api_key=SECRET_B,
            base_url=server.base_url,
        )
        base_args = (
            "--database",
            str(db),
            "--topic",
            "本地日线动量假设是否值得预注册",
            "--goal",
            "判断动量假设是否值得进入预注册流程",
            "--end-condition",
            "记录明确结论或保留分歧",
            "--participants",
            "A02,A06",
            "--max-rounds",
            "2",
            "--model-config-database",
            str(service.database),
            "--model-secrets-dir",
            str(service.secrets.root),
        )
        result = _cli(*base_args, "--evidence-ref", "local-csv:600000")
        assert result.returncode == 0, result.stderr
        assert "讨论编号：" in result.stdout
        assert f"A02（openai_compatible / model-a）：{CLAIM_A}" in result.stdout
        assert f"A06（openai_compatible / model-b）：{CLAIM_B}" in result.stdout
        assert "讨论状态：OPEN" in result.stdout
        assert "当前轮次：2 / 2" in result.stdout
        assert [request["body"]["model"] for request in server.requests] == [
            "model-a",
            "model-b",
        ]
        assert [request["authorization"] for request in server.requests] == [
            f"Bearer {SECRET_A}",
            f"Bearer {SECRET_B}",
        ]

        blocked = _cli(*base_args)
        assert blocked.returncode == 0, blocked.stderr
        assert "讨论状态：BLOCKED" in blocked.stdout
        assert "阻塞原因：NO_NEW_EVIDENCE" in blocked.stdout


def test_cli_rejects_bad_participants_and_unconfigured_roles(tmp_path):
    db = tmp_path / "discussion.sqlite3"
    service = _service(tmp_path)
    _configure(
        service, "A02", model="model-a", api_key=SECRET_A, base_url="https://api.example.com/v1"
    )
    common = (
        "--database",
        str(db),
        "--topic",
        "本地日线动量假设是否值得预注册",
        "--goal",
        "判断动量假设是否值得进入预注册流程",
        "--end-condition",
        "记录明确结论或保留分歧",
        "--model-config-database",
        str(service.database),
        "--model-secrets-dir",
        str(service.secrets.root),
    )
    bad = _cli(*common, "--participants", "A99")
    assert bad.returncode == 2
    assert "unknown agent id" in bad.stderr
    unconfigured = _cli(*common, "--participants", "A02,A04")
    assert unconfigured.returncode == 2
    assert "错误：" in unconfigured.stderr
    assert "角色 A04 的模型尚未配置" in unconfigured.stderr
    assert not db.exists()
    empty = _cli(*common, "--participants", ",")
    assert empty.returncode == 2
    assert "--participants" in empty.stderr


def test_cli_database_records_generated_statements(tmp_path):
    db = tmp_path / "discussion.sqlite3"
    with _ModelServer([_claim_body(CLAIM_A), _claim_body(CLAIM_B)]) as server:
        service = _service(tmp_path)
        _configure(service, "A02", model="model-a", api_key=SECRET_A, base_url=server.base_url)
        _configure(service, "A06", model="model-b", api_key=SECRET_B, base_url=server.base_url)
        result = _cli(
            "--database",
            str(db),
            "--topic",
            "本地日线动量假设是否值得预注册",
            "--goal",
            "判断动量假设是否值得进入预注册流程",
            "--end-condition",
            "记录明确结论或保留分歧",
            "--participants",
            "A02,A06",
            "--max-rounds",
            "1",
            "--model-config-database",
            str(service.database),
            "--model-secrets-dir",
            str(service.secrets.root),
        )
        assert result.returncode == 0, result.stderr
    with closing(sqlite3.connect(db)) as conn:
        claims = [
            row[0]
            for row in conn.execute(
                "SELECT claim FROM m04_discussion_statements ORDER BY rowid"
            ).fetchall()
        ]
        statuses = [
            row[0] for row in conn.execute("SELECT status FROM m04_discussion_sessions").fetchall()
        ]
    assert claims == [CLAIM_A, CLAIM_B]
    assert statuses == ["BLOCKED"]
