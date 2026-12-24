"""Local console checks use the saved revision and no real model or secret."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from poc.dashboard.model_config_service import (
    MODEL_CONFIG_PATH,
    build_model_config_service,
    register_model_config_routes,
)
from poc.model_gateway.role_model_config import ModelConfigRejected

PROBE = {"mode": "OFFLINE", "revision": 1}
URL = MODEL_CONFIG_PATH + "/A02/test"
CONFIG = {
    "provider": "custom",
    "base_url": "https://example.invalid/v1",
    "model": "saved-v1",
    "enabled": True,
}


@pytest.fixture
def console(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    service = build_model_config_service(tmp_path / "console.db")
    service.update_role("A02", **CONFIG, api_key="synthetic-test-value-only")
    app = FastAPI()
    register_model_config_routes(app, service)
    monkeypatch.setattr(
        service.secrets, "get", lambda *_: pytest.fail("unexpected credential read")
    )
    with TestClient(app) as client:
        yield client, service


def test_v33_t12_offline_saved_role(console):
    client, service = console
    reply = client.post(URL, json=PROBE)
    assert reply.status_code == 200
    result = reply.json()
    assert result["ok"] and result["modelSource"] == "TEST_TRANSPORT"
    assert result["revision"] == 1 and result["mode"] == "OFFLINE"
    assert result["model"] == "saved-v1" and "未验证" in result["message"]
    detail = service.list_audits()[0]["detail"]
    assert detail["revision"] == 1 and detail["state"] == "SETTLED"
    assert detail["actualMinor"] == 0 and detail["modelSource"] == "TEST_TRANSPORT"
    assert "synthetic-test-value" not in reply.text + json.dumps(detail)
    assert not client.post(URL).json()["ok"]


def test_v33_t12_metadata_only(console):
    client, service = console
    service.update_role(
        "A03",
        provider="ollama",
        base_url="http://127.0.0.1/v1",
        model="local-fixture",
        enabled=True,
    )
    reply = client.post(URL.replace("A02", "A03"), json=PROBE).json()
    assert reply["ok"] and reply["modelSource"] == "NONE" and "仅" in reply["message"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        {"mode": "REAL", "revision": 1},
        {**PROBE, "revision": True},
        {**PROBE, "revision": 1.0},
        {**PROBE, "revision": 0},
        {**PROBE, "api_key": "not-a-key"},
        {**PROBE, "actor": "admin"},
        {**PROBE, "base_url": "http://127.0.0.1"},
        {**PROBE, "prompt": "extra"},
        {**PROBE, "retry": 1},
    ],
)
def test_v33_t12_no_client_overrides(console, body):
    client, _ = console
    assert client.post(URL, json=body).status_code == 400


def test_v33_t12_stale_disabled_and_missing(console):
    client, service = console
    assert client.post(URL, json={**PROBE, "revision": 2}).status_code == 409
    assert client.post(URL.replace("A02", "A04"), json=PROBE).status_code == 400
    service.secrets.delete("role-model-A02")
    assert client.post(URL, json=PROBE).status_code == 400
    service.update_role("A02", **{**CONFIG, "enabled": False})
    assert client.post(URL, json={**PROBE, "revision": 2}).status_code == 400


def test_v33_t12_origin_change_requires_explicit_key_action(console):
    _, service = console
    with pytest.raises(ModelConfigRejected):
        service.update_role("A02", **{**CONFIG, "base_url": "https://other.invalid/v1"})


def test_v33_t12_no_implicit_host_access(console, monkeypatch):
    client, _ = console
    monkeypatch.setenv("AQS_V33_LAB_HOST", "1")
    reply = client.post(URL, json=PROBE)
    assert reply.status_code == 200 and not reply.json()["ok"]
    assert reply.json()["modelSource"] == "NONE"


@pytest.mark.parametrize(
    "raw",
    [
        b'{"mode":"OTHER","mode":"OFFLINE","revision":1}',
        b'{"mode":"OFFLINE","revision":3,"revision":1}',
        b"{",
        b"null",
        b" " * 300,
    ],
)
def test_v33_t12_reject_ambiguous_body(console, raw):
    client, _ = console
    assert (
        client.post(URL, content=raw, headers={"Content-Type": "application/json"}).status_code
        == 400
    )


def test_v33_t12_stale_run_never_displays_success(console, monkeypatch):
    from poc.model_gateway import connection_check

    client, service = console

    def switch():
        service.secrets.delete("role-model-A02")
        return {
            "source": "TEST_TRANSPORT",
            "state": "SETTLED",
            "outcome": "VALID_ROLE",
            "actual_minor": 0,
            "data": "SYNTHETIC",
        }

    monkeypatch.setattr(connection_check, "_rehearse", switch)
    assert client.post(URL, json=PROBE).status_code == 409
    assert service.list_audits()[0]["detail"]["ok"] is False


def test_v33_t12_escaped_path_reads(tmp_path):
    service = build_model_config_service(tmp_path / "fixture#console" / "console.db")
    saved = service.update_role("A02", **CONFIG, api_key="only-synthetic-fixture")
    assert saved.revision == 1 and service.count_audits() == len(service.list_audits()) == 1


def test_v33_t12_unknown_not_reported_free(console, monkeypatch):
    from poc.model_gateway import connection_check

    client, service = console
    monkeypatch.setattr(
        connection_check,
        "_rehearse",
        lambda: {
            "source": "TEST_TRANSPORT",
            "state": "UNKNOWN",
            "outcome": "UNKNOWN",
            "actual_minor": None,
            "data": "SYNTHETIC",
        },
    )
    assert not client.post(URL, json=PROBE).json()["ok"]
    assert service.list_audits()[0]["detail"]["actualMinor"] is None
