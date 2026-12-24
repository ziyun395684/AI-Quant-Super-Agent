"""Offline deployment contract. This suite never builds or runs a live container."""

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "infrastructure" / "t12"


def test_tls_standard_library_and_external_signature_dependency():
    from .test_app_container_packaging import _imported_third_party

    imports = _imported_third_party()
    assert "ssl" in sys.stdlib_module_names and "ssl" not in imports
    assert "cryptography" in imports


def test_t12_separate_host_no_default_dispatch():
    data = yaml.safe_load((DIR / "compose.yaml").read_text(encoding="utf-8"))
    assert set(data["services"]) == {"host"}
    service = data["services"]["host"]
    assert service["profiles"] == ["controlled"]
    assert service["image"].startswith("aqs-t12-host@sha256:${T12_HOST_SHA256:?")
    assert service["command"] == ["status"]
    assert service["pull_policy"] == "never" and service["restart"] == "no"
    assert service["read_only"] and service["cap_drop"] == ["ALL"]
    assert service["user"] == "10001:10001"
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert not (
        service.keys() & {"ports", "privileged", "devices", "build", "network_mode", "env_file"}
    )
    assert service["environment"] == {"AQS_PROFILE": "CONTROLLED_HOST"}
    assert service["networks"] == ["controlled"] and data["networks"]["controlled"]["external"]
    assert service["mem_limit"] == "256m" and service["pids_limit"] <= 64 and service["cpus"] <= 1
    mounts = {entry["target"]: entry for entry in service["volumes"]}
    assert set(mounts) == {"/data", "/etc/aqs-t12", "/var/lib/aqs-t12", "/run/aqs-t12"}
    assert all(m["read_only"] for t, m in mounts.items() if t != "/var/lib/aqs-t12")
    assert mounts["/data"]["volume"]["nocopy"] and mounts["/data"]["source"] == "config"
    assert data["volumes"]["config"] == {"external": True, "name": "aqs-local-console-data"}
    assert data["volumes"]["state"]["external"] and mounts["/var/lib/aqs-t12"]["source"] == "state"
    for t in ("/etc/aqs-t12", "/run/aqs-t12"):
        assert mounts[t]["type"] == "bind" and mounts[t]["bind"]["create_host_path"] is False


def test_t12_offline_build_is_independent_of_dashboard_and_issuers():
    context = (DIR / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert context[0] == "**"
    assert {line for line in context if line.startswith("!")} == {
        "!poc/**/*.py",
        "!scripts/t12_host.py",
        "!infrastructure/t12/requirements.txt",
        "!infrastructure/t12/wheels/*.whl",
    }
    content = (DIR / "Dockerfile").read_text(encoding="utf-8")
    assert content.startswith("FROM python:3.11-slim@sha256:")
    assert "--no-index" in content and "--network=none" in content and "USER 10001:10001" in content
    assert (
        "COPY ." not in content and "scripts/t12_host.py" in content and "frontend" not in content
    )
    assert 'CMD ["status"]' in content and "execute" not in content
    deps = (DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert all(
        "==" in line
        and line in (ROOT / "requirements-test.txt").read_text(encoding="utf-8").splitlines()
        for line in deps
    )
    assert any(line.startswith("cryptography==") for line in deps)
    assert any(line.startswith("SQLAlchemy==") for line in deps)
