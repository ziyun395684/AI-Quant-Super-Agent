"""Verify locked dependency inventories and fingerprint the named local evidence files."""

import argparse
import json
import tomllib
from hashlib import sha256
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_COMPOSE = _ROOT / "infrastructure/compose.poc.yaml"
_PYTHON_LOCK = _ROOT / "uv.lock"
_FRONTEND_LOCK = _ROOT / "frontend/package-lock.json"
_BOMS = (
    "python-runtime.cdx.json",
    "frontend-full.cdx.json",
    "frontend-runtime.cdx.json",
    "redis.spdx.json",
    "mysql.spdx.json",
)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _locked_python(lock: Path) -> set[tuple[str, str]]:
    rows = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    return {(row["name"], row["version"]) for row in rows if "registry" in row["source"]}


def _locked_frontend(lock: Path, *, runtime: bool) -> set[tuple[str, str]]:
    rows = _read_json(lock)["packages"]
    return {
        (row.get("name", key.rsplit("node_modules/", 1)[-1]), row["version"])
        for key, row in rows.items()
        if key and (not runtime or not row.get("dev", False))
    }


def _check_cyclonedx(path: Path, expected: set[tuple[str, str]]) -> int:
    document = _read_json(path)
    if document.get("bomFormat") != "CycloneDX":
        raise ValueError(f"{path.name} is not a CycloneDX inventory")
    observed = {(row["name"], row["version"]) for row in document["components"]}
    if not expected or observed != expected:
        raise ValueError(
            f"{path.name} differs from lock: {len(expected - observed)} missing, "
            f"{len(observed - expected)} unexpected names or versions"
        )
    return len(observed)


def verify(directory: Path) -> dict:
    counts = {
        _BOMS[0]: _check_cyclonedx(directory / _BOMS[0], _locked_python(_PYTHON_LOCK)),
        _BOMS[1]: _check_cyclonedx(
            directory / _BOMS[1], _locked_frontend(_FRONTEND_LOCK, runtime=False)
        ),
        _BOMS[2]: _check_cyclonedx(
            directory / _BOMS[2], _locked_frontend(_FRONTEND_LOCK, runtime=True)
        ),
    }
    for name in _BOMS[3:]:
        document = _read_json(directory / name)
        if not document.get("spdxVersion", "").startswith("SPDX-") or not document.get("packages"):
            raise ValueError(f"{name} is missing a populated SPDX package inventory")
        counts[name] = len(document["packages"])
    return {
        "inputSha256": {
            path.relative_to(_ROOT).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in (_COMPOSE, _PYTHON_LOCK, _FRONTEND_LOCK)
        },
        "sbomSha256": {name: sha256((directory / name).read_bytes()).hexdigest() for name in _BOMS},
        "inventoryCounts": counts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_directory", type=Path)
    arguments = parser.parse_args()
    print(json.dumps(verify(arguments.evidence_directory), indent=2, sort_keys=True))
