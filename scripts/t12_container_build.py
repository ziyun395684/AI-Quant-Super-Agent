"""Assemble a disposable, lab-only Host.2 image using immutable cached Linux layers."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

BASE = "sha256:1c7eef0f467c1acea360d350ef2b0fb6e93edf124b0fce2571235c1188a65317"
ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "scripts": "t12_container_check t12_host t12_inspect",
    "poc/research": "lab_spec",
    "poc/budget": "ledger",
    "poc/scheduler": "agent_roster",
    "poc/security": (
        "application approval authz control model_secret_store paid_call recovery "
        "sandbox_artifacts sandbox_fixture_staging"
    ),
    "poc/model_gateway": (
        "_x02_loopback _x02_lab_verify call_gate connection_check flash_billing flash_preflight "
        "lab_roles offline research_roles role_model_config role_router usage x02_authority "
        "x02_channel x02_host x02_meter x02_offline x02_protocol x02_provider x02_registration "
        "x02_signatures x02_station x02_preparation"
    ),
}


def require(ok):
    if not ok:
        raise ValueError("T12 offline image precondition failed")


def bundle(root: Path):
    """Build a deterministic source-only tar. No environment, credentials, caches or user data."""
    require(root == ROOT)
    stream = io.BytesIO()
    files = {}
    with tarfile.open(fileobj=stream, mode="w") as archive:

        def add(name, content):
            info = tarfile.TarInfo(name)
            info.mode = 0o644
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))

        for directory, modules in SOURCES.items():
            for module in modules.split():
                name = f"{directory}/{module}.py"
                path = root / name
                require(
                    path.resolve(strict=True) == path
                    and path.is_file()
                    and path.stat().st_nlink == 1
                )
                raw = path.read_bytes()
                files[name] = hashlib.sha256(raw).hexdigest()
                add(name, raw)
        add("lab-manifest.json", json.dumps(files, sort_keys=True).encode())
    return stream.getvalue(), files


def docker(*args, data=None):
    result = subprocess.run(
        ["docker", *args], input=data, capture_output=True, check=True, timeout=65
    )
    return result.stdout.decode().strip()


def safety_gate():
    require(os.name == "nt" and not os.getenv("DOCKER_HOST"))
    stats = (ctypes.c_ulonglong * 8)()
    stats[0] = 64
    require(ctypes.windll.kernel32.GlobalMemoryStatusEx(stats) and stats[2] >= 2**31)
    require(
        docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        == "npipe:////./pipe/dockerDesktopLinuxEngine"
    )
    require(
        docker("image", "inspect", BASE, "--format", "{{.Id}} {{.Os}} {{.Architecture}}")
        == f"{BASE} linux amd64"
    )
    running = docker("ps", "--filter", "name=aqs-", "--format", "{{.ID}}").split()
    if running:
        loads = docker("stats", "--no-stream", "--format", "{{.MemPerc}}", *running).split()
        require(len(loads) == len(running) and all(float(v.removesuffix("%")) < 75 for v in loads))


def assemble(suffix: str, manifest: Path):
    require(re.fullmatch(r"[0-9]{6}-v[1-9][0-9]*", suffix))
    manifest = manifest.absolute()
    require(
        manifest.resolve() == manifest
        and manifest.parent.is_dir()
        and not manifest.exists()
        and manifest.is_relative_to(ROOT / "artifacts/v33/T12")
        and manifest.suffix == ".json"
    )
    data, files = bundle(ROOT)
    name = "aqs-t12-account-stage-" + suffix
    tag = "aqs-t12-host:offline-" + suffix
    safety_gate()
    require(not docker("image", "ls", "-q", "--filter", "reference=" + tag))
    cid = docker(
        "create",
        "--name",
        name,
        "--pull=never",
        "--network",
        "none",
        "--no-healthcheck",
        "--log-driver",
        "none",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "10001:10001",
        "--memory",
        "96m",
        "--memory-swap",
        "96m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "16",
        "--workdir",
        "/opt/aqs",
        "--entrypoint",
        "python",
        BASE,
        "-I",
        "-B",
        "scripts/t12_container_check.py",
    )
    require(re.fullmatch("[a-f0-9]{64}", cid))

    def check_stage():
        fields = "{{.Id}} {{.Name}} {{.State.Status}} {{.Image}} {{len .Mounts}} {{.HostConfig.NetworkMode}}"
        require(
            docker("inspect", cid, "--format", fields) == f"{cid} /{name} created {BASE} 0 none"
        )

    try:
        check_stage()
        docker("cp", "-", cid + ":/opt/aqs/", data=data)
        safety_gate()
        check_stage()
        require(not docker("image", "ls", "-q", "--filter", "reference=" + tag))
        image = docker("commit", "--change", "LABEL org.aqs.t12=account-lab", cid, tag)
        require(re.fullmatch("sha256:[0-9a-f]{64}", image))
        require(docker("image", "inspect", tag, "--format", "{{.Id}}") == image)
    finally:
        check_stage()
        require(docker("rm", cid) == cid)
    record = {
        "id": image,
        "tag": tag,
        "base": BASE,
        "profile": "LAB_OFFLINE",
        "files": files,
        "context_sha256": hashlib.sha256(data).hexdigest(),
    }
    with manifest.open("x", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
    return {"id": image, "tag": tag, "source_files": len(files), "profile": "LAB_OFFLINE"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--suffix", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    cli = parser.parse_args()
    print(json.dumps(assemble(cli.suffix, cli.manifest)))
