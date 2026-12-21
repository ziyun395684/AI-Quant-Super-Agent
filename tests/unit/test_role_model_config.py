"""Per-role model config: encrypted key store, validation, connectivity test and API."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from poc.dashboard.overview_service import create_app
from poc.model_gateway.role_model_config import (
    MODEL_CONFIG_FORMAT,
    PROVIDER_PRESETS,
    ModelConfigRejected,
    RoleModelConfigService,
)
from poc.security.model_secret_store import (
    LocalModelSecretStore,
    SecretStoreError,
    mask_api_key,
)

SECRET = "sk-synthetic-test-key-0001-abcd"
CONFIG_PATH = "/api/v1/dashboard/model-config"


class _ModelServer:
    def __init__(self, responses: list[tuple[int, Any, dict[str, str]]]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, url, payload, headers, timeout):
        self.requests.append(
            {
                "path": urlsplit(url).path,
                "authorization": headers.get("Authorization"),
                "content_type": headers.get("Content-Type"),
                "body": payload,
            }
        )
        status, body, _extra = self.responses.pop(0)
        return status, body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

    base_url = "http://127.0.0.1:11434/v1"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass


def _audits(database: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(database)) as conn:
        return list(
            conn.execute(
                "SELECT agent_id, action FROM role_model_config_audits ORDER BY audit_id"
            ).fetchall()
        )


def _service(tmp_path: Path) -> tuple[RoleModelConfigService, Path, Path]:
    database = tmp_path / "model-config.sqlite3"
    secrets_dir = tmp_path / "model-secrets"
    return (
        RoleModelConfigService(database, LocalModelSecretStore(secrets_dir)),
        database,
        secrets_dir,
    )


def test_secret_store_roundtrip_masks_and_does_not_store_plaintext(tmp_path):
    store = LocalModelSecretStore(tmp_path / "secrets")
    assert mask_api_key(SECRET) == "****abcd"
    assert mask_api_key("short") == "****"
    hint = store.put("role-model-A02", SECRET)
    assert hint == "****abcd"
    assert store.exists("role-model-A02")
    assert store.get("role-model-A02") == SECRET
    secret_file = tmp_path / "secrets" / "role-model-A02.secret"
    raw = secret_file.read_bytes()
    assert SECRET.encode("utf-8") not in raw
    if store.protection == "dpapi-current-user":
        assert raw.startswith(b"AQS-DPAPI-1\n")
    assert store.delete("role-model-A02") is True
    assert store.delete("role-model-A02") is False
    assert store.exists("role-model-A02") is False
    with pytest.raises(SecretStoreError, match="secret not found"):
        store.get("role-model-A02")


@pytest.mark.parametrize("secret_id", ["../evil", "a", "bad id", "role/model", ""])
def test_secret_store_rejects_invalid_secret_ids(tmp_path, secret_id):
    store = LocalModelSecretStore(tmp_path / "secrets")
    with pytest.raises(SecretStoreError, match="invalid secret id"):
        store.put(secret_id, SECRET)


@pytest.mark.parametrize(
    ("api_key", "message"),
    [
        ("short", "too short"),
        ("has space\x00inside-key-1234", "control characters"),
        ("x" * 513, "too long"),
        (123456789, "must be a string"),
    ],
)
def test_secret_store_rejects_invalid_api_keys(tmp_path, api_key, message):
    store = LocalModelSecretStore(tmp_path / "secrets")
    with pytest.raises(SecretStoreError, match=message):
        store.put("role-model-A02", api_key)


def test_secret_store_rejects_corrupted_file(tmp_path):
    store = LocalModelSecretStore(tmp_path / "secrets")
    store.put("role-model-A02", SECRET)
    (tmp_path / "secrets" / "role-model-A02.secret").write_bytes(b"garbage")
    with pytest.raises(SecretStoreError, match="unknown format"):
        store.get("role-model-A02")


def test_defaults_list_all_ten_roles_without_creating_database(tmp_path):
    service, database, _secrets = _service(tmp_path)
    roles = service.list_roles()
    assert [role["agentId"] for role in roles] == [f"A0{index}" for index in range(10)]
    assert all(role["configured"] is False for role in roles)
    assert all(role["enabled"] is False for role in roles)
    assert all(role["apiKeyConfigured"] is False for role in roles)
    assert roles[0]["agentName"] == "Super Agent"
    assert set(PROVIDER_PRESETS) == {
        "openai_compatible",
        "deepseek",
        "dashscope",
        "ollama",
        "custom",
    }
    assert not database.exists()


def test_update_role_stores_encrypted_key_and_audits_without_secrets(tmp_path):
    service, database, secrets_dir = _service(tmp_path)
    saved = service.update_role(
        "A02",
        provider="deepseek",
        base_url="https://api.deepseek.com/v1/",
        model="deepseek-chat",
        temperature=0.3,
        max_tokens=2048,
        timeout_seconds=20,
        enabled=True,
        api_key=SECRET,
        actor="HUMAN-LOCAL",
    )
    assert saved.configured is True
    assert saved.base_url == "https://api.deepseek.com/v1"
    assert saved.enabled is True
    assert saved.api_key_configured is True
    assert saved.api_key_hint == "****abcd"
    assert saved.revision == 1
    assert saved.temperature == 0.3
    assert saved.max_tokens == 2048
    assert saved.timeout_seconds == 20.0
    assert (secrets_dir / "role-model-A02.secret").is_file()
    db_bytes = database.read_bytes()
    assert SECRET.encode("utf-8") not in db_bytes
    assert SECRET not in json.dumps(saved.to_payload())
    row = service.get_role("A02")
    assert row.api_key_configured is True
    assert _audits(database) == [("A02", "updated")]

    kept = service.update_role(
        "A02",
        provider="deepseek",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-reasoner",
        enabled=True,
    )
    assert kept.model == "deepseek-reasoner"
    assert kept.api_key_configured is True
    assert kept.api_key_hint == "****abcd"
    assert kept.revision == 2
    assert service.secrets.get("role-model-A02") == SECRET

    cleared = service.update_role(
        "A02",
        provider="deepseek",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-reasoner",
        enabled=False,
        clear_api_key=True,
    )
    assert cleared.api_key_configured is False
    assert cleared.api_key_hint is None
    assert cleared.revision == 3
    assert not (secrets_dir / "role-model-A02.secret").exists()


def test_enabling_key_provider_requires_existing_or_new_key(tmp_path):
    service, database, secrets_dir = _service(tmp_path)
    with pytest.raises(ModelConfigRejected, match="api_key is required"):
        service.update_role(
            "A03",
            provider="deepseek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            enabled=True,
        )
    assert not database.exists()
    assert not (secrets_dir / "role-model-A03.secret").exists()

    saved = service.update_role(
        "A03",
        provider="deepseek",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        enabled=False,
    )
    assert saved.configured is True
    assert saved.api_key_configured is False
    with pytest.raises(ModelConfigRejected, match="api_key is required"):
        service.update_role(
            "A03",
            provider="deepseek",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            enabled=True,
        )


def test_ollama_can_enable_without_key(tmp_path):
    service, _database, _secrets = _service(tmp_path)
    saved = service.update_role(
        "A04",
        provider="ollama",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen2.5-coder:7b",
        enabled=True,
    )
    assert saved.enabled is True
    assert saved.api_key_configured is False
    assert saved.api_key_hint is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"provider": "unknown"}, "unknown provider"),
        ({"base_url": "ftp://example.com/v1"}, "http or https"),
        ({"base_url": "http://api.example.com/v1"}, "https unless targeting loopback"),
        ({"base_url": "https://" + "user:" + "pass" + "@api.example.com/v1"}, "embed credentials"),
        ({"base_url": "https://api.example.com/v1?x=1"}, "query or fragment"),
        ({"base_url": "not a url"}, "whitespace"),
        ({"model": "   "}, "must not be empty"),
        ({"temperature": 2.5}, "temperature must be between"),
        ({"temperature": True}, "temperature must be a number"),
        ({"max_tokens": 0}, "max_tokens must be between"),
        ({"max_tokens": 10.5}, "max_tokens must be an integer"),
        ({"timeout_seconds": 0.5}, "timeout_seconds must be between"),
        ({"enabled": "yes"}, "enabled must be a boolean"),
        ({"actor": ""}, "actor must not be empty"),
        ({"api_key": "short"}, "api_key is too short"),
        ({"api_key": SECRET, "clear_api_key": True}, "cannot be combined"),
        ({"clear_api_key": "yes"}, "clear_api_key must be a boolean"),
    ],
)
def test_update_role_validation(tmp_path, kwargs, message):
    service, _database, _secrets = _service(tmp_path)
    arguments: dict[str, Any] = {
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "enabled": False,
        **kwargs,
    }
    with pytest.raises(ModelConfigRejected, match=message):
        service.update_role("A05", **arguments)


def test_unknown_agent_is_rejected(tmp_path):
    service, _database, _secrets = _service(tmp_path)
    with pytest.raises(ModelConfigRejected, match="unknown agent id"):
        service.get_role("A10")
    with pytest.raises(ModelConfigRejected, match="unknown agent id"):
        service.update_role(
            "HUMAN",
            provider="ollama",
            base_url="http://127.0.0.1:11434/v1",
            model="qwen2.5:7b",
        )


@pytest.mark.parametrize(
    "provider,base_url,key",
    [
        ("openai_compatible", "https://api.example.com/v1", SECRET),
        ("ollama", "http://127.0.0.1:11434/v1", None),
    ],
)
def test_v33_t08_default_connection_test_closed(tmp_path, monkeypatch, provider, base_url, key):
    service, _database, _secrets = _service(tmp_path)
    service.update_role(
        "A02", provider=provider, base_url=base_url, model="fixture", enabled=True, api_key=key
    )
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        pytest.fail("legacy connection test attempted real transport")

    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    monkeypatch.setattr(service.secrets, "get", forbidden)
    result = service.test_connection("A02")
    assert not result.ok
    assert result.status_code is None
    assert "call_gate" in result.message
    assert not calls


def test_v33_t08_old_raw_sender_closed(monkeypatch):
    from poc.model_gateway.role_model_config import _http_post_json

    def forbidden(*args, **kwargs):
        pytest.fail("legacy HTTP sender attempted real transport")

    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    with pytest.raises(ModelConfigRejected, match="call_gate"):
        _http_post_json("https://api.example.com/v1", {}, {}, 1.0)


def test_connection_success_sends_minimal_request_and_audits(tmp_path):
    service, database, _secrets = _service(tmp_path)
    with _ModelServer([(200, {"choices": [{"message": {"content": "pong"}}]}, {})]) as server:
        service.update_role(
            "A02",
            provider="openai_compatible",
            base_url=server.base_url,
            model="mock-model",
            temperature=0.2,
            max_tokens=512,
            timeout_seconds=10,
            enabled=True,
            api_key=SECRET,
        )
        result = service.test_connection("A02", actor="HUMAN-LOCAL", transport=server)
    assert result.ok is True
    assert result.model_source == result.to_payload()["modelSource"] == "TEST_TRANSPORT"
    assert result.status_code == 200
    assert result.message == "pong"
    assert result.model == "mock-model"
    assert isinstance(result.latency_ms, int) and result.latency_ms >= 0
    assert len(server.requests) == 1
    sent = server.requests[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["authorization"] == f"Bearer {SECRET}"
    assert sent["body"]["model"] == "mock-model"
    assert sent["body"]["max_tokens"] == 8
    assert sent["body"]["temperature"] == 0
    assert sent["body"]["messages"] == [{"role": "user", "content": "ping"}]
    assert _audits(database) == [("A02", "updated"), ("A02", "tested")]
    with closing(sqlite3.connect(database)) as conn:
        detail = conn.execute(
            "SELECT detail_json FROM role_model_config_audits WHERE action = 'tested'"
        ).fetchone()[0]
    assert SECRET not in detail
    assert "tested_at" not in json.loads(detail)


def test_connection_http_error_is_sanitized(tmp_path):
    service, _database, _secrets = _service(tmp_path)
    error_body = {"error": {"message": f"bad key {SECRET}\nplease retry"}}
    with _ModelServer([(401, error_body, {})]) as server:
        service.update_role(
            "A02",
            provider="openai_compatible",
            base_url=server.base_url,
            model="mock-model",
            enabled=True,
            api_key=SECRET,
        )
        result = service.test_connection("A02", transport=server)
    assert result.ok is False
    assert result.status_code == 401
    assert "HTTP 401" in result.message
    assert SECRET not in result.message
    assert "\n" not in result.message


def test_connection_refuses_redirect_without_following(tmp_path):
    service, _database, _secrets = _service(tmp_path)
    with _ModelServer(
        [(302, {"error": "moved"}, {"Location": "http://127.0.0.1:1/steal"})]
    ) as server:
        service.update_role(
            "A02",
            provider="openai_compatible",
            base_url=server.base_url,
            model="mock-model",
            enabled=True,
            api_key=SECRET,
        )
        result = service.test_connection("A02", transport=server)
    assert result.ok is False
    assert result.status_code == 302
    assert "重定向" in result.message
    assert len(server.requests) == 1


def test_connection_invalid_response_shape_and_missing_key(tmp_path):
    service, _database, secrets_dir = _service(tmp_path)
    with _ModelServer([(200, {"choices": []}, {})]) as server:
        service.update_role(
            "A02",
            provider="openai_compatible",
            base_url=server.base_url,
            model="mock-model",
            enabled=True,
            api_key=SECRET,
        )
        result = service.test_connection("A02", transport=server)
    assert result.ok is False
    assert result.status_code == 200
    assert "choices" in result.message

    (secrets_dir / "role-model-A02.secret").unlink()
    assert service.get_role("A02").api_key_configured is False
    missing = service.test_connection("A02", transport=server)
    assert missing.ok is False
    assert missing.status_code is None
    assert "密钥未配置" in missing.message


def test_connection_timeout_and_network_error_via_transport(tmp_path):
    service, _database, _secrets = _service(tmp_path)
    service.update_role(
        "A02",
        provider="ollama",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen2.5:7b",
        enabled=True,
    )

    def timeout_transport(_url, _payload, _headers, _timeout):
        raise TimeoutError("timed out")

    timed = service.test_connection("A02", transport=timeout_transport)
    assert timed.ok is False
    assert timed.status_code is None
    assert timed.message == "请求超时"

    def error_transport(_url, _payload, _headers, _timeout):
        raise OSError("connection refused")

    failed = service.test_connection("A02", transport=error_transport)
    assert failed.ok is False
    assert "无法连接模型端点" in failed.message


def test_connection_requires_existing_config(tmp_path):
    service, _database, _secrets = _service(tmp_path)
    with pytest.raises(ModelConfigRejected, match="not set"):
        service.test_connection("A06")


def test_api_lists_updates_masks_and_tests(tmp_path):
    database = tmp_path / "research.sqlite"
    config_db = tmp_path / "model-config.sqlite3"
    secrets_dir = tmp_path / "secrets"
    app = create_app(
        database,
        model_config_database=config_db,
        model_secrets_dir=secrets_dir,
    )
    with TestClient(app) as client:
        listing = client.get(CONFIG_PATH)
        assert listing.status_code == 200
        body = listing.json()
        assert body["format"] == MODEL_CONFIG_FORMAT
        assert len(body["agents"]) == 10
        assert len(body["providers"]) == len(PROVIDER_PRESETS)
        assert body["secretsProtection"] in {"dpapi-current-user", "file-permissions-0600"}

        with _ModelServer([(200, {"choices": [{"message": {"content": "ok"}}]}, {})]) as server:
            reply = client.put(
                f"{CONFIG_PATH}/A02",
                json={
                    "provider": "openai_compatible",
                    "base_url": server.base_url,
                    "model": "mock-model",
                    "temperature": 0.5,
                    "max_tokens": 1024,
                    "timeout_seconds": 10,
                    "enabled": True,
                    "api_key": SECRET,
                },
            )
            assert reply.status_code == 200
            saved = reply.json()
            assert saved["apiKeyConfigured"] is True
            assert saved["apiKeyHint"] == "****abcd"
            assert SECRET not in reply.text
            assert saved["revision"] == 1

            fetched = client.get(CONFIG_PATH).json()["agents"]
            role_a02 = next(item for item in fetched if item["agentId"] == "A02")
            assert role_a02["apiKeyHint"] == "****abcd"
            assert role_a02["enabled"] is True

            tested = client.post(f"{CONFIG_PATH}/A02/test")
            assert tested.status_code == 200
            assert tested.json()["ok"] is False
            assert tested.json()["modelSource"] == "NONE"
            assert "call_gate" in tested.json()["message"]
            assert server.requests == []
            assert SECRET not in tested.text

        bad = client.put(
            f"{CONFIG_PATH}/A02",
            json={"provider": "deepseek", "base_url": "http://example.com/v1", "model": "x"},
        )
        assert bad.status_code == 400
        assert "https" in bad.json()["detail"]

        missing_field = client.put(f"{CONFIG_PATH}/A02", json={"provider": "deepseek"})
        assert missing_field.status_code == 400
        assert "missing field" in missing_field.json()["detail"]

        bad_body = client.put(
            f"{CONFIG_PATH}/A02", content=b"not json", headers={"Content-Type": "application/json"}
        )
        assert bad_body.status_code == 400

        unknown = client.put(
            f"{CONFIG_PATH}/A99",
            json={"provider": "ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen"},
        )
        assert unknown.status_code == 400

        unconfigured = client.post(f"{CONFIG_PATH}/A07/test")
        assert unconfigured.status_code == 400

        assert client.get("/api/v1/dashboard/overview").status_code == 200

    assert SECRET.encode("utf-8") not in config_db.read_bytes()
    assert (secrets_dir / "role-model-A02.secret").is_file()
    assert not database.exists()
