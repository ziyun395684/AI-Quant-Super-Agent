"""Tests for the automatic simulated-replay evaluation report (SIM-011)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from poc.replay.local_daily_replay import run_local_replay
from poc.replay.local_replay_evaluation import (
    ReplayEvaluationRejected,
    build_replay_evaluation,
    render_replay_evaluation_markdown,
    replay_evaluation_digest,
)
from poc.replay.synthetic_ledger import SyntheticAccountLedger
from poc.replay.synthetic_matching import SyntheticFill
from poc.research.provisional_evaluation_defaults import (
    DEFAULT_CONFIG,
    EvaluationConfig,
    StrategyEvaluationThresholds,
)

ROOT = Path(__file__).resolve().parents[2]
CSV = (
    "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)


def _write_csv(path: Path, code: str = "600000") -> Path:
    path.write_text(CSV.replace("600000", code), encoding="utf-8")
    return path


def _fill(
    account_id: str,
    ordinal: int,
    side: str,
    price: str,
    *,
    quantity: int = 100,
    fee: str = "1",
    instrument: str = "SYN_600000",
) -> SyntheticFill:
    return SyntheticFill(
        fill_id=sha256(f"{account_id}:{ordinal}:{side}".encode()).hexdigest(),
        run_id="test-run",
        ordinal=ordinal,
        instrument=instrument,
        side=side,
        quantity_lots=quantity,
        fill_price=Decimal(price),
        fee=Decimal(fee),
        event_time=datetime(2021, 1, 4 + ordinal, 15, 0),
        bar_digest="b" * 64,
    )


def _closed_account(tmp_path: Path, sell_price: str) -> tuple[Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    database = tmp_path / "replay.sqlite3"
    ledger = SyntheticAccountLedger(database)
    account = "SYNTH-EVAL-CLOSED"
    ledger.create_account(account, "100000")
    ledger.apply_fill(account, _fill(account, 1, "BUY", "10"))
    ledger.apply_fill(account, _fill(account, 2, "SELL", sell_price))
    return database, account


def test_flat_account_is_unevaluated_without_drawdown(tmp_path):
    database = tmp_path / "replay.sqlite3"
    ledger = SyntheticAccountLedger(database)
    account = "SYNTH-EVAL-FLAT"
    ledger.create_account(account, "100000")
    evaluation = build_replay_evaluation(database, account)
    assert evaluation.ledger_entries == 0
    assert evaluation.valuation_source == "flat-account"
    assert evaluation.verdict == "UNEVALUATED"
    assert evaluation.net_pnl == Decimal(0)
    assert evaluation.fee_ratio == Decimal(0)
    assert evaluation.buy_count == evaluation.sell_count == evaluation.completed_trades == 0
    assert evaluation.trades == ()
    assert "最大回撤" in evaluation.reasons[0]


def test_profitable_closed_trade_is_satisfied_with_drawdown(tmp_path):
    database, account = _closed_account(tmp_path, "11")
    evaluation = build_replay_evaluation(database, account, observed_max_drawdown_pct=Decimal(5))
    assert evaluation.valuation_source == "flat-account"
    assert evaluation.ledger_entries == 2
    assert (evaluation.buy_count, evaluation.sell_count) == (1, 1)
    assert evaluation.completed_trades == 1
    assert evaluation.total_fees == Decimal(2)
    assert evaluation.fee_ratio == Decimal("0.00002")
    assert evaluation.realized_pnl == Decimal(98)
    assert evaluation.net_pnl == Decimal(98)
    assert evaluation.final_equity == Decimal(100098)
    assert evaluation.reconciliation_residual == Decimal(0)
    assert evaluation.verdict == "SATISFIED"
    assert evaluation.reasons == ()
    assert [trade.side for trade in evaluation.trades] == ["BUY", "SELL"]


def test_losing_trade_is_not_satisfied(tmp_path):
    database, account = _closed_account(tmp_path, "9")
    evaluation = build_replay_evaluation(database, account, observed_max_drawdown_pct="5")
    assert evaluation.net_pnl == Decimal(-102)
    assert evaluation.verdict == "NOT_SATISFIED"
    assert any("total_return_pct" in reason for reason in evaluation.reasons)


def test_custom_thresholds_change_verdict(tmp_path):
    database, account = _closed_account(tmp_path, "9")
    loose = EvaluationConfig(
        strategy=StrategyEvaluationThresholds(
            min_total_return_pct=Decimal(-100),
            max_drawdown_pct=Decimal(100),
            min_completed_trades=0,
        ),
        weights=DEFAULT_CONFIG.weights,
        data_quality=DEFAULT_CONFIG.data_quality,
        return_normalization=DEFAULT_CONFIG.return_normalization,
        drawdown_normalization=DEFAULT_CONFIG.drawdown_normalization,
        source="test",
    )
    evaluation = build_replay_evaluation(
        database, account, observed_max_drawdown_pct="5", config=loose
    )
    assert evaluation.verdict == "SATISFIED"
    assert "结论：SATISFIED" in render_replay_evaluation_markdown(evaluation, config=loose)


def test_open_position_requires_csv_and_uses_closing_marks(tmp_path):
    csv_path = _write_csv(tmp_path / "600000.csv")
    database = tmp_path / "replay.sqlite3"
    account = "SYNTH-EVAL-OPEN"
    run_local_replay(
        csv_path,
        database=database,
        run_id="SYNTH-EVAL-RUN",
        account_id=account,
        initial_cash="100000",
        threshold_ticks=700,
    )
    with pytest.raises(ReplayEvaluationRejected, match="require a CSV"):
        build_replay_evaluation(database, account)
    evaluation = build_replay_evaluation(database, account, csv_path=csv_path)
    assert evaluation.valuation_source == "closing-marks"
    assert evaluation.ledger_entries >= 1
    assert evaluation.net_pnl == evaluation.final_equity - evaluation.initial_cash
    assert evaluation.reconciliation_residual == Decimal(0)
    assert evaluation.verdict == "UNEVALUATED"


def test_open_position_without_matching_mark_is_rejected(tmp_path):
    csv_path = _write_csv(tmp_path / "other.csv", code="600519")
    database = tmp_path / "replay.sqlite3"
    ledger = SyntheticAccountLedger(database)
    account = "SYNTH-EVAL-NOMARK"
    ledger.create_account(account, "100000")
    ledger.apply_fill(account, _fill(account, 1, "BUY", "10"))
    with pytest.raises(ReplayEvaluationRejected, match="no positive closing mark"):
        build_replay_evaluation(database, account, csv_path=csv_path)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"account_id": "bad id"}, "synthetic account identifier"),
        ({"account_id": "SYNTH-EVAL-MISSING"}, "replay account unavailable"),
        ({"observed_max_drawdown_pct": "-1"}, "within 0..100"),
        ({"observed_max_drawdown_pct": "101"}, "within 0..100"),
        ({"observed_max_drawdown_pct": "abc"}, "finite decimal"),
    ],
)
def test_rejects_invalid_inputs(tmp_path, kwargs, message):
    database = tmp_path / "replay.sqlite3"
    ledger = SyntheticAccountLedger(database)
    ledger.create_account("SYNTH-EVAL-VALID", "100000")
    arguments = {
        "database": database,
        "account_id": "SYNTH-EVAL-VALID",
        **kwargs,
    }
    with pytest.raises(ReplayEvaluationRejected, match=message):
        build_replay_evaluation(**arguments)


def test_rejects_missing_database(tmp_path):
    with pytest.raises(ReplayEvaluationRejected, match="replay database not found"):
        build_replay_evaluation(tmp_path / "missing.sqlite3", "SYNTH-EVAL-VALID")


def test_digest_is_deterministic_and_account_sensitive(tmp_path):
    database, account = _closed_account(tmp_path, "11")
    first = build_replay_evaluation(database, account)
    second = build_replay_evaluation(database, account)
    assert replay_evaluation_digest(first) == replay_evaluation_digest(second)
    other_database, other_account = _closed_account(tmp_path / "other", "9")
    assert replay_evaluation_digest(first) != replay_evaluation_digest(
        build_replay_evaluation(other_database, other_account)
    )
    assert len(replay_evaluation_digest(first)) == 64


def test_report_renders_boundary_and_trades(tmp_path):
    database, account = _closed_account(tmp_path, "11")
    evaluation = build_replay_evaluation(database, account, observed_max_drawdown_pct="5")
    report = render_replay_evaluation_markdown(evaluation)
    digest = replay_evaluation_digest(evaluation)
    assert "## 模拟盘自动评价报告（本地合成）" in report
    assert "### 评价门槛（TBD-006 非最终默认，可配置）" in report
    assert "结论：SATISFIED" in report
    assert "### 成交明细" in report
    assert "| 1 | SYN_600000 | BUY | 100 | 10.00000000 | 1.00000000 | -1001.00000000 |" in report
    assert "不是正式 SIM-011 验收" in report
    assert digest in report


def test_cli_appends_section_and_prints_summary(tmp_path):
    csv_path = _write_csv(tmp_path / "600000.csv")
    report = tmp_path / "report.md"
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
            str(tmp_path / "research.sqlite3"),
            "--protocol-id",
            "SYNTH-SIM011-CLI",
            "--attempt-id",
            "SYNTH-SIM011-ATTEMPT",
            "--report",
            str(report),
            "--backtest-replay",
            "--replay-database",
            str(tmp_path / "replay.sqlite3"),
            "--replay-evaluation",
            "--replay-max-drawdown-pct",
            "5",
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
    assert "模拟盘评价：" in completed.stdout
    assert "模拟盘评价摘要：" in completed.stdout
    text = report.read_text(encoding="utf-8")
    assert "## 模拟盘自动评价报告（本地合成）" in text
    assert "### 成交明细" in text
