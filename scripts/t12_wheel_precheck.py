"""Offline receipt check for the pinned Linux Host.2 build. Never install or run candidates."""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import sys
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import compatible_tags, cpython_tags, parse_tag
from packaging.utils import canonicalize_name, parse_wheel_filename

DIR = Path(__file__).resolve().parents[1] / "infrastructure/t12"
BASE = "python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34"
SHA = re.compile(r"[0-9a-f]{64}")
NAMES = {"sqlalchemy", "typing-extensions", "cryptography", "cffi", "pycparser"}


class UnsafePath(ValueError):
    pass


def require(ok):
    if not ok:
        raise ValueError


def local(path, *, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not kind(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (not directory and info.st_nlink != 1)
        or path.resolve(strict=True) != path
    ):
        raise UnsafePath
    return info


def read(path, limit=65536):
    info = local(path)
    require(0 < info.st_size <= limit)
    with path.open("rb") as src:
        data = src.read(limit + 1)
    after = local(path)
    require(len(data) == info.st_size == after.st_size and info.st_ino == after.st_ino)
    return data


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def pins():
    versions = {}
    for line in read(DIR / "requirements.txt").decode("ascii").splitlines():
        require(re.fullmatch(r"[a-zA-Z0-9_-]+==[0-9]+\.[0-9]+(?:\.[0-9]+)?", line))
        pkg, version = line.split("==")
        name = canonicalize_name(pkg)
        require(name in NAMES and name not in versions)
        versions[name] = version
    require(versions.keys() == NAMES)
    return versions


def target(lock):
    require(set(lock) == {"schema", "base", "python", "glibc", "platform", "wheels"})
    require(lock["schema"] == "T12.Wheels.1" and lock["base"] == BASE)
    require(lock["platform"] == "linux/amd64" and re.fullmatch(r"3\.11\.\d+", lock["python"]))
    require(re.fullmatch(r"2\.\d{1,2}", lock["glibc"]))
    minor = int(lock["glibc"].split(".")[1])
    platforms = ["linux_x86_64"]
    platforms += [f"manylinux_2_{n}_x86_64" for n in range(5, minor + 1)]
    platforms += [
        f"manylinux{year}_x86_64" for n, year in ((5, 1), (12, 2010), (17, 2014)) if n <= minor
    ]
    # Do not use sys_tags() or resolve marker defaults from this Windows workstation.
    return set(cpython_tags((3, 11), ["cp311"], platforms)) | set(
        compatible_tags((3, 11), "cp311", platforms)
    )


def metadata(data, filename, tags, versions, python):
    folder = "-".join(filename.split("-")[:2]) + ".dist-info/"
    with ZipFile(io.BytesIO(data)) as wheel:
        names = wheel.namelist()
        require(len(set(names)) == len(names))
        require({n.split("/")[0] for n in names if ".dist-info/" in n} == {folder[:-1]})

        def header(name):
            entry = wheel.getinfo(folder + name)
            require(0 < entry.file_size <= 1024 * 1024)
            fields = BytesParser().parsebytes(wheel.read(entry), headersonly=True)
            require(not fields.defects)
            return fields

        info = header("METADATA")
        wheel_info = header("WHEEL")
    require(wheel_info.get_all("Wheel-Version") == ["1.0"])
    require(set().union(*(parse_tag(t) for t in wheel_info.get_all("Tag", []))) == tags)
    require(len(info.get_all("Name", [])) == 1)
    require(canonicalize_name(info["Name"]) == canonicalize_name(filename.split("-")[0]))
    require(info.get_all("Version") == [filename.split("-")[1]])
    require(len(info.get_all("Requires-Python", [])) <= 1)
    require(python in SpecifierSet(info.get("Requires-Python", "")))
    for spec in info.get_all("Requires-Dist", []):
        req = Requirement(spec)
        if req.marker and not req.marker.evaluate(
            {
                "python_version": "3.11",
                "python_full_version": python,
                "implementation_name": "cpython",
                "implementation_version": python,
                "platform_python_implementation": "CPython",
                "platform_machine": "x86_64",
                "os_name": "posix",
                "sys_platform": "linux",
                "platform_system": "Linux",
                "platform_release": "",
                "platform_version": "",
                "extra": "",
            }
        ):
            continue
        name = canonicalize_name(req.name)
        require(
            not req.url and not req.extras and name in versions and versions[name] in req.specifier
        )


def check(lock_sha256):
    issues = set()
    versions = {}
    approved_digest = None
    missing = set(NAMES)
    verified = 0
    step = "BUILD_INPUT_INVALID"
    try:
        local(DIR.parent, directory=True)
        local(DIR, directory=True)
        dockerfile = read(DIR / "Dockerfile").decode("utf-8").splitlines()
        require(
            [line for line in dockerfile if re.match(r"(?i)^\s*FROM\s", line)] == ["FROM " + BASE]
        )
        versions = pins()
        lock_path = DIR / "wheel-lock.json"
        house = DIR / "wheels"
        if not isinstance(lock_sha256, str) or not SHA.fullmatch(lock_sha256):
            issues.add("LOCK_DIGEST_REQUIRED")
        try:
            local(lock_path)
        except FileNotFoundError:
            issues.add("LOCK_REQUIRED")
        files = {}
        try:
            local(house, directory=True)
        except FileNotFoundError:
            issues.add("WHEELS_REQUIRED")
        else:
            for path in house.iterdir():
                local(path)
                try:
                    name, version, _, tags = parse_wheel_filename(path.name)
                    require(name in versions and name in missing)
                    require(path.name.split("-")[1] == versions[name] == str(version))
                    files[path.name] = tags
                    missing.remove(name)
                except ValueError:
                    issues.add("UNEXPECTED_WHEEL_OR_VERSION")
        if missing:
            issues.add("MISSING_WHEELS")
        if not issues:
            step = "LOCK_DIGEST_MISMATCH"
            raw = read(lock_path)
            require(hashlib.sha256(raw).hexdigest() == lock_sha256)
            approved_digest = lock_sha256
            step = "LOCK_INVALID"
            lock = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            accepted = target(lock)
            approved = lock["wheels"]
            require(isinstance(approved, dict) and approved.keys() == files.keys())
            require(all(SHA.fullmatch(sha) for sha in approved.values()))
            for filename, tags in sorted(files.items()):
                step = "INCOMPATIBLE_TAG"
                require(tags & accepted)
                step = "WHEEL_DIGEST_MISMATCH"
                data = read(house / filename, 128 * 1024 * 1024)
                require(hashlib.sha256(data).hexdigest() == approved[filename])
                step = "METADATA_INVALID"
                metadata(data, filename, tags, versions, lock["python"])
                verified += 1
    except UnsafePath:
        issues.add("UNSAFE_PATH")
    except Exception:  # noqa: BLE001 - parser failures must return a code without untrusted content
        issues.add(step)
    return {
        "result": "BLOCKED" if issues else "PASS",
        "platform": "linux/amd64",
        "interpreter": "cp311",
        "required": versions,
        "base": BASE,
        "lock_sha256": approved_digest,
        "missing": sorted(missing),
        "verified": verified,
        "issues": sorted(issues),
        "build": "NOT_RUN",
        "real": "NOT_RUN",
    }


def main(argv):
    anchor = argv[1] if len(argv) == 2 and argv[0] == "--lock-sha256" else None
    report = check(anchor)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["result"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
