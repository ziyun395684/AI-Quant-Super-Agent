"""Run T35 Playwright with a fresh loopback workspace, never an installed account."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

PROJECT = Path(__file__).resolve().parents[2]
ROOT = PROJECT / "artifacts/v33/T35"
sys.path.insert(0, str(PROJECT))

from poc.dashboard.t35_views import publish, reports
from poc.dashboard.workspace_console import create_workspace, initialize_workspace
from poc.dashboard.workspace_library import Library
from poc.model_gateway._x02_loopback import offline
from poc.security.workspace_accounts import NOTICE_VERSION, Accounts


def local(path):
    """Fixtures and output stay under the project's T35 evidence directory."""
    path = path.absolute()
    if not path.is_relative_to(ROOT) or path.resolve() != path:
        raise ValueError("local T35 path required")
    return path


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def fixture(path):
    if path is None:
        sys.path.insert(0, str(PROJECT / "tests"))
        from unit.test_t35_views import sample

        return sample()
    source = local(path)
    if (
        source.suffix != ".json"
        or not source.is_file()
        or source.stat().st_nlink != 1
        or source.stat().st_size > 16384
    ):
        raise ValueError("expected one small local desensitized report")
    return json.loads(source.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def verify(output, dist, report_path):
    if not offline():
        raise ValueError("LAB_OFFLINE required")
    output, dist = local(output), local(dist)
    report = fixture(report_path)
    output.mkdir(parents=True, exist_ok=False)
    admin = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="aqs-t35-") as tmp, socket.socket() as listener:
        root = Path(tmp) / "workspace"
        initialize_workspace(root, "superadmin", admin)
        accounts = Accounts(root / "accounts.sqlite3")
        user = accounts.register("reviewer35", password, True, NOTICE_VERSION)
        owner = user["user"]["id"]
        accounts.logout(user["token"])
        library = Library(root / "library.sqlite3")
        if not publish(library, owner, report) or reports(library, owner) != [report]:
            raise ValueError("host publication failed")
        raw = json.dumps(report, sort_keys=True, separators=(",", ":"))
        app = create_workspace(root, dist=dist)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                proxy_headers=False,
                access_log=False,
                ws="websockets-sansio",
                ws_max_size=4096,
                log_level="error",
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("temporary workspace unavailable")
                time.sleep(0.1)
            env = {
                **os.environ,
                "AQS_WORKSPACE_PORT": str(port),
                "AQS_BROWSER_RUN": str(output),
                "AQS_WORKSPACE_TEST_PASSWORD": admin,
                "AQS_T35_PASSWORD": password,
                "AQS_T35_EXPECTED": raw,
                "AQS_BROWSER_T35": "1",
            }
            result = subprocess.run(
                [
                    "node",
                    "node_modules/@playwright/test/cli.js",
                    "test",
                    "--config",
                    "workspace-e2e/playwright.config.ts",
                ],
                env=env,
                cwd=PROJECT / "frontend",
                timeout=180,
                check=False,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=90)
            if thread.is_alive():
                raise RuntimeError("temporary workspace did not close")
        with library.transaction() as db:
            for table in (
                "strategies",
                "versions",
                "model_usage",
                "personal_model_holds",
                "workspace_a02",
            ):
                if db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]:
                    raise ValueError("unexpected workspace changes")
        if reports(library, owner) != [report]:
            raise ValueError("report changed")
        print(
            json.dumps(
                {
                    "fixture": "synthetic" if report_path is None else "local-sanitized",
                    "report_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                    "model_usage": 0,
                    "holds": 0,
                    "strategy_writes": 0,
                    "browser_exit": result.returncode,
                }
            )
        )
        return result.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument(
        "--report", type=Path, help="One sanitized T35 report JSON under artifacts/v33/T35"
    )
    args = parser.parse_args()
    raise SystemExit(verify(args.output, args.dist, args.report))
