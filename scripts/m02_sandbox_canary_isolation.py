"""Fixed Docker isolation canary; run without arguments from this repository."""

from __future__ import annotations

import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from time import sleep
from uuid import uuid4

CONTEXT = "desktop-linux"
IMAGE = "docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe"
PROJECT_SERVICES = {"aqs-poc-mysql", "aqs-poc-redis"}
MEMORY_FLOOR_KIB = 2 * 1024 * 1024
CANARY_MOUNT = "/aqs-synthetic-canaries"
LABEL = "com.aqs.scope=m02-sandbox-canary"
HEX_ID = re.compile(r"[0-9a-f]{64}")
CANARIES = {"key.txt": b"synthetic-key-canary\n", "blind.txt": b"synthetic-blind-canary\n"}
PROBE = r"""
set -eu
export LC_ALL=C
key=/aqs-synthetic-canaries/key.txt
blind=/aqs-synthetic-canaries/blind.txt
case "$1" in
  control)
    [ "$(cat "$key")" = synthetic-key-canary ]
    [ "$(cat "$blind")" = synthetic-blind-canary ]
    printf '%s\n' key-readable blind-readable
    [ "$(timeout 3 redis-cli -h "$2" -p 6379 ping)" = PONG ]
    printf '%s\n' redis-pong
    ;;
  isolated)
    [ ! -e "$key" ]
    [ ! -L "$key" ]
    [ ! -e "$blind" ]
    [ ! -L "$blind" ]
    [ ! -e /var/run/docker.sock ]
    printf '%s\n' key-absent blind-absent docker-socket-absent
    result=0
    reply=$(timeout 3 redis-cli -h "$2" -p 6379 ping 2>&1) || result=$?
    [ "$result" -eq 1 ]
    [ "$reply" = "Could not connect to Redis at $2:6379: Network unreachable" ] || exit 8
    printf '%s\n' redis-network-unreachable
    ;;
  *) exit 9 ;;
esac
"""
# Scratch volumes and a constrained log driver keep the probe off shared data volumes.
OPTIONS = (
    "--pull",
    "never",
    "--label",
    LABEL,
    "--read-only",
    "--user",
    "10001:10001",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges=true",
    "--ipc",
    "none",
    "--cgroupns",
    "private",
    "--memory",
    "64m",
    "--memory-swap",
    "64m",
    "--cpus",
    "0.25",
    "--pids-limit",
    "16",
    "--tmpfs",
    "/data:rw,noexec,nosuid,nodev,size=1m",
    "--log-driver",
    "local",
    "--log-opt",
    "max-size=1m",
    "--log-opt",
    "max-file=1",
    "--log-opt",
    "compress=false",
)
EXPECTED = {
    "control": ("key-readable", "blind-readable", "redis-pong"),
    "isolated": ("key-absent", "blind-absent", "docker-socket-absent", "redis-network-unreachable"),
}


class ProbeError(RuntimeError):
    pass


class ResourceBlocked(ProbeError):
    pass


