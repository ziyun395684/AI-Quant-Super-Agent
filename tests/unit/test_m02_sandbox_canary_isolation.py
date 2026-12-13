import copy
from pathlib import PureWindowsPath

import pytest

from scripts import m02_sandbox_canary_isolation as canary
from scripts.m02_sandbox_canary_isolation import (
    CANARY_MOUNT,
    EXPECTED,
    ProbeError,
    ResourceBlocked,
    resource_gate,
    verify_container,
    verify_result,
)

CID = "1" * 64
IMAGE_ID = "sha256:" + "2" * 64


@pytest.fixture
def inspect_doc():
    return {
        "Id": CID,
        "Image": IMAGE_ID,
        "State": {"Status": "created"},
        "Config": {"User": "10001:10001", "Labels": {"com.aqs.scope": "m02-sandbox-canary"}},
        "HostConfig": {
            "NetworkMode": "none",
            "Privileged": False,
            "ReadonlyRootfs": True,
            "PortBindings": {},
            "PublishAllPorts": False,
            "CapAdd": None,
            "CapDrop": ["ALL"],
            "IpcMode": "none",
            "CgroupnsMode": "private",
            "Memory": 64 * (1 << 20),
            "MemorySwap": 64 * (1 << 20),
            "NanoCpus": 250_000_000,
            "PidsLimit": 16,
            "LogConfig": {
                "Type": "local",
                "Config": {"max-size": "1m", "max-file": "1", "compress": "false"},
            },
            "SecurityOpt": ["no-new-privileges=true"],
            "Tmpfs": {"/data": "rw,noexec,nosuid,nodev,size=1m"},
            "Binds": None,
        },
        "Mounts": [],
    }


def test_missing_optional_host_mount_metadata_is_valid_only_without_mounts(inspect_doc):
    verify_container(inspect_doc, cid=CID, image_id=IMAGE_ID, network="none")
    inspect_doc["Mounts"] = [{"Type": "volume", "Destination": "/data"}]
    with pytest.raises(ProbeError, match="unexpected"):
        verify_container(inspect_doc, cid=CID, image_id=IMAGE_ID, network="none")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("NetworkMode", "bridge"),
        ("Privileged", True),
        ("PortBindings", {"6379/tcp": []}),
        ("MemorySwap", 0),
        ("SecurityOpt", []),
        ("LogConfig", {}),
        ("PidsLimit", 0),
        ("Tmpfs", {"/data": "rw"}),
        ("Binds", ["somewhere:/data"]),
    ],
)
def test_rejects_boundary_mismatch(inspect_doc, key, value):
    inspect_doc["HostConfig"][key] = value
    with pytest.raises(ProbeError):
        verify_container(inspect_doc, cid=CID, image_id=IMAGE_ID, network="none")


def test_control_has_exact_read_only_synthetic_nonrecursive_source(inspect_doc):
    # PureWindowsPath matches the paths Docker Desktop rewrites for Linux containers.
    source = PureWindowsPath("D:/repo/artifacts/synthetic")
    inspect_doc["HostConfig"]["NetworkMode"] = "control-net"
    inspect_doc["HostConfig"]["Mounts"] = [
        {"Target": CANARY_MOUNT, "ReadOnly": True, "BindOptions": {"NonRecursive": True}},
    ]
    inspect_doc["Mounts"] = [
        {
            "Type": "bind",
            "Source": "/run/desktop/mnt/host/d/repo/artifacts/synthetic",
            "Destination": CANARY_MOUNT,
            "RW": False,
            "Propagation": "rprivate",
        }
    ]
    verify_container(
        inspect_doc, cid=CID, image_id=IMAGE_ID, network="control-net", canaries=source
    )
    for key, value in [("RW", True), ("Source", "/host_mnt/d/repo/other")]:
        wrong = copy.deepcopy(inspect_doc)
        wrong["Mounts"][0][key] = value
        with pytest.raises(ProbeError, match="synthetic bind"):
            verify_container(
                wrong, cid=CID, image_id=IMAGE_ID, network="control-net", canaries=source
            )


@pytest.mark.parametrize("mode", ["control", "isolated"])
def test_requires_exact_output_and_successful_non_oom_exit(mode):
    state = {"Status": "exited", "ExitCode": 0, "OOMKilled": False}
    output = "\n".join(EXPECTED[mode])
    verify_result(mode, state, output)
    for modified in ({"Status": "running"}, {"ExitCode": 1}, {"OOMKilled": True}):
        with pytest.raises(ProbeError):
            verify_result(mode, state | modified, output)
    with pytest.raises(ProbeError):
        verify_result(mode, state, output + "\nunexpected")
    with pytest.raises(ProbeError):
        verify_result(mode, state, output.splitlines()[0])


def test_resource_gate_does_not_contact_docker_below_floor(monkeypatch):
    monkeypatch.setattr("subprocess.check_output", lambda *a, **k: "2097151")

    def fail_if_called(*args):
        pytest.fail(f"Docker should not be called below the resource floor: {args}")

    monkeypatch.setattr("scripts.m02_sandbox_canary_isolation.docker", fail_if_called)
    with pytest.raises(ResourceBlocked, match="below"):
        resource_gate()


@pytest.mark.parametrize("stats", ["aqs-poc-redis 1%", "aqs-poc-redis 1%\naqs-poc-mysql 75%"])
def test_resource_gate_rejects_incomplete_or_high_load(monkeypatch, stats):
    monkeypatch.setattr("subprocess.check_output", lambda *a, **k: "2097152")
    monkeypatch.setattr("scripts.m02_sandbox_canary_isolation.docker", lambda *a: stats)
    with pytest.raises(ResourceBlocked):
        resource_gate()


def test_backend_readiness_retries_only_until_real_pong(monkeypatch, capsys):
    replies = iter(("", "PONG"))
    calls = []

    def ping(*args, timeout):
        calls.append((args, timeout))
        return next(replies)

    monkeypatch.setattr(canary, "docker", ping)
    monkeypatch.setattr(canary, "sleep", lambda _: None)
    canary.wait_for_endpoint(CID)
    expected = ("exec", CID, "redis-cli", "-h", "127.0.0.1", "-p", "6379", "ping")
    assert calls == [(expected, 2)] * 2
    assert "initial Redis=PONG (attempt 2)" in capsys.readouterr().out


def test_backend_readiness_exhaustion_is_not_isolation_success(monkeypatch):
    attempts = []

    def unavailable(*args, timeout):
        attempts.append(timeout)
        raise canary.subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(canary, "docker", unavailable)
    monkeypatch.setattr(canary, "sleep", lambda _: None)
    with pytest.raises(ProbeError, match="within five PINGs"):
        canary.wait_for_endpoint(CID)
    assert attempts == [2] * 5
