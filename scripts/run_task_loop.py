"""Run the local periodic synthetic worker loop (M04/M14 local slice)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.chat.public_chat import PublicChat
from poc.chat.task_execution import LocalTaskRunner
from poc.scheduler.agent_roster import WorkType
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.worker_loop import LocalTaskLoop, LocalTaskLoopRejected


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local AQS periodic task loop")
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
