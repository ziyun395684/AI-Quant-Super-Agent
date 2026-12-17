"""Run one local daily-bar experiment from a CSV and write its review report."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from poc.backtest.local_cost_stress import (
    cost_stress_digest,
    render_cost_stress_markdown,
    run_local_cost_stress,
)
from poc.backtest.local_daily_analysis import (
    bootstrap_digest,
    parameter_search_digest,
    render_bootstrap_markdown,
    render_parameter_search_markdown,
    run_local_bootstrap,
    run_local_parameter_search,
)
from poc.backtest.local_daily_robustness import (
    render_local_robustness_markdown,
    robustness_digest,
    run_local_robustness,
)
from poc.backtest.local_daily_walk_forward import (
    render_walk_forward_markdown,
    run_walk_forward,
    walk_forward_digest,
)
from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.data.local_daily import SHANGHAI, evaluate_local_daily
from poc.replay.local_backtest_replay_comparison import (
    compare_local_backtest_replay,
    comparison_digest,
    render_comparison_markdown,
)
from poc.replay.local_replay_evaluation import (
    build_replay_evaluation,
    render_replay_evaluation_markdown,
    replay_evaluation_digest,
)
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.local_research_report import (
    render_local_failure_archive_report,
    render_local_research_comparison,
    render_local_research_report,
)
from poc.research.local_result_analysis import (
    analyze_local_results,
    render_local_result_analysis_markdown,
    result_analysis_digest,
)
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_CONFIG,
    EvaluationConfigError,
    config_digest,
    load_evaluation_config,
    render_provisional_defaults_markdown,
)
from poc.research.synthetic_experiment_register import OutcomeKind


def _moment(value: str | None) -> datetime | None:
    if value is None:
        return None
    if len(value) == 10:
        date = datetime.strptime(value, "%Y-%m-%d")
        return datetime(date.year, date.month, date.day, 15, 0, tzinfo=SHANGHAI)
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=SHANGHAI)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a local daily-bar experiment and write a report"
    )
    parser.add_argument("--csv", type=Path, default=None, help="Tencent daily CSV export")
    parser.add_argument("--database", type=Path, default=ROOT / "artifacts" / "research.sqlite3")
    parser.add_argument("--protocol-id", default="SYNTH-LOCAL-RESEARCH")
    parser.add_argument("--attempt-id", default="SYNTH-LOCAL-ATTEMPT-1")
    parser.add_argument("--initial-cash", type=int, default=100000)
    parser.add_argument("--threshold-ticks", type=int, default=1)
    parser.add_argument("--fee-per-change", type=int, default=5)
    parser.add_argument("--start", default=None, help="YYYY-MM-DD or ISO datetime")
    parser.add_argument("--end", default=None, help="YYYY-MM-DD or ISO datetime")
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument(
        "--compare",
        default=None,
        help="comma separated protocol ids to compare without running an experiment",
    )
    parser.add_argument(
        "--failures",
        nargs="?",
        const="",
        default=None,
        help="write the local failure archive report for all protocols or a comma separated list",
    )
    parser.add_argument(
        "--analyze",
        default=None,
        help="comma separated protocol ids to analyze deterministically without running an experiment",
    )
    parser.add_argument(
        "--analysis",
        action="store_true",
        help="append the deterministic research result analysis section",
    )
    parser.add_argument(
        "--robustness",
        action="store_true",
        help="append the local threshold-sensitivity and fee-stress section",
    )
    parser.add_argument(
        "--cost-stress",
        action="store_true",
        help="append the local transaction-cost stress section",
    )
    parser.add_argument(
        "--cost-multipliers",
        default="0,1,2,3,5,10",
        help="comma separated nonnegative integer fee multipliers for --cost-stress",
    )
    parser.add_argument(
        "--walk-forward",
        action="store_true",
        help="append the local walk-forward out-of-sample section",
    )
    parser.add_argument(
        "--parameter-search",
        action="store_true",
        help="append the local threshold parameter-search section",
    )
    parser.add_argument(
        "--bootstrap",
        action="store_true",
        help="append the local daily-return bootstrap section",
    )
    parser.add_argument(
        "--backtest-replay",
        action="store_true",
        help="append the local backtest vs simulated-replay comparison section",
    )
    parser.add_argument(
        "--replay-database",
        type=Path,
        default=None,
        help="separate SQLite file for the M09 replay account (default: <database>.replay)",
    )
    parser.add_argument("--replay-run-id", default="SYNTH-LOCAL-REPLAY")
    parser.add_argument("--replay-account-id", default="SYNTH-LOCAL-ACCOUNT")
    parser.add_argument(
        "--replay-evaluation",
        action="store_true",
        help="append the automatic simulated-replay evaluation report",
    )
    parser.add_argument(
        "--replay-max-drawdown-pct",
        default=None,
        help="observed max drawdown percent (0..100) for the provisional SIM-011 gates",
    )
    parser.add_argument("--bootstrap-seed", type=int, default=0)
    parser.add_argument("--bootstrap-samples", type=int, default=200)
    parser.add_argument("--train-days", type=int, default=60)
    parser.add_argument("--test-days", type=int, default=20)
    parser.add_argument(
        "--thresholds",
        default="1,5,20",
        help="comma separated positive integer thresholds in ticks",
    )
    parser.add_argument(
        "--eval-config",
        type=Path,
        default=None,
        help="JSON config for TBD-006/007/009/016 defaults (missing sections use builtin defaults)",
    )
    parser.add_argument(
        "--quality",
        action="store_true",
        help="append the local data-quality section using the effective evaluation config",
    )
    args = parser.parse_args()
    try:
        eval_config = (
            load_evaluation_config(args.eval_config)
            if args.eval_config is not None
            else DEFAULT_CONFIG
        )
    except EvaluationConfigError as exc:
        print(f"评价配置错误：{exc}", file=sys.stderr)
        sys.exit(2)
    if args.failures is not None:
        ids = None
        if args.failures.strip():
            ids = [part.strip() for part in args.failures.split(",") if part.strip()]
            if not ids:
                parser.error("--failures requires at least one protocol id")
        try:
            failures = render_local_failure_archive_report(args.database, ids)
        except (KeyError, ValueError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            sys.exit(2)
        target = args.report or ROOT / "artifacts" / "reports" / "failures.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(failures, encoding="utf-8")
        print(f"失败归档报告：{target}")
        return
    if args.compare is not None:
        ids = [part.strip() for part in args.compare.split(",") if part.strip()]
        if not ids:
            parser.error("--compare requires at least one protocol id")
        try:
            comparison = render_local_research_comparison(args.database, ids)
        except (KeyError, ValueError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            sys.exit(2)
        target = args.report or ROOT / "artifacts" / "reports" / "comparison.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(comparison, encoding="utf-8")
        print(f"对比报告：{target}")
        return
    if args.analyze is not None:
        ids = [part.strip() for part in args.analyze.split(",") if part.strip()]
        if not ids:
            parser.error("--analyze requires at least one protocol id")
        try:
            analysis = analyze_local_results(args.database, ids, config=eval_config)
        except (KeyError, ValueError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            sys.exit(2)
        target = args.report or ROOT / "artifacts" / "reports" / "analysis.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_local_result_analysis_markdown(analysis), encoding="utf-8")
        print(f"分析证据摘要：{result_analysis_digest(analysis)}")
        print(f"结果分析报告：{target}")
        return
    if args.csv is None:
        parser.error("--csv is required unless --compare/--failures/--analyze is used")
    quality_report = None
    if args.quality:
        try:
            quality_report = evaluate_local_daily(
                args.csv,
                as_of=_moment(args.end) or datetime.now(SHANGHAI),
                weights=eval_config.weights,
                admission_threshold=eval_config.data_quality.admission_candidate,
                exploratory_threshold=eval_config.data_quality.exploratory,
            )
        except (OSError, ValueError) as exc:
            print(f"质量评价错误：{exc}", file=sys.stderr)
            sys.exit(2)
    if args.walk_forward or args.parameter_search:
        try:
            thresholds = tuple(int(part) for part in args.thresholds.split(",") if part.strip())
        except ValueError as exc:
            parser.error(f"invalid --thresholds: {exc}")
        if not thresholds or any(value <= 0 for value in thresholds):
            parser.error("--thresholds requires positive integers")
    if args.cost_stress:
        raw_multipliers = [
            part.strip() for part in args.cost_multipliers.split(",") if part.strip()
        ]
        try:
            cost_multipliers = tuple(int(part) for part in raw_multipliers)
        except ValueError as exc:
            parser.error(f"invalid --cost-multipliers: {exc}")
        if not cost_multipliers or any(value < 0 for value in cost_multipliers):
            parser.error("--cost-multipliers requires nonnegative integers")
    else:
        cost_multipliers = ()

    args.database.parent.mkdir(parents=True, exist_ok=True)
    config = FixedThreshold(args.initial_cash, args.threshold_ticks, args.fee_per_change)
    outcome, digest = run_registered_local_experiment(
        args.csv,
        register_path=args.database,
        protocol_id=args.protocol_id,
        attempt_id=args.attempt_id,
        config=config,
        start=_moment(args.start),
        end=_moment(args.end),
    )
    report = render_local_research_report(args.database, args.protocol_id)
    report = f"{report}\n{render_provisional_defaults_markdown(eval_config)}"
    if quality_report is not None:
        report = (
            f"{report}\n## 本地数据质量评价（生效配置）\n\n"
            f"- 批次：{quality_report.batch_id}\n"
            f"- 得分：{quality_report.score}\n"
            f"- 处置：{quality_report.disposition}\n"
            f"- 硬否决：{', '.join(quality_report.hard_vetoes) or '无'}\n"
        )
    robustness = None
    if args.robustness:
        robustness = run_local_robustness(
            args.csv,
            store_path=args.database,
            config=config,
            start=_moment(args.start),
            end=_moment(args.end),
        )
        report = f"{report}\n{render_local_robustness_markdown(robustness)}"
    cost_stress = None
    if args.cost_stress:
        cost_stress = run_local_cost_stress(
            args.csv,
            store_path=args.database,
            config=config,
            multipliers=cost_multipliers,
            start=_moment(args.start),
            end=_moment(args.end),
        )
        report = f"{report}\n{render_cost_stress_markdown(cost_stress)}"
    walk_forward = None
    if args.walk_forward:
        walk_forward = run_walk_forward(
            args.csv,
            store_path=args.database,
            config=config,
            train_days=args.train_days,
            test_days=args.test_days,
            thresholds=thresholds,
        )
        report = f"{report}\n{render_walk_forward_markdown(walk_forward)}"
    parameter_search = None
    if args.parameter_search:
        parameter_search = run_local_parameter_search(
            args.csv,
            store_path=args.database,
            config=config,
            thresholds=thresholds,
            start=_moment(args.start),
            end=_moment(args.end),
        )
        report = f"{report}\n{render_parameter_search_markdown(parameter_search)}"
    bootstrap = None
    if args.bootstrap:
        bootstrap = run_local_bootstrap(
            args.csv,
            store_path=args.database,
            config=config,
            seed=args.bootstrap_seed,
            samples=args.bootstrap_samples,
            start=_moment(args.start),
            end=_moment(args.end),
        )
        report = f"{report}\n{render_bootstrap_markdown(bootstrap)}"
    comparison = None
    if args.backtest_replay:
        replay_database = args.replay_database or args.database.with_suffix(".replay.sqlite3")
        replay_database.parent.mkdir(parents=True, exist_ok=True)
        comparison = compare_local_backtest_replay(
            args.csv,
            database=replay_database,
            config=config,
            run_id=args.replay_run_id,
            account_id=args.replay_account_id,
            threshold_ticks=args.threshold_ticks,
            initial_cash=args.initial_cash,
            protocol_id=args.protocol_id,
            start=_moment(args.start),
            end=_moment(args.end),
        )
        report = f"{report}\n{render_comparison_markdown(comparison)}"
    replay_evaluation = None
    if args.replay_evaluation:
        replay_evaluation_database = args.replay_database or args.database.with_suffix(
            ".replay.sqlite3"
        )
        try:
            replay_evaluation = build_replay_evaluation(
                replay_evaluation_database,
                args.replay_account_id,
                csv_path=args.csv,
                observed_max_drawdown_pct=args.replay_max_drawdown_pct,
                config=eval_config,
            )
        except (OSError, ValueError) as exc:
            print(f"模拟盘评价错误：{exc}", file=sys.stderr)
            sys.exit(2)
        report = (
            f"{report}\n{render_replay_evaluation_markdown(replay_evaluation, config=eval_config)}"
        )
    analysis = None
    if args.analysis:
        try:
            analysis = analyze_local_results(args.database, [args.protocol_id], config=eval_config)
        except (KeyError, ValueError) as exc:
            print(f"分析错误：{exc}", file=sys.stderr)
            sys.exit(2)
        report = f"{report}\n{render_local_result_analysis_markdown(analysis)}"
    report_path = args.report or ROOT / "artifacts" / "reports" / f"{args.protocol_id}.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    status = f"结果：{outcome.kind}"
    if outcome.kind is not OutcomeKind.COMPLETED:
        status += f"（{outcome.detail}）"
    print(status)
    print(f"结果证据摘要：{digest}")
    print(f"生效评价配置摘要：{config_digest(eval_config)}（来源：{eval_config.source}）")
    if quality_report is not None:
        print(f"质量评价：{quality_report.disposition} / {quality_report.score}")
    if robustness is not None:
        print(f"稳健性证据摘要：{robustness_digest(robustness)}")
    if cost_stress is not None:
        print(f"成本压力证据摘要：{cost_stress_digest(cost_stress)}")
    if walk_forward is not None:
        print(f"样本外证据摘要：{walk_forward_digest(walk_forward)}")
    if parameter_search is not None:
        print(f"参数搜索证据摘要：{parameter_search_digest(parameter_search)}")
    if bootstrap is not None:
        print(f"重采样证据摘要：{bootstrap_digest(bootstrap)}")
    if comparison is not None:
        print(f"对比证据摘要：{comparison_digest(comparison)}")
    if replay_evaluation is not None:
        print(f"模拟盘评价：{replay_evaluation.verdict}")
        print(f"模拟盘评价摘要：{replay_evaluation_digest(replay_evaluation)}")
    if analysis is not None:
        print(f"分析证据摘要：{result_analysis_digest(analysis)}")
    print(f"报告：{report_path}")


if __name__ == "__main__":
    main()
