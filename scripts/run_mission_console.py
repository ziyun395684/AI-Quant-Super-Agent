"""Opt-in loopback console for one private, zero-cost stock fixture."""

import argparse
import json
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.dashboard.missions import MissionConsole
from poc.dashboard.overview_service import create_app
from poc.scheduler.mission_worker import MissionWorker, WorkerPolicy
from poc.security.authz import Principal, Role, ServerAuthorizer
from scripts.mission_worker_host import _database, _workspace, prepare
from scripts.run_task_loop import _serve


def _open(root, access, initialize=False, mode="AUTONOMOUS", *, actor=None, rounds=4):
    service, entries = prepare(
        root, initialize=initialize, console_mode=mode if initialize else None, rounds=rounds
    )
    worker = MissionWorker(service, entries)
    if initialize:
        policy = WorkerPolicy(approved_until=int(time.time()) + entries[0][0].limits.wall_seconds)
        worker.register("alpha", policy, controlled=True)
    if len(entries) != 1 or "console" not in worker.status("alpha"):
        raise ValueError("CONSOLE_FIXTURE_REQUIRED")
    role = {"operator": Role.HUMAN_ADMIN, "viewer": Role.SPECIALIST}.get(access)
    identity = Principal(actor or "local-" + access, role, "LOCAL_FIXTURE_ONLY") if role else None
    return MissionConsole(
        worker, ServerAuthorizer(lambda key: identity if key == access else None), access
    )


def application(root, *, initialize=False, mode="AUTONOMOUS", access="viewer", dist=None):
    console = _open(root, access, initialize, mode)
    reference = root / "reference"
    if reference.is_dir():
        from scripts.stock_e2e_fixture import read_stock_reference

        console.reference = lambda: read_stock_reference(reference)
    return create_app(
        root / "tasks.db", chat_database=_database(root / "chat.db"), dist=dist, missions=console
    )


def _drain(worker):
    """Settle only committed console grants. Do not poll while awaiting a human."""
    clean = False
    try:
        for _ in range(3):
            if not worker.tick()["executed"]:
                break
        clean = True
    finally:
        worker.release(completed_batch=clean)
    return {"state": worker.status("alpha")["state"]}


def _registered(root, mid):
    """Verify a public workspace alias before exposing the private alpha fixture."""
    root = _workspace(root)
    if not (
        root.name == mid
        and re.fullmatch("lab-[0-9a-f]{32}", mid)
        and root.parent.name == "missions"
        and root.parents[1].name == "research"
        and re.fullmatch("[0-9a-f]{32}", root.parents[2].name)
    ):
        return False
    registry = _database(root.parent / "registry.db", required=True)
    with closing(sqlite3.connect(registry.as_uri() + "?mode=ro", uri=True)) as conn:
        return bool(
            conn.execute(
                "SELECT 1 FROM runs WHERE id=? AND owner=?", (mid, root.parents[2].name)
            ).fetchone()
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--mode", choices=["AUTONOMOUS", "GUIDED", "APPROVAL"], default="AUTONOMOUS")
    api = sub.add_parser("serve")
    api.add_argument("--port", type=int, default=8766)
    api.add_argument(
        "--dist", type=Path, default=Path(__file__).resolve().parents[1] / "frontend" / "dist"
    )
    api.add_argument("--access", choices=["viewer", "operator"], default="viewer")
    sub.add_parser("status").add_argument("--mission", default="alpha")
    sub.add_parser("worker").add_argument("--ticks", type=int, default=0)
    sub.add_parser("drain")
    args = parser.parse_args()
    if (
        args.command == "status"
        and args.mission != "alpha"
        and not _registered(args.workspace, args.mission)
    ):
        parser.error("mission is not registered in this workspace")
    if args.command == "serve":
        import uvicorn

        app = application(args.workspace, access=args.access, dist=args.dist)
        uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False)
        return
    console = _open(args.workspace, "viewer", args.command == "init", getattr(args, "mode", None))
    worker = console.worker
    try:
        if args.command in ("worker", "drain"):
            if args.command == "worker" and args.ticks < 0:
                parser.error("ticks must be nonnegative")
            result = (
                _drain(worker)
                if args.command == "drain"
                else _serve(worker, tuple(worker.projects), args.ticks, 0.2)
            )
            state = worker.control.snapshot()
            if state.status == "STOPPING" and all(
                worker.status(mid)["state"] in ("STOPPED", "FAILED", "COMPLETED")
                for mid in worker.projects
            ):
                worker.control.acknowledge_stopped(
                    service_id="scheduler", fencing_token=state.fencing_token
                )
        else:
            result = console.detail("alpha")
            if args.command == "status" and args.mission != "alpha":
                result = {**result, "id": args.mission}
        print(json.dumps(result))
    finally:
        worker.engine.dispose()


if __name__ == "__main__":
    main()
