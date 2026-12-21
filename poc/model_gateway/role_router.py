"""Role-routed model invocation using per-role model API configurations.

Real calls are closed until a gated adapter is wired. Explicit injected fixture
transports exercise the OpenAI-compatible protocol and append non-sensitive audit
rows; their source is TEST_TRANSPORT, not a real model or LAB Mock. Keys, prompts
and model output never enter the database, audit rows or error messages.

Pre-call problems (unknown/unconfigured/disabled role, unreadable or missing key,
invalid messages) raise :class:`RoleCallRejected`; transport or protocol failures raise
:class:`RoleCallFailed`.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from poc.model_gateway.role_model_config import (
    _EGRESS_CLOSED,
    PROVIDER_PRESETS,
    ModelConfigRejected,
    RoleModelConfig,
    RoleModelConfigService,
    _extract_error_message,
    _http_post_json,
    _sanitize,
)
from poc.scheduler.agent_roster import AgentId
from poc.security.model_secret_store import SecretStoreError

ROLE_CALL_FORMAT = "aqs-role-model-call-v1"
MESSAGE_ROLES = ("system", "user", "assistant")
MAX_MESSAGES = 32
MAX_MESSAGE_CHARS = 32_000
MAX_TOTAL_CHARS = 64_000
MAX_REPLY_CHARS = 32_000
_FORBIDDEN_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ACTOR_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RoleCallRejected(ValueError):
    """The role model cannot be called as requested (precondition failure)."""


class RoleCallFailed(RuntimeError):
    """The role model call failed after leaving the local process."""


@dataclass(frozen=True, slots=True)
class RoleMessage:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class RoleModelReply:
    agent_id: str
    provider: str
    model: str
    content: str
    latency_ms: int
    status_code: int
    prompt_digest: str
    response_digest: str
    input_tokens: int | None
    output_tokens: int | None
    called_at: str
    model_source: str = "TEST_TRANSPORT"

    def to_payload(self) -> dict[str, Any]:
        return {
            "format": ROLE_CALL_FORMAT,
            "agentId": self.agent_id,
            "provider": self.provider,
            "model": self.model,
            "content": self.content,
            "latencyMs": self.latency_ms,
            "statusCode": self.status_code,
            "promptDigest": self.prompt_digest,
            "responseDigest": self.response_digest,
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "calledAt": self.called_at,
            "modelSource": self.model_source,
        }


def _validate_actor(actor: object) -> str:
    if not isinstance(actor, str):
        raise RoleCallRejected("actor must be a string")
    cleaned = actor.strip()
    if not 1 <= len(cleaned) <= 64 or _ACTOR_CONTROL.search(cleaned):
        raise RoleCallRejected("actor must be 1-64 characters without control characters")
    return cleaned


def _normalize_messages(messages: object) -> tuple[RoleMessage, ...]:
    if isinstance(messages, (str, bytes)) or not isinstance(messages, Sequence):
        raise RoleCallRejected("messages must be a sequence of RoleMessage")
    if not 1 <= len(messages) <= MAX_MESSAGES:
        raise RoleCallRejected(f"messages must contain 1-{MAX_MESSAGES} entries")
    normalized: list[RoleMessage] = []
    total = 0
    for index, item in enumerate(messages):
        if not isinstance(item, RoleMessage):
            raise RoleCallRejected(f"messages[{index}] must be a RoleMessage")
        if item.role not in MESSAGE_ROLES:
            raise RoleCallRejected(f"messages[{index}] has an unsupported role")
        if not isinstance(item.content, str):
            raise RoleCallRejected(f"messages[{index}] content must be a string")
        content = item.content.strip()
        if not content:
            raise RoleCallRejected(f"messages[{index}] content must not be empty")
        if len(content) > MAX_MESSAGE_CHARS:
            raise RoleCallRejected(f"messages[{index}] content is too long")
        if _FORBIDDEN_CONTROL.search(content):
            raise RoleCallRejected(f"messages[{index}] content has control characters")
        total += len(content)
        if total > MAX_TOTAL_CHARS:
            raise RoleCallRejected("messages total length is too long")
        normalized.append(RoleMessage(item.role, content))
    return tuple(normalized)


def messages_digest(messages: object) -> str:
    """Deterministic SHA-256 over the normalized role/content message list."""
    normalized = _normalize_messages(messages)
    payload = json.dumps(
        [[message.role, message.content] for message in normalized],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _parse_reply(body: bytes) -> tuple[str, int | None, int | None]:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RoleCallFailed("模型响应不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise RoleCallFailed("模型响应格式不符合 OpenAI 兼容协议")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RoleCallFailed("模型响应缺少 choices")
    message = choices[0].get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise RoleCallFailed("模型响应缺少 assistant 内容")
    content = message["content"].strip()
    if not content:
        raise RoleCallFailed("模型响应内容为空")
    if len(content) > MAX_REPLY_CHARS:
        raise RoleCallFailed("模型响应内容过长")
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage = data.get("usage")
    if isinstance(usage, dict):
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if (
            type(prompt_tokens) is int
            and prompt_tokens >= 0
            and type(completion_tokens) is int
            and completion_tokens >= 0
        ):
            input_tokens = prompt_tokens
            output_tokens = completion_tokens
    return content, input_tokens, output_tokens


class RoleModelRouter:
    """Route one chat request to the configured model of a single Agent role."""

    def __init__(
        self,
        configs: RoleModelConfigService,
        *,
        transport: Callable[[str, dict[str, Any], dict[str, str], float], tuple[int, bytes]]
        | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(configs, RoleModelConfigService):
            raise RoleCallRejected("configs must be a RoleModelConfigService")
        self.configs = configs
        self.secrets = configs.secrets
        self._transport = transport
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()

    def preflight_metadata(self, agent_id: str | AgentId) -> RoleModelConfig:
        """Validate configured role availability without resolving a credential or egress."""
        try:
            config = self.configs.get_role(agent_id)
        except ModelConfigRejected as exc:
            raise RoleCallRejected(str(exc)) from exc
        if not config.configured:
            raise RoleCallRejected(f"角色 {config.agent_id} 的模型尚未配置")
        if not config.enabled:
            raise RoleCallRejected(f"角色 {config.agent_id} 的模型已停用")
        return config

    def _resolve(self, agent_id: str | AgentId) -> tuple[RoleModelConfig, str | None]:
        config = self.preflight_metadata(agent_id)
        if self._transport is None or self._transport is _http_post_json:
            raise RoleCallRejected(_EGRESS_CLOSED)
        preset = PROVIDER_PRESETS[config.provider]
        key: str | None = None
        if config.api_key_configured:
            try:
                key = self.secrets.get(f"role-model-{config.agent_id}")
            except SecretStoreError as exc:
                raise RoleCallRejected(
                    f"角色 {config.agent_id} 的 API 密钥不可读取，请在模型配置页重新录入"
                ) from exc
        if bool(preset["requiresApiKey"]) and not key:
            raise RoleCallRejected(f"角色 {config.agent_id} 缺少 API 密钥")
        return config, key

    def preflight(self, agent_id: str | AgentId) -> RoleModelConfig:
        """Verify a role can be called without sending any request."""
        config, _ = self._resolve(agent_id)
        return config

    def invoke(
        self,
        agent_id: str | AgentId,
        messages: Sequence[RoleMessage],
        *,
        actor: str = "HUMAN-LOCAL",
        now: datetime | None = None,
    ) -> RoleModelReply:
        normalized_actor = _validate_actor(actor)
        normalized_messages = _normalize_messages(messages)
        prompt_digest = messages_digest(normalized_messages)
        config, key = self._resolve(agent_id)
        url = f"{config.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": config.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in normalized_messages
            ],
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
            "stream": False,
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        started = time.monotonic()

        def elapsed() -> int:
            return max(0, round((time.monotonic() - started) * 1000))

        def audit(ok: bool, detail: dict[str, Any]) -> None:
            self.configs.record_audit(
                config.agent_id,
                "invoked",
                normalized_actor,
                {
                    "ok": ok,
                    "provider": config.provider,
                    "model": config.model,
                    "modelSource": "TEST_TRANSPORT",
                    "promptDigest": prompt_digest,
                    "latencyMs": elapsed(),
                    **detail,
                },
            )

        status_code: int | None = None
        assert self._transport is not None  # checked before secret resolution in _resolve
        try:
            status, body = self._transport(url, payload, headers, config.timeout_seconds)
        except urllib.error.HTTPError as exc:
            status_code = int(exc.code)
            if 300 <= status_code < 400:
                message = f"模型端点返回重定向 HTTP {status_code}，已拒绝以避免密钥泄露"
                reason = "redirect"
            else:
                try:
                    error_body = exc.read(200_000)
                except (OSError, ValueError, http.client.HTTPException):
                    error_body = b""
                detail = _sanitize(_extract_error_message(error_body), key)
                suffix = f": {detail}" if detail else ""
                message = f"模型端点返回 HTTP {status_code}{suffix}"
                reason = "http_error"
            audit(False, {"statusCode": status_code, "reason": reason})
            raise RoleCallFailed(message) from exc
        except TimeoutError as exc:
            audit(False, {"statusCode": None, "reason": "timeout"})
            raise RoleCallFailed("模型请求超时") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                message = "模型请求超时"
                reason = "timeout"
            else:
                message = f"无法连接模型端点: {_sanitize(str(exc.reason), key)}"
                reason = "network"
            audit(False, {"statusCode": None, "reason": reason})
            raise RoleCallFailed(message) from exc
        except OSError as exc:
            audit(False, {"statusCode": None, "reason": "network"})
            raise RoleCallFailed(f"无法连接模型端点: {_sanitize(str(exc), key)}") from exc

        status_code = int(status)
        if 300 <= status_code < 400:
            audit(False, {"statusCode": status_code, "reason": "redirect"})
            raise RoleCallFailed(f"模型端点返回重定向 HTTP {status_code}，已拒绝以避免密钥泄露")
        if not 200 <= status_code < 300:
            detail = _sanitize(_extract_error_message(body), key)
            suffix = f": {detail}" if detail else ""
            audit(False, {"statusCode": status_code, "reason": "http_error"})
            raise RoleCallFailed(f"模型端点返回 HTTP {status_code}{suffix}")
        try:
            content, input_tokens, output_tokens = _parse_reply(body)
        except RoleCallFailed:
            audit(False, {"statusCode": status_code, "reason": "invalid_response"})
            raise
        response_digest = sha256(content.encode("utf-8")).hexdigest()
        latency = elapsed()
        audit(
            True,
            {
                "statusCode": status_code,
                "responseDigest": response_digest,
                "inputTokens": input_tokens,
                "outputTokens": output_tokens,
                "latencyMs": latency,
            },
        )
        return RoleModelReply(
            agent_id=config.agent_id,
            provider=config.provider,
            model=config.model,
            content=content,
            latency_ms=latency,
            status_code=status_code,
            prompt_digest=prompt_digest,
            response_digest=response_digest,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            called_at=(now or self._clock()).astimezone(UTC).isoformat(),
        )
