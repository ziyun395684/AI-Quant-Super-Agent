"""Synthetic saved configuration. Never use the user's database or an external URL."""

import json
import sqlite3
from contextlib import closing

import pytest

from poc.dashboard.model_config_service import build_model_config_service
from poc.model_gateway.x02_protocol import build_request
from poc.security.model_secret_store import LocalModelSecretStore

MODEL = "deepseek-v4-flash"
BASE = "https://api.deepseek.com/v1"
CONFIG = {"provider": "deepseek", "model": MODEL, "base_url": BASE, "enabled": True}
DUMMY = "only-the-synthetic-marker"


@pytest.mark.parametrize("model", [MODEL, "deepseek-flash"])
def test_v33_t12_flash_minimal_protocol(model):
    payload = json.loads(build_request(model, 128))
    assert payload["model"] == model and payload["thinking"] == {"type": "disabled"}
    assert payload["stream"] is False and payload["response_format"] == {"type": "json_object"}
    assert payload["max_tokens"] == 128 and "tools" not in payload
    assert "SYNTHETIC-REFERENCE" in payload["messages"][1]["content"]


def test_v33_t12_generic_protocol_unchanged():
    assert "thinking" not in json.loads(build_request("demo-v7", 128))


@pytest.fixture
def service(tmp_path):
    return build_model_config_service(tmp_path / "private#config" / "model-config.sqlite3")


def never_open(*_):
    pytest.fail("preflight must never read credentials")


@pytest.mark.parametrize("model", [MODEL, "deepseek-flash"])
@pytest.mark.parametrize("url", [BASE, "https://api.deepseek.com"])
def test_v33_t12_flash_readonly(service, monkeypatch, model, url):
    from poc.model_gateway.flash_preflight import inspect_saved

    service.update_role("A02", **{**CONFIG, "base_url": url, "model": model}, api_key=DUMMY)
    files = list(service.database.parent.rglob("*"))
    before = [(p, p.stat().st_mtime_ns) for p in files]
    monkeypatch.setattr(LocalModelSecretStore, "get", never_open)
    monkeypatch.setattr(LocalModelSecretStore, "put", never_open)
    result = inspect_saved(service)
    assert result["configuration"] == "MATCH" and result["model"] == model
    assert result["route"] == url + "/chat/completions" and result["revision"] == 1
    assert result["key_present"] and result["enabled"]
    assert result["real"] == "NOT_RUN" and result["state"] == "WAIT_EXT"
    assert not result["authorized"] and result["fee_limit_minor"] == 0
    assert result["pricing"] == "UNVERIFIED" and result["model_identity"] == "UNVERIFIED"
    assert DUMMY[-4:] not in json.dumps(result) and str(service.database) not in json.dumps(result)
    assert [(p, p.stat().st_mtime_ns) for p in service.database.parent.rglob("*")] == before


def test_v33_t12_no_database_no_side_effects(service):
    from poc.model_gateway.flash_preflight import inspect_saved

    assert inspect_saved(service)["configuration"] == "NOT_FOUND"
    assert not service.database.parent.exists()


@pytest.mark.parametrize(
    "change",
    [
        {"model": "deepseek-chat"},
        {"model": "unverified-model-value"},
        {"provider": "custom"},
        {"base_url": "https://api.deepseek.com.example.invalid/v1"},
        {"base_url": "https://api.deepseek.com/other"},
        {"enabled": False},
    ],
)
def test_v33_t12_wrong_route_or_role(service, monkeypatch, change):
    from poc.model_gateway.flash_preflight import inspect_saved

    service.update_role("A02", **{**CONFIG, **change}, api_key=DUMMY)
    monkeypatch.setattr(LocalModelSecretStore, "get", never_open)
    result = inspect_saved(service)
    assert result["configuration"] == "BLOCKED" and result["state"] == "WAIT_EXT"
    assert not result["authorized"]
    assert "example.invalid" not in json.dumps(
        result
    ) and "unverified-model-value" not in json.dumps(result)


def test_v33_t12_no_role_borrowing(service):
    from poc.model_gateway.flash_preflight import inspect_saved

    service.update_role("A00", **CONFIG, api_key=DUMMY)
    assert inspect_saved(service)["configuration"] == "NOT_CONFIGURED"


@pytest.mark.parametrize("fault", ["cleared", "replaced", "wrong_ref", "malformed"])
def test_v33_t12_no_unusable_reference(service, monkeypatch, fault):
    from poc.model_gateway.flash_preflight import inspect_saved

    service.update_role("A02", **CONFIG, api_key=DUMMY)
    if fault == "cleared":
        service.secrets.delete("role-model-A02")
    elif fault == "replaced":
        service.secrets.put("role-model-A02", "different-synthetic-test")
    else:
        with closing(sqlite3.connect(service.database)) as conn, conn:
            if fault == "wrong_ref":
                conn.execute("UPDATE role_model_configs SET api_key_ref='role-model-A00'")
            else:
                conn.execute("UPDATE role_model_configs SET provider='unrecognized-provider'")
    monkeypatch.setattr(LocalModelSecretStore, "get", never_open)
    result = inspect_saved(service)
    assert result["configuration"] == "BLOCKED" and not result["authorized"]
    assert "unrecognized-provider" not in json.dumps(result)


def test_v33_t12_preflight_cli(service, capsys):
    from scripts.t12_flash_preflight import main

    assert main(["--database", str(service.database)]) == 2
    assert not service.database.exists()
    assert json.loads(capsys.readouterr().out)["configuration"] == "NOT_FOUND"
    service.update_role("A02", **CONFIG, api_key=DUMMY)
    assert main(["--database", str(service.database)]) == 0
    output = capsys.readouterr().out
    assert DUMMY[-4:] not in output and json.loads(output)["state"] == "WAIT_EXT"
