"""Model config audit listing: service filtering, API and secret-free details."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from poc.dashboard.model_config_service import register_model_config_routes
from poc.model_gateway.role_model_config import (
    MODEL_AUDIT_FORMAT,
    ModelConfigRejected,
    RoleModelConfigService,
)
from poc.model_gateway.role_router import RoleMessage, RoleModelRouter
from poc.security.model_secret_store import LocalModelSecretStore

_FIXTURE_PREFIX = "sk"
SECRET = f"{_FIXTURE_PREFIX}-fixture-audit-list-0001-zzzz"
AUDIT_PATH = "/api/v1/dashboard/model-config/audits"


def _service(tmp_path: Path) -> RoleModelConfigService:
    return RoleModelConfigService(
        tmp_path / "config.sqlite3", LocalModelSecretStore(tmp_path / "secrets")
    )


def _configure(service: RoleModelConfigService, agent_id: str, *, model: str = "model-a") -> None:
    service.update_role(
        agent_id,
        provider="openai_compatible",
        base_url="https://api.example.com/v1",
        model=model,
        enabled=True,
        api_key=SECRET,
        actor="HUMAN-ONE",
    )


def _client(service: RoleModelConfigService) -> TestClient:
    app = FastAPI()
    register_model_config_routes(app, service)
    return TestClient(app)


def test_list_audits_on_missing_database_is_empty_and_read_only(tmp_path):
    service = _service(tmp_path)
    assert service.list_audits() == []
    assert not service.database.exists()


def test_list_audits_without_audit_table_is_empty(tmp_path):
    service = _service(tmp_path)
    with closing(sqlite3.connect(service.database)) as conn:
        conn.execute("CREATE TABLE other (id INTEGER PRIMARY KEY)")
        conn.commit()
    assert service.list_audits() == []


@pytest.mark.parametrize("limit", [0, -1, 101, True, "5", 1.5, None])
def test_list_audits_rejects_bad_limit(tmp_path, limit):
    service = _service(tmp_path)
    with pytest.raises(ModelConfigRejected, match="limit"):
        service.list_audits(limit=limit)


@pytest.mark.parametrize("offset", [-1, True, "0", 1.5, None])
def test_list_audits_rejects_bad_offset(tmp_path, offset):
    service = _service(tmp_path)
    with pytest.raises(ModelConfigRejected, match="offset"):
        service.list_audits(offset=offset)


def test_count_audits_missing_db_and_table_are_zero(tmp_path):
    service = _service(tmp_path)
    assert service.count_audits() == 0
    assert not service.database.exists()
    with closing(sqlite3.connect(service.database)) as conn:
        conn.execute("CREATE TABLE other (id INTEGER PRIMARY KEY)")
        conn.commit()
    assert service.count_audits() == 0


def test_count_audits_filters_by_agent_and_rejects_unknown(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a")
    _configure(service, "A03", model="model-b")
    service.record_audit("A02", "invoked", "HUMAN-TWO", {"ok": True})
    assert service.count_audits() == 3
    assert service.count_audits(agent_id="A02") == 2
    assert service.count_audits(agent_id="A03") == 1
    with pytest.raises(ModelConfigRejected, match="unknown agent"):
        service.count_audits(agent_id="A99")


def test_list_audits_paginates_newest_first(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a")
    _configure(service, "A03", model="model-b")
    service.record_audit("A02", "invoked", "HUMAN-TWO", {"ok": True})
    first_page = service.list_audits(limit=2, offset=0)
    second_page = service.list_audits(limit=2, offset=2)
    assert [row["action"] for row in first_page] == ["invoked", "updated"]
    assert first_page[1]["agentId"] == "A03"
    assert first_page[1]["detail"]["model"] == "model-b"
    assert len(second_page) == 1
    assert second_page[0]["detail"]["model"] == "model-a"
    assert first_page[0]["auditId"] > first_page[1]["auditId"] > second_page[0]["auditId"]
    assert service.list_audits(limit=2, offset=10) == []
    assert service.count_audits() == 3


def test_list_audits_rejects_unknown_agent(tmp_path):
    service = _service(tmp_path)
    with pytest.raises(ModelConfigRejected, match="unknown agent"):
        service.list_audits(agent_id="A99")


def test_list_audits_orders_filters_and_parses_details(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a")
    _configure(service, "A03", model="model-b")
    service.test_connection(
        "A02", transport=lambda *_: (200, b'{"choices":[{"message":{"content":"ok"}}]}')
    )
    service.record_audit(
        "A02",
        "invoked",
        "HUMAN-TWO",
        {"ok": True, "provider": "openai_compatible", "model": "model-a", "latencyMs": 12},
    )
    all_rows = service.list_audits(limit=10)
    assert [row["agentId"] for row in all_rows] == ["A02", "A02", "A03", "A02"]
    assert [row["action"] for row in all_rows] == ["invoked", "tested", "updated", "updated"]
    assert all(isinstance(row["detail"], dict) for row in all_rows)
    assert all(row["auditId"] > 0 for row in all_rows)
    assert all(row["createdAt"].endswith("+00:00") for row in all_rows)
    assert all_rows[0]["actor"] == "HUMAN-TWO"
    assert all_rows[0]["detail"]["latencyMs"] == 12
    assert all_rows[1]["detail"]["ok"] is True
    assert [row["action"] for row in service.list_audits(limit=2)] == ["invoked", "tested"]
    filtered = service.list_audits(agent_id="A03")
    assert len(filtered) == 1
    assert filtered[0]["action"] == "updated"
    assert filtered[0]["detail"]["model"] == "model-b"
    assert SECRET not in json.dumps(all_rows, ensure_ascii=False)


def test_list_audits_handles_corrupted_detail_json(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02")
    with closing(sqlite3.connect(service.database)) as conn:
        conn.execute("UPDATE role_model_config_audits SET detail_json = 'not-json'")
        conn.commit()
    rows = service.list_audits(agent_id="A02")
    assert len(rows) == 1
    assert rows[0]["detail"] == {}


def test_audit_api_lists_filters_and_hides_secrets(tmp_path):
    service = _service(tmp_path)
    _configure(service, "A02", model="model-a")
    _configure(service, "A03", model="model-b")
    transport_calls: list[dict[str, Any]] = []

    def transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        transport_calls.append({"url": url, "payload": payload, "headers": headers})
        return 200, b'{"choices":[{"message":{"content":"pong"}}]}'

    router = RoleModelRouter(service, transport=transport)
    router.invoke("A02", [RoleMessage("user", "ping")])
    client = _client(service)
    response = client.get(AUDIT_PATH)
    assert response.status_code == 200
    body = response.json()
    assert body["format"] == MODEL_AUDIT_FORMAT
    assert len(body["audits"]) == 3
    assert body["audits"][0]["action"] == "invoked"
    assert body["audits"][0]["agentId"] == "A02"
    assert body["audits"][0]["detail"]["ok"] is True
    assert body["audits"][0]["detail"]["provider"] == "openai_compatible"
    assert body["audits"][0]["detail"]["model"] == "model-a"
    assert "promptDigest" in body["audits"][0]["detail"]
    assert "responseDigest" in body["audits"][0]["detail"]
    assert SECRET not in response.text
    assert len(transport_calls) == 1

    filtered = client.get(AUDIT_PATH, params={"agent_id": "A03", "limit": 1})
    assert filtered.status_code == 200
    assert len(filtered.json()["audits"]) == 1
    assert filtered.json()["audits"][0]["agentId"] == "A03"
    assert filtered.json()["audits"][0]["detail"]["model"] == "model-b"

    paged = client.get(AUDIT_PATH, params={"limit": 2, "offset": 1})
    assert paged.status_code == 200
    page_body = paged.json()
    assert page_body["format"] == MODEL_AUDIT_FORMAT
    assert page_body["total"] == 3
    assert page_body["limit"] == 2
    assert page_body["offset"] == 1
    assert [row["agentId"] for row in page_body["audits"]] == ["A03", "A02"]
    assert [row["action"] for row in page_body["audits"]] == ["updated", "updated"]
    assert SECRET not in paged.text


def test_audit_api_error_paths(tmp_path):
    service = _service(tmp_path)
    client = _client(service)
    missing = client.get(AUDIT_PATH)
    assert missing.status_code == 200
    assert missing.json() == {
        "format": MODEL_AUDIT_FORMAT,
        "audits": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }
    assert not service.database.exists()
    unknown = client.get(AUDIT_PATH, params={"agent_id": "A99"})
    assert unknown.status_code == 400
    assert "unknown agent" in unknown.json()["detail"]
    assert client.get(AUDIT_PATH, params={"limit": 0}).status_code == 422
    assert client.get(AUDIT_PATH, params={"limit": 101}).status_code == 422
    assert client.get(AUDIT_PATH, params={"limit": "x"}).status_code == 422
    assert client.get(AUDIT_PATH, params={"offset": -1}).status_code == 422
    assert client.get(AUDIT_PATH, params={"offset": "x"}).status_code == 422
