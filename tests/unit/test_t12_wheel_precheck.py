"""Synthetic cp311 wheel metadata only. No pip, Docker, or external operations."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from scripts import t12_wheel_precheck as gate

SOURCE = Path(__file__).resolve().parents[2] / "infrastructure/t12"
PACKAGES = {
    "sqlalchemy": ("2.1.9", "cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64"),
    "typing_extensions": ("4.16.0", "py3-none-any"),
    "cryptography": ("50.0.2", "cp39-abi3-manylinux_2_34_x86_64"),
    "cffi": ("2.1.1", "cp311-cp311-manylinux_2_28_x86_64"),
    "pycparser": ("3.11", "py3-none-any"),
}


def synthetic(name, version, tag, extra="", tag_override=None):
    info = f"{name}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{extra}"
    tags = tag_override or tag
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        out.writestr(f"{info}/METADATA", metadata)
        out.writestr(f"{info}/WHEEL", f"Wheel-Version: 1.0\nTag: {tags}\n")
    return buffer.getvalue()


@pytest.fixture()
def stage(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "DIR", tmp_path)
    for f in ("requirements.txt", "Dockerfile"):
        (tmp_path / f).write_bytes((SOURCE / f).read_bytes())
    (tmp_path / "wheels").mkdir()
    return tmp_path


def supply(stage, *, tag=None, version=None, extra="", tags_inside=None, **change):
    # Independently create reference bytes before staging any synthetic candidates.
    wheels = {}
    for name, (v, t) in PACKAGES.items():
        opts = {}
        if name == "cryptography":
            v, t = version or v, tag or t
            opts = {"extra": extra, "tag_override": tags_inside}
        wheels[f"{name}-{v}-{t}.whl"] = synthetic(name, v, t, **opts)
    lock = {
        "schema": "T12.Wheels.1",
        "base": (SOURCE / "Dockerfile").read_text().splitlines()[0].removeprefix("FROM "),
        "platform": "linux/amd64",
        "python": "3.11.9",
        "glibc": "2.36",
        "wheels": {k: hashlib.sha256(v).hexdigest() for k, v in wheels.items()},
    }
    lock.update(change)
    raw = json.dumps(lock, sort_keys=True).encode()
    (stage / "wheel-lock.json").write_bytes(raw)
    for filename, content in wheels.items():
        (stage / "wheels" / filename).write_bytes(content)
    return hashlib.sha256(raw).hexdigest()


def test_exact_approved_set(stage, capsys):
    trusted = supply(stage, extra="Requires-Python: >=3.11\nRequires-Dist: cffi>=2\n")
    assert gate.main(["--lock-sha256", trusted]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "PASS" and report["verified"] == 5
    assert report["issues"] == [] and report["real"] == "NOT_RUN"


def test_machine_readable_missing_no_approved_lock(stage, capsys):
    (stage / "wheels").rmdir()
    assert gate.main([]) == 2
    report = json.loads(capsys.readouterr().out)
    assert {"LOCK_REQUIRED", "WHEELS_REQUIRED", "LOCK_DIGEST_REQUIRED"} <= set(report["issues"])
    assert report["result"] == "BLOCKED" and len(report["missing"]) == 5


@pytest.mark.parametrize("anchor", [None, "f" * 64, "untrusted"])
def test_cannot_use_self_supplied_digests(stage, anchor):
    supply(stage)
    assert gate.check(anchor)["result"] == "BLOCKED"


@pytest.mark.parametrize(
    "change",
    [
        {"platform": "linux/arm64"},
        {"python": "3.12.0"},
        {"glibc": "2.20"},
        {"base": "python:3.11-slim"},
        {"wheels": {}},
        {"path": "ignored"},
        {"tag": "cp312-cp312-manylinux_2_17_x86_64"},
        {"tag": "cp311-cp311-manylinux_2_17_aarch64"},
        {"tag": "cp311-cp311-win_amd64"},
        {"tag": "cp311-cp311-musllinux_1_2_x86_64"},
        {"tag": "cp311-cp311-manylinux_2_40_x86_64"},
        {"version": "50.0.3"},
        {"version": "50.0.2.0"},
        {"extra": "Requires-Python: >=3.12\n"},
        {"extra": "Requires-Dist: missingdep>=1\n"},
        {"extra": "Requires-Dist: cffi>=4\n"},
        {"tags_inside": "cp312-cp312-win_amd64"},
    ],
)
def test_reviewed_but_inapplicable(stage, change):
    assert gate.check(supply(stage, **change))["result"] == "BLOCKED"


@pytest.mark.parametrize(
    "what", ["missing", "extra", "unexpected", "hash", "dockerfile", "pins", "linked"]
)
def test_changes_after_approval(stage, what):
    trusted = supply(stage)
    wheel = next((stage / "wheels").glob("cffi-*.whl"))
    if what == "missing":
        wheel.unlink()
    elif what == "extra":
        (wheel.parent / "cffi-2.1.1-py3-none-any.whl").write_bytes(b"unapproved")
    elif what == "unexpected":
        (wheel.parent / "unexpected_marker.txt").write_bytes(b"unapproved")
    elif what == "hash":
        wheel.write_bytes(wheel.read_bytes() + b"unapproved")
    elif what == "dockerfile":
        (stage / "Dockerfile").write_text("FROM python:3.11-slim\n")
    elif what == "pins":
        (stage / "requirements.txt").write_text("cryptography>=50.0.2\n")
    elif what == "linked":
        (stage / "linked").hardlink_to(wheel)
    report = gate.check(trusted)
    assert report["result"] == "BLOCKED"
    assert "unexpected_marker" not in str(report) and "unapproved" not in str(report)
    if what == "linked":
        assert "UNSAFE_PATH" in report["issues"]


def test_lock_must_not_be_a_link_or_contain_duplicate_fields(stage):
    supply(stage)
    file = stage / "wheel-lock.json"
    raw = b'{"schema":"T12.Wheels.1",' + file.read_bytes()[1:]
    file.write_bytes(raw)
    assert gate.check(hashlib.sha256(raw).hexdigest())["result"] == "BLOCKED"
    (stage / "linked").hardlink_to(file)
    assert "UNSAFE_PATH" in gate.check(hashlib.sha256(raw).hexdigest())["issues"]
