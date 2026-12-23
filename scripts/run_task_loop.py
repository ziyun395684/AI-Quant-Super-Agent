"""Run the local synthetic chat loop or an isolated offline stock Mission worker."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.chat.public_chat import PublicChat
from poc.chat.task_execution import LocalTaskRunner
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.worker_loop import LocalTaskLoop, LocalTaskLoopRejected, WorkerRejected
from poc.security.control import OperationBlocked


def _serve(worker, ids, ticks: int, interval: float) -> dict:
    """Use the same worker session for every check. Never re-register or auto-resume."""
    count = executed = 0
    try:
        while not ticks or count < ticks:
            try:
                result = worker.tick()
            except (OperationBlocked, WorkerRejected):
                # A stop can invalidate an in-progress dispatch. Propagate other failures.
                if not all(worker.status(mid)["state"] == "STOPPED" for mid in ids):
                    raise
                break
            count += 1
            executed += int(result["executed"])
            if not ticks and count == 1:
                print(json.dumps({"ticks": count, "first": result}), flush=True)
            if all(
                worker.status(mid)["state"] in ("STOPPED", "COMPLETED", "FAILED") for mid in ids
            ):
                break
            if not ticks or count < ticks:
                time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        worker.release()
    return {"ticks": count, "executed": executed}


def _mission_main() -> None:
    from poc.scheduler.worker_loop import MissionWorker, WorkerPolicy
    from scripts.mission_worker_host import prepare, stop_workspace

    parser = argparse.ArgumentParser(
        description="Private LAB_OFFLINE synthetic stock Mission workspace (MOCK only)",
        allow_abbrev=False,
    )
    parser.add_argument("--mission-workspace", type=Path, required=True)
    parser.add_argument(
        "--mission-action",
        choices=("init", "serve", "signal", "status", "stop", "resume"),
        required=True,
    )
    parser.add_argument("--mission-id", choices=("alpha", "beta"))
    parser.add_argument("--projects", type=int, choices=(1, 2))
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--wall-seconds", type=int)
    parser.add_argument("--version", type=int, help="authorized synthetic data window, from 1")
    parser.add_argument("--ticks", type=int, help="serve checks, 0 until stopped (default 1)")
    parser.add_argument("--interval-seconds", type=float)
    args = parser.parse_args()
    action = args.mission_action
    init = {
        name: value
        for name, value in vars(args).items()
        if name in ("projects", "rounds", "wall_seconds") and value is not None
    }
    if init and action != "init":
        parser.error("only init accepts project configuration")
    if action in ("signal", "resume") and not args.mission_id:
        parser.error("--mission-id is required")
    if action in ("init", "serve") and args.mission_id:
        parser.error("init and serve apply to the workspace")
    if (action == "signal") != (args.version is not None):
        parser.error("--version is required only for signal")
    if action != "serve" and (args.ticks is not None or args.interval_seconds is not None):
        parser.error("only serve accepts loop settings")
    ticks = 1 if args.ticks is None else args.ticks
    interval = 0.5 if args.interval_seconds is None else args.interval_seconds
    if ticks < 0 or not math.isfinite(interval) or interval <= 0:
        parser.error("expected non-negative ticks and a positive finite interval")

    entries = None
    try:
        report = {}
        if action == "stop" and not args.mission_id:
            report["control"] = stop_workspace(args.mission_workspace)
        service, entries = prepare(args.mission_workspace, initialize=action == "init", **init)
        ids = [spec.mission_id for spec, _ in entries]
        if args.mission_id:
            if args.mission_id not in ids:
                parser.error("unknown project")
            ids = [args.mission_id]
        worker = MissionWorker(service, entries)
        if action == "init":
            now = int(time.time())
            for index, (spec, _) in enumerate(entries):
                policy = WorkerPolicy(
                    approved_until=now + spec.limits.wall_seconds, priority=4 if index == 0 else 6
                )
                worker.register(spec.mission_id, policy)
        elif action == "signal":
            worker.signal(args.mission_id, args.version)
        elif action == "serve":
            report = _serve(worker, ids, ticks, interval)
        elif action == "stop":
            for mid in ids:
                worker.stop(mid)
        elif action == "resume":
            worker.resume(args.mission_id)
        report["projects"] = {mid: worker.status(mid) for mid in ids}
        print(json.dumps(report, allow_nan=False))
    except (ValueError, PermissionError):
        parser.error("offline Mission command rejected")
    except (OSError, RuntimeError, sqlite3.Error, SQLAlchemyError):
        parser.exit(3, "offline Mission workspace unavailable\n")
    finally:
        if entries:
            entries[0][1].journal.engine.dispose()


def main() -> None:
    if any(
        arg.partition("=")[0] in ("--mission-workspace", "--mission-action") for arg in sys.argv
    ):
        _mission_main()
        return
    parser = argparse.ArgumentParser(
        description="Run the local AQS periodic task loop",
        epilog="For offline stock missions, use --mission-action init --help.",
    )
    parser.add_argument(
        "--chat-database",
        type=Path,
        default=ROOT / "artifacts" / "public-chat.sqlite3",
    )
    parser.add_argument(
        "--tasks-database",
        type=Path,
        default=ROOT / "artifacts" / "tasks.sqlite3",
    )
    parser.add_argument(
        "--worker-work-type",
        choices=[item.value for item in WorkType],
        default=WorkType.BACKTEST.value,
    )
    parser.add_argument("--interval-seconds", type=float, default=5.0)
    parser.add_argument("--max-tasks", type=int, default=5)
    parser.add_argument("--max-expiries", type=int, default=2)
    parser.add_argument(
        "--ticks",
        type=int,
        default=1,
        help="number of ticks to run; 0 runs until interrupted",
    )
    parser.add_argument(
        "--simulate-failure",
        action="append",
        default=[],
        metavar="TASK_ID",
        help="task id whose local synthetic execution fails (repeatable)",
    )
    args = parser.parse_args()
    if args.ticks < 0:
        parser.error("--ticks must be non-negative")

    args.chat_database.parent.mkdir(parents=True, exist_ok=True)
    args.tasks_database.parent.mkdir(parents=True, exist_ok=True)
    chat = PublicChat(args.chat_database)
    chat.join_human("HUMAN-LOCAL", "本地用户")
    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{args.tasks_database}"))
    journal.initialize()
    failures = frozenset(args.simulate_failure)
    if any(not task_id for task_id in failures):
        parser.error("--simulate-failure requires non-empty task ids")
    runner = LocalTaskRunner(
        journal,
        chat,
        work_type=WorkType(args.worker_work_type),
        simulated_failures=failures,
    )
    try:
        loop = LocalTaskLoop(
            runner,
            interval_seconds=args.interval_seconds,
            max_tasks=args.max_tasks,
            max_expiries=args.max_expiries,
        )
    except LocalTaskLoopRejected as exc:
        parser.error(str(exc))

    if args.ticks > 0:
        loop.run_ticks(args.ticks)
        print(json.dumps(loop.status().as_dict(), ensure_ascii=False))
        return

    loop.start()
    try:
        while loop.running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        loop.stop()
    print(json.dumps(loop.status().as_dict(), ensure_ascii=False))


if __name__ == "__main__":
    main()
