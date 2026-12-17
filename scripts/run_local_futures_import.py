"""List or export local TDX futures daily bars (vipdoc/ds/lday) as read-only CSVs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.data.tdx_futures_daily import (
    TdxFuturesRejected,
    TdxFuturesScanIssue,
    TdxFuturesSeries,
    export_tdx_futures_csv,
    render_tdx_futures_inventory,
    scan_tdx_futures_dir,
)

DEFAULT_SOURCE_DIR = Path(r"D:\tongdaxin\vipdoc\ds\lday")
DEFAULT_OUT_DIR = ROOT / "artifacts" / "tdx-futures"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="List or export local TDX extension-market futures daily .day files"
    )
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--list", action="store_true", help="print an inventory summary")
    parser.add_argument(
        "--export-main", action="store_true", help="export every main-continuous (L9) contract"
    )
    parser.add_argument(
        "--export-all", action="store_true", help="export every supported futures contract"
    )
    parser.add_argument(
        "--contracts",
        action="append",
        default=[],
        help="comma-separated contract codes to export, for example 29#AL9,30#RBL9",
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--verbose", action="store_true", help="list each exported CSV")
    return parser


def _selected_contracts(args: argparse.Namespace) -> list[str]:
    codes: list[str] = []
    for chunk in args.contracts:
        for part in chunk.split(","):
            code = part.strip().removesuffix(".day")
            if code:
                codes.append(code)
    return codes


def _render_export(
    exported: list[tuple[TdxFuturesSeries, Path]],
    out_dir: Path,
    problems: list[TdxFuturesScanIssue],
    *,
    verbose: bool,
) -> str:
    lines = [
        f"已导出 {len(exported)} 个 CSV 到 {out_dir}（合计 {sum(len(s.bars) for s, _ in exported):,} 条）"
    ]
    if verbose:
        for series, path in exported:
            lines.append(
                f"  - {path.name}：{len(series.bars):,} 条，"
                f"{series.bars[0].trading_day.isoformat()} ~ {series.bars[-1].trading_day.isoformat()}"
            )
    else:
        counts: dict[str, int] = {}
        for series, _ in exported:
            counts[series.exchange] = counts.get(series.exchange, 0) + 1
        for exchange in sorted(counts):
            lines.append(f"  - {exchange}：{counts[exchange]} 个")
    if problems:
        lines.append(f"未导出异常文件 {len(problems)} 个：")
        for issue in problems:
            lines.append(f"  - {issue.file_name}：{issue.reason}")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    requested = _selected_contracts(args)
    if sum((args.list, args.export_main, args.export_all, bool(requested))) != 1:
        parser.error(
            "exactly one of --list, --export-main, --export-all or --contracts is required"
        )
    try:
        scan = scan_tdx_futures_dir(args.source_dir)
    except TdxFuturesRejected as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if args.list:
        print(render_tdx_futures_inventory(scan), end="")
        return
    problems: list[TdxFuturesScanIssue] = []
    if args.export_main:
        selected = list(scan.main_continuous)
        problems = list(scan.main_continuous_issues)
    elif args.export_all:
        selected = list(scan.series)
        problems = [issue for issue in scan.issues if issue.kind != "unsupported_market"]
    else:
        by_contract = {item.contract: item for item in scan.series}
        issues_by_name = {issue.file_name: issue for issue in scan.issues}
        selected = []
        missing: list[str] = []
        for contract in requested:
            series = by_contract.get(contract)
            if series is not None:
                selected.append(series)
                continue
            issue = issues_by_name.get(f"{contract}.day")
            if issue is not None:
                problems.append(issue)
            else:
                missing.append(contract)
        if missing:
            print(
                f"错误：未找到合约 {', '.join(missing)}（目录：{args.source_dir}）", file=sys.stderr
            )
            raise SystemExit(2)
        if problems:
            for issue in problems:
                print(f"错误：{issue.file_name} 无法导出：{issue.reason}", file=sys.stderr)
            raise SystemExit(2)
    try:
        exported = [(series, export_tdx_futures_csv(series, args.out_dir)) for series in selected]
    except OSError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(_render_export(exported, args.out_dir, problems, verbose=args.verbose), end="")
    if problems:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
