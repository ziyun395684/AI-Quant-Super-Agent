"""Design a local strategy logic, generate code, self-test/repair, and optionally register."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.research.local_strategy_forge import (
    MODES,
    ForgeRejected,
    forge_strategy,
    register_forged_strategy,
    render_forge_markdown,
)
from poc.research.local_strategy_registry import StrategyRegistryRejected


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Forge a deterministic local strategy, self-test it and optionally register"
    )
    parser.add_argument("--mode", choices=MODES, default="breakout")
    parser.add_argument("--threshold-ticks", type=int, default=20)
    parser.add_argument("--fee-per-change", type=int, default=5)
    parser.add_argument("--initial-cash", type=int, default=100000)
    parser.add_argument("--max-drawdown-pct", type=int, default=20)
    parser.add_argument("--candidate-code-file", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--database", type=Path, default=None)
    parser.add_argument("--strategy-id", default=None)
    parser.add_argument("--message", default="")
    args = parser.parse_args()
    if (args.database is None) != (args.strategy_id is None):
        parser.error("--database and --strategy-id must be provided together")
    candidate = None
    if args.candidate_code_file is not None:
        try:
            candidate = args.candidate_code_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"错误：cannot read --candidate-code-file: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
    try:
        forged = forge_strategy(
            mode=args.mode,
            threshold_ticks=args.threshold_ticks,
            fee_per_change=args.fee_per_change,
            initial_cash=args.initial_cash,
            max_drawdown_pct=args.max_drawdown_pct,
            candidate_code=candidate,
        )
    except ForgeRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    passed = sum(1 for test in forged.tests if test.passed)
    print(f"已设计策略逻辑：{forged.logic.mode}（阈值 {forged.logic.threshold_ticks} 跳）")
    print(f"自检结果：{passed}/{len(forged.tests)} {'通过' if forged.passed else '未通过'}")
    print(f"修复记录：{'；'.join(forged.repairs) if forged.repairs else '无'}")
    print(f"代码摘要：{forged.code_digest}")
    report = render_forge_markdown(forged)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
        print(f"报告：{args.report}")
    if not forged.passed:
        for test in forged.tests:
            if not test.passed:
                print(f"未通过自检：{test.name} - {test.detail}", file=sys.stderr)
        raise SystemExit(2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(forged.code, encoding="utf-8")
        print(f"代码文件：{args.output}")
    if args.database is not None and args.strategy_id is not None:
        try:
            record, created = register_forged_strategy(
                args.database,
                args.strategy_id,
                forged,
                message=args.message,
            )
        except (ForgeRejected, StrategyRegistryRejected, OSError, ValueError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        prefix = "已登记策略版本" if created else "已存在相同策略版本"
        print(f"{prefix}：{record.strategy_id} v{record.version}")


if __name__ == "__main__":
    main()
