"""Deployment contract for a disconnected real image. No Docker daemon needed."""

from pathlib import Path

import yaml

DIR = Path(__file__).resolve().parents[2] / "infrastructure/t12"


def standby():
    return yaml.safe_load((DIR / "compose.standby.yaml").read_text("utf-8"))


def test_standby_only_checks_status_without_a_route():
    spec = standby()
    assert set(spec) == {"name", "services", "volumes"}
    assert spec["name"] == "aqs-t12-standby" and set(spec["services"]) == {"host"}
    service = spec["services"]["host"]
    assert service["image"].startswith("sha256:${T12_LOCAL_SHA256:?")
    assert service["command"] == ["status"] and service["pull_policy"] == "never"
    assert service["entrypoint"] == ["python", "-I", "-B", "scripts/t12_host.py"]
    assert service["environment"] == {"AQS_PROFILE": "CONTROLLED_HOST"}
    assert service["network_mode"] == "none" and service["restart"] == "no"
    assert service["read_only"] and service["user"] == "10001:10001"
    assert service["security_opt"] == ["no-new-privileges:true"] and service["cap_drop"] == ["ALL"]
    assert service["logging"] == {"driver": "none"}
    assert service["memswap_limit"] == service["mem_limit"] == "256m"
    assert service["cpus"] == 0.5 and service["pids_limit"] == 32
    assert not set(service) & {
        "devices",
        "privileged",
        "ports",
        "env_file",
        "build",
        "networks",
        "secrets",
        "cap_add",
        "volumes_from",
        "pid",
        "extra_hosts",
        "ipc",
        "configs",
    }


def test_standby_uses_only_separate_read_only_owner_volumes():
    spec = standby()
    overlay = yaml.safe_load((DIR / "compose.account-volumes.yaml").read_text("utf-8"))
    expected = {
        "config": "/data",
        "state": "/var/lib/aqs-t12",
        "registry": "/etc/aqs-t12",
        "inbox": "/run/aqs-t12",
    }
    mounts = spec["services"]["host"]["volumes"]
    assert len(mounts) == len(expected)
    assert {m["source"]: m["target"] for m in mounts} == expected
    assert set(spec["volumes"]) == expected.keys()
    for m in mounts:
        assert m["type"] == "volume" and m["read_only"] is True and m["volume"]["nocopy"] is True
        key = m["source"]
        volume = spec["volumes"][key]
        assert volume["external"] is True
        if key in overlay["volumes"]:
            assert volume == overlay["volumes"][key]
        else:
            assert volume["name"].startswith("aqs-t12-" + key + "-${T12_OWNER_ID:?")
