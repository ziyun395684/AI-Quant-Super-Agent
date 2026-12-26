"""Local metadata check for the activated Windows superadmin A02. Never issues a grant."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
from contextlib import closing, contextmanager
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.model_gateway import flash_preflight as flash
from poc.model_gateway._x02_loopback import offline
from poc.security import model_secret_store
from poc.security import workspace_accounts as accounts
from scripts import t12_attended_workspace as attended


class _Blocked(Exception):
    """Only fixed, non-sensitive reason codes."""


def _require(condition, reason):
    if not condition:
        raise _Blocked(reason)


def _check(path, *, directory=False, reason="PATH"):
    try:
        info = path.lstat()
    except OSError:
        raise _Blocked(reason) from None
    _require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT, reason)
    if directory:
        _require(stat.S_ISDIR(info.st_mode), reason)
    else:
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0, reason)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _root(path):
    root = Path(path)
    _require(
        root.is_absolute()
        and re.fullmatch("[a-zA-Z]:", root.drive)
        and len(root.parts) > 1
        and all(
            ":" not in part and not part.endswith((" ", ".")) and not Path(part).is_reserved()
            for part in root.parts[1:]
        ),
        "PATH",
    )
    # Reject mapped network drives before making any directory lookups.
    _require(ctypes.windll.kernel32.GetDriveTypeW(root.anchor) == 3, "PATH")
    for parent in reversed(root.parents):
        _check(parent, directory=True)
    _check(root, directory=True)
    _require(root.resolve(strict=True) == root, "PATH")
    return root


def _no_sidecars(path):
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise _Blocked("BUSY")


@contextmanager
def _reader(path, tables):
    before = _check(path, reason="DATABASE")
    _no_sidecars(path)
    # Even mode=ro can create -wal/-shm on a WAL database. Only accept the
    # workspace's rollback format. Bytes 18 and 19 are SQLite's write/read modes.
    with path.open("rb", buffering=0) as source:
        header = source.read(20)
    _require(header[:16] == b"SQLite format 3\0" and header[18:] == b"\x01\x01", "DATABASE")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        ordinary = {r[1] for r in db.execute("PRAGMA main.table_list") if r[2] == "table"}
        _require(tables <= ordinary, "SCHEMA")
        yield db
        _require(before == _check(path), "CHANGED")
        _no_sidecars(path)


def _owner(db):
    _require(
        db.execute("PRAGMA application_id").fetchone()[0] == accounts._APP_ID
        and db.execute("PRAGMA user_version").fetchone()[0] == accounts._SCHEMA,
        "SCHEMA",
    )
    _require(not db.execute("SELECT 1 FROM workspace_activation LIMIT 1").fetchone(), "ACTIVATION")
    rows = db.execute(
        """SELECT id FROM workspace_account
           WHERE admin=1 AND username COLLATE BINARY=?
           AND (SELECT count(*) FROM workspace_account WHERE admin=1)=1
           AND (SELECT count(*) FROM workspace_account WHERE username COLLATE NOCASE=?)=1
           LIMIT 2""",
        (accounts._ADMIN, accounts._ADMIN),
    ).fetchall()
    _require(len(rows) == 1, "OWNER")
    uid = rows[0][0]
    _require(isinstance(uid, str) and re.fullmatch("[0-9a-f]{32}", uid), "OWNER")
    _require(
        db.execute(
            "SELECT count(*) FROM workspace_account WHERE id COLLATE NOCASE=?", (uid,)
        ).fetchone()[0]
        == 1,
        "OWNER",
    )
    return uid


def _model(folder, uid):
    vault = folder / ".secrets"
    _check(vault, directory=True)
    key = vault / "role-model-A02.secret"
    database = folder / "models.sqlite3"
    with _reader(database, {"role_model_configs", "role_model_key_versions"}) as db:
        _require(
            db.execute(
                "SELECT count(*) FROM role_model_configs WHERE agent_id COLLATE NOCASE='A02'"
            ).fetchone()[0]
            == 1,
            "A02",
        )
        _require(
            db.execute(
                "SELECT count(*) FROM role_model_key_versions WHERE agent_id COLLATE NOCASE='A02'"
            ).fetchone()[0]
            == 1,
            "KEY_VERSION",
        )
        before = _check(key, reason="KEY_MISSING")
        generation = flash._generation(key)
        summary = flash.inspect_database(database, vault)
        _require(before == _check(key) and generation == flash._generation(key), "CHANGED")
        _require(summary["configuration"] == "MATCH" and summary["version_record"], "CONFIGURATION")
        _require(summary["model"] == "deepseek-flash" and summary["timeout_seconds"] <= 30, "PLAN")
        return {
            "owner_digest": hashlib.sha256(uid.encode("ascii")).hexdigest(),
            "provider": summary["provider"],
            "model": summary["model"],
            "base_url": summary["route"].removesuffix("/chat/completions"),
            "revision": summary["revision"],
            "key_generation": generation,
            "timeout_seconds": summary["timeout_seconds"],
            "max_output_tokens": summary["max_output_tokens"],
        }


def _research_operator(root, owner):
    if Path(sys.argv[0]).name not in (
        "t18_stock.py",
        "t28_research.py",
        "t35_stock.py",
        "t40_futures.py",
    ):
        return False
    from scripts.t18_access import can_inspect

    return can_inspect(root, owner)


def _inspect(root, owner=None):
    try:
        _require(
            (offline() or attended.can_inspect(root, owner) or _research_operator(root, owner))
            and model_secret_store._dpapi_available(),
            "ENVIRONMENT",
        )
        root = _root(root)
        required = {"workspace_account"}
        if owner is None:
            required.add("workspace_activation")
        with _reader(root / "accounts.sqlite3", required) as db:
            if owner is None:
                uid = _owner(db)
            else:
                _require(type(owner) is str and re.fullmatch("[a-f0-9]{32}", owner), "OWNER")
                _require(
                    db.execute("PRAGMA application_id").fetchone()[0] == accounts._APP_ID
                    and db.execute("PRAGMA user_version").fetchone()[0] == accounts._SCHEMA,
                    "SCHEMA",
                )
                _require(
                    db.execute(
                        "SELECT count(*) FROM workspace_account WHERE id=?", (owner,)
                    ).fetchone()[0]
                    == 1,
                    "OWNER",
                )
                if db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='workspace_activation'"
                ).fetchone():
                    _require(
                        not db.execute(
                            "SELECT 1 FROM workspace_activation WHERE account_id=?", (owner,)
                        ).fetchone(),
                        "ACTIVATION",
                    )
                uid = owner
            _check(root / ".secrets", directory=True)
            master = root / ".secrets" / "accounts-v1.secret"
            before = _check(master, reason="MASTER")
            _check(root / "owners", directory=True)
            folder = root / "owners" / uid
            _check(folder, directory=True)
            binding = _model(folder, uid)
            _require(before == _check(master), "CHANGED")
            # A change to either layer invalidates an earlier source observation.
            combined = ["AQS.T12.WorkspaceGeneration.1", before, binding["key_generation"]]
            binding["key_generation"] = hashlib.sha256(json.dumps(combined).encode()).hexdigest()
            return binding, []
    except _Blocked as exc:
        return None, [str(exc)]
    except (OSError, RuntimeError, sqlite3.Error, ValueError, TypeError, OverflowError):
        return None, ["UNAVAILABLE"]


def workspace_binding(root: Path | str) -> dict | None:
    """In-process metadata only. Recheck before use. Neither a credential nor approval."""
    return _inspect(root)[0]


def account_binding(root: Path | str, owner: str) -> dict | None:
    """Only for the authenticated owner or a pinned installation task, never a URL parameter."""
    if not isinstance(owner, str):
        return None
    return _inspect(root, owner)[0]


def workspace_precheck(root: Path | str) -> dict:
    """Redacted CLI surface. Local file presence cannot prove key validity or DPAPI access."""
    binding, reasons = _inspect(root)
    report = {
        "configuration": "MATCH" if binding else "BLOCKED",
        "role": "A02",
        "reasons": reasons,
        "state": "WAIT_EXT",
        "real": "NOT_RUN",
        "authorized": False,
        "fee_limit_minor": 0,
        "model_identity": "UNVERIFIED",
        "pricing": "UNVERIFIED",
        "key_validity": "UNVERIFIED",
        "master_decryption": "UNVERIFIED",
    }
    if binding:
        report.update(master_present=True, key_present=True, version_record=True)
        for name in ("model", "provider", "revision", "timeout_seconds", "max_output_tokens"):
            report[name] = binding[name]
    return report


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Expected --root <local workspace>\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True, action="append")
    args = parser.parse_args(argv)
    if len(args.root) != 1:
        parser.error("one directory required")
    os.environ.setdefault("LAB_OFFLINE", "1")
    os.environ.setdefault("AQS_PROFILE", "LAB_OFFLINE")
    report = workspace_precheck(args.root[0])
    print(json.dumps(report, sort_keys=True))
    return 0 if report["configuration"] == "MATCH" else 2


if __name__ == "__main__":
    raise SystemExit(main())
