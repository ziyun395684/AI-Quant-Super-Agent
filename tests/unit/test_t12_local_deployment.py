"""Offline station packaging and passive evidence. Never open the user's volume."""

import json
from pathlib import Path

import pytest
import yaml

from scripts import t12_inspect as check

ROOT = Path(__file__).resolve().parents[2]


def test_deployment_does_not_share_the_controlled_network_or_allow_dispatch():
    data = yaml.safe_load((ROOT / "infrastructure/t12/compose.offline.yaml").read_text("utf-8"))
    assert data["name"] == "aqs-t12-offline" and set(data["services"]) == {"inspect"}
    service = data["services"]["inspect"]
    assert service["entrypoint"] == ["python", "-I", "-B", "scripts/t12_inspect.py"]
    assert service["command"] == []
    assert service["image"].startswith("sha256:${T12_OFFLINE_ID:?")
    assert service["pull_policy"] == "never" and service["restart"] == "no"
    assert service["network_mode"] == "none" and service["read_only"]
    assert service["user"] == "10001:10001" and service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["logging"] == {"driver": "none"}
    assert service["mem_limit"] == "192m" and service["cpus"] == 0.5 and service["pids_limit"] == 24
    assert not service.keys() & {
        "networks",
        "ports",
        "build",
        "env_file",
        "privileged",
        "devices",
        "secrets",
    }
    assert service["environment"] == {
        "AQS_PROFILE": "LAB_OFFLINE",
        "LAB_OFFLINE": "1",
        "AQS_T12_LAB_VERIFY": "openssl",
    }
    volumes = data["volumes"]
    actual = {}
    for v in service["volumes"]:
        assert v["type"] == "volume" and v["volume"]["nocopy"] and v["read_only"]
        resource = volumes[v["source"]]
        assert resource["external"]
        actual[v["target"]] = resource["name"]
    assert actual == {
        "/data": "aqs-local-console-data",
        "/var/lib/aqs-t12": "aqs-t12-authority",
        "/etc/aqs-t12": "aqs-t12-registry",
        "/run/aqs-t12": "aqs-t12-inbox",
    }


@pytest.mark.parametrize(
    "interfaces, routes",
    [
        (["lo", "eth0"], ["Iface Destination"]),
        (["lo"], ["Iface Destination", "lo 00000000"]),
        ([], ["Iface Destination"]),
        (["lo"], []),
    ],
)
def test_fail_closed_on_unexpected_interfaces_or_routes(interfaces, routes):
    with pytest.raises(ValueError):
        check.check_network(interfaces, routes)
    check.check_network(["lo"], ["Iface Destination"])


def test_public_roles_require_distinct_registered_keys_and_do_not_imply_authority(tmp_path):
    slots = tmp_path / "issuers"
    slots.mkdir()
    assert check.public_status(slots) == "MISSING"
    roles = ["requester", "approver", "auditor", "meter"]
    for i, role in enumerate(roles, 1):
        (slots / (role + ".pub")).write_bytes((f"{i:02x}" * 32).encode())
    assert check.public_status(slots) == "PRESENT_UNVERIFIED"
    (slots / "meter.pub").write_bytes(b"01" * 32)
    assert check.public_status(slots) == "INVALID"
    (slots / "meter.pub").write_bytes(b"00" * 32)
    assert check.public_status(slots) == "INVALID"
    (slots / "meter.pub").write_bytes(b"non-hex" * 100)
    assert check.public_status(slots) == "INVALID"


def test_even_populated_inputs_never_authorize_or_expose_contents(tmp_path):
    (tmp_path / "registry.json").write_bytes(b"do-not-read")
    (tmp_path / "meter").mkdir()
    (tmp_path / "meter" / ("a" * 32 + ".json")).write_bytes(b"do-not-read")
    result = check.evidence(tmp_path, tmp_path)
    assert result["issuer_keys"] == "MISSING"
    assert result["registry"] == result["statements"] == "PRESENT_UNVERIFIED"
    assert result["independent_billing"] == "UNVERIFIED"
    assert result["authorized"] is False and result["fee_limit_minor"] == 0
    assert "do-not-read" not in json.dumps(result)
    assert "a" * 32 not in json.dumps(result)
