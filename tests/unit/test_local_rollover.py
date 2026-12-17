from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from poc.backtest.local_rollover import (
    ROLLOVER_FORMAT,
    RolloverRejected,
    render_rollover_markdown,
    rollover_digest,
    rollover_evidence,
    simulate_contract_rollover,
)
from poc.replay.synthetic_matching import SyntheticBar

ROOT = Path(__file__).resolve().parents[2]
SHANGHAI = timezone(timedelta(hours=8))
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量\n"


def _bar(symbol: str, day: str, close: str, volume: int = 1000) -> SyntheticBar:
    year, month, date_part = (int(part) for part in day.split("-"))
    moment = datetime(year, month, date_part, 15, 0, tzinfo=SHANGHAI)
    price = Decimal(close)
    return SyntheticBar(symbol, moment, moment, price, price, price, price, volume)


def _old() -> list[SyntheticBar]:
    return [
        _bar("SYN_IC2406", "2021-01-04", "100"),
        _bar("SYN_IC2406", "2021-01-05", "101"),
        _bar("SYN_IC2406", "2021-01-06", "102"),
        _bar("SYN_IC2406", "2021-01-07", "103"),
    ]


def _new() -> list[SyntheticBar]:
    return [
        _bar("SYN_IC2409", "2021-01-04", "110"),
        _bar("SYN_IC2409", "2021-01-05", "111"),
        _bar("SYN_IC2409", "2021-01-06", "112"),
        _bar("SYN_IC2409", "2021-01-07", "113"),
    ]


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "scripts" / "run_local_rollover.py"),
            *args,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _csv(path: Path, code: str, closes: tuple[str, ...]) -> Path:
    days = ("2021-01-04", "2021-01-05", "2021-01-06", "2021-01-07")
    rows = "".join(
        f"{day},{code},{close},{close},{close},{close},1000\n"
        for day, close in zip(days, closes, strict=True)
    )
    path.write_text(HEADER + rows, encoding="utf-8")
    return path


def test_rollover_decides_on_decision_close_and_executes_next_common_close():
    result = simulate_contract_rollover(
        _old(), _new(), decision_day="2021-01-04", units=2, fee_per_leg=3
    )
    assert result.old_contract == "SYN_IC2406"
    assert result.new_contract == "SYN_IC2409"
    assert result.decision_day == "2021-01-04"
    assert result.execution_day == "2021-01-05"
    assert result.units == 2
    assert result.fee_per_leg == 3
    assert result.decision_old_close == Decimal(100)
    assert result.decision_new_close == Decimal(110)
    assert result.old_exit_price == Decimal(101)
    assert result.new_entry_price == Decimal(111)
    assert result.price_difference == Decimal(10)
    assert result.cash_flow_before_fees == Decimal(-20)
    assert result.total_fees == 6
    assert result.net_cash_flow == Decimal(-26)


def test_rollover_skips_days_missing_in_either_contract():
    new = [
        _bar("SYN_IC2409", "2021-01-04", "110"),
        _bar("SYN_IC2409", "2021-01-06", "112"),
        _bar("SYN_IC2409", "2021-01-07", "113"),
    ]
    result = simulate_contract_rollover(_old(), new, decision_day="2021-01-04")
    assert result.execution_day == "2021-01-06"
    assert result.old_exit_price == Decimal(102)
    assert result.new_entry_price == Decimal(112)


def test_decision_day_at_last_common_day_is_rejected():
    with pytest.raises(RolloverRejected, match="no common trading day after decision day"):
        simulate_contract_rollover(_old(), _new(), decision_day="2021-01-07")


@pytest.mark.parametrize(
    ("day", "message"),
    [
        ("2021-01-03", "not a common trading day"),
        ("2020-12-31", "not a common trading day"),
        ("2021-1-4", "must be YYYY-MM-DD"),
        ("not-a-date", "must be YYYY-MM-DD"),
        (20210104, "must be YYYY-MM-DD"),
    ],
)
def test_decision_day_must_be_common_trading_day(day, message):
    with pytest.raises(RolloverRejected, match=message):
        simulate_contract_rollover(_old(), _new(), decision_day=day)


