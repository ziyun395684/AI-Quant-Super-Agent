"""Opt-in loopback console for one private, zero-cost stock fixture."""

import argparse
import json
import time
from pathlib import Path

from poc.dashboard.missions import MissionConsole
from poc.dashboard.overview_service import create_app
from poc.scheduler.mission_worker import MissionWorker, WorkerPolicy
from poc.security.authz import Principal, Role, ServerAuthorizer
from scripts.mission_worker_host import _database, prepare
from scripts.run_task_loop import _serve


def _open(root, access, initialize=False, mode="AUTONOMOUS"):
    service, entries = prepare(
        root, initialize=initialize, console_mode=mode if initialize else None
    )
    worker = MissionWorker(service, entries)
    if initialize:
        policy = WorkerPolicy(approved_until=int(time.time()) + entries[0][0].limits.wall_seconds)
        worker.register("alpha", policy, controlled=True)
    if len(entries) != 1 or "console" not in worker.status("alpha"):
        raise ValueError("CONSOLE_FIXTURE_REQUIRED")
    role = {"operator": Role.HUMAN_ADMIN, "viewer": Role.SPECIALIST}.get(access)
    identity = Principal("local-" + access, role, "LOCAL_FIXTURE_ONLY") if role else None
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
    sub.add_parser("status").add_argument("--mission", choices=["alpha"], default="alpha")
    sub.add_parser("worker").add_argument("--ticks", type=int, default=0)
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        app = application(args.workspace, access=args.access, dist=args.dist)
        uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False)
        return
    console = _open(args.workspace, "viewer", args.command == "init", getattr(args, "mode", None))
    worker = console.worker
    try:
        if args.command == "worker":
            if args.ticks < 0:
                parser.error("ticks must be nonnegative")
            result = _serve(worker, tuple(worker.projects), args.ticks, 0.2)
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
        print(json.dumps(result))
    finally:
        worker.engine.dispose()


if __name__ == "__main__":
    main()
