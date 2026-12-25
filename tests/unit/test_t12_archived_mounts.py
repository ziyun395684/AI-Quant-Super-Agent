"""Only the exact, terminal Windows records can explain a retained Docker attachment."""

from copy import deepcopy

import pytest

from poc.model_gateway.call_gate import CallRejected
from scripts import t12_enroll as enroll

OWNER = "a" * 32
INSTANCE = "1" * 32
IMAGE = "sha256:" + "c" * 64
NAME = "aqs-t12-once-" + INSTANCE


def case():
    return {
        "owner": OWNER,
        "deployment": {"instance": INSTANCE, "owner": OWNER, "host": IMAGE},
        "observation": {"container": "e" * 64},
        "result": {
            "state": "UNKNOWN",
            "outcome": "UNKNOWN",
            "control": "STOPPED",
            "usage": "RECORDED",
            "retry": False,
        },
        "container": {
            "Id": "e" * 64,
            "Name": "/" + NAME,
            "Image": IMAGE,
            "Config": {"Cmd": ["execute"], "User": "10001:10001"},
            "State": {"Status": "exited", "Running": False, "ExitCode": 3},
            "HostConfig": {
                "NetworkMode": "none",
                "ReadonlyRootfs": True,
                "RestartPolicy": {"Name": "no"},
            },
            "Mounts": [
                {
                    "Name": "aqs-t12-account-" + OWNER,
                    "Destination": "/data",
                    "RW": False,
                    "Type": "volume",
                },
                *[
                    {
                        "Name": f"aqs-t12-once-{kind}-{INSTANCE}",
                        "Destination": target,
                        "RW": kind == "ledger",
                        "Type": "volume",
                    }
                    for kind, target in [
                        ("inbox", "/run/aqs-t12"),
                        ("registry", "/etc/aqs-t12"),
                        ("ledger", "/var/lib/aqs-t12"),
                    ]
                ],
            ],
        },
    }


def test_archived_exact_only():
    sample = case()
    before = deepcopy(sample)
    enroll._check_archived(**sample)
    assert sample == before
    sample["result"].update(state="SETTLED", outcome="INVALID_ROLE")
    sample["container"]["State"]["ExitCode"] = 0
    enroll._check_archived(**sample)


@pytest.mark.parametrize(
    "path,value",
    [
        ("owner", "2" * 32),
        ("observation.container", "0" * 64),
        ("deployment.instance", "2" * 32),
        ("container.Image", "sha256:" + "1" * 64),
        ("container.Name", "/other"),
        ("container.Config.Cmd", ["status"]),
        ("container.State.Status", "created"),
        ("container.State.Running", True),
        ("container.State.ExitCode", 0),
        ("container.HostConfig.NetworkMode", "default"),
        ("container.HostConfig.ReadonlyRootfs", False),
        ("container.HostConfig.RestartPolicy.Name", "always"),
        ("container.Mounts.0.Name", "other"),
        ("container.Mounts.0.RW", True),
        ("container.Mounts.0.Type", "bind"),
        ("container.Mounts.2.RW", True),
        ("container.Mounts.3.Name", "other"),
        ("result.control", "RUNNING"),
        ("result.usage", "MISSING"),
        ("result.retry", True),
        ("result.state", "PENDING"),
        ("result.outcome", "VALID_ROLE"),
    ],
)
def test_invalid_archive_rejected(path, value):
    sample = case()
    item = sample
    *parts, key = path.split(".")
    for part in parts:
        item = item[int(part)] if isinstance(item, list) else item[part]
    item[key] = value
    with pytest.raises(CallRejected):
        enroll._check_archived(**sample)


def test_archived_reader_is_ineligible_for_new_install(monkeypatch):
    monkeypatch.setattr(enroll, "_archive_by_name", lambda *_: pytest.fail("no archive allowed"))
    for kind, exclusive, attached in [
        ("account", True, [enroll.PROJECT, NAME]),
        ("account", False, [NAME]),
        ("account", False, [enroll.PROJECT, "unrelated"]),
        ("registry", False, [enroll.PROJECT, NAME]),
        ("authority", False, [NAME]),
    ]:
        with pytest.raises(CallRejected):
            enroll._check_attachments(kind, attached, OWNER, exclusive=exclusive)