def test_future_bars_after_execution_do_not_change_result():
    base = simulate_contract_rollover(
        _old(), _new(), decision_day="2021-01-04", units=3, fee_per_leg=2
    )
    old = _old() + [_bar("SYN_IC2406", "2021-01-08", "999"), _bar("SYN_IC2406", "2021-01-11", "1")]
    new = _new() + [_bar("SYN_IC2409", "2021-01-08", "5"), _bar("SYN_IC2409", "2021-01-11", "500")]
    extended = simulate_contract_rollover(
        old, new, decision_day="2021-01-04", units=3, fee_per_leg=2
    )
    assert extended == base
    assert rollover_digest(extended) == rollover_digest(base)


def test_input_validation_rejects_bad_bars_and_parameters():
    with pytest.raises(RolloverRejected, match="old bars must be a sequence"):
        simulate_contract_rollover("not-bars", _new(), decision_day="2021-01-04")
    with pytest.raises(RolloverRejected, match="new bars must not be empty"):
        simulate_contract_rollover(_old(), [], decision_day="2021-01-04")
    with pytest.raises(RolloverRejected, match="must be SyntheticBar items"):
        simulate_contract_rollover([{"close": "1"}], _new(), decision_day="2021-01-04")
    mixed = _old() + [_bar("SYN_IC2406", "2021-01-08", "1")]
    mixed[1] = _bar("SYN_IC2409", "2021-01-05", "101")
    with pytest.raises(RolloverRejected, match="old bars must use one contract"):
        simulate_contract_rollover(mixed, _new(), decision_day="2021-01-04")
    unsorted = list(reversed(_old()))
    with pytest.raises(RolloverRejected, match="strictly ordered"):
        simulate_contract_rollover(unsorted, _new(), decision_day="2021-01-04")
    duplicated = _old()
    duplicated[2] = _bar("SYN_IC2406", "2021-01-05", "102")
    with pytest.raises(RolloverRejected, match="strictly ordered"):
        simulate_contract_rollover(duplicated, _new(), decision_day="2021-01-04")
    with pytest.raises(RolloverRejected, match="old and new contracts must differ"):
        simulate_contract_rollover(_old(), _old(), decision_day="2021-01-04")
    for units in (0, -1, True, "1", 10**12):
        with pytest.raises(RolloverRejected, match="units must be a positive integer"):
            simulate_contract_rollover(_old(), _new(), decision_day="2021-01-04", units=units)
    for fee in (-1, True, "1", 10**12):
        with pytest.raises(RolloverRejected, match="fee_per_leg must be a non-negative integer"):
            simulate_contract_rollover(_old(), _new(), decision_day="2021-01-04", fee_per_leg=fee)


def test_evidence_is_canonical_and_digest_is_sensitive():
    base = simulate_contract_rollover(
        _old(), _new(), decision_day="2021-01-04", units=2, fee_per_leg=3
    )
    payload = json.loads(rollover_evidence(base))
    assert payload == {
        "format": ROLLOVER_FORMAT,
        "old_contract": "SYN_IC2406",
        "new_contract": "SYN_IC2409",
        "decision_day": "2021-01-04",
        "execution_day": "2021-01-05",
        "units": 2,
        "fee_per_leg": 3,
        "decision_closes": ["100", "110"],
        "execution_prices": ["101", "111"],
        "price_difference": "10",
        "cash_flow_before_fees": "-20",
        "total_fees": 6,
        "net_cash_flow": "-26",
    }
    assert rollover_evidence(base) == json.dumps(
        payload, sort_keys=True, separators=(",", ":")
    ).encode("ascii")
    assert rollover_digest(base) == rollover_digest(
        simulate_contract_rollover(
            _old(), _new(), decision_day="2021-01-04", units=2, fee_per_leg=3
        )
    )
    assert len(rollover_digest(base)) == 64
    other_fee = simulate_contract_rollover(
        _old(), _new(), decision_day="2021-01-04", units=2, fee_per_leg=4
    )
    assert rollover_digest(other_fee) != rollover_digest(base)
    with pytest.raises(RolloverRejected, match="LocalRolloverResult"):
        rollover_evidence("not-a-result")