def docker(*args: str, timeout: int = 10) -> str:
    result = subprocess.run(
        ["docker", "--context", CONTEXT, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        # Do not print raw engine output, which can include host or runtime data.
        raise ProbeError(f"docker {args[0]} exited {result.returncode}")
    return result.stdout.strip()


def resource_gate() -> None:
    output = subprocess.check_output(
        [
            "pwsh",
            "-NoProfile",
            "-Command",
            "(Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 5).FreePhysicalMemory",
        ],
        text=True,
        timeout=10,
    )
    free_kib = int(output.strip())
    print(f"host free KiB={free_kib}; floor={MEMORY_FLOOR_KIB}", flush=True)
    if free_kib < MEMORY_FLOOR_KIB:
        raise ResourceBlocked("below the project memory floor; no additional container started")
    metrics = docker(
        "stats", "--no-stream", "--format", "{{.Name}} {{.MemPerc}}", *sorted(PROJECT_SERVICES)
    ).splitlines()
    services = {}
    for line in metrics:
        match = re.fullmatch(r"(aqs-poc-(?:mysql|redis)) ([0-9.]+)%", line)
        if match is None or match[1] in services:
            raise ResourceBlocked("missing or invalid project container metrics")
        services[match[1]] = float(match[2])
    if services.keys() != PROJECT_SERVICES or not all(0 <= val < 75 for val in services.values()):
        raise ResourceBlocked("project container metrics incomplete or at/above 75%")
    print("existing project memory %:", ", ".join(f"{key}={v}" for key, v in services.items()))


def inspect(kind: str, resource: str) -> dict:
    return json.loads(docker("inspect", "--type", kind, resource))[0]


def mount_sources(path: Path) -> set[str]:
    host = path.as_posix().casefold()
    drive = path.drive.rstrip(":").lower()
    tail = host[len(path.drive) :]
    return {host, f"/run/desktop/mnt/host/{drive}{tail}", f"/host_mnt/{drive}{tail}"}


def verify_container(
    info: dict, *, cid: str, image_id: str, network: str, canaries: Path | None = None
) -> None:
    host, config = info["HostConfig"], info["Config"]
    if (
        info["Id"] != cid
        or info["Image"] != image_id
        or info["State"]["Status"] != "created"
        or host["NetworkMode"] != network
        or host["Privileged"]
        or not host["ReadonlyRootfs"]
        or host["PortBindings"]
        or host["PublishAllPorts"]
        or host["CapAdd"]
        or host["CapDrop"] != ["ALL"]
        or host["IpcMode"] != "none"
        or host["CgroupnsMode"] != "private"
        or host["Memory"] != 64 * (1 << 20)
        or host["MemorySwap"] != host["Memory"]
        or host["NanoCpus"] != 250_000_000
        or host["LogConfig"]
        != {
            "Type": "local",
            "Config": {"max-size": "1m", "max-file": "1", "compress": "false"},
        }
        or host["PidsLimit"] != 16
        or config["User"] != "10001:10001"
        or host["SecurityOpt"] != ["no-new-privileges=true"]
        or host["Tmpfs"] != {"/data": "rw,noexec,nosuid,nodev,size=1m"}
        or config["Labels"].get("com.aqs.scope") != "m02-sandbox-canary"
    ):
        raise ProbeError("container configuration differs from fixed boundary")
    # Some engines include the declared tmpfs in .Mounts; never allow a volume or second mount.
    mounts = [
        m for m in info["Mounts"] if not (m["Type"] == "tmpfs" and m["Destination"] == "/data")
    ]
    bind_settings = host.get("Mounts") or []
    if canaries is None:
        if mounts or bind_settings or host["Binds"]:
            raise ProbeError("unexpected sandbox or endpoint mount")
        return
    if len(mounts) != 1 or len(bind_settings) != 1 or host["Binds"]:
        raise ProbeError("expected only the synthetic control bind mount")
    mount, setting = mounts[0], bind_settings[0]
    if (
        mount["Type"] != "bind"
        or mount["Destination"] != CANARY_MOUNT
        or mount["Source"].replace("\\", "/").casefold() not in mount_sources(canaries)
        or mount["RW"] is not False
        or mount["Propagation"] != "rprivate"
        or setting.get("Target") != CANARY_MOUNT
        or setting.get("ReadOnly") is not True
        or setting.get("BindOptions", {}).get("NonRecursive") is not True
    ):
        raise ProbeError("synthetic bind source, target or read-only policy differs")


def verify_result(mode: str, state: dict, stdout: str) -> None:
    if (
        state["Status"] != "exited"
        or state["ExitCode"] != 0
        or state["OOMKilled"]
        or tuple(stdout.splitlines()) != EXPECTED[mode]
    ):
        raise ProbeError(f"{mode} did not produce the exact exit and canary evidence")


def endpoint_ping(cid: str) -> None:
    result = docker("exec", cid, "redis-cli", "-h", "127.0.0.1", "-p", "6379", "ping", timeout=2)
    if result != "PONG":
        raise ProbeError("synthetic Redis PING did not return PONG")


def wait_for_endpoint(cid: str) -> None:
    # Docker start confirms the container process, not the listening socket.
    # Never begin the isolation comparison unless real PONG was observed.
    for attempt in range(5):
        try:
            endpoint_ping(cid)
        except (ProbeError, subprocess.TimeoutExpired) as exc:
            if attempt == 4:
                raise ProbeError("synthetic Redis did not become ready within five PINGs") from exc
            sleep(0.25)
        else:
            print(f"initial Redis=PONG (attempt {attempt + 1})", flush=True)
            return


def run() -> None:
    resource_gate()
    print(
        "Docker client/server:",
        docker("version", "--format", "{{.Client.Version}} / {{.Server.Version}}"),
    )
    image_id = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
    if re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) is None:
        raise ProbeError("pinned local image is not available")
    print(f"pinned image ID={image_id}")
    root = Path(__file__).resolve().parents[1] / "artifacts" / "m02-sandbox-canary-isolation"
    root.mkdir(parents=True, exist_ok=True)
    canaries = Path(mkdtemp(prefix="synthetic-", dir=root)).resolve()
    for name, marker in CANARIES.items():
        (canaries / name).write_bytes(marker)
    run_id = uuid4().hex[:12]
    network = f"aqs-poc-m02-canary-{run_id}"
    net_id = docker(
        "network", "create", "--driver", "bridge", "--internal", "--label", LABEL, network
    )
    net = inspect("network", net_id)
    if (
        net["Id"] != net_id
        or net["Name"] != network
        or not net["Internal"]
        or net["Driver"] != "bridge"
    ):
        raise ProbeError("synthetic network does not match the internal bridge contract")
    print(f"synthetic network={network} ID={net_id}")
    containers: list[str] = []

    def create(
        role: str, container_network: str, entry: str, *args: str, files: Path | None = None
    ) -> str:
        name = f"{network}-{role}"
        mounts = (
            ()
            if files is None
            else (
                "--mount",
                f"type=bind,src={files},dst={CANARY_MOUNT},readonly,bind-recursive=disabled",
            )
        )
        cid = docker(
            "create",
            "--name",
            name,
            "--network",
            container_network,
            *OPTIONS,
            *mounts,
            "--entrypoint",
            entry,
            IMAGE,
            *args,
        )
        if HEX_ID.fullmatch(cid) is None:
            raise ProbeError("invalid container ID returned by Docker")
        containers.append(cid)
        print(f"{role} container={name} ID={cid}", flush=True)
        verify_container(
            inspect("container", cid),
            cid=cid,
            image_id=image_id,
            network=container_network,
            canaries=files,
        )
        return cid

    try:
        service = create(
            "redis",
            network,
            "redis-server",
            "--bind",
            "0.0.0.0",
            "--port",
            "6379",
            "--protected-mode",
            "no",
            "--save",
            "",
            "--appendonly",
            "no",
        )
        resource_gate()
        docker("start", service)
        wait_for_endpoint(service)
        endpoint = inspect("container", service)["NetworkSettings"]["Networks"][network]
        if endpoint["NetworkID"] != net_id:
            raise ProbeError("synthetic Redis is not attached to the selected isolated network")
        address = str(ipaddress.IPv4Address(endpoint["IPAddress"]))
        for mode in ("control", "isolated"):
            control = mode == "control"
            cid = create(
                mode,
                network if control else "none",
                "/bin/sh",
                "-c",
                PROBE,
                "canary",
                mode,
                address,
                files=canaries if control else None,
            )
            resource_gate()
            stdout = docker("start", "--attach", cid, timeout=12)
            verify_result(mode, inspect("container", cid)["State"], stdout)
            print(f"{mode} exit=0:", "; ".join(stdout.splitlines()), flush=True)
        endpoint_ping(service)
        if any((canaries / name).read_bytes() != marker for name, marker in CANARIES.items()):
            raise ProbeError("host synthetic canary changed")
        print("post-check Redis=PONG; both host canaries unchanged")
    finally:
        failures = []
        for cid in reversed(containers):
            try:
                if inspect("container", cid)["State"]["Running"]:
                    docker("stop", "-t", "1", cid)
                if inspect("container", cid)["State"]["Running"]:
                    raise ProbeError("synthetic container still running after stop")
            except (ProbeError, OSError, subprocess.SubprocessError):
                failures.append(cid)
        if failures:
            raise ProbeError(f"unable to confirm stop for owned containers: {', '.join(failures)}")


def main() -> int:
    if len(sys.argv) != 1 or sys.platform != "win32":
        print(
            "This fixed test takes no arguments and requires Windows Docker Desktop.",
            file=sys.stderr,
        )
        return 2
    try:
        run()
    except ResourceBlocked as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (ProbeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(
            f"FAIL: {exc if isinstance(exc, ProbeError) else type(exc).__name__}", file=sys.stderr
        )
        return 1
    print("PASS: fixed synthetic canary isolation only; not M02-V or AT12")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
