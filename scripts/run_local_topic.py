"""Register or check a local research topic and optionally update its linked plan."""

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
    build_local_research_plan,
    create_local_research_plan,
    render_local_research_plan,
)
from poc.research.local_research_topic import (
    DEFAULT_METHOD,
    DuplicateResearchHypothesis,
    LocalResearchTopicStore,
    ResearchTopicRejected,
    check_topic_duplicates,
    register_human_topic,
    render_duplicate_check,
    render_research_topics_markdown,
)
from poc.scheduler.task_journal import SyntheticTaskJournal


def _require(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    missing = [
        flag
        for flag, value in (
            ("--topic", args.topic),
            ("--symbol", args.symbol),
            ("--hypothesis", args.hypothesis),
        )
        if value is None
    ]
    if missing:
        parser.error(
            "the following arguments are required unless --list is used: " + ", ".join(missing)
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Register or check a human-specified local research topic"
    )
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--topic", default=None)
    parser.add_argument("--symbol", default=None)
    parser.add_argument("--timeframe", default="1d")
    parser.add_argument("--hypothesis", default=None)
    parser.add_argument("--rationale", default="")
    parser.add_argument("--method", default=DEFAULT_METHOD)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="only run the duplicate check and do not register",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_topics",
        help="list registered research topics without registering",
    )
    parser.add_argument(
        "--plan-database",
        type=Path,
        default=None,
        help="optional M04 task-journal database to create/update the linked plan",
    )
    parser.add_argument("--now", type=int, default=int(time.time()))
    args = parser.parse_args()
    args.database.parent.mkdir(parents=True, exist_ok=True)
    try:
        store = LocalResearchTopicStore(args.database)
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.list_topics:
        print(render_research_topics_markdown(store.list_topics()), end="")
        return
    _require(parser, args)
    if args.check_only:
        try:
            check = check_topic_duplicates(
                store,
                topic=args.topic,
                symbol=args.symbol,
                timeframe=args.timeframe,
                hypothesis=args.hypothesis,
            )
        except ResearchTopicRejected as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        print(render_duplicate_check(check))
        return
    try:
        record, created = register_human_topic(
            store,
            topic=args.topic,
            symbol=args.symbol,
            timeframe=args.timeframe,
            hypothesis=args.hypothesis,
            rationale=args.rationale,
            method=args.method,
        )
    except DuplicateResearchHypothesis as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    except ResearchTopicRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    title = "已登记研究课题" if created else "已存在相同研究课题"
    print(f"{title}：{record.hypothesis_id}")
    print(
        f"课题：{record.topic}；标的：{record.symbol}；周期：{record.timeframe}；"
        f"方法：{record.method}"
    )
    if args.plan_database is not None:
        if type(args.now) is not int or args.now < 0:
            print("错误：invalid --now", file=sys.stderr)
            raise SystemExit(2)
        args.plan_database.parent.mkdir(parents=True, exist_ok=True)
        journal = SyntheticTaskJournal(create_engine(f"sqlite+pysqlite:///{args.plan_database}"))
        journal.initialize()
        plan = build_local_research_plan(record.topic)
        tasks = create_local_research_plan(journal, record.topic, now=args.now)
        print(render_local_research_plan(plan))
        print(f"任务数：{len(tasks)}")


if __name__ == "__main__":
    main()