def test_render_markdown_states_boundary_schedule_and_amounts():
    result = simulate_contract_rollover(
        _old(), _new(), decision_day="2021-01-04", units=2, fee_per_leg=3
    )
    text = render_rollover_markdown(result)
    assert text.startswith("## 合约换月（本地合成机制）\n")
    assert "不构成 BT-006 正式验收" in text
    assert "`SYN_IC2406` → `SYN_IC2409`" in text
    assert "- 决策日 / 执行日：2021-01-04 / 2021-01-05" in text
    assert "- 决策日收盘：旧 100 / 新 110" in text
    assert "- 执行日收盘：旧平仓价 101 / 新开仓价 111" in text
    assert "- 单位：2；单腿费用：3；两腿合计费用：6" in text
    assert "- 价差（新开仓价 − 旧平仓价）：10" in text
    assert "- 换月前现金净变化：-20" in text
    assert "- 扣费后净现金变化：-26" in text
    assert f"换月证据摘要：`{rollover_digest(result)}`" in text
    with pytest.raises(RolloverRejected, match="LocalRolloverResult"):
        render_rollover_markdown(object())


def test_cli_runs_from_two_csvs_writes_output_and_rejects_errors(tmp_path):
    old_csv = _csv(tmp_path / "old.csv", "600000", ("100", "101", "102", "103"))
    new_csv = _csv(tmp_path / "new.csv", "600001", ("110", "111", "112", "113"))

    stdout_run = _cli(
        "--old-csv",
        str(old_csv),
        "--new-csv",
        str(new_csv),
        "--decision-day",
        "2021-01-04",
        "--units",
        "2",
        "--fee-per-leg",
        "3",
    )
    assert stdout_run.returncode == 0, stdout_run.stderr
    assert "## 合约换月（本地合成机制）" in stdout_run.stdout
    assert "- 扣费后净现金变化：-26" in stdout_run.stdout

    output = tmp_path / "out" / "rollover.md"
    file_run = _cli(
        "--old-csv",
        str(old_csv),
        "--new-csv",
        str(new_csv),
        "--decision-day",
        "2021-01-04",
        "--units",
        "2",
        "--fee-per-leg",
        "3",
        "--output",
        str(output),
    )
    assert file_run.returncode == 0, file_run.stderr
    assert "换月证据摘要：" in file_run.stdout
    assert f"已写入：{output}" in file_run.stdout
    assert output.read_text(encoding="utf-8").startswith("## 合约换月（本地合成机制）\n")

    last_day = _cli(
        "--old-csv",
        str(old_csv),
        "--new-csv",
        str(new_csv),
        "--decision-day",
        "2021-01-07",
    )
    assert last_day.returncode == 2
    assert "no common trading day after decision day" in last_day.stderr

    negative_fee = _cli(
        "--old-csv",
        str(old_csv),
        "--new-csv",
        str(new_csv),
        "--decision-day",
        "2021-01-04",
        "--fee-per-leg",
        "-1",
    )
    assert negative_fee.returncode == 2
    assert "non-negative integer" in negative_fee.stderr

    missing = _cli(
        "--old-csv",
        str(tmp_path / "missing.csv"),
        "--new-csv",
        str(new_csv),
        "--decision-day",
        "2021-01-04",
    )
    assert missing.returncode == 2
    assert "错误：" in missing.stderr

    bad_args = _cli("--old-csv", str(old_csv))
    assert bad_args.returncode == 2
