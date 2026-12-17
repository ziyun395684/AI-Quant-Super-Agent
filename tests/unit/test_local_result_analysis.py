from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.research.local_daily_experiment import run_registered_local_experiment
from poc.research.local_result_analysis import (
    AnalysisVerdict,
    ResearchAnalysisRejected,
    analyze_local_results,
    render_local_result_analysis_markdown,
    result_analysis_digest,
)
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_CONFIG,
    StrategyEvaluationThresholds,
)
from poc.research.synthetic_experiment_register import (
    AttemptOutcome,
    OutcomeKind,
    StopReason,
    SyntheticExperimentRegister,
)

ROOT = Path(__file__).resolve().parents[2]
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
ROWS_4 = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
ROWS_8 = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.28,7.23,7.30,7.19,653438\n"
    "2021-01-06,600000,7.21,7.17,7.22,7.12,912542\n"
    "2021-01-07,600000,7.18,7.12,7.21,7.08,1186876\n"
    "2021-01-08,600000,7.15,7.20,7.23,7.10,1000000\n"
    "2021-01-11,600000,7.20,7.26,7.30,7.18,1100000\n"
    "2021-01-12,600000,7.26,7.31,7.36,7.22,1200000\n"
    "2021-01-13,600000,7.31,7.25,7.33,7.20,900000\n"
)
PROTOCOL = "SYNTH-ANALYSIS-A"


def _write_csv(tmp_path: Path, rows: str = ROWS_4) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def _run(
    tmp_path: Path,
    *,
    database: Path | None = None,
    rows: str = ROWS_4,
    threshold_ticks: int = 20,
    fee_per_change: int = 100,
    protocol_id: str = PROTOCOL,
    attempt_id: str = "SYNTH-ANALYSIS-A-1",
) -> tuple[Path, str]:
    db = database or tmp_path / "register.sqlite"
    outcome, digest = run_registered_local_experiment(
        _write_csv(tmp_path, rows),
        register_path=db,
        protocol_id=protocol_id,
        attempt_id=attempt_id,
        config=FixedThreshold(1_000_000, threshold_ticks, fee_per_change),
    )
    assert outcome.kind is OutcomeKind.COMPLETED
    assert digest is not None
    return db, digest


def _replace_evidence(database: Path, old_digest: str, payload: bytes) -> str:
    new_digest = sha256(payload).hexdigest()
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE synthetic_experiment_evidence SET digest = ?, payload = ? WHERE digest = ?",
            (new_digest, payload, old_digest),
        )
        conn.execute(
            "UPDATE synthetic_attempt_outcomes SET detail = ? WHERE detail = ?",
            (new_digest, old_digest),
        )
    return new_digest


def test_analysis_reports_metrics_attribution_and_failed_gates(tmp_path):
    database, _ = _run(tmp_path, threshold_ticks=20, fee_per_change=100)

    analysis = analyze_local_results(database, [PROTOCOL])

    protocol = analysis.protocols[0]
    assert protocol.completed_count == 1
    assert protocol.failed_count == 0
    assert protocol.cancelled_count == 0
    assert protocol.unfinished_count == 0
    assert protocol.best_attempt_id == "SYNTH-ANALYSIS-A-1"
    attempt = protocol.attempts[0]
    assert attempt.verdict is AnalysisVerdict.FAIL_PROVISIONAL
    assert attempt.total_return == Fraction(-19, 125000)
    assert attempt.max_drawdown == Fraction(19, 125000)
    assert attempt.total_fees == 100
    assert attempt.fee_drag == Fraction(1, 10000)
    assert attempt.equity_change == -152
    assert attempt.end_equity == 999848
    assert attempt.pre_fee_equity_change == Fraction(-13, 250000)
    assert attempt.buy_events == 1
    assert attempt.completed_trades == 0
    assert attempt.point_count == 4
    assert attempt.holding_points == 3
    assert attempt.holding_ratio == Fraction(3, 4)
    assert any(gate.startswith("total_return_pct") for gate in attempt.failed_gates)
    assert any(gate.startswith("completed_trades") for gate in attempt.failed_gates)

    text = render_local_result_analysis_markdown(analysis)
    assert "# 本地研究结果自动分析" in text
    assert "自动判定（占位门槛）：未通过（FAIL_PROVISIONAL）" in text
    assert "总收益率未达占位门槛" in text
    assert "完成交易笔数不足" in text
    assert f"分析证据摘要：`{result_analysis_digest(analysis)}`" in text
    assert "下一步建议：" in text
    assert "PROVISIONAL=True / IS_FINAL=False" in text


