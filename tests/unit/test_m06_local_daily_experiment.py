from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from poc.backtest.synthetic_close_accounting import FixedThreshold
from poc.research.local_daily_experiment import (
    RESULT_FORMAT,
    LocalExperimentRejected,
    run_registered_local_experiment,
)
from poc.research.synthetic_experiment_register import (
    OutcomeKind,
    SyntheticExperimentRegister,
)

SHANGHAI = timezone(timedelta(hours=8))
HEADER = "日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,振幅,涨跌幅,涨跌额,换手率\n"
ROWS = (
    "2021-01-04,600000,7.28,7.30,7.37,7.19,629069,606364960.0,2.46,0.14,0.01,0.21\n"
    "2021-01-05,600000,7.32,7.32,7.32,7.16,538592,517135744.0,2.18,-0.14,-0.01,0.18\n"
    "2021-01-06,600000,7.31,7.40,7.40,7.25,410000,299000000.0,1.36,-0.41,-0.03,0.14\n"
    "2021-01-07,600000,7.40,7.20,7.41,7.18,390000,281000000.0,1.20,-0.50,-0.04,0.12\n"
)
CONFIG = FixedThreshold(initial_cash=1_000_000, threshold_ticks=735, fee_per_change=100)


def write_csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(HEADER + ROWS, encoding="utf-8")
    return path


def test_completed_attempt_persists_protocol_evidence_and_outcome(tmp_path):
    path = write_csv(tmp_path)
    db = tmp_path / "register.sqlite"
    outcome, evidence_id = run_registered_local_experiment(
        path,
        register_path=db,
        protocol_id="SYNTH-LOCAL-CLOSE-1",
        attempt_id="SYNTH-ATTEMPT-1",
        config=CONFIG,
    )

    assert outcome.kind is OutcomeKind.COMPLETED
    assert evidence_id == outcome.detail
    register = SyntheticExperimentRegister(db)
    payload = json.loads(register.evidence(evidence_id))
    assert payload[0] == RESULT_FORMAT
    assert len(payload[3]) == 4
    records = register.attempts("SYNTH-LOCAL-CLOSE-1")
    assert [(r.attempt_id, r.outcome.kind) for r in records] == [
        ("SYNTH-ATTEMPT-1", OutcomeKind.COMPLETED)
    ]


def test_repeat_attempt_is_idempotent_and_conflicting_reuse_is_rejected(tmp_path):
    path = write_csv(tmp_path)
    db = tmp_path / "register.sqlite"
    first = run_registered_local_experiment(
        path,
        register_path=db,
        protocol_id="SYNTH-LOCAL-CLOSE-1",
        attempt_id="SYNTH-ATTEMPT-1",
        config=CONFIG,
    )
    second = run_registered_local_experiment(
        path,
        register_path=db,
        protocol_id="SYNTH-LOCAL-CLOSE-1",
        attempt_id="SYNTH-ATTEMPT-1",
        config=CONFIG,
    )
    assert first == second

    with pytest.raises(Exception, match="existing registration differs|differs"):
        run_registered_local_experiment(
            path,
            register_path=db,
            protocol_id="SYNTH-LOCAL-CLOSE-1",
            attempt_id="SYNTH-ATTEMPT-1",
            config=FixedThreshold(initial_cash=2_000_000, threshold_ticks=735, fee_per_change=0),
        )


def test_window_shorter_than_two_days_is_refused_before_registration(tmp_path):
    path = write_csv(tmp_path)
    db = tmp_path / "register.sqlite"
    moment = datetime(2021, 1, 6, 15, 0, tzinfo=SHANGHAI)
    with pytest.raises(LocalExperimentRejected, match="at least two"):
        run_registered_local_experiment(
            path,
            register_path=db,
            protocol_id="SYNTH-LOCAL-CLOSE-1",
            attempt_id="SYNTH-ATTEMPT-1",
            config=CONFIG,
            start=moment,
            end=moment,
        )
    assert not db.exists()


REAL_CSV = Path(r"D:\操盘\_bt\data\600000.csv")


@pytest.mark.skipif(not REAL_CSV.is_file(), reason="local daily export is not present")
def test_real_export_registers_a_windowed_attempt(tmp_path):
    outcome, evidence_id = run_registered_local_experiment(
        REAL_CSV,
        register_path=tmp_path / "register.sqlite",
        protocol_id="SYNTH-LOCAL-REAL-1",
        attempt_id="SYNTH-LOCAL-REAL-ATTEMPT-1",
        config=FixedThreshold(initial_cash=1_000_000, threshold_ticks=800, fee_per_change=1),
        start=datetime(2025, 1, 2, 15, 0, tzinfo=SHANGHAI),
        end=datetime(2025, 3, 1, 15, 0, tzinfo=SHANGHAI),
    )
    assert outcome.kind is OutcomeKind.COMPLETED
    payload = json.loads(
        SyntheticExperimentRegister(tmp_path / "register.sqlite").evidence(evidence_id)
    )
    assert payload[3][0][0] == "SYNTH-600000"
    assert 30 < len(payload[3]) < 50
