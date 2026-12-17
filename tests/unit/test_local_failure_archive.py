from __future__ import annotations

import os
import subprocess
import sys
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.local_research_report import (
    ResearchReportRejected,
    render_local_failure_archive_report,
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


def _setup(tmp_path: Path) -> tuple[Path, str]:
    database = tmp_path / "register.sqlite"
    _, digest = run_registered_local_experiment(
        _csv(tmp_path),
        register_path=database,
        protocol_id="SYNTH-FAIL-A",
        attempt_id="SYNTH-FAIL-A-DONE",
        config=FixedThreshold(1_000_000, 1, 100),
    )
    assert digest is not None
    register = SyntheticExperimentRegister(database)
    frozen_at = register.protocol("SYNTH-FAIL-A").frozen_at
    register.claim_start(
        "SYNTH-FAIL-A-BROKEN",
        "SYNTH-FAIL-A",
        started_at=frozen_at + timedelta(minutes=1),
    )
    diagnostic = "对账不一致：日期 2021-01-06 缺少收盘价".encode()
    register.finish(
        "SYNTH-FAIL-A-BROKEN",
        AttemptOutcome(
            frozen_at + timedelta(minutes=2),
            OutcomeKind.FAILED,
            StopReason.RECONCILIATION_MISMATCH,
        ),
        diagnostic=diagnostic,
    )
    register.claim_start(
        "SYNTH-FAIL-A-CANCELLED",
        "SYNTH-FAIL-A",
        started_at=frozen_at + timedelta(minutes=3),
    )
    register.finish(
        "SYNTH-FAIL-A-CANCELLED",
        AttemptOutcome(
            frozen_at + timedelta(minutes=4),
            OutcomeKind.CANCELLED,
            StopReason.CANCEL_REQUESTED,
        ),
    )
    _, digest_b = run_registered_local_experiment(
        _csv(tmp_path),
        register_path=database,
        protocol_id="SYNTH-FAIL-B",
        attempt_id="SYNTH-FAIL-B-DONE",
        config=FixedThreshold(1_000_000, 1, 0),
    )
    assert digest_b is not None
    return database, diagnostic.decode()


def test_failure_archive_lists_failed_cancelled_and_diagnostics(tmp_path: Path) -> None:
    database, diagnostic = _setup(tmp_path)
    text = render_local_failure_archive_report(database, ["SYNTH-FAIL-A"])
    assert "# 本地失败研究归档" in text
    assert "## 协议 `SYNTH-FAIL-A`" in text
    assert "### 失败或取消尝试 `SYNTH-FAIL-A-BROKEN`" in text
    assert "FAILED（RECONCILIATION_MISMATCH）" in text
    assert f"`{sha256(diagnostic.encode()).hexdigest()}`" in text
    assert diagnostic in text
    assert "### 失败或取消尝试 `SYNTH-FAIL-A-CANCELLED`" in text
    assert "CANCELLED（CANCEL_REQUESTED）" in text
    assert "无登记诊断" in text
    assert "SYNTH-FAIL-A-DONE" not in text
    assert "- 尝试数：3（失败或取消 2）" in text


def test_failure_archive_all_protocols_and_empty_database(tmp_path: Path) -> None:
    database, _ = _setup(tmp_path)
    text = render_local_failure_archive_report(database)
    assert "## 协议 `SYNTH-FAIL-A`" in text and "## 协议 `SYNTH-FAIL-B`" in text
    section_b = text.split("## 协议 `SYNTH-FAIL-B`", 1)[1]
    assert "无失败或取消尝试。" in section_b
    register = SyntheticExperimentRegister(database)
    assert register.protocol_ids() == ("SYNTH-FAIL-A", "SYNTH-FAIL-B")
    empty = render_local_failure_archive_report(tmp_path / "empty.sqlite")
    assert "尚无已冻结协议。" in empty


def test_failure_archive_rejects_bad_protocol_lists(tmp_path: Path) -> None:
    database, _ = _setup(tmp_path)
    for ids in ([], ["SYNTH-FAIL-A", "SYNTH-FAIL-A"], [""]):
        with pytest.raises(ResearchReportRejected):
            render_local_failure_archive_report(database, ids)
    with pytest.raises(KeyError):
        render_local_failure_archive_report(database, ["SYNTH-FAIL-MISSING"])


def test_cli_failure_archive(tmp_path: Path) -> None:
    database, _ = _setup(tmp_path)
    env = os.environ | {"PYTHONIOENCODING": "utf-8"}
    base = [sys.executable, str(ROOT / "scripts" / "run_local_research.py")]
    all_target = tmp_path / "failures.md"
    ok = subprocess.run(
        [*base, "--failures", "--database", str(database), "--report", str(all_target)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert "失败归档报告" in ok.stdout
    content = all_target.read_text(encoding="utf-8")
    assert "SYNTH-FAIL-A-BROKEN" in content and "SYNTH-FAIL-B" in content
    selected_target = tmp_path / "failures-a.md"
    selected = subprocess.run(
        [
            *base,
            "--failures",
            "SYNTH-FAIL-B",
            "--database",
            str(database),
            "--report",
            str(selected_target),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert selected.returncode == 0, selected.stderr
    assert "SYNTH-FAIL-A" not in selected_target.read_text(encoding="utf-8")
    missing = subprocess.run(
        [*base, "--failures", "SYNTH-FAIL-MISSING", "--database", str(database)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert missing.returncode == 2 and "错误：" in missing.stderr
