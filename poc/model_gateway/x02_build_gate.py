"""Revalidate the separately reviewed public wheel manifest inside the offline build."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
from pathlib import Path

_BASE = "python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34"
_REQUIRED = {"sqlalchemy", "typing_extensions", "cryptography", "cffi", "pycparser"}


def _require(ok):
    if not ok:
        raise ValueError("offline build inputs do not match review")


def _unique(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs))
    return data


def locked_requirements(root: Path, raw: bytes, pin: str, python: str, glibc: str) -> str:
    """Generate only pinned lines with independently approved hashes. Never run a wheel."""
    _require(0 < len(raw) <= 65536 and hashlib.sha256(raw).hexdigest() == pin)
    lock = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    approved = lock.pop("wheels")
    _require(
        lock
        == {
            "schema": "T12.Wheels.1",
            "base": _BASE,
            "platform": "linux/amd64",
            "python": python,
            "glibc": glibc,
        }
        and re.fullmatch(r"3\.11\.\d+", python)
        and re.fullmatch(r"2\.\d{1,2}", glibc)
        and type(approved) is dict
        and len(approved) == len(_REQUIRED)
    )
    lines = (root / "requirements.txt").read_text(encoding="ascii").splitlines()
    expected = {}
    for line in lines:
        _require(re.fullmatch(r"[a-zA-Z0-9_]+==[0-9]+\.[0-9]+(?:\.[0-9]+)?", line))
        name, version = line.split("==")
        _require(name.lower() not in expected)
        expected[name.lower()] = version
    _require(expected.keys() == _REQUIRED)
    folder = root / "wheels"
    _require(folder.resolve(strict=True) == folder)
    _require({p.name for p in folder.iterdir()} == approved.keys())
    result = []
    for filename, limit in sorted(approved.items()):
        _require(re.fullmatch(r"[0-9a-f]{64}", limit))
        path = folder / filename
        _require(path.resolve(strict=True) == path and path.is_file() and path.suffix == ".whl")
        _require(0 < path.stat().st_size <= 128 * 1024 * 1024)
        name, version, _ = filename.split("-", 2)
        _require(expected.pop(name.lower(), None) == version)
        with path.open("rb") as stream:
            _require(hashlib.file_digest(stream, "sha256").hexdigest() == limit)
        result.append(f"{name}=={version} --hash=sha256:{limit}")
    _require(not expected)
    return "\n".join(result) + "\n"


def main():
    try:
        _require(sys.platform == "linux" and platform.machine() == "x86_64")
        _require(platform.python_implementation() == "CPython")
        family, glibc = os.confstr("CS_GNU_LIBC_VERSION").split()
        _require(family == "glibc")
        result = locked_requirements(
            Path("/opt/aqs"),
            Path("/tmp/t12-lock.json").read_bytes(),
            os.environ["T12_LOCK_SHA256"],
            platform.python_version(),
            glibc,
        )
        print(result, end="")
        return 0
    except (OSError, AttributeError, ValueError, TypeError, KeyError, RecursionError):
        print("Reviewed T12 wheel set required", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
