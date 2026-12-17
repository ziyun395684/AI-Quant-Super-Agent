"""Run the local research loop end to end and emit a verifiable runbook report.

Local-only orchestration: preflight -> full research chain -> comparison ->
failure archive -> artifact verification. No network, no commit, no real orders.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESEARCH_SCRIPT = ROOT / "scripts" / "run_local_research.py"
DEFAULT_OUT_DIR = ROOT / "artifacts" / "runbook"
BOUNDARY = (
    "本 runbook 仅覆盖本地合成与本地日线研究链路；不接真实订单、真实资金或真实费用，"
    "不构成 Mxx-V / AT01–13 正式验收，也不替代多 Agent 协作与控制台长驻服务的手工启动。"
)


@dataclass(frozen=True)
class RunbookStep:
    name: str
    purpose: str
    argv: tuple[str, ...]
    outputs: tuple[Path, ...]


@dataclass(frozen=True)
class StepResult:
    name: str
    command: str
    returncode: int
    executed: bool
    outputs_ok: bool
    missing: tuple[str, ...]
    stdout_tail: str


class RunbookError(ValueError):
    """Raised when the runbook cannot be started from the given inputs."""


def _cmd(*args: str) -> tuple[str, ...]:
    return (sys.executable, "-X", "utf8", str(RESEARCH_SCRIPT), *args)


def _quote(value: str) -> str:
    return f'"{value}"' if not value or any(ch.isspace() for ch in value) else value


def display_command(step: RunbookStep) -> str:
    """Render a copyable command rooted at the workspace, using a generic python."""
    parts = [
        part.replace(str(ROOT), "").lstrip("\\/").replace("\\", "/")
        if part.startswith(str(ROOT))
        else part
        for part in step.argv
    ]
    parts[0] = "python"
    return " ".join(_quote(part) for part in parts)


def build_steps(
    csv: Path,
    out_dir: Path,
    *,
    protocol_id: str = "SYNTH-RUNBOOK",
    attempt_id: str = "SYNTH-RUNBOOK-ATTEMPT-1",
    eval_config: Path | None = None,
    bootstrap_samples: int = 20,
    train_days: int = 2,
    test_days: int = 2,
    thresholds: str = "1,5,20",
) -> tuple[RunbookStep, ...]:
    """Build the exact, ordered command list of the local research runbook."""
    if bootstrap_samples <= 0 or train_days <= 0 or test_days <= 0:
        raise RunbookError("bootstrap samples and walk-forward windows must be positive")
    if not protocol_id or not attempt_id:
        raise RunbookError("protocol and attempt ids required")
    database = out_dir / "research.sqlite3"
    research_report = out_dir / "research-report.md"
    comparison_report = out_dir / "comparison.md"
    failures_report = out_dir / "failures.md"
    analysis_report = out_dir / "analysis.md"
    research_args = [
        "--csv",
        str(csv),
        "--database",
        str(database),
        "--protocol-id",
        protocol_id,
        "--attempt-id",
        attempt_id,
        "--report",
        str(research_report),
        "--quality",
        "--robustness",
        "--walk-forward",
        "--parameter-search",
        "--bootstrap",
        "--backtest-replay",
        "--replay-evaluation",
        "--analysis",
        "--replay-database",
        str(out_dir / "replay.sqlite3"),
        "--bootstrap-samples",
        str(bootstrap_samples),
        "--train-days",
        str(train_days),
        "--test-days",
        str(test_days),
        "--thresholds",
        thresholds,
    ]
    if eval_config is not None:
        research_args.extend(["--eval-config", str(eval_config)])
    analysis_args = [
        "--database",
        str(database),
        "--analyze",
        protocol_id,
        "--report",
        str(analysis_report),
    ]
    if eval_config is not None:
        analysis_args.extend(["--eval-config", str(eval_config)])
    return (
        RunbookStep(
            "research",
            "数据质量评价 + 实验登记/回测 + 稳健性 + walk-forward + 参数搜索 + 重采样 + 回测回放对比 + 模拟盘自动评价 + 结果自动分析 + 主报告",
            _cmd(*research_args),
            (database, research_report),
        ),
        RunbookStep(
            "comparison",
            "按登记库只读生成协议横向对比报告",
            _cmd(
                "--database",
                str(database),
                "--compare",
                protocol_id,
                "--report",
                str(comparison_report),
            ),
            (comparison_report,),
        ),
        RunbookStep(
            "failure-archive",
            "按登记库只读生成失败/取消尝试归档报告",
            _cmd(
                "--database",
                str(database),
                "--failures",
                "",
                "--report",
                str(failures_report),
            ),
            (failures_report,),
        ),
        RunbookStep(
            "result-analysis",
            "按登记库与生效评价配置只读生成研究结果自动分析报告",
            _cmd(*analysis_args),
            (analysis_report,),
        ),
    )


def preflight(csv: Path, eval_config: Path | None, out_dir: Path) -> None:
    """Fail early with a clear reason instead of producing partial artifacts."""
    if not csv.is_file():
        raise RunbookError(f"CSV not found: {csv}")
    if csv.stat().st_size == 0:
        raise RunbookError(f"CSV is empty: {csv}")
    if eval_config is not None and not eval_config.is_file():
        raise RunbookError(f"evaluation config not found: {eval_config}")
    if out_dir.exists() and not out_dir.is_dir():
        raise RunbookError(f"output path is not a directory: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)


def _missing(step: RunbookStep) -> tuple[str, ...]:
    return tuple(
        str(path) for path in step.outputs if not path.is_file() or path.stat().st_size == 0
    )


def execute_step(step: RunbookStep) -> StepResult:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        list(step.argv),
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    missing = _missing(step)
    tail = "\n".join(completed.stdout.strip().splitlines()[-3:])
    if completed.returncode != 0 and completed.stderr.strip():
        tail = f"{tail}\n{completed.stderr.strip().splitlines()[-1]}".strip()
    return StepResult(
        name=step.name,
        command=display_command(step),
        returncode=completed.returncode,
        executed=True,
        outputs_ok=not missing and completed.returncode == 0,
        missing=missing,
        stdout_tail=tail,
    )


def verify_step(step: RunbookStep) -> StepResult:
    missing = _missing(step)
    return StepResult(
        name=step.name,
        command=display_command(step),
        returncode=0,
        executed=False,
        outputs_ok=not missing,
        missing=missing,
        stdout_tail="",
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.is_file() else "missing"


def runbook_digest(steps: tuple[RunbookStep, ...], results: tuple[StepResult, ...]) -> str:
    """Deterministic evidence digest over commands, outcomes and artifact bytes."""
    lines = []
    for step, result in zip(steps, results):
        lines.append(
            f"{step.name}|{result.command}|{result.returncode}|{int(result.executed)}|"
            f"{int(result.outputs_ok)}|" + ",".join(_sha(path) for path in step.outputs)
        )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def render_runbook_report(
    steps: tuple[RunbookStep, ...],
    results: tuple[StepResult, ...],
    *,
    csv: Path,
    out_dir: Path,
    digest: str,
    mode: str,
) -> str:
    lines = [
        "# 本地研究端到端运行清单（runbook）",
        "",
        f"- 生成方式：`scripts/run_local_runbook.py`（模式：{mode}；纯本地，不联网、不提交）",
        f"- 输入 CSV：`{csv}`",
        f"- 产物目录：`{out_dir}`",
        f"- 运行清单摘要：`{digest}`",
        "",
        "## 步骤结果",
        "",
        "| 步骤 | 目的 | 退出码 | 产物核验 | 摘要 |",
        "| --- | --- | ---: | --- | --- |",
    ]
    for step, result in zip(steps, results):
        verdict = "通过" if result.outputs_ok else "失败"
        lines.append(
            f"| `{step.name}` | {step.purpose} | {result.returncode} | {verdict} | "
            f"{result.stdout_tail.splitlines()[0] if result.stdout_tail else '—'} |"
        )
        if result.missing:
            lines.append(f"| ↳ 缺失产物 | {', '.join(f'`{m}`' for m in result.missing)} | | | |")
    lines.extend(["", "## 可复制命令（按序执行）", ""])
    for step, result in zip(steps, results):
        lines.extend([f"### {step.name}", "", "```bash", result.command, "```", ""])
    lines.extend(["## 边界", "", BOUNDARY, ""])
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run or verify the end-to-end local research runbook"
    )
    parser.add_argument("--csv", type=Path, default=None, help="Tencent daily CSV export")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--protocol-id", default="SYNTH-RUNBOOK")
    parser.add_argument("--attempt-id", default="SYNTH-RUNBOOK-ATTEMPT-1")
    parser.add_argument("--eval-config", type=Path, default=None)
    parser.add_argument("--bootstrap-samples", type=int, default=20)
    parser.add_argument("--train-days", type=int, default=2)
    parser.add_argument("--test-days", type=int, default=2)
    parser.add_argument("--dry-run", action="store_true", help="print commands without executing")
    parser.add_argument("--verify-only", action="store_true", help="verify existing artifacts only")
    args = parser.parse_args()
    if args.csv is None:
        parser.error("--csv is required")
    try:
        steps = build_steps(
            args.csv,
            args.out_dir,
            protocol_id=args.protocol_id,
            attempt_id=args.attempt_id,
            eval_config=args.eval_config,
            bootstrap_samples=args.bootstrap_samples,
            train_days=args.train_days,
            test_days=args.test_days,
        )
        preflight(args.csv, args.eval_config, args.out_dir)
    except (RunbookError, OSError) as exc:
        print(f"runbook 预检失败：{exc}", file=sys.stderr)
        sys.exit(2)

    if args.dry_run:
        for step in steps:
            print(f"[{step.name}] {display_command(step)}")
        print(f"共 {len(steps)} 步（dry-run 未执行，未产生产物）")
        return

    if args.verify_only:
        results = tuple(verify_step(step) for step in steps)
    else:
        results_list: list[StepResult] = []
        for step in steps:
            result = execute_step(step)
            results_list.append(result)
            if not result.outputs_ok:
                break
        results = tuple(results_list)
    digest = runbook_digest(steps[: len(results)], results)
    mode = "verify-only" if args.verify_only else "execute"
    report = render_runbook_report(
        steps[: len(results)],
        results,
        csv=args.csv,
        out_dir=args.out_dir,
        digest=digest,
        mode=mode,
    )
    target = args.report or args.out_dir / "runbook-report.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report, encoding="utf-8")
    for result in results:
        print(
            f"[{result.name}] 退出码 {result.returncode} / 产物核验 {'通过' if result.outputs_ok else '失败'}"
        )
    print(f"运行清单摘要：{digest}")
    print(f"运行清单报告：{target}")
    failed = any(not result.outputs_ok for result in results) or len(results) != len(steps)
    if failed:
        print("runbook 未完成：存在失败步骤或产物缺失", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
