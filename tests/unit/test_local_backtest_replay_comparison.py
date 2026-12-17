"""Local backtest vs simulated-replay comparison (SIM-010 local slice)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.replay.local_backtest_replay_comparison import (
    ComparisonRejected,
    compare_local_backtest_replay,
    comparison_digest,
    render_comparison_markdown,
)
from poc.replay.local_daily_replay import run_local_replay
from poc.replay.synthetic_ledger import SyntheticAccountLedger

ROOT = Path(__file__).resolve().parents[2]
CSV_TEXT = (
    "日期,股票代码,开盘,收盘,最高,最低,成交量\n"
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069\n"
    "2021-01-05,600000,7.32,7.72,7.72,7.16,538592\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000\n"
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=740, fee_per_change=100)


def _csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(CSV_TEXT, encoding="utf-8")
    return path


def _compare(csv: Path, db: Path, *, run_id: str = "SYNTH-CMP-RUN"):
    return compare_local_backtest_replay(
        csv,
        database=db,
        config=CONFIG,
        run_id=run_id,
        account_id="SYNTH-CMP-ACC",
        threshold_ticks=740,
        initial_cash=1_000_000,
        protocol_id="SIM010-CMP",
    )


def test_backtest_side_matches_direct_fixture(tmp_path):
    csv = _csv(tmp_path)
    db = tmp_path / "r.sqlite3"
    result = _compare(csv, db)
    assert result.backtest.trades >= 1
    assert result.backtest.final_equity == 999880
    assert result.protocol_id == "SIM010-CMP"
    assert result.threshold_ticks == 740
    assert result.initial_cash == 1_000_000


def test_replay_side_binds_completion_digest_and_ledger(tmp_path):
    csv = _csv(tmp_path)
    db = tmp_path / "r.sqlite3"
    result = _compare(csv, db)
    direct = run_local_replay(
        csv,
        database=db,
        run_id="SYNTH-CMP-RUN",
        account_id="SYNTH-CMP-ACC",
        initial_cash="1000000",
        threshold_ticks=740,
    )
    # A second drive of the same frozen run is a no-op and keeps the same digest.
    assert result.replay.completion_digest == direct
    snapshot = SyntheticAccountLedger(db).snapshot("SYNTH-CMP-ACC")
    assert result.replay.ledger_entries == snapshot.ledger_entries
    assert result.replay.net_pnl == snapshot.realized_pnl
    assert result.replay.total_fees > 0


def test_comparison_is_deterministic_and_run_sensitive(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "c").mkdir()
    a = _compare(_csv(tmp_path / "a"), tmp_path / "a.sqlite3", run_id="SYNTH-CMP-RUN")
    b = _compare(_csv(tmp_path / "b"), tmp_path / "b.sqlite3", run_id="SYNTH-CMP-RUN")
    c = _compare(_csv(tmp_path / "c"), tmp_path / "c.sqlite3", run_id="SYNTH-CMP-OTHER")
    assert comparison_digest(a) == comparison_digest(b)
    assert comparison_digest(b) != comparison_digest(c)


def test_render_states_non_equivalence_boundary(tmp_path):
    result = _compare(_csv(tmp_path), tmp_path / "r.sqlite3")
    text = render_comparison_markdown(result)
    assert "回测与模拟盘表现对比（本地合成）" in text
    assert "不构成一致性断言" in text
    assert "数值不可直接对等" in text
    assert "不是正式 SIM-010" in text
    assert "NET_V2" in text
    assert "整数分币" in text


@pytest.mark.parametrize(
    ("kwargs",),
    [
        ({"threshold_ticks": 0},),
        ({"threshold_ticks": 741},),
        ({"initial_cash": 999_999},),
        ({"account_id": "bad"},),
        ({"run_id": "bad"},),
        ({"protocol_id": "bad id"},),
        ({"config": object(), "threshold_ticks": 740},),
    ],
)
def test_invalid_input_rejected(tmp_path, kwargs):
    csv = _csv(tmp_path)
    params = {
        "database": tmp_path / "r.sqlite3",
        "config": CONFIG,
        "run_id": "SYNTH-CMP-RUN",
        "account_id": "SYNTH-CMP-ACC",
        "threshold_ticks": 740,
        "initial_cash": 1_000_000,
        "protocol_id": "SIM010-CMP",
    }
    params.update(kwargs)
    with pytest.raises(ComparisonRejected):
        compare_local_backtest_replay(csv, **params)


def test_cli_appends_comparison_section(tmp_path):
    csv = _csv(tmp_path)
    report = tmp_path / "report.md"
    command = [
        sys.executable,
        str(ROOT / "scripts" / "run_local_research.py"),
        "--csv",
        str(csv),
        "--database",
        str(tmp_path / "research.sqlite3"),
        "--protocol-id",
        "SYNTH-SIM010-CMP",
        "--attempt-id",
        "SYNTH-SIM010-ATTEMPT",
        "--threshold-ticks",
        "740",
        "--backtest-replay",
        "--replay-database",
        str(tmp_path / "replay.sqlite3"),
        "--replay-run-id",
        "SYNTH-CMP-RUN",
        "--replay-account-id",
        "SYNTH-CMP-ACC",
        "--report",
        str(report),
    ]
    completed = subprocess.run(
        command, check=False, capture_output=True, text=True, encoding="utf-8"
    )
    assert completed.returncode == 0, completed.stderr
    assert "对比证据摘要：" in completed.stdout
    text = report.read_text(encoding="utf-8")
    assert "## 回测与模拟盘表现对比（本地合成）" in text
    assert "不构成一致性断言" in text
