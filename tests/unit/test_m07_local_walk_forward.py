"""Walk-forward OOS evaluation of the local daily close fixture (BT-007/BT-008 slice)."""

from __future__ import annotations

import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from poc.backtest.local_daily_close import run_local_close_backtest
from poc.backtest.local_daily_walk_forward import (
    WalkForwardRejected,
    render_walk_forward_markdown,
    run_walk_forward,
    walk_forward_digest,
    walk_forward_evidence,
)
from poc.backtest.synthetic_close_accounting import FixedThreshold

ROOT = Path(__file__).resolve().parents[2]

CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=700, fee_per_change=100)
THRESHOLDS = (650, 700, 750)
CLOSES = (
    "6.60",
    "6.80",
    "6.60",
    "6.90",
    "7.10",
    "6.70",
    "6.50",
    "7.30",
    "6.90",
    "6.60",
    "7.20",
    "7.40",
    "6.50",
    "6.80",
)
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"


def _csv(tmp_path, closes=CLOSES):
    rows = [
        f"2026-01-{day:02d},600000,{close},{close},{close},{close},1000\n"
        for day, close in enumerate(closes, start=5)
    ]
    path = tmp_path / "600000.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER + "".join(rows), encoding="utf-8")
    return path


def test_walk_forward_scores_test_windows_without_overlap(tmp_path):
    path = _csv(tmp_path)
    store = tmp_path / "wf.sqlite"
    result = run_walk_forward(
        path,
        store_path=store,
        config=CONFIG,
        train_days=4,
        test_days=3,
        thresholds=THRESHOLDS,
    )

    assert result.thresholds == THRESHOLDS
    assert len(result.folds) == 3
    for previous, current in zip(result.folds, result.folds[1:], strict=False):
        assert previous.test_end < current.test_start
    for fold in result.folds:
        assert fold.train_end < fold.test_start
        assert fold.selected_threshold_ticks in THRESHOLDS
        assert fold.train_start.isoformat(timespec="microseconds") < fold.train_end.isoformat(
            timespec="microseconds"
        )
        measured = run_local_close_backtest(
            path,
            store_path=store,
            config=FixedThreshold(
                initial_cash=CONFIG.initial_cash,
                threshold_ticks=fold.selected_threshold_ticks,
                fee_per_change=CONFIG.fee_per_change,
            ),
            start=fold.test_start,
            end=fold.test_end,
        )
        assert fold.test_return == measured.total_return
        for threshold in THRESHOLDS:
            train = run_local_close_backtest(
                path,
                store_path=store,
                config=FixedThreshold(
                    initial_cash=CONFIG.initial_cash,
                    threshold_ticks=threshold,
                    fee_per_change=CONFIG.fee_per_change,
                ),
                start=fold.train_start,
                end=fold.train_end,
            )
            assert fold.train_return >= train.total_return
    assert walk_forward_digest(result) == sha256(walk_forward_evidence(result)).hexdigest()


def test_future_bars_do_not_change_earlier_folds(tmp_path):
    baseline = run_walk_forward(
        _csv(tmp_path / "a"),
        store_path=tmp_path / "a.sqlite",
        config=CONFIG,
        train_days=4,
        test_days=3,
        thresholds=THRESHOLDS,
    )
    later = _csv(tmp_path / "b", closes=CLOSES[:11] + ("8.50",) + CLOSES[12:])
    changed = run_walk_forward(
        later,
        store_path=tmp_path / "b.sqlite",
        config=CONFIG,
        train_days=4,
        test_days=3,
        thresholds=THRESHOLDS,
    )
    assert baseline.folds[0] == changed.folds[0]
    assert baseline.folds[1] == changed.folds[1]
    assert baseline.folds[-1].test_return != changed.folds[-1].test_return


def test_walk_forward_rejects_invalid_windows_and_thresholds(tmp_path):
    path = _csv(tmp_path)
    with pytest.raises(WalkForwardRejected, match="at least two trading days"):
        run_walk_forward(
            path,
            store_path=tmp_path / "s.sqlite",
            config=CONFIG,
            train_days=1,
            test_days=3,
            thresholds=THRESHOLDS,
        )
    with pytest.raises(WalkForwardRejected, match="at least one threshold"):
        run_walk_forward(
            path,
            store_path=tmp_path / "s.sqlite",
            config=CONFIG,
            train_days=4,
            test_days=3,
            thresholds=(),
        )
    with pytest.raises(WalkForwardRejected, match="not enough trading days"):
        run_walk_forward(
            path,
            store_path=tmp_path / "s.sqlite",
            config=CONFIG,
            train_days=9,
            test_days=9,
            thresholds=THRESHOLDS,
        )


def test_render_walk_forward_markdown_lists_folds_and_oos_summary(tmp_path):
    result = run_walk_forward(
        _csv(tmp_path),
        store_path=tmp_path / "wf.sqlite",
        config=CONFIG,
        train_days=4,
        test_days=3,
        thresholds=THRESHOLDS,
    )
    text = render_walk_forward_markdown(result)
    assert text.startswith("## 样本外 Walk-Forward（本地合成夹具）")
    assert "训练 / 测试交易日：4 / 3；候选阈值（跳）：650、700、750" in text
    assert "2026-01-" in text
    assert "样本外测试折数：3" in text
    assert walk_forward_digest(result) in text
    assert "不是正式 BT-007/BT-008 验收" in text


def test_cli_walk_forward_flag_appends_section(tmp_path):
    csv = _csv(tmp_path)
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
            str(csv),
            "--database",
            str(database),
            "--protocol-id",
            "SYNTH-WF-1",
            "--attempt-id",
            "SYNTH-WF-ATTEMPT-1",
            "--initial-cash",
            "1000000",
            "--threshold-ticks",
            "700",
            "--fee-per-change",
            "100",
            "--report",
            str(report_path),
            "--walk-forward",
            "--train-days",
            "4",
            "--test-days",
            "3",
            "--thresholds",
            "650,700,750",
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
    assert "样本外证据摘要：" in completed.stdout
    text = report_path.read_text(encoding="utf-8")
    assert "## 样本外 Walk-Forward（本地合成夹具）" in text
    assert "SYNTH-WF-1" in text
