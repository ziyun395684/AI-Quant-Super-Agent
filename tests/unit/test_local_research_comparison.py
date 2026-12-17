from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.local_research_report import (
    ResearchReportRejected,
    render_local_research_comparison,
)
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
    "2021-01-05,600000,7.28,7.23,7.30,7.19,653438\n"
    "2021-01-06,600000,7.21,7.17,7.22,7.12,912542\n"
    "2021-01-07,600000,7.18,7.12,7.21,7.08,1186876\n"
    "2021-01-08,600000,7.15,7.20,7.23,7.10,1000000\n"
    "2021-01-11,600000,7.20,7.26,7.30,7.18,1100000\n"
    "2021-01-12,600000,7.26,7.31,7.36,7.22,1200000\n"
    "2021-01-13,600000,7.31,7.25,7.33,7.20,900000\n"
)


def _csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + ROWS, encoding="utf-8")
    return path


def _run(tmp_path: Path, protocol_id: str, fee_per_change: int = 100) -> str:
    _, digest = run_registered_local_experiment(
        _csv(tmp_path),
        register_path=tmp_path / "register.sqlite",
        protocol_id=protocol_id,
        attempt_id=f"{protocol_id}-ATTEMPT-1",
        config=FixedThreshold(1_000_000, 1, fee_per_change),
    )
    assert digest is not None and len(digest) == 64
    return digest


def test_comparison_sorts_completed_attempts_by_total_return(tmp_path: Path) -> None:
    digest_a = _run(tmp_path, "SYNTH-COMPARE-A", 0)
    digest_b = _run(tmp_path, "SYNTH-COMPARE-B")
    register = SyntheticExperimentRegister(tmp_path / "register.sqlite")

    def total_return(protocol_id: str) -> Fraction:
        record = register.attempts(protocol_id)[0]
        assert record.outcome is not None
        evidence = json.loads(register.evidence(record.outcome.detail))
        return Fraction(evidence[5][0], evidence[5][1])

    returns = {
        protocol_id: total_return(protocol_id)
        for protocol_id in ("SYNTH-COMPARE-A", "SYNTH-COMPARE-B")
    }
    assert returns["SYNTH-COMPARE-A"] != returns["SYNTH-COMPARE-B"]
    text = render_local_research_comparison(
        tmp_path / "register.sqlite", ["SYNTH-COMPARE-A", "SYNTH-COMPARE-B"]
    )
    rows = [line for line in text.splitlines() if line.startswith("| SYNTH-COMPARE-")]
    assert len(rows) == 2
    ordered = sorted(returns, key=lambda protocol_id: -returns[protocol_id])
    assert rows[0].startswith(f"| {ordered[0]} |")
    assert rows[1].startswith(f"| {ordered[1]} |")
    assert digest_a in text and digest_b in text
    assert "| 协议 | 尝试 | 数据版本 |" in text


def test_comparison_lists_failed_and_unfinished_attempts(tmp_path: Path) -> None:
    _run(tmp_path, "SYNTH-COMPARE-A")
    _run(tmp_path, "SYNTH-COMPARE-B", 5)
    register = SyntheticExperimentRegister(tmp_path / "register.sqlite")
    frozen_at = register.protocol("SYNTH-COMPARE-B").frozen_at
    register.claim_start("SYNTH-COMPARE-B-FAILED", "SYNTH-COMPARE-B", started_at=frozen_at)
    register.finish(
        "SYNTH-COMPARE-B-FAILED",
        AttemptOutcome(
            frozen_at + timedelta(minutes=1), OutcomeKind.FAILED, StopReason.INVALID_INPUT
        ),
    )
    register.claim_start(
        "SYNTH-COMPARE-B-OPEN", "SYNTH-COMPARE-B", started_at=frozen_at + timedelta(minutes=2)
    )
    text = render_local_research_comparison(
        tmp_path / "register.sqlite", ["SYNTH-COMPARE-A", "SYNTH-COMPARE-B"]
    )
    assert "SYNTH-COMPARE-B-FAILED" in text and "INVALID_INPUT" in text
    assert "SYNTH-COMPARE-B-OPEN" in text and "未结束" in text
    completed_rows = [line for line in text.splitlines() if line.startswith("| SYNTH-COMPARE-")]
    assert len(completed_rows) == 2


def test_comparison_rejects_bad_protocol_lists(tmp_path: Path) -> None:
    _run(tmp_path, "SYNTH-COMPARE-A")
    database = tmp_path / "register.sqlite"
    for ids in ([], ["SYNTH-COMPARE-A", "SYNTH-COMPARE-A"], [""]):
        with pytest.raises(ResearchReportRejected):
            render_local_research_comparison(database, ids)
    with pytest.raises(KeyError):
        render_local_research_comparison(database, ["SYNTH-COMPARE-MISSING"])


def test_cli_compares_protocols_and_reports_errors(tmp_path: Path) -> None:
    _run(tmp_path, "SYNTH-COMPARE-A")
    _run(tmp_path, "SYNTH-COMPARE-B", 5)
    database = tmp_path / "register.sqlite"
    target = tmp_path / "comparison.md"
    env = os.environ | {"PYTHONIOENCODING": "utf-8"}
    base = [sys.executable, str(ROOT / "scripts" / "run_local_research.py")]
    compared = subprocess.run(
        [
            *base,
            "--compare",
            "SYNTH-COMPARE-A,SYNTH-COMPARE-B",
            "--database",
            str(database),
            "--report",
            str(target),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert compared.returncode == 0, compared.stderr
    assert "对比报告" in compared.stdout
    content = target.read_text(encoding="utf-8")
    assert "SYNTH-COMPARE-A" in content and "SYNTH-COMPARE-B" in content
    missing = subprocess.run(
        [*base, "--compare", "SYNTH-COMPARE-MISSING", "--database", str(database)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert missing.returncode == 2 and "错误：" in missing.stderr
    no_csv = subprocess.run(
        [*base, "--database", str(database)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert no_csv.returncode == 2 and "--csv" in no_csv.stderr
