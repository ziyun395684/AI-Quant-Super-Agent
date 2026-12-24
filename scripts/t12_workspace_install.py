"""Session-delegated local installation. No network, prompts, payments or execution approval."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.dashboard.model_access import _effective, _matches, _row
from poc.model_gateway.research_roles import _encode, _load
from poc.model_gateway.x02_custody import origin_digest
from poc.model_gateway.x02_registration import require
from poc.security.model_secret_store import _dpapi_call
from scripts import t12_enroll as ui
from scripts import t12_workspace_precheck as ws

ACTION = "AQS.T12.PersonalInstall.1"
# Only new, empty volumes. Never give either credential process this capability.
INIT = """
from pathlib import Path
import os
for name,uid,mode in (("/data",10001,0o700),("/etc/aqs-t12",0,0o750)):
    directory=Path(name)
    assert directory.is_mount() and directory.stat().st_uid==0 and not any(directory.iterdir())
    directory.chmod(mode)
    os.chown(directory,uid,10001)
"""


def current(root, job):
    require(
        type(job) is dict
        and set(job) == {"owner", "version", "monthFen", "issued", "origin", "job", "binding"}
    )
    require(all(type(job[k]) is int and job[k] > 0 for k in ("version", "monthFen", "issued")))
    require(
        all(type(job[k]) is str and re.fullmatch("[0-9a-f]{32}", job[k]) for k in ("owner", "job"))
    )
    require(
        job["binding"] is None
        or type(job["binding"]) is str
        and re.fullmatch("[a-f0-9]{32}", job["binding"])
    )
    path = root / "library.sqlite3"
    ws._check(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        row = _row(db, job["owner"])
        require(
            row["state"] == "INSTALLING" and _matches(row, job) and row["binding"] == job["binding"]
        )
        meta = ws.account_binding(root, job["owner"])
        require(meta and _effective(row, origin_digest(meta)) == "INSTALLING")
        return meta


def managed(instance, create):
    require(re.fullmatch("[a-f0-9]{32}", instance))
    vols = {k: f"aqs-t12-personal-{k}-{instance}" for k in ui.MOUNTS}
    for role, name in vols.items():
        if create:
            require(
                not ui.docker("volume", "ls", "--filter", "name=" + name, "--format", "{{.Name}}")
            )
            require(
                ui.docker(
                    "volume",
                    "create",
                    "--driver",
                    "local",
                    "--label",
                    "org.aqs.t12.instance=" + instance,
                    "--label",
                    "org.aqs.t12.purpose=" + role,
                    name,
                )
                == name
            )
        v = json.loads(ui.docker("volume", "inspect", name))[0]
        require(
            v["Name"] == name
            and v["Scope"] == "local"
            and v["Driver"] == "local"
            and not v.get("Options")
        )
        require(
            v["Labels"]["org.aqs.t12.instance"] == instance
            and v["Labels"]["org.aqs.t12.purpose"] == role
        )
        require(not ui.docker("ps", "-a", "--filter", "volume=" + name, "--format", "{{.ID}}"))
    if create:
        args = ui.options("receive", vols)
        args = args[: args.index("--mount")]
        args[args.index("10001:10001")] = "0:0"
        for role in ("account", "registry"):
            args.extend(
                ["--mount", f"type=volume,src={vols[role]},dst={ui.MOUNTS[role]},volume-nocopy"]
            )
        ui.memory()
        ui.docker(
            *args, "--cap-add=CHOWN", "--entrypoint", "python", ui.IMAGE, "-I", "-B", "-c", INIT
        )
    return vols


def existing(root, job):
    # Only the original dedicated admin workspace may reuse its manual installation.
    if root != Path(os.environ["LOCALAPPDATA"]) / "AQS" / "workspaces-dev":
        return False
    admin = ws.workspace_binding(root)
    if not admin or origin_digest(admin) != job["origin"]:
        return False
    marker = root.parent / "t12-local-enrollment" / "owner.dpapi"
    if not marker.exists():
        return False
    ws._root(marker.parent)
    enrollment = ui.read_user(marker)["registration"]
    require(enrollment["account_id"] == job["owner"])
    if enrollment["custody"]["origin"] != job["origin"]:
        return False
    require(ui.run("verify") == "BOUND_AND_VERIFIED")
    return True


def install(root, job):
    meta = current(root, job)
    ui.engine()
    if existing(root, job):
        return current(root, job) == meta
    owner = job["owner"]
    instance = job["binding"] or job["job"]
    create = job["binding"] is None
    directory = root / "owners" / owner / ("installation-" + instance)
    if create:
        directory.mkdir(mode=0o700)
    ws._root(directory)
    vols = managed(instance, create)
    anchor = ui.binding(owner, job["origin"])
    identity = directory / "owner.dpapi"
    receipt = directory / "receipt.dpapi"
    if create:
        require(ui.once("empty", vols) == "EMPTY")
        system = ui.once("init", vols, anchor)
        require(current(root, job) == meta)
        # This key is scoped to the logged-in account's one install intent, not Host.2.
        proof = ui.transfer(
            root,
            owner,
            meta,
            vols,
            system,
            identity,
            Ed25519PrivateKey.generate(),
            current=lambda: current(root, job),
        )
        ui.private_write(receipt, {"proof": proof})
    r = ui.read_user(identity)["registration"]
    require(r["account_id"] == owner and r["custody"]["origin"] == job["origin"])
    require(ui.once("public", vols, anchor) == r["keys"]["system"])
    require(ui.read_user(receipt) == {"proof": ui.once("verify", vols, r)})
    return current(root, job) == meta


def unpack(raw):
    try:
        require(0 < len(raw) <= 65536)
        ticket = _load(_dpapi_call(raw, protect=False))
        require(set(ticket) == {"action", "root", "job"} and ticket["action"] == ACTION)
        return ws._root(Path(ticket["root"])), ticket["job"]
    except Exception:  # noqa: BLE001 - fixed rejection for malformed local dispatch
        require(False)


def launch(root, job):
    """The only IPC is an inherited private pipe, no bearer token or API key."""
    require(os.name == "nt" and current(root, job))
    packet = _dpapi_call(_encode({"action": ACTION, "root": str(root), "job": job}), protect=True)
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
        input=packet,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=240,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return child.returncode == 0 and child.stdout.strip() == b"VERIFIED"


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 1 and sys.flags.isolated and not sys.stdin.isatty())
        require(install(*unpack(sys.stdin.buffer.read(65537))))
        print("VERIFIED")
    except Exception:  # noqa: BLE001 - never reveal account or Docker details
        sys.exit(2)
