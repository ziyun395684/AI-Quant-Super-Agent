"""Cross-process, local account usage delivery through the one-shot CLI."""

import json
import subprocess
import sys

from . import test_workspace_console as workspace
from . import test_x02_user_policy as policy

flash = policy.flash
host_lab = policy.host_lab
site = workspace.site


def test_v33_t12_lab_worker_publishes_once(site, flash, tmp_path):
    c, _, a, _, root = site
    host = policy.UserStation(flash, tmp_path, account_id=a["user"]["id"])
    host.approve()
    entry = [sys.executable, "-I", "-B", "scripts/t12_host.py"]
    args = ["--lab-workspace", str(root)]
    rejected = subprocess.run(
        [*entry, "execute", *args], capture_output=True, timeout=15, check=False
    )
    assert rejected.returncode == 2 and not flash.requests
    for command in ("execute", "recover"):
        result = subprocess.run(
            [*entry, command, "--lab-root", str(host.root), *args],
            capture_output=True,
            timeout=35,
            check=False,
        )
        assert result.returncode == 0 and not result.stderr
        assert json.loads(result.stdout)["usage_sync"] == "RECORDED"
    replay = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "scripts/run_workspace_console.py",
            "--root",
            str(root),
            "sync-usage",
            "--lab-root",
            str(host.root),
        ],
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert replay.returncode == 0 and not replay.stderr
    rows = workspace.action(c, "GET", workspace.ROOT + "/usage", a["token"]).json()["rows"]
    assert len(rows) == 1 and rows[0]["calls"] == 1
    assert len(flash.requests) == 1
