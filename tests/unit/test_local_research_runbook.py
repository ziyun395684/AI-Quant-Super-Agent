"""Tests for the end-to-end local research runbook orchestrator and its docs."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import run_local_runbook as rb

ROOT = Path(__file__).resolve().parents[2]
RUNBOOK_SCRIPT = ROOT / "scripts" / "run_local_runbook.py"
DOC = ROOT / "docs" / "LOCAL-RESEARCH-RUNBOOK.md"
CSV = (
    "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
ARTIFACTS = (
    "research.sqlite3",
    "replay.sqlite3",
    "research-report.md",
    "comparison.md",
    "failures.md",
    "analysis.md",
    "runbook-report.md",
)


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(RUNBOOK_SCRIPT), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.fixture(scope="module")
def completed_run(tmp_path_factory) -> tuple[Path, Path, subprocess.CompletedProcess[str], str]:
    base = tmp_path_factory.mktemp("runbook-e2e")
    csv = base / "600000.csv"
    csv.write_text(CSV, encoding="utf-8")
    out = base / "out"
    completed = _cli("--csv", str(csv), "--out-dir", str(out))
    match = re.search(r"运行清单摘要：([0-9a-f]{64})", completed.stdout)
    return csv, out, completed, match.group(1) if match else ""


def test_build_steps_are_deterministic_and_ordered(tmp_path):
    first = rb.build_steps(tmp_path / "a.csv", tmp_path / "out")
    second = rb.build_steps(tmp_path / "a.csv", tmp_path / "out")
    assert first == second
    assert [step.name for step in first] == [
        "research",
        "comparison",
        "failure-archive",
        "result-analysis",
    ]
    assert all(step.outputs and step.purpose for step in first)
    assert all(step.argv[0] == sys.executable for step in first)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"bootstrap_samples": 0},
        {"train_days": 0},
        {"test_days": -1},
        {"protocol_id": ""},
        {"attempt_id": ""},
    ],
)
def test_build_steps_reject_invalid_inputs(tmp_path, kwargs):
    with pytest.raises(rb.RunbookError):
        rb.build_steps(tmp_path / "a.csv", tmp_path / "out", **kwargs)


def test_display_command_is_workspace_relative_and_copyable(tmp_path):
    steps = rb.build_steps(tmp_path / "a.csv", tmp_path / "out")
    for step in steps:
        command = rb.display_command(step)
        assert command.startswith("python -X utf8 scripts/run_local_research.py ")
        assert str(ROOT) not in command
    assert '--failures ""' in rb.display_command(steps[2])
    research = rb.display_command(steps[0])
    for flag in (
        "--quality",
        "--robustness",
        "--walk-forward",
        "--parameter-search",
        "--bootstrap",
        "--backtest-replay",
        "--analysis",
    ):
        assert flag in research
    analysis = rb.display_command(steps[3])
    assert "--analyze SYNTH-RUNBOOK" in analysis
    assert "analysis.md" in analysis


def test_preflight_rejects_bad_inputs(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text(CSV, encoding="utf-8")
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(rb.RunbookError, match="CSV not found"):
        rb.preflight(tmp_path / "missing.csv", None, tmp_path / "out")
    with pytest.raises(rb.RunbookError, match="CSV is empty"):
        rb.preflight(empty, None, tmp_path / "out")
    with pytest.raises(rb.RunbookError, match="evaluation config not found"):
        rb.preflight(csv, tmp_path / "missing.json", tmp_path / "out")
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(rb.RunbookError, match="not a directory"):
        rb.preflight(csv, None, blocker)
    rb.preflight(csv, None, tmp_path / "out")
    assert (tmp_path / "out").is_dir()


def test_dry_run_executes_nothing(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text(CSV, encoding="utf-8")
    out = tmp_path / "out"
    completed = _cli("--csv", str(csv), "--out-dir", str(out), "--dry-run")
    assert completed.returncode == 0
    assert all(
        f"[{name}]" in completed.stdout
        for name in ("research", "comparison", "failure-archive", "result-analysis")
    )
    assert "dry-run 未执行" in completed.stdout
    assert not out.exists() or not list(out.iterdir())


def test_runbook_runs_end_to_end_from_empty_dir(completed_run):
    _, out, completed, digest = completed_run
    assert completed.returncode == 0, completed.stderr
    assert digest
    for name in ARTIFACTS:
        path = out / name
        assert path.is_file() and path.stat().st_size > 0, name
    report = (out / "runbook-report.md").read_text(encoding="utf-8")
    assert "| 步骤 | 目的 | 退出码 | 产物核验 | 摘要 |" in report
    assert "## 可复制命令（按序执行）" in report
    assert "## 边界" in report
    assert "| 通过 |" in report
    assert "| 失败 |" not in report
    assert digest in report


def test_verify_only_is_stable_and_distinguishes_mode(completed_run):
    csv, out, _, execute_digest = completed_run
    first = _cli("--csv", str(csv), "--out-dir", str(out), "--verify-only")
    second = _cli("--csv", str(csv), "--out-dir", str(out), "--verify-only")
    assert first.returncode == second.returncode == 0
    first_match = re.search(r"运行清单摘要：([0-9a-f]{64})", first.stdout)
    second_match = re.search(r"运行清单摘要：([0-9a-f]{64})", second.stdout)
    assert first_match and second_match
    assert first_match.group(1) == second_match.group(1)
    # digest records whether steps were executed, so verify-only must not spoof an execution
    assert first_match.group(1) != execute_digest
    report = (out / "runbook-report.md").read_text(encoding="utf-8")
    assert "模式：verify-only" in report


def test_verify_only_fails_on_empty_output_dir(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text(CSV, encoding="utf-8")
    out = tmp_path / "empty"
    completed = _cli("--csv", str(csv), "--out-dir", str(out), "--verify-only")
    assert completed.returncode == 2
    assert "runbook 未完成" in completed.stderr
    report = (out / "runbook-report.md").read_text(encoding="utf-8")
    assert "| 失败 |" in report
    assert "缺失产物" in report


def test_missing_csv_exits_two(tmp_path):
    completed = _cli("--csv", str(tmp_path / "nope.csv"), "--out-dir", str(tmp_path / "out"))
    assert completed.returncode == 2
    assert "预检失败" in completed.stderr


def test_invalid_eval_config_surfaces_step_failure(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text(CSV, encoding="utf-8")
    config = tmp_path / "bad.json"
    config.write_text('{"weights": {"completeness": "30"}}', encoding="utf-8")
    out = tmp_path / "out"
    completed = _cli("--csv", str(csv), "--out-dir", str(out), "--eval-config", str(config))
    assert completed.returncode == 2
    report = (out / "runbook-report.md").read_text(encoding="utf-8")
    assert "| 失败 |" in report
    assert "## 可复制命令" in report


def test_digest_is_stable_and_outcome_sensitive(tmp_path):
    steps = rb.build_steps(tmp_path / "a.csv", tmp_path / "out")
    for step in steps:
        for path in step.outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixed content", encoding="utf-8")
    results = tuple(rb.verify_step(step) for step in steps)
    digest = rb.runbook_digest(steps, results)
    assert digest == rb.runbook_digest(steps, results)
    changed = list(results)
    changed[0] = rb.StepResult(
        changed[0].name,
        changed[0].command,
        2,
        True,
        False,
        ("missing.md",),
        "err",
    )
    assert rb.runbook_digest(steps, tuple(changed)) != digest
    (steps[1].outputs[0]).write_text("different bytes", encoding="utf-8")
    assert rb.runbook_digest(steps, tuple(rb.verify_step(step) for step in steps)) != digest


def test_report_contains_boundary_and_all_commands(tmp_path):
    steps = rb.build_steps(tmp_path / "a.csv", tmp_path / "out")
    results = tuple(rb.verify_step(step) for step in steps)
    report = rb.render_runbook_report(
        steps,
        results,
        csv=tmp_path / "a.csv",
        out_dir=tmp_path / "out",
        digest="0" * 64,
        mode="verify-only",
    )
    assert rb.BOUNDARY in report
    assert all(rb.display_command(step) in report for step in steps)
    assert "不接真实订单" in report


def test_documentation_matches_orchestrator(tmp_path):
    text = DOC.read_text(encoding="utf-8")
    assert "scripts/run_local_runbook.py" in text
    assert "scripts/run_local_research.py" in text
    assert "config/evaluation_defaults.json" in text
    assert "--dry-run" in text and "--verify-only" in text
    for name in ARTIFACTS:
        assert name in text
    for flag in (
        "--quality",
        "--robustness",
        "--walk-forward",
        "--parameter-search",
        "--bootstrap",
        "--backtest-replay",
        "--compare",
        "--failures",
        "--eval-config",
    ):
        assert flag in text, flag
    assert "不接真实订单、真实资金或真实费用" in text
    steps = rb.build_steps(tmp_path / "a.csv", tmp_path / "out")
    assert "--bootstrap-samples" in rb.display_command(steps[0])
