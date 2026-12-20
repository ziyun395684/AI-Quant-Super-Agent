"""Contract tests for the local personal-use console container packaging."""

from __future__ import annotations

import importlib.util
import re
import tomllib
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "infrastructure" / "app" / "Dockerfile"
REQUIREMENTS = ROOT / "infrastructure" / "app" / "requirements.txt"
COMPOSE = ROOT / "infrastructure" / "compose.app.yaml"
DOCKERIGNORE = ROOT / ".dockerignore"
PYPROJECT = ROOT / "pyproject.toml"


def _load_script(name: str) -> ModuleType:
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"_packaging_{path.stem}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _compose() -> dict:
    data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _dockerfile_instructions() -> list[str]:
    instructions: list[str] = []
    pending = ""
    for raw in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        if text.endswith("\\"):
            pending += text[:-1].rstrip() + " "
            continue
        instructions.append((pending + text).strip())
        pending = ""
    assert pending == ""
    return instructions


def _requirements() -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9.+-]+", text), text
        name, version = text.split("==", 1)
        assert name.lower() not in pins, name
        pins[name.lower()] = version
    return pins


@pytest.mark.parametrize("script", ["run_dashboard_service.py", "run_chat_service.py"])
def test_service_scripts_default_to_loopback_and_allow_explicit_container_bind(script):
    module = _load_script(script)
    parser = module.build_parser()
    assert parser.parse_args([]).host == "127.0.0.1"
    assert parser.parse_args(["--host", "0.0.0.0"]).host == "0.0.0.0"
    with pytest.raises(SystemExit):
        parser.parse_args(["--host", "192.168.1.10"])
    source = (ROOT / "scripts" / script).read_text(encoding="utf-8")
    assert "uvicorn.run" in source
    assert "host=args.host" in source


