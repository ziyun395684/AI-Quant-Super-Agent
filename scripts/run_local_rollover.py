"""Run a local next-close contract rollover between two daily CSV exports."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.backtest.local_rollover import (
    RolloverRejected,
    render_rollover_markdown,
    rollover_digest,
    simulate_contract_rollover,
)
from poc.data.local_daily import LocalDailyRejected, read_daily_csv


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulate a local next-close rollover between two daily CSV contracts"
    )
    parser.add_argument("--old-csv", type=Path, required=True)
    parser.add_argument("--new-csv", type=Path, required=True)
    parser.add_argument("--decision-day", required=True, help="YYYY-MM-DD")
    parser.add_argument("--units", type=int, default=1)
    parser.add_argument("--fee-per-leg", type=int, default=0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        old_bars = read_daily_csv(args.old_csv)
        new_bars = read_daily_csv(args.new_csv)
    except (LocalDailyRejected, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        result = simulate_contract_rollover(
            old_bars,
            new_bars,
            decision_day=args.decision_day,
            units=args.units,
            fee_per_leg=args.fee_per_leg,
        )
        markdown = render_rollover_markdown(result)
    except RolloverRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.output is not None:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(markdown, encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        print(f"换月证据摘要：{rollover_digest(result)}")
        print(f"已写入：{args.output}")
    else:
        print(markdown, end="")


if __name__ == "__main__":
    main()
