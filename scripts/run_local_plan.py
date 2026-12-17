"""Generate a linked local research plan in the synthetic M04 task journal."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine

from poc.research.local_research_plan import (
    ResearchPlanRejected,
    build_local_research_plan,
    create_local_research_plan,
    prior_research_memories,
    render_local_research_plan,
    render_prior_research,
)
from poc.scheduler.task_journal import SyntheticTaskJournal
from poc.scheduler.task_state import Priority, TransitionDenied


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a local linked research plan")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--topic", required=True)
    parser.add_argument("--now", type=int, default=int(time.time()))
    parser.add_argument("--priority", type=int, default=int(Priority.ACTIVE_RESEARCH))
    parser.add_argument("--max-attempts", type=int, default=1)
    parser.add_argument("--lease-duration", type=int, default=300)
    parser.add_argument("--retry-delay", type=int, default=30)
    parser.add_argument("--depends-on", default="", help="comma-separated existing task ids")
    parser.add_argument("--memory-database", type=Path, default=None)
    args = parser.parse_args()
    try:
        priority = Priority(args.priority)
    except ValueError as exc:
        parser.error(f"invalid --priority: {exc}")
    depends_on = tuple(part.strip() for part in args.depends_on.split(",") if part.strip())
    args.database.parent.mkdir(parents=True, exist_ok=True)
    journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{args.database}"))
    journal.initialize()
    try:
        plan = build_local_research_plan(args.topic)
        prior = (
            prior_research_memories(args.memory_database, args.topic)
            if args.memory_database is not None
            else ()
        )
        tasks = create_local_research_plan(
            journal,
            args.topic,
            now=args.now,
            priority=priority,
            max_attempts=args.max_attempts,
            lease_duration=args.lease_duration,
            retry_delay=args.retry_delay,
            depends_on=depends_on,
        )
    except (ResearchPlanRejected, TransitionDenied) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.memory_database is not None:
        print(render_prior_research(prior))
    print(render_local_research_plan(plan))
    print(f"任务数：{len(tasks)}")


if __name__ == "__main__":
    main()
