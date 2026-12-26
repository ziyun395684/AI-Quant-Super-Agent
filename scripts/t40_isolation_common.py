"""Offline T40 contracts shared by the independent processes."""

import json
import os
from pathlib import Path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def offline():
    require(
        os.getenv("LAB_OFFLINE") == "1"
        and os.getenv("AQS_PROFILE") == "LAB_OFFLINE"
        and not os.getenv("AQS_V33_LAB_HOST"),
        "offline only",
    )


def read(path):
    require(
        path.is_file() and path.absolute() == path.resolve() and path.stat().st_nlink == 1,
        "unexpected input",
    )
    return json.loads(path.read_bytes())


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True, default=str, indent=2)


def isolated(uid, hidden, readonly):
    offline()
    require(os.getuid() == os.getgid() == uid and os.getpid() == 1, "identity")
    flags = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    require(int(flags["NoNewPrivs"]) == 1 and int(flags["CapEff"], 16) == 0, "privilege")
    for mount in ("/", "/t40", *readonly):
        require(os.statvfs(mount).f_flag & os.ST_RDONLY, "read-only bind required")
    for p in (
        *hidden,
        "/var/run/docker.sock",
        "/authority.sqlite",
        "/t40/scripts/t40_isolation.py",
    ):
        require(not os.access(p, os.R_OK), "unexpected visibility")
    return {
        "uid": uid,
        "pid": 1,
        "readonly": True,
        "no_new_privileges": True,
        "effective_caps": 0,
        "excluded_paths": list(hidden),
    }
