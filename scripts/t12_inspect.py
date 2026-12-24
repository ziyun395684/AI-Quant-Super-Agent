"""Read-only T12 deployment check. No signing, dispatch, grant creation or network calls."""

from __future__ import annotations

import json
import os
import re
import socket
import stat
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.model_gateway._x02_lab_verify import enabled
from poc.model_gateway.flash_preflight import inspect_database

ROLES = ("requester", "approver", "auditor", "meter")


def require(condition):
    if not condition:
        raise ValueError


def check_network(interfaces, routes):
    require(interfaces == ["lo"] and len(routes) == 1 and routes[0].startswith("Iface"))


def public_status(folder: Path) -> str:
    """Only check the shape of separately provisioned public inputs. Never enroll them."""
    keys = set()
    for role in ROLES:
        path = folder / (role + ".pub")
        try:
            info = path.lstat()
        except FileNotFoundError:
            return "MISSING"
        if not (
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_size in (64, 65)
            and (
                os.name != "posix"
                or (info.st_uid == folder.stat().st_uid and not info.st_mode & 0o022)
            )
        ):
            return "INVALID"
        key = path.read_bytes().removesuffix(b"\n")
        if not re.fullmatch(b"[0-9a-f]{64}", key) or not int(key, 16) or key in keys:
            return "INVALID"
        keys.add(key)
    return "PRESENT_UNVERIFIED"


def evidence(registry: Path, inbox: Path) -> dict:
    def status(found):
        return "PRESENT_UNVERIFIED" if found else "MISSING"

    return {
        "issuer_keys": public_status(registry / "issuers"),
        "registry": status((registry / "registry.json").is_file()),
        "statements": status(any((inbox / "meter").glob("*.json"))),
        "independent_billing": "UNVERIFIED",
        "authorized": False,
        "fee_limit_minor": 0,
    }


def inspect():
    require(len(sys.argv) == 1 and enabled() and os.geteuid() == os.getegid() == 10001)
    interfaces = [name for _, name in socket.if_nameindex()]
    check_network(interfaces, Path("/proc/net/route").read_text("ascii").splitlines())
    config, state = Path("/data"), Path("/var/lib/aqs-t12")
    registry, inbox = Path("/etc/aqs-t12"), Path("/run/aqs-t12")
    for folder in (
        Path("/"),
        config,
        state,
        registry,
        inbox,
        registry / "issuers",
        inbox / "meter",
    ):
        require(folder.resolve(strict=True) == folder and folder.is_dir())
        require(os.statvfs(folder).f_flag & os.ST_RDONLY)
        info = folder.stat()
        if folder == state:
            require(info.st_uid == 10001 and stat.S_IMODE(info.st_mode) == 0o700)
        elif folder != config:
            require(info.st_uid == 0 and not info.st_mode & 0o022)
    database = config / "model-config.sqlite3"
    secrets = config / "model-secrets"
    require(database.resolve(strict=True) == database and secrets.resolve(strict=True) == secrets)
    require(database.is_file() and database.stat().st_nlink == 1 and secrets.is_dir())
    key = (secrets / "role-model-A02.secret").lstat()
    require(stat.S_ISREG(key.st_mode) and key.st_nlink == 1)
    saved = inspect_database(database, secrets)
    require(saved["configuration"] == "MATCH")
    return {
        **evidence(registry, inbox),
        "state": "WAIT_EXT",
        "real": "NOT_RUN",
        "interfaces": interfaces,
        "read_only": True,
        "uid": os.geteuid(),
        "ledger_present": (state / "authority.sqlite3").exists(),
        "key_owner_mode_ok": key.st_uid == 10001 and not key.st_mode & 0o077,
        "configuration": saved,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(inspect(), sort_keys=True))
    except (ValueError, OSError, RuntimeError):
        print(json.dumps({"state": "BLOCKED", "authorized": False, "fee_limit_minor": 0}))
        raise SystemExit(2) from None
