"""Offline Host.2 container contract and temporary two-party fixture. No Docker dependency."""

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[2]


def test_v33_t12_account_lab_has_no_routes_or_volumes():
    path = ROOT / "infrastructure/t12/compose.account-lab.yaml"
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert set(spec) == {"name", "services"} and spec["name"] == "aqs-t12-account-lab"
    assert set(spec["services"]) == {"inspect"}
    svc = spec["services"]["inspect"]
    assert svc["image"].startswith("${T12_ACCOUNT_LAB_ID:?")
    assert svc["pull_policy"] == "never" and svc["network_mode"] == "none"
    assert svc["cap_drop"] == ["ALL"] and svc["security_opt"] == ["no-new-privileges:true"]
    assert svc["user"] == "10001:10001" and svc["read_only"] is True
    assert svc["command"] == [] and svc["restart"] == "no"
    assert svc["entrypoint"] == ["python", "-I", "-B", "scripts/t12_container_check.py"]
    assert svc["memswap_limit"] == svc["mem_limit"] == "192m"
    assert svc["pids_limit"] == 24 and svc["cpus"] == 0.5 and svc["logging"]["driver"] == "none"
    assert svc["tmpfs"] == ["/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777"]
    assert not (svc.keys() & {"volumes", "devices", "ports", "networks", "privileged", "env_file"})
    assert svc["environment"] == {
        "LAB_OFFLINE": "1",
        "AQS_PROFILE": "LAB_OFFLINE",
        "AQS_T12_LAB_VERIFY": "openssl",
    }


def test_v33_t12_offline_source_allowlist():
    from scripts.t12_container_build import BASE, bundle

    archive, files = bundle(ROOT)
    assert BASE == "sha256:1c7eef0f467c1acea360d350ef2b0fb6e93edf124b0fce2571235c1188a65317"
    assert {
        "scripts/t12_container_check.py",
        "poc/model_gateway/x02_preparation.py",
        "poc/model_gateway/usage.py",
        "poc/model_gateway/x02_station.py",
    } <= files.keys()
    assert all(f.endswith(".py") and ".." not in f and not f.startswith("/") for f in files)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        assert set(tar.getnames()) == files.keys() | {"lab-manifest.json"}
        assert all(m.isfile() and m.mode == 0o644 and m.uid == 0 for m in tar)
        assert json.load(tar.extractfile("lab-manifest.json")) == files
        for name, sha in files.items():
            assert hashlib.sha256(tar.extractfile(name).read()).hexdigest() == sha
    assert bundle(ROOT)[0] == archive


def test_v33_t12_build_rejects_relocated_sources(tmp_path):
    from scripts.t12_container_build import bundle

    with pytest.raises((OSError, ValueError)):
        bundle(tmp_path)


def test_v33_t12_container_requires_offline(monkeypatch, tmp_path):
    from scripts.t12_container_check import exercise

    monkeypatch.setenv("AQS_PROFILE", "CONTROLLED_HOST")
    monkeypatch.delenv("LAB_OFFLINE", raising=False)
    with pytest.raises(ValueError):
        exercise(tmp_path, {})
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("invalid_usage", [False, True])
def test_v33_t12_container_synthetic_loopback(monkeypatch, tmp_path, invalid_usage):
    from scripts.t12_container_check import exercise

    monkeypatch.setenv("LAB_OFFLINE", "1")
    monkeypatch.setenv("AQS_PROFILE", "LAB_OFFLINE")
    monkeypatch.delenv("AQS_V33_LAB_HOST", raising=False)
    keys = {}
    for role in ("requester", "system"):
        key = Ed25519PrivateKey.generate()
        keys[role] = (key.public_key().public_bytes_raw().hex(), key.sign)
    result = exercise(tmp_path, keys, invalid_usage=invalid_usage)
    assert result["source"] == "TEST_TRANSPORT" and result["loopback_requests"] == 1
    assert result["precheck"] == "MATCH" and result["delivery"] == "VERIFIED"
    assert result["state"] == ("UNKNOWN" if invalid_usage else "SETTLED")
    assert result["estimated_micro_fen"] == (None if invalid_usage else 100800)
    assert result["total_tokens"] == (None if invalid_usage else 1200)
    assert result["control"] == "STOPPED" and result["recovery_equal"] is True
    assert result["retry"] == result["wrong_system"] == result["wrong_user"] == "BLOCKED"
    assert result["actual_minor"] is None and result["metering"] == "PROVIDER_USAGE"
    assert "synthetic-t12-loopback" not in json.dumps(result)