def test_analysis_passes_only_under_overridden_provisional_gates(tmp_path):
    database, _ = _run(
        tmp_path,
        rows=ROWS_8,
        threshold_ticks=720,
        fee_per_change=0,
        attempt_id="SYNTH-ANALYSIS-A-720",
    )
    default_analysis = analyze_local_results(database, [PROTOCOL])
    default_attempt = default_analysis.protocols[0].attempts[0]
    assert default_attempt.verdict is AnalysisVerdict.FAIL_PROVISIONAL
    assert default_attempt.completed_trades == 1
    assert default_attempt.failed_gates[0].startswith("total_return_pct")

    relaxed = replace(
        DEFAULT_CONFIG,
        strategy=StrategyEvaluationThresholds(
            min_total_return_pct=Decimal(-1),
            max_drawdown_pct=Decimal(1),
            min_completed_trades=1,
        ),
    )
    relaxed_analysis = analyze_local_results(database, [PROTOCOL], config=relaxed)
    relaxed_attempt = relaxed_analysis.protocols[0].attempts[0]
    assert relaxed_attempt.verdict is AnalysisVerdict.PASS_PROVISIONAL
    assert relaxed_attempt.failed_gates == ()
    assert "样本外" in relaxed_analysis.protocols[0].next_action
    assert "不构成" in relaxed_analysis.protocols[0].next_action
    assert result_analysis_digest(relaxed_analysis) != result_analysis_digest(default_analysis)
    text = render_local_result_analysis_markdown(relaxed_analysis)
    assert "自动判定（占位门槛）：通过（PASS_PROVISIONAL）" in text


def test_analysis_lists_non_completed_attempts_without_inventing_metrics(tmp_path):
    database, _ = _run(tmp_path)
    register = SyntheticExperimentRegister(database)
    frozen_at = register.protocol(PROTOCOL).frozen_at
    register.claim_start(
        "SYNTH-ANALYSIS-A-FAIL", PROTOCOL, started_at=frozen_at + timedelta(minutes=1)
    )
    register.finish(
        "SYNTH-ANALYSIS-A-FAIL",
        AttemptOutcome(
            frozen_at + timedelta(minutes=2), OutcomeKind.FAILED, StopReason.INVALID_INPUT
        ),
    )
    register.claim_start(
        "SYNTH-ANALYSIS-A-CANCEL", PROTOCOL, started_at=frozen_at + timedelta(minutes=3)
    )
    register.finish(
        "SYNTH-ANALYSIS-A-CANCEL",
        AttemptOutcome(
            frozen_at + timedelta(minutes=4), OutcomeKind.CANCELLED, StopReason.CANCEL_REQUESTED
        ),
    )
    register.claim_start(
        "SYNTH-ANALYSIS-A-OPEN", PROTOCOL, started_at=frozen_at + timedelta(minutes=5)
    )

    analysis = analyze_local_results(database, [PROTOCOL])

    protocol = analysis.protocols[0]
    assert len(protocol.attempts) == 4
    assert protocol.completed_count == 1
    assert protocol.failed_count == 1
    assert protocol.cancelled_count == 1
    assert protocol.unfinished_count == 1
    assert "另有 3 个失败/取消/未结束尝试" in protocol.next_action
    for attempt in protocol.attempts:
        if attempt.attempt_id == "SYNTH-ANALYSIS-A-1":
            continue
        assert attempt.verdict is AnalysisVerdict.NOT_COMPLETED
        assert attempt.total_return is None
        assert attempt.evidence_digest is None
        assert attempt.failed_gates == ()
    text = render_local_result_analysis_markdown(analysis)
    assert text.count("总收益率：") == 1
    assert "结果：FAILED（INVALID_INPUT）" in text
    assert "结果：CANCELLED（CANCEL_REQUESTED）" in text
    assert "结果：未结束" in text
    assert text.count("未完成（NOT_COMPLETED），无可分析指标") == 3


