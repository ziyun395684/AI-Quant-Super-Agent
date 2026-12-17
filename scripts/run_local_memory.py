"""Record local experiment results into memory or search visible local memories."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.memory.local_research_memory import (
    record_local_experiment_memories,
    search_local_memories,
)
from poc.memory.synthetic_store import MemoryType


def _utc_moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local experiment memory bridge and search")
    commands = parser.add_subparsers(dest="command", required=True)
    remember = commands.add_parser("remember", help="store local experiment attempts as memories")
    remember.add_argument("--register", type=Path, required=True)
    remember.add_argument("--protocol-id", required=True)
    remember.add_argument("--database", type=Path, required=True)
    remember.add_argument("--no-verify", action="store_true")
    search = commands.add_parser("search", help="search visible validated memories by keyword")
    search.add_argument("--database", type=Path, required=True)
    search.add_argument("--query", required=True)
    search.add_argument("--actor", default="A00")
    search.add_argument("--as-of", default=None, help="ISO datetime; default now (UTC)")
    search.add_argument("--type", choices=[item.value for item in MemoryType], default=None)
    search.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    try:
        if args.command == "remember":
            records = record_local_experiment_memories(
                args.register, args.database, args.protocol_id, verify=not args.no_verify
            )
            for record in records:
                print(f"记忆：{record.memory_id}（{record.memory_type}，{record.status}）")
                print(record.content)
            print(f"记忆记录数：{len(records)}")
            return
        results = search_local_memories(
            args.database,
            query=args.query,
            actor=args.actor,
            as_of=_utc_moment(args.as_of) if args.as_of else None,
            memory_type=MemoryType(args.type) if args.type else None,
            limit=args.limit,
        )
    except (KeyError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(2)
        return
    if not results:
        print("无匹配记忆。")
        return
    for record in results:
        print(f"- {record.memory_id} [{record.memory_type}] {record.created_at.isoformat()}")
        print(f"  {record.content}")


if __name__ == "__main__":
    main()
