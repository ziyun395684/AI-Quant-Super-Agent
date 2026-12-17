from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.local_research_report import render_local_research_report
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=20, fee_per_change=100)
PROTOCOL = "SYNTH-REPORT-1"


def _write_csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + ROWS, encoding="utf-8")
    return path


def _run(tmp_path: Path):
    path = _write_csv(tmp_path)
    database = tmp_path / "register.sqlite"
    outcome, digest = run_registered_local_experiment(
        path,
        register_path=database,
        protocol_id=PROTOCOL,
        attempt_id="SYNTH-ATTEMPT-1",
        config=CONFIG,
    )
    return path, database, outcome, digest


def test_report_summarises_protocol_attempt_evidence_and_metrics(tmp_path):
    _, database, outcome, digest = _run(tmp_path)
    assert outcome.kind is OutcomeKind.COMPLETED
    protocol = SyntheticExperimentRegister(database).protocol(PROTOCOL)

    report = render_local_research_report(database, PROTOCOL)

    assert f"# 本地研究复盘报告：{PROTOCOL}" in report
    assert protocol.hypothesis_ref in report
    assert protocol.parameters_ref in report
    assert "SYNTH-ATTEMPT-1" in report
    assert f"结果证据摘要：`{digest}`" in report
    assert "数据版本：1" in report
    assert "1000000 / 20 / 100" in report
    assert "收盘价节点：4" in report
    assert "总收益率：" in report
    assert "最大回撤：" in report
    assert "### 交易事件" in report


def test_report_records_failed_attempt_without_inventing_metrics(tmp_path):
    _, database, _, _ = _run(tmp_path)
    register = SyntheticExperimentRegister(database)
    protocol = register.protocol(PROTOCOL)
    register.claim_start("SYNTH-ATTEMPT-FAIL", PROTOCOL, started_at=protocol.frozen_at)
    register.finish(
        "SYNTH-ATTEMPT-FAIL",
        AttemptOutcome(protocol.frozen_at, OutcomeKind.FAILED, StopReason.INVALID_INPUT),
    )

    report = render_local_research_report(database, PROTOCOL)

    assert "结果：FAILED（INVALID_INPUT）" in report
    assert report.count("总收益率：") == 1
    assert report.count("结果证据摘要：") == 1


def test_report_lists_unfinished_attempt(tmp_path):
    _, database, _, _ = _run(tmp_path)
    register = SyntheticExperimentRegister(database)
    protocol = register.protocol(PROTOCOL)
    register.claim_start("SYNTH-ATTEMPT-OPEN", PROTOCOL, started_at=protocol.frozen_at)

    report = render_local_research_report(database, PROTOCOL)

    assert "SYNTH-ATTEMPT-OPEN" in report
    assert "结果：未结束" in report


def test_report_rejects_unknown_protocol(tmp_path):
    _, database, _, _ = _run(tmp_path)

    with pytest.raises(KeyError):
        render_local_research_report(database, "SYNTH-MISSING-1")


def test_cli_runs_experiment_and_writes_report(tmp_path):
    path = _write_csv(tmp_path)
    database = tmp_path / "cli.sqlite"
    report_path = tmp_path / "reports" / "cli.md"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_research.py"),
            "--csv",
            str(path),
            "--database",
            str(database),
            "--protocol-id",
            "SYNTH-CLI-1",
            "--attempt-id",
            "SYNTH-CLI-ATTEMPT-1",
            "--initial-cash",
            "1000000",
            "--threshold-ticks",
            "20",
            "--fee-per-change",
            "100",
            "--report",
            str(report_path),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "结果：COMPLETED" in completed.stdout
    assert report_path.is_file()
    assert "SYNTH-CLI-1" in report_path.read_text(encoding="utf-8")