def test_analysis_rejects_tampered_and_inconsistent_evidence(tmp_path):
    _run(tmp_path)
    tampered = tmp_path / "tampered"
    tampered.mkdir()
    tampered_db, tampered_digest = _run(tampered)
    with sqlite3.connect(tampered_db) as conn:
        conn.execute(
            "UPDATE synthetic_experiment_evidence SET payload = ? WHERE digest = ?",
            (b"not-json", tampered_digest),
        )
    with pytest.raises(ValueError):
        analyze_local_results(tampered_db, [PROTOCOL])

    malformed = tmp_path / "malformed"
    malformed.mkdir()
    malformed_db, malformed_digest = _run(malformed)
    _replace_evidence(malformed_db, malformed_digest, b'["bad"]')
    with pytest.raises(ResearchAnalysisRejected):
        analyze_local_results(malformed_db, [PROTOCOL])

    inconsistent = tmp_path / "inconsistent"
    inconsistent.mkdir()
    inconsistent_db, inconsistent_digest = _run(inconsistent)
    register = SyntheticExperimentRegister(inconsistent_db)
    payload = json.loads(register.evidence(inconsistent_digest))
    payload[4] = 999
    _replace_evidence(
        inconsistent_db,
        inconsistent_digest,
        json.dumps(payload, separators=(",", ":")).encode("ascii"),
    )
    with pytest.raises(ResearchAnalysisRejected, match="fees"):
        analyze_local_results(inconsistent_db, [PROTOCOL])


def test_analysis_rejects_bad_protocol_lists_and_config(tmp_path):
    database, _ = _run(tmp_path)
    for ids in ([], [PROTOCOL, PROTOCOL], [""]):
        with pytest.raises(ResearchAnalysisRejected):
            analyze_local_results(database, ids)
    with pytest.raises(KeyError):
        analyze_local_results(database, ["SYNTH-ANALYSIS-MISSING"])
    with pytest.raises(ResearchAnalysisRejected):
        analyze_local_results(database, [PROTOCOL], config="builtin")  # type: ignore[arg-type]


def test_analysis_digest_is_deterministic_and_fact_sensitive(tmp_path):
    database, _ = _run(tmp_path)
    first = analyze_local_results(database, [PROTOCOL])
    second = analyze_local_results(database, [PROTOCOL])
    assert result_analysis_digest(first) == result_analysis_digest(second)
    assert render_local_result_analysis_markdown(first) == render_local_result_analysis_markdown(
        second
    )
    changed = analyze_local_results(
        database,
        [PROTOCOL],
        config=replace(
            DEFAULT_CONFIG,
            strategy=StrategyEvaluationThresholds(
                min_total_return_pct=Decimal(-5),
                max_drawdown_pct=Decimal(20),
                min_completed_trades=1,
            ),
        ),
    )
    assert result_analysis_digest(changed) != result_analysis_digest(first)

    register = SyntheticExperimentRegister(database)
    register.claim_start(
        "SYNTH-ANALYSIS-A-2",
        PROTOCOL,
        started_at=register.protocol(PROTOCOL).frozen_at + timedelta(minutes=1),
    )
    after_second_attempt = analyze_local_results(database, [PROTOCOL])
    assert result_analysis_digest(after_second_attempt) != result_analysis_digest(first)


def test_analysis_empty_register_has_no_protocols(tmp_path):
    analysis = analyze_local_results(tmp_path / "empty.sqlite")
    assert analysis.protocols == ()
    text = render_local_result_analysis_markdown(analysis)
    assert "尚无已冻结协议" in text
    assert len(result_analysis_digest(analysis)) == 64


def test_cli_analyze_mode_writes_report_and_reports_errors(tmp_path):
    database, _ = _run(tmp_path)
    report_path = tmp_path / "reports" / "analysis.md"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_research.py"),
            "--database",
            str(database),
            "--analyze",
            PROTOCOL,
            "--report",
            str(report_path),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    match = re.search(r"分析证据摘要：([0-9a-f]{64})", completed.stdout)
    assert match is not None
    text = report_path.read_text(encoding="utf-8")
    assert "# 本地研究结果自动分析" in text
    assert match.group(1) in text

    missing = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_research.py"),
            "--database",
            str(database),
            "--analyze",
            "SYNTH-ANALYSIS-MISSING",
            "--report",
            str(tmp_path / "reports" / "missing.md"),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert missing.returncode == 2
    assert "错误：" in missing.stderr


def test_cli_analysis_flag_appends_section_to_main_report(tmp_path):
    csv_path = _write_csv(tmp_path)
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
            str(csv_path),
            "--database",
            str(database),
            "--protocol-id",
            PROTOCOL,
            "--attempt-id",
            "SYNTH-ANALYSIS-CLI-1",
            "--report",
            str(report_path),
            "--analysis",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "分析证据摘要：" in completed.stdout
    text = report_path.read_text(encoding="utf-8")
    assert "# 本地研究结果自动分析" in text
    assert "自动判定（占位门槛）" in text
