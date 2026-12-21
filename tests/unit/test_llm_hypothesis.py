"""Model-assisted hypothesis generation, strict JSON parsing and template fallback."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

import pytest

from poc.model_gateway.role_model_config import RoleModelConfigService
from poc.model_gateway.role_router import RoleModelRouter, messages_digest
from poc.research.llm_hypothesis import (
    GENERATION_FORMAT,
    LlmHypothesisRejected,
    build_hypothesis_messages,
    generate_hypothesis_with_model,
    generation_digest,
    generation_evidence,
    parse_llm_statement,
    render_generation_markdown,
)
from poc.research.local_hypothesis_templates import (
    candidate_digest,
    generate_hypothesis_candidate,
)
from poc.security.model_secret_store import LocalModelSecretStore

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
CLOSES = ("10.00", "10.30", "10.10", "10.60", "10.40", "10.90")
DAYS = ("2021-01-04", "2021-01-05", "2021-01-06", "2021-01-07", "2021-01-08", "2021-01-11")
_FIXTURE_PREFIX = "sk"
SECRET = f"{_FIXTURE_PREFIX}-fixture-hypothesis-0001-zzzz"
GOOD_STATEMENT = (
    "在 SYN_600000 日线上，若收盘价较 5 个交易日前收盘价上涨不少于 25 tick（0.25 元），"
    "则预计随后 2 个交易日收益为正。"
)


def _csv(path: Path) -> Path:
    rows = "".join(
        f"{day},600000,{close},{close},{close},{close},1000\n"
        for day, close in zip(DAYS, CLOSES, strict=True)
    )
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def _statement_content(statement: str = GOOD_STATEMENT) -> str:
    return json.dumps({"statement": statement}, ensure_ascii=False)


def _statement_body(statement: str = GOOD_STATEMENT) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"content": _statement_content(statement)}}]},
        ensure_ascii=False,
    ).encode("utf-8")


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


def _service(
    tmp_path: Path, base_url: str = "https://api.example.com/v1"
) -> RoleModelConfigService:
    store = LocalModelSecretStore(tmp_path / "secrets")
    service = RoleModelConfigService(tmp_path / "config.sqlite3", store)
    service.update_role(
        "A02",
        provider="openai_compatible",
        base_url=base_url,
        model="research-model",
        temperature=0.2,
        max_tokens=512,
        timeout_seconds=5.0,
        enabled=True,
        api_key=SECRET,
    )
    return service


def _generate(
    tmp_path: Path,
    transport: _Transport,
    *,
    fallback: bool = True,
    agent_id: str = "A02",
    template: str = "momentum",
    lookback_days: int = 5,
    horizon_days: int = 2,
    threshold_ticks: int = 25,
):
    service = _service(tmp_path)
    router = RoleModelRouter(service, transport=transport)
    return generate_hypothesis_with_model(
        _csv(tmp_path / "600000.csv"),
        router=router,
        agent_id=agent_id,
        template=template,
        lookback_days=lookback_days,
        horizon_days=horizon_days,
        threshold_ticks=threshold_ticks,
        fallback=fallback,
    )


def test_llm_generation_records_provenance_and_validated_statement(tmp_path):
    transport = _Transport([(200, _statement_body())])
    result = _generate(tmp_path, transport)
    base = generate_hypothesis_candidate(
        _csv(tmp_path / "base.csv"),
        template="momentum",
        lookback_days=5,
        horizon_days=2,
        threshold_ticks=25,
    )
    assert result.engine == "llm"
    assert result.candidate.statement == GOOD_STATEMENT
    assert result.candidate.candidate_id.startswith("CAND-")
    assert result.candidate.candidate_id != base.candidate_id
    assert result.candidate.template == base.template
    assert result.candidate.instrument == base.instrument
    assert result.candidate.source_digest == base.source_digest
    assert result.candidate.bar_count == base.bar_count
    assert result.candidate.first_day == base.first_day
    assert result.candidate.last_day == base.last_day
    assert result.agent_id == "A02"
    assert result.provider == "openai_compatible"
    assert result.model == "research-model"
    assert result.fallback_reason is None
    assert result.response_digest == sha256(_statement_content().encode("utf-8")).hexdigest()
    assert result.latency_ms is not None and result.latency_ms >= 0
    expected_messages = build_hypothesis_messages(base)
    assert result.prompt_digest == messages_digest(expected_messages)
    assert transport.calls[0]["payload"]["model"] == "research-model"
    assert transport.calls[0]["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert transport.calls[0]["payload"]["messages"][0]["role"] == "system"
    evidence = json.loads(generation_evidence(result))
    assert evidence["format"] == GENERATION_FORMAT
    assert evidence["engine"] == "llm"
    assert evidence["candidate_id"] == result.candidate.candidate_id
    assert evidence["candidate_digest"] == candidate_digest(result.candidate)
    assert evidence["agent_id"] == "A02"
    assert evidence["provider"] == "openai_compatible"
    assert evidence["model"] == "research-model"
    assert evidence["prompt_digest"] == result.prompt_digest
    assert evidence["response_digest"] == result.response_digest
    assert evidence["fallback_reason"] is None
    assert evidence["source_digest"] == base.source_digest
    assert generation_digest(result) == sha256(generation_evidence(result)).hexdigest()


def test_prompt_contains_metadata_and_schema_instruction(tmp_path):
    base = generate_hypothesis_candidate(
        _csv(tmp_path / "600000.csv"),
        template="reversion",
        lookback_days=5,
        horizon_days=2,
        threshold_ticks=25,
    )
    messages = build_hypothesis_messages(base)
    assert [message.role for message in messages] == ["system", "user"]
    assert "A02" in messages[0].content
    assert '{"statement": "..."}' in messages[0].content
    assert "不得改变参数含义" in messages[1].content
    for fact in ("SYN_600000", "reversion", "回看交易日：5", "预测交易日：2", "阈值 tick：25"):
        assert fact in messages[1].content
    assert len(messages[1].content) < 32_000


def test_llm_generation_is_deterministic_and_sensitive_to_statement(tmp_path):
    first = _generate(tmp_path, _Transport([(200, _statement_body())]))
    second = _generate(tmp_path, _Transport([(200, _statement_body())]))
    assert first.candidate == second.candidate
    assert first.prompt_digest == second.prompt_digest
    assert generation_digest(first) == generation_digest(second)
    other = _generate(
        tmp_path,
        _Transport(
            [
                (
                    200,
                    _statement_body(
                        "在 SYN_600000 日线上，若收盘价较 5 个交易日前收盘价上涨不少于 25 tick，"
                        "则预计随后 2 个交易日出现延续走势。"
                    ),
                )
            ]
        ),
    )
    assert other.candidate.candidate_id != first.candidate.candidate_id
    assert other.candidate.statement != first.candidate.statement


def test_fenced_json_is_accepted(tmp_path):
    content = "```json\n" + json.dumps({"statement": GOOD_STATEMENT}, ensure_ascii=False) + "\n```"
    result = _generate(
        tmp_path,
        _Transport([(200, json.dumps({"choices": [{"message": {"content": content}}]}).encode())]),
    )
    assert result.engine == "llm"
    assert result.candidate.statement == GOOD_STATEMENT


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "合法 JSON"),
        ("   ", "为空"),
        ("[]", "JSON 对象"),
        ('{"statement": "太短"}', "长度"),
        ('{"statement": "', "合法 JSON"),
        ('{"statement": 123}', "字符串"),
        ('{"statement": "' + "x" * 601 + '"}', "长度"),
        (
            json.dumps(
                {"statement": "第一行\n第二行，长度足够长的一段陈述文本。"}, ensure_ascii=False
            ),
            "控制字符",
        ),
        (json.dumps({"statement": "足够长的一段合法陈述文本\x01"}, ensure_ascii=False), "控制字符"),
        ('{"statement": "足够长的一段合法陈述文本", "extra": 1}', '仅含 "statement"'),
        ('{"other": "足够长的一段合法陈述文本"}', '仅含 "statement"'),
        (
            "```python\n" + json.dumps({"statement": GOOD_STATEMENT}, ensure_ascii=False) + "\n```",
            "语言标记",
        ),
        ("```json\n" + json.dumps({"statement": GOOD_STATEMENT}, ensure_ascii=False), "不完整"),
    ],
)
def test_parse_llm_statement_rejects_invalid_schema(content, message):
    with pytest.raises(LlmHypothesisRejected, match=message):
        parse_llm_statement(content)


@pytest.mark.parametrize("content", [123, None, b"{}"])
def test_parse_llm_statement_requires_string(content):
    with pytest.raises(LlmHypothesisRejected, match="字符串"):
        parse_llm_statement(content)


def test_invalid_output_falls_back_to_template_candidate(tmp_path):
    raw = "not json at all"
    transport = _Transport(
        [(200, json.dumps({"choices": [{"message": {"content": raw}}]}).encode())]
    )
    result = _generate(tmp_path, transport)
    base = generate_hypothesis_candidate(
        _csv(tmp_path / "base.csv"),
        template="momentum",
        lookback_days=5,
        horizon_days=2,
        threshold_ticks=25,
    )
    assert result.engine == "template_fallback"
    assert result.candidate == base
    assert result.fallback_reason is not None
    assert result.fallback_reason.startswith("invalid_output:")
    assert result.provider == "openai_compatible"
    assert result.model == "research-model"
    assert result.response_digest == sha256(raw.encode("utf-8")).hexdigest()
    assert result.latency_ms is not None
    evidence = json.loads(generation_evidence(result))
    assert evidence["engine"] == "template_fallback"
    assert evidence["fallback_reason"] == result.fallback_reason
    assert evidence["candidate_id"] == base.candidate_id
    markdown = render_generation_markdown(result)
    assert "确定性回退到本地模板" in markdown
    assert result.fallback_reason in markdown
    assert base.candidate_id in markdown
    assert "template_fallback" in markdown
    assert "不构成 AI 验证结论" in markdown


def test_call_failure_falls_back_or_raises_when_disabled(tmp_path):
    transport = _Transport(
        [
            (500, json.dumps({"error": {"message": f"boom {SECRET}"}}).encode()),
            (500, b'{"error": {"message": "boom"}}'),
        ]
    )
    result = _generate(tmp_path, transport)
    assert result.engine == "template_fallback"
    assert result.fallback_reason is not None
    assert result.fallback_reason.startswith("call_failed:")
    assert SECRET not in result.fallback_reason
    assert result.provider is None
    assert result.model is None
    assert result.response_digest is None
    assert result.latency_ms is None
    markdown = render_generation_markdown(result)
    assert "call_failed:" in markdown
    with pytest.raises(LlmHypothesisRejected, match="模型调用失败"):
        _generate(tmp_path, _Transport([(500, b"{}")]), fallback=False)


def test_unusable_role_model_never_falls_back(tmp_path):
    service = RoleModelConfigService(
        tmp_path / "empty.sqlite3", LocalModelSecretStore(tmp_path / "empty-secrets")
    )
    router = RoleModelRouter(service, transport=_Transport([]))
    csv = _csv(tmp_path / "600000.csv")
    with pytest.raises(LlmHypothesisRejected, match="角色模型不可用"):
        generate_hypothesis_with_model(csv, router=router, lookback_days=5, horizon_days=2)
    service.update_role(
        "A02",
        provider="openai_compatible",
        base_url="https://api.example.com/v1",
        model="m",
        enabled=False,
        api_key=SECRET,
    )
    with pytest.raises(LlmHypothesisRejected, match="已停用"):
        generate_hypothesis_with_model(csv, router=router, lookback_days=5, horizon_days=2)
    with pytest.raises(LlmHypothesisRejected, match="unknown agent"):
        generate_hypothesis_with_model(
            csv, router=router, agent_id="A99", lookback_days=5, horizon_days=2
        )


def test_input_validation_errors(tmp_path):
    service = _service(tmp_path)
    router = RoleModelRouter(service, transport=_Transport([]))
    csv = _csv(tmp_path / "600000.csv")
    with pytest.raises(LlmHypothesisRejected, match="RoleModelRouter"):
        generate_hypothesis_with_model(csv, router=object(), lookback_days=5, horizon_days=2)  # type: ignore[arg-type]
    with pytest.raises(LlmHypothesisRejected, match="fallback"):
        generate_hypothesis_with_model(
            csv,
            router=router,
            fallback="yes",
            lookback_days=5,
            horizon_days=2,  # type: ignore[arg-type]
        )
    with pytest.raises(LlmHypothesisRejected, match="template"):
        generate_hypothesis_with_model(
            csv, router=router, template="bad", lookback_days=5, horizon_days=2
        )
    with pytest.raises(LlmHypothesisRejected, match="cannot read daily CSV"):
        generate_hypothesis_with_model(
            tmp_path / "missing.csv", router=router, lookback_days=5, horizon_days=2
        )
    with pytest.raises(LlmHypothesisRejected, match="lookback_days"):
        generate_hypothesis_with_model(csv, router=router, lookback_days=0, horizon_days=2)


def test_render_markdown_for_llm_includes_boundary_and_provenance(tmp_path):
    result = _generate(tmp_path, _Transport([(200, _statement_body())]))
    markdown = render_generation_markdown(result)
    assert result.candidate.candidate_id in markdown
    assert "角色模型生成（llm）" in markdown
    assert "A02 / openai_compatible / research-model" in markdown
    assert result.prompt_digest in markdown
    assert result.response_digest in markdown
    assert generation_digest(result) in markdown
    assert GOOD_STATEMENT in markdown
    assert "不构成预注册或人工确认" in markdown
    assert "## 使用边界" in markdown
    with pytest.raises(LlmHypothesisRejected, match="HypothesisGeneration"):
        render_generation_markdown(object())  # type: ignore[arg-type]


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "run_local_hypothesis.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def test_cli_llm_generation_and_fallback_and_errors(tmp_path):
    csv = _csv(tmp_path / "600000.csv")
    output = tmp_path / "out" / "candidate.md"
    with _ModelServer(
        [
            json.dumps({"statement": GOOD_STATEMENT}, ensure_ascii=False),
            "not json",
        ]
    ) as server:
        service = _service(tmp_path, base_url=server.base_url)
        config_db = str(service.database)
        secrets_dir = str(service.secrets.root)
        first = _cli(
            "--csv",
            str(csv),
            "--template",
            "momentum",
            "--lookback-days",
            "5",
            "--horizon-days",
            "2",
            "--threshold-ticks",
            "25",
            "--engine",
            "llm",
            "--model-config-database",
            config_db,
            "--model-secrets-dir",
            secrets_dir,
        )
        assert first.returncode == 0, first.stderr
        assert "角色模型生成（llm）" in first.stdout
        assert GOOD_STATEMENT in first.stdout
        assert "生成证据摘要：" in first.stdout
        assert "角色模型（A02 / openai_compatible / research-model）" in first.stdout
        assert server.requests[0]["body"]["model"] == "research-model"
        assert server.requests[0]["authorization"] == f"Bearer {SECRET}"

        second = _cli(
            "--csv",
            str(csv),
            "--template",
            "momentum",
            "--lookback-days",
            "5",
            "--horizon-days",
            "2",
            "--threshold-ticks",
            "25",
            "--engine",
            "llm",
            "--model-config-database",
            config_db,
            "--model-secrets-dir",
            secrets_dir,
            "--output",
            str(output),
        )
        assert second.returncode == 0, second.stderr
        assert "生成方式：template_fallback" in second.stdout
        assert "生成证据摘要：" in second.stdout
        text = output.read_text(encoding="utf-8")
        assert "确定性回退到本地模板" in text
        assert "invalid_output:" in text

        missing = _cli(
            "--csv",
            str(csv),
            "--template",
            "momentum",
            "--lookback-days",
            "5",
            "--horizon-days",
            "2",
            "--engine",
            "llm",
            "--agent-id",
            "A03",
            "--model-config-database",
            config_db,
            "--model-secrets-dir",
            secrets_dir,
        )
        assert missing.returncode == 2
        assert "角色模型不可用" in missing.stderr

        flags = _cli("--csv", str(csv), "--template", "momentum", "--engine", "llm")
        assert flags.returncode == 2
        assert "--model-config-database" in flags.stderr