def test_compose_publishes_console_only_on_loopback_with_hardening():
    data = _compose()
    assert data["name"] == "aqs-app"
    assert list(data["services"]) == ["console"]
    service = data["services"]["console"]
    assert service["image"] == "aqs-local-console:local"
    assert service["ports"] == ["127.0.0.1:${AQS_CONSOLE_PORT:-8770}:8770"]
    assert service["restart"] == "unless-stopped"
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["mem_limit"] == "512m"
    assert service["cpus"] == 1.0
    assert service["pids_limit"] == 128
    assert service["tmpfs"] == ["/tmp:rw,noexec,nosuid,size=64m,mode=1777"]
    assert service["volumes"] == [
        "aqs_app_data:/data",
        "${AQS_TDX_FUTURES_DIR:-D:/tongdaxin/vipdoc/ds/lday}:/data/tdx-futures/lday:ro",
        "${AQS_STOCK_CSV_DIR:-D:/操盘/_bt/data}:/data/stocks:ro",
    ]
    assert service["networks"] == ["aqs-app-network"]
    assert service["environment"] == {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    assert service["healthcheck"]["test"][0] == "CMD"
    assert "/api/v1/dashboard/overview" in " ".join(
        str(item) for item in service["healthcheck"]["test"]
    )
    build = service["build"]
    assert build["context"] == ".."
    assert build["dockerfile"] == "infrastructure/app/Dockerfile"
    assert (ROOT / build["dockerfile"]).is_file()
    assert data["volumes"]["aqs_app_data"] == {"name": "aqs-local-console-data"}
    assert data["networks"]["aqs-app-network"]["name"] == "aqs-app-network"


def test_compose_never_exposes_unauthenticated_console_beyond_loopback():
    service = _compose()["services"]["console"]
    published = " ".join(service["ports"])
    assert "0.0.0.0" not in published
    assert "[::]" not in published
    rendered = repr(service.get("environment", {}))
    assert not re.search(r"KEY|TOKEN|SECRET|PASSWORD", rendered, re.IGNORECASE)
    assert "secrets" not in service
    assert "env_file" not in service


def test_dockerfile_pins_bases_runs_non_root_and_ships_built_console():
    instructions = _dockerfile_instructions()
    froms = [line for line in instructions if line.startswith("FROM ")]
    assert len(froms) == 2
    assert froms[0].startswith("FROM node:22.23.1-bookworm-slim@sha256:")
    assert froms[0].endswith(" AS frontend-build")
    assert froms[1].startswith("FROM python:3.11-slim@sha256:")
    assert froms[1].endswith(" AS runtime")
    for line in froms:
        assert re.search(r"@sha256:[0-9a-f]{64} ", line), line
    users = [line for line in instructions if line.startswith("USER ")]
    assert users == ["USER 10001:10001"]
    assert instructions.index(users[0]) > instructions.index(froms[1])
    assert not any(line.startswith("ADD ") for line in instructions)
    assert not any(line.startswith("ARG ") for line in instructions)
    assert not any(".secrets" in line or "artifacts" in line for line in instructions)
    joined = "\n".join(instructions)
    assert "RUN npm ci" in joined
    assert "RUN npm run build" in joined
    assert "pip install --no-cache-dir --no-compile -r /tmp/requirements.txt" in joined
    assert "COPY --from=frontend-build" in joined
    assert "/app/frontend/dist" in joined
    assert "chmod 0700 /data /data/model-secrets" in joined
    cmd = instructions[-1]
    assert cmd.startswith("CMD [")
    for token in (
        "scripts/run_dashboard_service.py",
        '"--host", "0.0.0.0"',
        '"--database", "/data/research.sqlite3"',
        '"--model-config-database", "/data/model-config.sqlite3"',
        '"--model-secrets-dir", "/data/model-secrets"',
        '"--dist", "/app/frontend/dist"',
    ):
        assert token in cmd, token
    assert "HEALTHCHECK" in joined
    assert "EXPOSE 8770" in instructions


def test_requirements_exactly_pin_declared_and_web_runtime_dependencies():
    pins = _requirements()
    for name in (
        "fastapi",
        "uvicorn",
        "websockets",
        "starlette",
        "pydantic",
        "pydantic_core",
        "sqlalchemy",
        "pymysql",
        "redis",
    ):
        assert name in pins, name
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    for dependency in project["project"]["dependencies"]:
        name, version = dependency.split("==", 1)
        assert pins.get(name.lower()) == version, dependency


def test_dockerignore_excludes_local_data_secrets_and_dependencies():
    patterns = [
        raw.strip()
        for raw in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    assert not any(pattern.startswith("!") for pattern in patterns)
    for required in (
        ".git",
        ".secrets",
        ".env",
        ".venv",
        ".tools",
        "artifacts",
        "docs",
        "tests",
        "openspec",
        "frontend/node_modules",
        "frontend/dist",
        "*.sqlite",
        "*.sqlite3",
        "*.db",
    ):
        assert required in patterns, required
    for needed in ("poc", "scripts", "config", "frontend", "infrastructure"):
        assert needed not in patterns, needed


# --- V3.3 T02: reproducible test dependency set shared by CI and local runs ---

CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
TEST_REQUIREMENTS = ROOT / "requirements-test.txt"

# Top-level third-party modules imported by the test suite. Standard library,
# first-party packages and pytest itself are excluded from the manifest check.
_STDLIB_AND_FIRST_PARTY = {
    "__future__", "abc", "array", "ast", "asyncio", "base64", "binascii", "bisect",
    "calendar", "collections", "concurrent", "configparser", "contextlib", "copy",
    "csv", "ctypes", "dataclasses", "datetime", "decimal", "difflib", "enum",
    "fnmatch", "fractions", "functools", "gc", "glob", "hashlib", "heapq", "hmac",
    "html", "http", "importlib", "inspect", "io", "itertools", "json", "linecache",
    "locale", "logging", "math", "mmap", "multiprocessing", "operator", "os",
    "pathlib", "pickle", "platform", "pprint", "queue", "random", "re", "secrets",
    "shlex", "shutil", "signal", "socket", "sqlite3", "stat", "string", "struct",
    "subprocess", "sys", "tempfile", "threading", "time", "tomllib", "traceback",
    "types", "typing", "unittest", "urllib", "uuid", "warnings", "weakref", "zlib",
    "zoneinfo", "email", "xml", "codecs", "numbers", "graphlib", "contextvars",
    "poc", "scripts", "tests", "pytest",
}
# import name -> canonical distribution name in requirements-test.txt
_IMPORT_TO_DIST = {
    "yaml": "PyYAML",
    "sqlalchemy": "SQLAlchemy",
    "pymysql": "PyMySQL",
    "redis": "redis",
    "fastapi": "fastapi",
    "httpx2": "httpx2",
    "starlette": "starlette",
    "pydantic": "pydantic",
    "uvicorn": "uvicorn",
    "websockets": "websockets",
}


def _test_requirements_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw in TEST_REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9.+-]+", text), text
        name, version = text.split("==", 1)
        pins[name.lower()] = version
    return pins


def _imported_third_party() -> set[str]:
    import ast

    found: set[str] = set()
    for path in (ROOT / "tests").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                if name not in _STDLIB_AND_FIRST_PARTY:
                    found.add(name)
    return found


def test_v33_t02_ci_installs_shared_test_requirements():
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "python -m pip install -r requirements-test.txt" in workflow
    assert "python -m pip check" in workflow
    assert "python -m pytest tests/unit -q" in workflow
    # The old partial manual install must not remain.
    assert "python -m pip install pytest " not in workflow


def test_v33_t02_manifest_covers_all_third_party_imports():
    pins = _test_requirements_pins()
    imported = _imported_third_party()
    for module in sorted(imported):
        dist = _IMPORT_TO_DIST.get(module, module).lower()
        assert dist in pins, f"test imports {module!r} but requirements-test.txt lacks {dist!r}"


def test_v33_t02_manifest_pins_testclient_and_web_stack():
    pins = _test_requirements_pins()
    for name in (
        "pytest", "pyyaml", "sqlalchemy", "pymysql", "redis",
        "fastapi", "starlette", "pydantic", "httpx2", "uvicorn",
    ):
        assert name in pins, name
