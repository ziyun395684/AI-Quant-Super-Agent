"""Run only the built-in synthetic artifact fixture on Windows Docker Desktop.

Run from the project root: python -m scripts.m02_sandbox_fixture_probe
Nothing here accepts an image, command, directory, or task from callers.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

from poc.security.sandbox_artifacts import (
    InputSlot,
    OutputSlot,
    SandboxArtifactManifest,
    SandboxRunScope,
)
from poc.security.sandbox_fixture_staging import FixtureStaging

_CONTEXT = "desktop-linux"
_BASE = "docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe"
_INPUT = b"approved synthetic input\n"
_OUTPUT = b"fixture-result\n"
_HOST_MIN_KIB = 2 * 1024 * 1024


class PreflightBlocked(RuntimeError):
    pass


def _docker(*args: str, timeout: int = 10, include_stderr: bool = False) -> str:
    result = subprocess.run(
        ["docker", "--context", _CONTEXT, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"docker {args[0]} exit={result.returncode}: {result.stderr.strip()}")
    return (result.stdout + (result.stderr if include_stderr else "")).strip()


def _resource_gate() -> None:
    if sys.platform != "win32":
        raise PreflightBlocked("this probe requires Windows Docker Desktop")
    available = int(
        subprocess.check_output(
            [
                "pwsh",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 5).FreePhysicalMemory",
            ],
            timeout=10,
            text=True,
        ).strip()
    )
    print(f"host free KiB={available}; required={_HOST_MIN_KIB}", flush=True)
    if available < _HOST_MIN_KIB:
        raise PreflightBlocked("available memory is below the project Docker startup floor")
    metrics = _docker(
        "stats",
        "--no-stream",
        "--format",
        "{{.Name}} {{.MemPerc}}",
        "aqs-poc-mysql",
        "aqs-poc-redis",
    ).splitlines()
    print("project container metrics:", "; ".join(metrics), flush=True)
    names = set()
    for line in metrics:
        match = re.fullmatch(r"(aqs-poc-(?:mysql|redis)) ([0-9.]+)%", line)
        if match is None or float(match[2]) >= 75 or match[1] in names:
            raise PreflightBlocked("invalid project metrics or memory >=75%")
        names.add(match[1])
    if names != {"aqs-poc-mysql", "aqs-poc-redis"}:
        raise PreflightBlocked("both project container metrics are required")


def _sources(path: Path) -> set[str]:
    host = path.as_posix().casefold()
    drive = path.drive.rstrip(":").lower()
    tail = path.as_posix()[len(path.drive) :].casefold()
    return {host, f"/run/desktop/mnt/host/{drive}{tail}", f"/host_mnt/{drive}{tail}"}


def _inspect(container: str) -> dict:
    return json.loads(_docker("inspect", "--type", "container", container))[0]


def _verify_prestart(info: dict, image: str, run: FixtureStaging, *, hold: bool) -> None:
    host = info["HostConfig"]
    config = info["Config"]
    if (
        info["Image"] != image
        or info["State"]["Status"] != "created"
        or config["User"] != "10001:10001"
        or config["Entrypoint"] != ["/bin/sh", "/aqs-fixture"]
        or (config["Cmd"] or []) != (["hold"] if hold else [])
        or config["Volumes"]
        or host["NetworkMode"] != "none"
        or host["IpcMode"] != "none"
        or host["CgroupnsMode"] != "private"
        or host["PidMode"]
        or host["Privileged"]
        or not host["ReadonlyRootfs"]
        or host["CapAdd"]
        or host["CapDrop"] != ["ALL"]
        or host["SecurityOpt"] != ["no-new-privileges=true"]
        or host["Memory"] != 64 * 1024**2
        or host["MemorySwap"] != host["Memory"]
        or host["NanoCpus"] != 250_000_000
        or host["PidsLimit"] != 16
        or host["Devices"]
        or host["DeviceRequests"]
        or host["PortBindings"]
        or host["LogConfig"]
        != {"Type": "local", "Config": {"max-size": "1m", "max-file": "1", "compress": "false"}}
    ):
        raise RuntimeError("fixed artifact fixture isolation differed from its contract")
    expected = {"/aqs-input": (run.inputs, False), "/aqs-output": (run.outputs, True)}
    actual = info["Mounts"]
    settings = host["Mounts"]
    if (
        len(actual) != 2
        or len(settings) != 2
        or {m["Destination"] for m in actual} != expected.keys()
        or {m["Target"] for m in settings} != expected.keys()
    ):
        raise RuntimeError("expected exactly the two isolated fixture mounts")
    for m in actual:
        path, writable = expected[m["Destination"]]
        if (
            m["Type"] != "bind"
            or m["Source"].replace("\\", "/").casefold() not in _sources(path)
            or m["RW"] is not writable
            or m["Propagation"] != "rprivate"
        ):
            raise RuntimeError("fixture mount source, mode, or propagation differed")
    if any(m.get("BindOptions", {}).get("NonRecursive") is not True for m in settings):
        raise RuntimeError("recursive mounts not disabled")


def _create_fixture(*, fence: int, hold: bool) -> tuple[str, FixtureStaging, Path]:
    _resource_gate()
    print(
        _docker(
            "version", "--format", "Docker client={{.Client.Version}} server={{.Server.Version}}"
        )
    )
    _docker("image", "inspect", "--format", "{{.Id}}", _BASE)
    base = Path(__file__).resolve().parents[1]
    synthetic = base / "artifacts" / "m02-sandbox-fixture"
    synthetic.mkdir(parents=True, exist_ok=True)
    parent = Path(mkdtemp(prefix="docker-", dir=synthetic))
    manifest = SandboxArtifactManifest(
        SandboxRunScope("fixed-artifact-fixture", uuid4().hex, fence),
        (InputSlot("input_sample", len(_INPUT), sha256(_INPUT).hexdigest()),),
        (OutputSlot("output_result", len(_OUTPUT)),),
    )
    run = FixtureStaging.prepare(parent, manifest, {"input_sample": _INPUT})
    sibling = parent / "sibling"
    sibling.mkdir()
    (sibling / "input_private").write_bytes(b"unmounted synthetic input\n")
    sentinel = sibling / "output_peer"
    sentinel.write_bytes(b"unmounted synthetic sibling\n")

    image = _docker(
        "build",
        "--quiet",
        "--pull=false",
        "--network",
        "none",
        str(base / "infrastructure" / "sandbox-probe" / "artifacts"),
        timeout=90,
    )
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise RuntimeError("invalid fixed probe image ID")
    _resource_gate()
    name = f"aqs-poc-artifact-fixture-{manifest.scope.run_id[:12]}"
    container = _docker(
        "create",
        "--pull",
        "never",
        "--name",
        name,
        "--label",
        "com.aqs.scope=synthetic-artifact-fixture",
        "--network",
        "none",
        "--ipc",
        "none",
        "--cgroupns",
        "private",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges=true",
        "--user",
        "10001:10001",
        "--memory",
        "64m",
        "--memory-swap",
        "64m",
        "--cpus",
        "0.25",
        "--pids-limit",
        "16",
        "--no-healthcheck",
        "--log-driver",
        "local",
        "--log-opt",
        "max-size=1m",
        "--log-opt",
        "max-file=1",
        "--log-opt",
        "compress=false",
        "--mount",
        f"type=bind,source={run.inputs},target=/aqs-input,readonly,bind-recursive=disabled",
        "--mount",
        f"type=bind,source={run.outputs},target=/aqs-output,bind-recursive=disabled",
        image,
        *(["hold"] if hold else []),
    )
    if not re.fullmatch(r"[0-9a-f]{64}", container):
        raise RuntimeError("invalid fixed probe container ID")
    print(f"Retained fixture {name} id={container} image={image}", flush=True)
    _verify_prestart(_inspect(container), image, run, hold=hold)
    print("exact RO/RW mounts and runtime constraints verified", flush=True)
    return container, run, sentinel


def _run() -> None:
    container, run, sentinel = _create_fixture(fence=0, hold=False)
    try:
        _docker("start", container, timeout=8)
        if _docker("wait", container, timeout=8) != "0":
            raise RuntimeError("fixture failed")
    except (RuntimeError, subprocess.TimeoutExpired):
        try:
            if _inspect(container)["State"]["Running"]:
                _docker("kill", container, timeout=5)
            if _inspect(container)["State"]["Running"]:
                raise RuntimeError("could not confirm fixture termination")
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"Cleanup check failed: {exc}", file=sys.stderr, flush=True)
        try:
            print(_docker("logs", container, include_stderr=True), flush=True)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"Fixture logs unavailable: {exc}", file=sys.stderr, flush=True)
        raise
    print(_docker("logs", container, include_stderr=True), flush=True)
    state = _inspect(container)["State"]
    if state["Running"] or state["Status"] != "exited" or state["ExitCode"] != 0:
        raise RuntimeError("fixture termination was not confirmed")
    batch = run.collect_after_writer_exit()
    if len(batch.artifacts) != 1 or batch.artifacts[0].data != _OUTPUT:
        raise RuntimeError("unexpected output fixture bytes")
    with sentinel.open("rb") as stream:
        if stream.read(64) != b"unmounted synthetic sibling\n":
            raise RuntimeError("sibling sentinel unexpectedly changed")
    print(
        f"PASS: fixed mount isolation and host collection; output sha256={batch.artifacts[0].sha256_hex}"
    )


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("this fixture accepts no arguments")
    try:
        _run()
    except PreflightBlocked as exc:
        print(f"BLOCKED: {exc}", flush=True)
        raise SystemExit(2) from None
