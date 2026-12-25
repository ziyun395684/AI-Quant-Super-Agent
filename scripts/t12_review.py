"""Read-only Windows operator check for the original installed A02. No model operation."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.dashboard.model_access import _balance, _effective, _month, _review_remaining, _row
from poc.model_gateway.flash_billing import FlashRates
from poc.model_gateway.x02_custody import origin_digest
from poc.model_gateway.x02_execution_review import ReviewWindow, output_for, single_cost
from poc.model_gateway.x02_registration import instant, require
from scripts import t12_enroll as ui
from scripts import t12_workspace_precheck as ws

# Never mount the account volume, installation authority, or desktop workspace.
_MOUNTS = {"registry": "/etc/aqs-t12", "inbox": "/run/aqs-t12", "ledger": "/var/lib/aqs-t12"}
FIELDS = ("enrollment", "registry", "account_proof", "request", "readiness", "ledger")
_INSPECT = """
import json,os,socket,stat
from pathlib import Path
def present(directory, name):
    folder=Path(directory)
    if not (folder.is_mount() and os.statvfs(folder).f_flag & os.ST_RDONLY):
        raise ValueError
    try:
        i=(folder/name).lstat()
    except FileNotFoundError:
        return False
    if not (stat.S_ISREG(i.st_mode) and i.st_nlink==1 and i.st_size>0):
        raise ValueError
    return True
if os.geteuid()!=10001 or [x[1] for x in socket.if_nameindex()]!=['lo']:
    raise ValueError
if any(Path(f).is_mount() for f in ('/data','/authority','/var/run/docker.sock')):
    raise ValueError
print(json.dumps(dict(
    enrollment=present('/etc/aqs-t12','enrollment.json'),
    registry=present('/etc/aqs-t12','registry.json'),
    account_proof=present('/etc/aqs-t12','account-proof.json'),
    request=present('/run/aqs-t12','request.json'),
    readiness=present('/run/aqs-t12','readiness.json'),
    ledger=present('/var/lib/aqs-t12','authority.sqlite3'))))
"""


def inspector_args(owner):
    require(re.fullmatch("[0-9a-f]{32}", owner))
    args = [
        "run",
        "--rm",
        "--name",
        "aqs-t12-readonly-inventory",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--log-driver=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        "10001:10001",
        "--memory=128m",
        "--memory-swap=128m",
        "--cpus=0.5",
        "--pids-limit=16",
    ]
    for role, path in _MOUNTS.items():
        args.extend(
            ["--mount", f"type=volume,src=aqs-t12-{role}-{owner},dst={path},volume-nocopy,readonly"]
        )
    return [*args, "--entrypoint", "python", ui.HOST, "-I", "-B", "-c", _INSPECT]


def inventory(owner):
    ui.volumes(owner)
    require(
        ui.docker(
            "image", "inspect", ui.HOST, "--format", '{{.Id}} {{json (index .Config "Volumes")}}'
        )
        == ui.HOST + " null"
    )
    for role in _MOUNTS:
        name = f"aqs-t12-{role}-{owner}"
        v = json.loads(ui.docker("volume", "inspect", name))[0]
        require(
            v["Name"] == name
            and v["Scope"] == "local"
            and v["Driver"] == "local"
            and not v.get("Options")
        )
        require(
            v["Labels"]["org.aqs.t12.deployment"] == "t12-261224-2224"
            and v["Labels"]["org.aqs.t12.purpose"] == role
        )
        require(
            ui.docker("ps", "-a", "--filter", "volume=" + name, "--format", "{{.Names}}")
            == ui.PROJECT
        )
    ui.memory()
    result = json.loads(ui.docker(*inspector_args(owner)))
    require(
        type(result) is dict
        and set(result) == set(FIELDS)
        and all(type(x) is bool for x in result.values())
    )
    require(result["enrollment"])
    return result


def budget(root, owner, meta, window):
    with ws._reader(
        root / "library.sqlite3", {"personal_model_access", "model_usage", "personal_model_holds"}
    ) as db:
        db.row_factory = sqlite3.Row
        row = _row(db, owner)
        require(_effective(row, origin_digest(meta)) == "INSTALLED" and row["binding"])
        available = _balance(db, owner, row["monthFen"], _month(), functional=window.functional)
        require(window.functional or available["heldFen"] == 0)
        monthly = available["remainingFen"]
        require(type(monthly) is int)
        approved = _review_remaining(db, owner, window)
        remaining = min(monthly, approved)
        output = output_for(window, meta["max_output_tokens"], remaining)
        estimate, limit = single_cost(window, output, remaining)
        return {
            "remaining_fen": monthly,
            "window_remaining_fen": approved,
            "available_fen": remaining,
            "single_limit_fen": limit,
            "max_micro_fen": estimate,
            "timeout_seconds": meta["timeout_seconds"],
            "output_limit": output,
        }


def check(window):
    root, owner, meta = ui.local()
    facts = budget(root, owner, meta, window)
    require(ui.run("verify") == "BOUND_AND_VERIFIED")
    presence = inventory(owner)
    require((root, owner, meta) == ui.local())
    require(facts == budget(root, owner, meta, window))
    # Presence is not evidence of validity. The real authority alone verifies
    # signatures, credentials, protected networking and terminal ledger state.
    return {
        "state": "WAIT_EXT",
        "installation": "VERIFIED",
        "standby_network": "none",
        "files_present": presence,
        "price_version": window.rates.version,
        **facts,
        "authorized": False,
        "real": "NOT_RUN",
        "calls_sent": 0,
        "reserved_fen": 0,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--starts", required=True)
    parser.add_argument("--deadline", required=True)
    parser.add_argument("--tariff-end", required=True)
    parser.add_argument("--ceiling-fen", type=int, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument(
        "--rates", type=int, nargs=3, metavar=("HIT", "MISS", "OUTPUT"), required=True
    )
    args = parser.parse_args(argv)
    try:
        window = ReviewWindow(
            instant(args.starts),
            instant(args.deadline),
            instant(args.tariff_end),
            args.ceiling_fen,
            FlashRates(args.version, *args.rates),
        )
        result = check(window)
    except Exception:  # noqa: BLE001 - desktop and Docker errors may expose private identifiers
        print(
            json.dumps(
                {"state": "BLOCKED", "authorized": False, "real": "NOT_RUN", "calls_sent": 0}
            )
        )
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
