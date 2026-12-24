"""Per-role model API configuration and connectivity checks for the ten local agents.

Each agent role (A00–A09) owns one model configuration: provider preset, base URL, model
name, sampling limits and an optional encrypted API key reference. API keys live only in
``LocalModelSecretStore``; the SQLite database stores a secret reference plus a masked hint.
Connectivity checks are closed until a gated real adapter is wired. Explicit injected
fixture transports can exercise the OpenAI-compatible protocol without network access.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
import urllib.error
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from poc.scheduler.agent_roster import ROLES, AgentId
from poc.security.model_secret_store import (
    LocalModelSecretStore,
    SecretStoreError,
    validate_api_key,
)

MODEL_CONFIG_FORMAT = "aqs-role-model-config-v1"
MODEL_AUDIT_FORMAT = "aqs-role-model-audit-v1"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MAX_RESPONSE_BYTES = 200_000
_DEFAULT_PROVIDER = "openai_compatible"
_DEFAULT_TEMPERATURE = 0.2
_DEFAULT_MAX_TOKENS = 1024
_DEFAULT_TIMEOUT_SECONDS = 30.0
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

PROVIDER_PRESETS: Mapping[str, Mapping[str, Any]] = {
    "openai_compatible": {
        "id": "openai_compatible",
        "label": "OpenAI 兼容",
        "baseUrl": "https://api.openai.com/v1",
        "defaultModel": "gpt-4o-mini",
        "requiresApiKey": True,
        "description": "任意兼容 /chat/completions 的端点",
    },
    "deepseek": {
        "id": "deepseek",
        "label": "DeepSeek",
        "baseUrl": "https://api.deepseek.com/v1",
        "defaultModel": "deepseek-chat",
        "requiresApiKey": True,
        "description": "DeepSeek 官方 OpenAI 兼容端点",
    },
    "dashscope": {
        "id": "dashscope",
        "label": "通义千问（DashScope 兼容）",
        "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "defaultModel": "qwen-plus",
        "requiresApiKey": True,
        "description": "阿里云百炼 OpenAI 兼容端点",
    },
    "ollama": {
        "id": "ollama",
        "label": "本地 Ollama",
        "baseUrl": "http://127.0.0.1:11434/v1",
        "defaultModel": "qwen2.5:7b",
        "requiresApiKey": False,
        "description": "本机 Ollama OpenAI 兼容端点，无需密钥",
    },
    "custom": {
        "id": "custom",
        "label": "自定义 OpenAI 兼容端点",
        "baseUrl": "",
        "defaultModel": "",
        "requiresApiKey": True,
        "description": "自定义 HTTPS 兼容端点（本机回环可用 HTTP）",
    },
}


class ModelConfigRejected(ValueError):
    """The role model configuration or connectivity check request is invalid."""


@dataclass(frozen=True, slots=True)
class RoleModelConfig:
    agent_id: str
    agent_name: str
    responsibility: str
    work_types: tuple[str, ...]
    configured: bool
    provider: str
    provider_label: str
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    timeout_seconds: float
    enabled: bool
    api_key_configured: bool
    api_key_hint: str | None
    updated_at: str | None
    updated_by: str | None
    revision: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "agentId": self.agent_id,
            "agentName": self.agent_name,
            "responsibility": self.responsibility,
            "workTypes": list(self.work_types),
            "configured": self.configured,
            "provider": self.provider,
            "providerLabel": self.provider_label,
            "baseUrl": self.base_url,
            "model": self.model,
            "temperature": self.temperature,
            "maxTokens": self.max_tokens,
            "timeoutSeconds": self.timeout_seconds,
            "enabled": self.enabled,
            "apiKeyConfigured": self.api_key_configured,
            "apiKeyHint": self.api_key_hint,
            "updatedAt": self.updated_at,
            "updatedBy": self.updated_by,
            "revision": self.revision,
        }


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    ok: bool
    latency_ms: int | None
    status_code: int | None
    message: str
    model: str
    tested_at: str
    model_source: str = "NONE"

    def to_payload(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "latencyMs": self.latency_ms,
            "statusCode": self.status_code,
            "message": self.message,
            "model": self.model,
            "testedAt": self.tested_at,
            "modelSource": self.model_source,
        }


def _validate_agent_id(agent_id: str) -> AgentId:
    if isinstance(agent_id, AgentId):
        return agent_id
    if not isinstance(agent_id, str):
        raise ModelConfigRejected("agent_id must be a string")
    try:
        return AgentId(agent_id)
    except ValueError as exc:
        raise ModelConfigRejected(f"unknown agent id: {agent_id}") from exc


def _validate_text(value: Any, name: str, *, minimum: int, maximum: int) -> str:
    if not isinstance(value, str):
        raise ModelConfigRejected(f"{name} must be a string")
    cleaned = value.strip()
    if len(cleaned) < minimum:
        raise ModelConfigRejected(f"{name} must not be empty")
    if len(cleaned) > maximum:
        raise ModelConfigRejected(f"{name} is too long")
    if _CONTROL.search(cleaned):
        raise ModelConfigRejected(f"{name} must not contain control characters")
    return cleaned


def _validate_base_url(base_url: Any) -> str:
    cleaned = _validate_text(base_url, "base_url", minimum=8, maximum=500)
    if any(char.isspace() for char in cleaned):
        raise ModelConfigRejected("base_url must not contain whitespace")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ModelConfigRejected("base_url must use http or https")
    if parsed.username or parsed.password:
        raise ModelConfigRejected("base_url must not embed credentials")
    if parsed.query or parsed.fragment:
        raise ModelConfigRejected("base_url must not include query or fragment")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ModelConfigRejected("base_url must include a host")
    if parsed.scheme == "http" and host not in _LOCAL_HOSTS:
        raise ModelConfigRejected("base_url must use https unless targeting loopback")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ModelConfigRejected("base_url has an invalid port") from exc
    if parsed.path not in {"", "/"} and not parsed.path.startswith("/"):
        raise ModelConfigRejected("base_url has an invalid path")
    return cleaned.rstrip("/")


def _validate_number(value: Any, name: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelConfigRejected(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < minimum or number > maximum:
        raise ModelConfigRejected(f"{name} must be between {minimum} and {maximum}")
    return number


def _validate_int(value: Any, name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ModelConfigRejected(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise ModelConfigRejected(f"{name} must be between {minimum} and {maximum}")
    return value


_EGRESS_CLOSED = "真实模型调用已关闭：必须通过 call_gate"


def _http_post_json(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float
) -> tuple[int, bytes]:
    """Former real HTTP boundary; only a future gated adapter may send."""
    raise ModelConfigRejected(_EGRESS_CLOSED)


def _sanitize(message: str, api_key: str | None) -> str:
    text = _CONTROL.sub(" ", message)
    if api_key:
        text = text.replace(api_key, "***")
    return text[:200].strip()


def _extract_content(body: bytes) -> tuple[bool, str]:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, "响应不是合法 JSON"
    if not isinstance(data, dict):
        return False, "响应格式不符合 OpenAI 兼容协议"
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return False, "响应缺少 choices"
    first = choices[0]
    if not isinstance(first, dict):
        return False, "响应格式不符合 OpenAI 兼容协议"
    message = first.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        return False, "响应缺少 assistant 内容"
    return True, message["content"].strip() or "连接成功"


def _extract_error_message(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body.decode("utf-8", errors="replace")[:200].strip()
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        if isinstance(error, str):
            return error
    return ""


class RoleModelConfigService:
    """Persist per-role model settings and run minimal connectivity checks."""

    def __init__(
        self,
        database: Path | str,
        secrets: LocalModelSecretStore,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.database = Path(database)
        self.secrets = secrets
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()

    def _server_ref(self, agent_id: str) -> str:
        return f"role-model-{agent_id}"

    def _generation(self, ref: str) -> str:
        return hashlib.sha256(json.dumps(self.secrets.generation(ref)).encode()).hexdigest()

    def credential_generation(self, config: RoleModelConfig) -> str:
        """Read file metadata only. Reject a revision between file and DB commits."""
        ref = self._server_ref(config.agent_id)
        generation = self._generation(ref)
        with closing(
            sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT revision,api_key_ref FROM role_model_configs WHERE agent_id=?",
                (config.agent_id,),
            ).fetchone()
            if row != (config.revision, ref):
                raise ModelConfigRejected("配置版本或密钥引用已变化。")
            # Old databases have no binding until their first update. Pin the
            # previous generation before replacing any legacy credential.
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='role_model_key_versions'"
            ).fetchone()
            if table:
                bound = conn.execute(
                    "SELECT revision,generation FROM role_model_key_versions WHERE agent_id=?",
                    (config.agent_id,),
                ).fetchone()
                if bound and bound != (config.revision, generation):
                    raise ModelConfigRejected("密钥与已保存的配置版本不一致。")
        if generation != self._generation(ref):
            raise ModelConfigRejected("密钥版本已变化。")
        return generation

    def _connect(self) -> sqlite3.Connection:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS role_model_configs (
                agent_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                base_url TEXT NOT NULL,
                model TEXT NOT NULL,
                temperature REAL NOT NULL,
                max_tokens INTEGER NOT NULL,
                timeout_seconds REAL NOT NULL,
                enabled INTEGER NOT NULL,
                api_key_ref TEXT,
                api_key_hint TEXT,
                updated_at TEXT NOT NULL,
                updated_by TEXT NOT NULL,
                revision INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS role_model_config_audits (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                action TEXT NOT NULL,
                actor TEXT NOT NULL,
                detail_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS role_model_key_versions ("
            "agent_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, generation TEXT)"
        )
        return connection

    def _read_row(self, agent_id: str) -> sqlite3.Row | None:
        if not self.database.exists():
            return None
        with closing(
            sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as conn:
            connection = conn
            connection.row_factory = sqlite3.Row
            table = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'role_model_configs'"
            ).fetchone()
            if table is None:
                return None
            return connection.execute(
                "SELECT * FROM role_model_configs WHERE agent_id = ?", (agent_id,)
            ).fetchone()

    def _default(self, agent: AgentId) -> RoleModelConfig:
        role = ROLES[agent]
        preset = PROVIDER_PRESETS[_DEFAULT_PROVIDER]
        return RoleModelConfig(
            agent_id=agent.value,
            agent_name=role.name,
            responsibility=role.responsibility,
            work_types=tuple(sorted(work_type.value for work_type in role.work_types)),
            configured=False,
            provider=_DEFAULT_PROVIDER,
            provider_label=str(preset["label"]),
            base_url=str(preset["baseUrl"]),
            model=str(preset["defaultModel"]),
            temperature=_DEFAULT_TEMPERATURE,
            max_tokens=_DEFAULT_MAX_TOKENS,
            timeout_seconds=_DEFAULT_TIMEOUT_SECONDS,
            enabled=False,
            api_key_configured=False,
            api_key_hint=None,
            updated_at=None,
            updated_by=None,
            revision=0,
        )

    def _from_row(self, agent: AgentId, row: sqlite3.Row) -> RoleModelConfig:
        role = ROLES[agent]
        preset = PROVIDER_PRESETS[row["provider"]]
        ref = row["api_key_ref"]
        key_configured = bool(ref) and self.secrets.exists(str(ref))
        return RoleModelConfig(
            agent_id=agent.value,
            agent_name=role.name,
            responsibility=role.responsibility,
            work_types=tuple(sorted(work_type.value for work_type in role.work_types)),
            configured=True,
            provider=str(row["provider"]),
            provider_label=str(preset["label"]),
            base_url=str(row["base_url"]),
            model=str(row["model"]),
            temperature=float(row["temperature"]),
            max_tokens=int(row["max_tokens"]),
            timeout_seconds=float(row["timeout_seconds"]),
            enabled=bool(row["enabled"]),
            api_key_configured=key_configured,
            api_key_hint=str(row["api_key_hint"])
            if key_configured and row["api_key_hint"]
            else None,
            updated_at=str(row["updated_at"]),
            updated_by=str(row["updated_by"]),
            revision=int(row["revision"]),
        )

    def list_roles(self) -> list[dict[str, Any]]:
        return [self.get_role(agent).to_payload() for agent in AgentId]

    def get_role(self, agent_id: str | AgentId) -> RoleModelConfig:
        agent = _validate_agent_id(agent_id)
        row = self._read_row(agent.value)
        if row is None:
            return self._default(agent)
        return self._from_row(agent, row)

    def list_audits(
        self,
        *,
        agent_id: str | AgentId | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return a page of non-sensitive audit rows, newest first."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ModelConfigRejected("limit must be an integer in 1..100")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ModelConfigRejected("offset must be a non-negative integer")
        agent_filter = _validate_agent_id(agent_id).value if agent_id is not None else None
        if not self.database.exists():
            return []
        with closing(
            sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as conn:
            connection = conn
            connection.row_factory = sqlite3.Row
            table = connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name = 'role_model_config_audits'"
            ).fetchone()
            if table is None:
                return []
            sql = (
                "SELECT audit_id, agent_id, action, actor, detail_json, created_at "
                "FROM role_model_config_audits"
            )
            params: list[Any] = []
            if agent_filter is not None:
                sql += " WHERE agent_id = ?"
                params.append(agent_filter)
            sql += " ORDER BY audit_id DESC LIMIT ? OFFSET ?"
            params.extend((limit, offset))
            rows = connection.execute(sql, params).fetchall()
        audits: list[dict[str, Any]] = []
        for row in rows:
            try:
                detail = json.loads(row["detail_json"])
            except (TypeError, ValueError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            audits.append(
                {
                    "auditId": int(row["audit_id"]),
                    "agentId": str(row["agent_id"]),
                    "action": str(row["action"]),
                    "actor": str(row["actor"]),
                    "detail": detail,
                    "createdAt": str(row["created_at"]),
                }
            )
        return audits

    def count_audits(self, *, agent_id: str | AgentId | None = None) -> int:
        """Count non-sensitive audit rows, optionally filtered by role."""
        agent_filter = _validate_agent_id(agent_id).value if agent_id is not None else None
        if not self.database.exists():
            return 0
        with closing(
            sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as conn:
            connection = conn
            table = connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name = 'role_model_config_audits'"
            ).fetchone()
            if table is None:
                return 0
            sql = "SELECT COUNT(*) FROM role_model_config_audits"
            params: list[Any] = []
            if agent_filter is not None:
                sql += " WHERE agent_id = ?"
                params.append(agent_filter)
            row = connection.execute(sql, params).fetchone()
        return int(row[0]) if row is not None else 0

    def update_role(
        self,
        agent_id: str | AgentId,
        *,
        provider: Any,
        base_url: Any,
        model: Any,
        temperature: Any = _DEFAULT_TEMPERATURE,
        max_tokens: Any = _DEFAULT_MAX_TOKENS,
        timeout_seconds: Any = _DEFAULT_TIMEOUT_SECONDS,
        enabled: Any = False,
        api_key: str | None = None,
        clear_api_key: Any = False,
        actor: str = "HUMAN-LOCAL",
    ) -> RoleModelConfig:
        agent = _validate_agent_id(agent_id)
        if not isinstance(provider, str) or provider not in PROVIDER_PRESETS:
            raise ModelConfigRejected(f"unknown provider: {provider}")
        preset = PROVIDER_PRESETS[provider]
        normalized_base_url = _validate_base_url(base_url)
        normalized_model = _validate_text(model, "model", minimum=1, maximum=128)
        normalized_temperature = _validate_number(
            temperature, "temperature", minimum=0.0, maximum=2.0
        )
        normalized_max_tokens = _validate_int(max_tokens, "max_tokens", minimum=1, maximum=200_000)
        normalized_timeout = _validate_number(
            timeout_seconds, "timeout_seconds", minimum=1.0, maximum=300.0
        )
        if not isinstance(enabled, bool):
            raise ModelConfigRejected("enabled must be a boolean")
        if not isinstance(clear_api_key, bool):
            raise ModelConfigRejected("clear_api_key must be a boolean")
        normalized_actor = _validate_text(actor, "actor", minimum=1, maximum=64)
        if api_key is not None and clear_api_key:
            raise ModelConfigRejected("api_key and clear_api_key cannot be combined")
        if api_key is not None:
            try:
                cleaned_key = validate_api_key(api_key)
            except SecretStoreError as exc:
                raise ModelConfigRejected(str(exc)) from exc
        else:
            cleaned_key = None

        current = self.get_role(agent)
        ref = self._server_ref(agent.value)
        existing_key = self.secrets.exists(ref)
        if (
            existing_key
            and cleaned_key is None
            and not clear_api_key
            and (
                not current.configured
                or (provider, normalized_base_url) != (current.provider, current.base_url)
            )
        ):
            raise ModelConfigRejected("更换提供方或地址时，请明确清除旧密钥或提供新密钥。")
        if cleaned_key is not None:
            prospective_key = True
        elif clear_api_key:
            prospective_key = False
        else:
            prospective_key = existing_key
        if enabled and bool(preset["requiresApiKey"]) and not prospective_key:
            raise ModelConfigRejected("api_key is required before enabling this role model")

        with closing(self._connect()) as conn:
            # Existing stores are migrated before a file replacement so that a
            # crash can never associate its new key with the previous endpoint.
            if current.api_key_configured:
                with conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO role_model_key_versions VALUES (?,?,?)",
                        (agent.value, current.revision, self._generation(ref)),
                    )
            conn.execute("BEGIN IMMEDIATE")
            latest = self.get_role(agent)
            if latest != current or self.secrets.exists(ref) != existing_key:
                raise ModelConfigRejected("配置已变化，请重新读取后再保存。")
            if existing_key and not clear_api_key and cleaned_key is None:
                self.credential_generation(current)
            now = self._now()
            revision = current.revision + 1
            changing = cleaned_key is not None or clear_api_key
            previous_secret = None
            if existing_key and changing:
                try:
                    self.credential_generation(current)
                    previous_secret = self.secrets.get(ref)
                except (SecretStoreError, ModelConfigRejected, OSError):
                    pass
            conn.execute("SAVEPOINT role_update")
            try:
                if cleaned_key is not None:
                    hint = self.secrets.put(ref, cleaned_key)
                elif clear_api_key:
                    self.secrets.delete(ref)
                    hint = None
                else:
                    hint = current.api_key_hint if existing_key else None
                api_key_ref = ref if hint else None
                conn.execute(
                    "INSERT OR REPLACE INTO role_model_key_versions VALUES (?,?,?)",
                    (agent.value, revision, self._generation(ref) if api_key_ref else None),
                )
                conn.execute(
                    """
                        INSERT INTO role_model_configs (
                            agent_id, provider, base_url, model, temperature, max_tokens,
                            timeout_seconds, enabled, api_key_ref, api_key_hint,
                            updated_at, updated_by, revision
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(agent_id) DO UPDATE SET
                            provider = excluded.provider,
                            base_url = excluded.base_url,
                            model = excluded.model,
                            temperature = excluded.temperature,
                            max_tokens = excluded.max_tokens,
                            timeout_seconds = excluded.timeout_seconds,
                            enabled = excluded.enabled,
                            api_key_ref = excluded.api_key_ref,
                            api_key_hint = excluded.api_key_hint,
                            updated_at = excluded.updated_at,
                            updated_by = excluded.updated_by,
                            revision = excluded.revision
                        """,
                    (
                        agent.value,
                        provider,
                        normalized_base_url,
                        normalized_model,
                        normalized_temperature,
                        normalized_max_tokens,
                        normalized_timeout,
                        1 if enabled else 0,
                        api_key_ref,
                        hint,
                        now,
                        normalized_actor,
                        revision,
                    ),
                )
                conn.execute(
                    """
                        INSERT INTO role_model_config_audits (agent_id, action, actor, detail_json, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                    (
                        agent.value,
                        "updated",
                        normalized_actor,
                        json.dumps(
                            {
                                "provider": provider,
                                "baseUrl": normalized_base_url,
                                "model": normalized_model,
                                "enabled": enabled,
                                "apiKeyConfigured": prospective_key,
                                "keyChanged": bool(cleaned_key is not None),
                                "keyCleared": clear_api_key,
                                "revision": revision,
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        now,
                    ),
                )
                conn.commit()
            except (sqlite3.Error, SecretStoreError, OSError) as exc:
                # Keep the writer lock until compensation completes. Never erase
                # an existing unreadable secret while handling a failed save.
                if changing:
                    try:
                        if previous_secret is not None and conn.in_transaction:
                            conn.execute("ROLLBACK TO role_update")
                            self.secrets.put(ref, previous_secret)
                            conn.execute(
                                "UPDATE role_model_key_versions SET generation=? "
                                "WHERE agent_id=? AND revision=?",
                                (self._generation(ref), agent.value, current.revision),
                            )
                            conn.commit()
                        elif not existing_key and conn.in_transaction:
                            self.secrets.delete(ref)
                    except (SecretStoreError, OSError, sqlite3.Error):
                        pass
                raise ModelConfigRejected("配置保存失败，请核对配置和密钥版本。") from exc

        return self.get_role(agent)

    def record_audit(
        self, agent_id: str | AgentId, action: str, actor: str, detail: Mapping[str, Any]
    ) -> None:
        """Append one non-sensitive audit row; audit failures never break the caller."""
        agent = _validate_agent_id(agent_id)
        if not isinstance(action, str) or not 1 <= len(action) <= 32:
            raise ModelConfigRejected("invalid audit action")
        normalized_actor = _validate_text(actor, "actor", minimum=1, maximum=64)
        encoded = json.dumps(dict(detail), sort_keys=True, separators=(",", ":"))
        try:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT INTO role_model_config_audits (agent_id, action, actor, detail_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (agent.value, action, normalized_actor, encoded, self._now()),
                )
        except sqlite3.Error:
            pass

    def _record_audit(self, agent_id: str, actor: str, detail: dict[str, Any]) -> None:
        self.record_audit(agent_id, "tested", actor, detail)

    def test_connection(
        self,
        agent_id: str | AgentId,
        *,
        actor: str = "HUMAN-LOCAL",
        transport: Callable[[str, dict[str, Any], dict[str, str], float], tuple[int, bytes]]
        | None = None,
    ) -> ConnectionTestResult:
        agent = _validate_agent_id(agent_id)
        normalized_actor = _validate_text(actor, "actor", minimum=1, maximum=64)
        config = self.get_role(agent)
        if not config.configured:
            raise ModelConfigRejected("role model config is not set")
        if transport is None or transport is _http_post_json:
            self._record_audit(
                agent.value,
                normalized_actor,
                {
                    "ok": False,
                    "statusCode": None,
                    "latencyMs": 0,
                    "reason": "call_gate_required",
                    "modelSource": "NONE",
                },
            )
            return ConnectionTestResult(
                False, None, None, _EGRESS_CLOSED, config.model, self._now()
            )
        ref = self._server_ref(agent.value)
        preset = PROVIDER_PRESETS[config.provider]
        key: str | None = None
        if config.api_key_configured:
            try:
                key = self.secrets.get(ref)
            except SecretStoreError:
                key = None
        tested_at = self._now()
        if bool(preset["requiresApiKey"]) and not key:
            message = "API 密钥未配置或不可读取"
            self._record_audit(
                agent.value,
                normalized_actor,
                {"ok": False, "statusCode": None, "latencyMs": 0, "reason": "missing_api_key"},
            )
            return ConnectionTestResult(False, None, None, message, config.model, tested_at)

        url = f"{config.base_url}/chat/completions"
        payload = {
            "model": config.model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
            "temperature": 0,
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        call = transport
        started = time.monotonic()

        def elapsed() -> int:
            return max(0, round((time.monotonic() - started) * 1000))

        status_code: int | None = None
        try:
            status, body = call(url, payload, headers, config.timeout_seconds)
        except urllib.error.HTTPError as exc:
            status_code = int(exc.code)
            if 300 <= status_code < 400:
                message = f"模型端点返回重定向 HTTP {status_code}，已拒绝以避免密钥泄露"
            else:
                try:
                    error_body = exc.read(_MAX_RESPONSE_BYTES)
                except Exception:  # noqa: BLE001 - error body is best effort
                    error_body = b""
                detail = _sanitize(_extract_error_message(error_body), key)
                suffix = f": {detail}" if detail else ""
                message = f"模型端点返回 HTTP {status_code}{suffix}"
            ok, latency = False, elapsed()
        except TimeoutError:
            message = "请求超时"
            ok, latency = False, elapsed()
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                message = "请求超时"
            else:
                message = f"无法连接模型端点: {_sanitize(str(exc.reason), key)}"
            ok, latency = False, elapsed()
        except OSError as exc:
            message = f"无法连接模型端点: {_sanitize(str(exc), key)}"
            ok, latency = False, elapsed()
        else:
            status_code = int(status)
            latency = elapsed()
            if 200 <= status_code < 300:
                ok, content = _extract_content(body)
                message = _sanitize(content, key) if ok else content
            elif 300 <= status_code < 400:
                ok, message = False, f"模型端点返回重定向 HTTP {status_code}，已拒绝以避免密钥泄露"
            else:
                detail = _sanitize(_extract_error_message(body), key)
                suffix = f": {detail}" if detail else ""
                ok, message = False, f"模型端点返回 HTTP {status_code}{suffix}"

        self._record_audit(
            agent.value,
            normalized_actor,
            {
                "ok": ok,
                "statusCode": status_code,
                "latencyMs": latency,
                "model": config.model,
                "modelSource": "TEST_TRANSPORT",
            },
        )
        return ConnectionTestResult(
            ok, latency, status_code, message, config.model, tested_at, "TEST_TRANSPORT"
        )
