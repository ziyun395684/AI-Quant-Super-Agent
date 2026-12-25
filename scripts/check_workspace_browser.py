"""Run local Playwright against an isolated account console. Never attach to an existing server."""

from __future__ import annotations

import argparse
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

_PROJECT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(_PROJECT))

from poc.dashboard.workspace_console import create_workspace, initialize_workspace
from poc.model_gateway._x02_loopback import offline
from scripts.run_workspace_console import run_fixture


def verify(output: Path, *, access=False, dist=None):
    if not offline():
        raise RuntimeError("LAB_OFFLINE required")
    client = _PROJECT / "frontend"
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    password = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="aqs-ui-") as temp, socket.socket() as listener:
        root = Path(temp) / "workspace"
        initialize_workspace(root, "superadmin", password)
        installer = None
        if access:
            from scripts.t12_workspace_install import launch

            installer = launch
        verifier = None
        if os.getenv("AQS_BROWSER_VERIFY") == "1":
            if access:
                raise ValueError("synthetic only")
            from poc.dashboard.workspace_verification import claim

            def verifier(root, ticket):
                claim(root, ticket)
                return "UNKNOWN"

            def installer(root, job):
                return True

        app = create_workspace(
            root,
            dist=dist or client / "dist-workspace",
            runner=run_fixture,
            installer=installer,
            verifier=verifier,
        )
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
                    raise RuntimeError("local UI server unavailable")
                time.sleep(0.1)
            env = {
                **os.environ,
                "AQS_WORKSPACE_PORT": str(port),
                "AQS_BROWSER_RUN": str(output),
                "AQS_WORKSPACE_TEST_PASSWORD": password,
                "AQS_BROWSER_ACCESS": "1" if access else "0",
            }
            return subprocess.run(
                [
                    "node",
                    "node_modules/@playwright/test/cli.js",
                    "test",
                    "--config",
                    "workspace-e2e/playwright.config.ts",
                ],
                env=env,
                cwd=client,
                check=False,
                timeout=300,
            ).returncode
        finally:
            server.should_exit = True
            thread.join(timeout=130)
            if thread.is_alive():
                raise RuntimeError("local UI server did not close")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--access", action="store_true", help="test isolated Docker enrollment")
    parser.add_argument("--dist", type=Path, help="staging workspace build")
    args = parser.parse_args()
    raise SystemExit(verify(args.output, access=args.access, dist=args.dist))
