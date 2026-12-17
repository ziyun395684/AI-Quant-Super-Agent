"""Incrementally ingest a local daily CSV export into frozen PIT snapshots."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.data.local_daily import SHANGHAI
from poc.data.local_incremental import (
    IncrementalIngestRejected,
    ingest_local_daily_incremental,
    render_incremental_result,
)


def _moment(value: str) -> datetime:
    text = value.strip()
    if len(text) == 10:
        date = datetime.strptime(text, "%Y-%m-%d").date()
        return datetime(date.year, date.month, date.day, 15, 0, tzinfo=SHANGHAI)
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=SHANGHAI)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Incrementally ingest a local daily CSV into frozen PIT snapshots"
    )
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--source-id", default="TENCENT_DAILY_CSV")
    parser.add_argument("--as-of", required=True, help="YYYY-MM-DD or ISO datetime")
    args = parser.parse_args()
    try:
        as_of = _moment(args.as_of)
    except ValueError as exc:
        print(f"错误：invalid --as-of: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        result = ingest_local_daily_incremental(
            args.csv,
            database_path=args.database,
            as_of=as_of,
            source_id=args.source_id,
        )
    except IncrementalIngestRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(render_incremental_result(result), end="")


if __name__ == "__main__":
    main()
