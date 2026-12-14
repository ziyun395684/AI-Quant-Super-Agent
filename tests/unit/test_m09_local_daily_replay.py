import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from poc.backtest.local_daily_close import build_close_version
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.local_daily_replay import LocalReplayRejected, run_local_replay
from poc.replay.synthetic_ledger import SyntheticAccountLedger
from poc.replay.synthetic_runtime import ReplayRuntimeConflict, SyntheticReplayRuntime
from poc.research.synthetic_admission import (
    Finding,
    Gate,
    GateEvidence,
    check_research_evidence,
    prerequisite_digest,
)

SHANGHAI = timezone(timedelta(hours=8))
RUN = "SYNTH-LOCAL-REPLAY"
ACCOUNT = "SYNTH-LOCAL-ACCOUNT"
CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,715,720,725,710,1000,720000
2025-01-03,600000,721,735,740,720,1200,882000
2025-01-06,600000,736,690,740,680,900,621000
2025-01-07,600000,689,745,750,680,1100,819500
"""


def _csv(tmp_path: Path) -> Path:
    path = tmp_path / "600000.csv"
    path.write_text(CSV, encoding="utf-8")
    return path


LIMIT_CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,10.00,10.00,10.00,10.00,1000,10000
2025-01-03,600000,11.00,11.00,11.00,11.00,1000,11000
2025-01-06,600000,10.80,10.80,10.80,10.80,1000,10800
"""

SUSPENDED_CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,10.00,10.00,10.00,10.00,1000,10000
2025-01-03,600000,10.50,10.50,10.50,10.50,0,0
2025-01-06,600000,10.40,10.40,10.40,10.40,1000,10400
"""


def _write(tmp_path: Path, name: str, rows: str) -> Path:
    path = tmp_path / name
    path.write_text(rows, encoding="utf-8")
    return path


def test_limit_up_day_does_not_fill_a_buy(tmp_path: Path) -> None:
    source = _write(tmp_path, "limit.csv", LIMIT_CSV)

    def run(name: str, threshold: int, enforce: bool) -> str:
        return run_local_replay(
            source,
            database=tmp_path / f"{name}.sqlite",
            run_id=RUN,
            account_id=ACCOUNT,
            threshold_ticks=threshold,
            enforce_constraints=enforce,
        )

    enforced = run("enforced", 1100, True)
    without_signal = run("no-signal", 100_000, True)
    unconstrained = run("unconstrained", 1100, False)
    assert enforced == without_signal
    assert unconstrained != enforced


def test_suspended_day_never_fills_a_buy(tmp_path: Path) -> None:
    source = _write(tmp_path, "suspended.csv", SUSPENDED_CSV)

    def run(name: str, threshold: int, enforce: bool) -> str:
        return run_local_replay(
            source,
            database=tmp_path / f"{name}.sqlite",
            run_id=RUN,
            account_id=ACCOUNT,
            threshold_ticks=threshold,
            enforce_constraints=enforce,
        )

    enforced = run("enforced", 1050, True)
    without_signal = run("no-signal", 100_000, True)
    unconstrained = run("unconstrained", 1050, False)
    # The matcher also refuses zero-volume bars, so both paths leave the ledger empty.
    assert enforced == without_signal == unconstrained


def test_local_bars_complete_a_replay_run(tmp_path: Path) -> None:
    database = tmp_path / "replay.sqlite"
    digest = run_local_replay(_csv(tmp_path), database=database, run_id=RUN, account_id=ACCOUNT)
    assert len(digest) == 64 and digest.strip("0")


def test_repeated_run_returns_the_same_digest(tmp_path: Path) -> None:
    source, database = _csv(tmp_path), tmp_path / "replay.sqlite"
    first = run_local_replay(source, database=database, run_id=RUN, account_id=ACCOUNT)
    assert run_local_replay(source, database=database, run_id=RUN, account_id=ACCOUNT) == first


def test_same_bars_produce_the_same_digest_in_a_fresh_database(tmp_path: Path) -> None:
    source = _csv(tmp_path)
    first = run_local_replay(source, database=tmp_path / "a.sqlite", run_id=RUN, account_id=ACCOUNT)
    second = run_local_replay(
        source, database=tmp_path / "b.sqlite", run_id=RUN, account_id=ACCOUNT
    )
    assert first == second


def test_threshold_changes_the_ledger_and_the_digest(tmp_path: Path) -> None:
    source = _csv(tmp_path)
    low = run_local_replay(
        source,
        database=tmp_path / "low.sqlite",
        run_id=RUN,
        account_id=ACCOUNT,
        threshold_ticks=72000,
    )
    high = run_local_replay(
        source,
        database=tmp_path / "high.sqlite",
        run_id=RUN,
        account_id=ACCOUNT,
        threshold_ticks=74000,
    )
    assert low != high


def test_window_needs_two_trading_days(tmp_path: Path) -> None:
    day = datetime(2025, 1, 3, 15, tzinfo=SHANGHAI)
    with pytest.raises(LocalReplayRejected, match="at least two trading days"):
        run_local_replay(
            _csv(tmp_path),
            database=tmp_path / "window.sqlite",
            run_id=RUN,
            account_id=ACCOUNT,
            start=day,
            end=day + timedelta(minutes=1),
        )


def test_incomplete_run_cannot_supply_evidence(tmp_path: Path) -> None:
    database = tmp_path / "partial.sqlite"
    version, schedule = build_close_version(_csv(tmp_path))
    store = SyntheticSnapshotStore(database)
    snapshot_id = store.save(version.freeze((schedule[0][0],), as_of=schedule[0][1]))
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "1000000")
    runtime.clock.freeze(RUN, (snapshot_id,))
    with pytest.raises(ReplayRuntimeConflict, match="not complete"):
        runtime.completion_digest(RUN, account_id=ACCOUNT)


ROUND_TRIP_CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,10.10,10.20,10.30,10.00,1000,10200
2025-01-03,600000,10.25,10.50,10.60,10.20,1000,10500
2025-01-06,600000,10.45,10.10,10.50,10.00,1000,10100
"""

LIMIT_DOWN_CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,10.10,10.20,10.30,10.00,1000,10200
2025-01-03,600000,10.20,10.50,10.60,10.15,1000,10500
2025-01-06,600000,9.45,9.45,9.45,9.45,1000,9450
2025-01-07,600000,9.40,9.30,9.50,9.20,1000,9300
"""


def test_round_trip_buys_above_and_sells_below_the_threshold(tmp_path: Path) -> None:
    database = tmp_path / "round-trip.sqlite"
    run_local_replay(
        _write(tmp_path, "round-trip.csv", ROUND_TRIP_CSV),
        database=database,
        run_id=RUN,
        account_id=ACCOUNT,
        threshold_ticks=1050,
    )
    snapshot = SyntheticAccountLedger(database).snapshot(ACCOUNT)
    assert snapshot.ledger_entries == 2
    assert all(lots == 0 for _, lots, _ in snapshot.positions)
    assert snapshot.realized_pnl > 0


def test_limit_down_day_delays_a_sell(tmp_path: Path) -> None:
    source = _write(tmp_path, "limit-down.csv", LIMIT_DOWN_CSV)

    def run(name: str, enforce: bool) -> str:
        return run_local_replay(
            source,
            database=tmp_path / f"{name}.sqlite",
            run_id=RUN,
            account_id=ACCOUNT,
            threshold_ticks=1050,
            enforce_constraints=enforce,
        )

    enforced, unconstrained = run("enforced", True), run("unconstrained", False)
    assert enforced != unconstrained

    def sells(name: str) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(tmp_path / f"{name}.sqlite")) as conn:
            return conn.execute(
                "SELECT side, price FROM synthetic_ledger_entries ORDER BY sequence"
            ).fetchall()

    # The limit-down day is skipped; the sell waits for the next sellable day.
    assert sells("enforced") == [("BUY", "10.20000000"), ("SELL", "9.40000000")]
    assert sells("unconstrained") == [("BUY", "10.20000000"), ("SELL", "9.45000000")]


PAUSE_CSV = """日期,股票代码,开盘,收盘,最高,最低,成交量,成交额
2025-01-02,600000,10.00,10.20,10.30,10.00,1000,10200
2025-01-03,600000,10.25,10.50,10.60,10.20,1000,10500
2025-01-06,600000,9.40,9.55,9.60,9.35,1000,9550
2025-01-07,600000,10.30,10.50,10.55,10.25,1000,10500
"""


def test_drawdown_limit_pauses_further_orders(tmp_path: Path) -> None:
    source = _write(tmp_path, "pause.csv", PAUSE_CSV)

    def run(name: str, limit: str | None) -> tuple[str, list[tuple[str, str]]]:
        database = tmp_path / f"{name}.sqlite"
        digest = run_local_replay(
            source,
            database=database,
            run_id=RUN,
            account_id=ACCOUNT,
            initial_cash="15",
            threshold_ticks=1050,
            max_drawdown_pct=limit,
        )
        with closing(sqlite3.connect(database)) as conn:
            trades = conn.execute(
                "SELECT side, price FROM synthetic_ledger_entries ORDER BY sequence"
            ).fetchall()
        return digest, trades

    guarded_digest, guarded_trades = run("guarded", "0.04")
    plain_digest, plain_trades = run("plain", None)
    assert guarded_trades == [("BUY", "10.25000000"), ("SELL", "9.55000000")]
    assert plain_trades == [
        ("BUY", "10.25000000"),
        ("SELL", "9.55000000"),
        ("BUY", "10.30000000"),
    ]
    assert guarded_digest != plain_digest


def test_drawdown_limit_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(LocalReplayRejected, match="max_drawdown_pct must be positive"):
        run_local_replay(
            _csv(tmp_path),
            database=tmp_path / "bad-limit.sqlite",
            run_id=RUN,
            account_id=ACCOUNT,
            max_drawdown_pct="0",
        )


def test_local_replay_digest_satisfies_g7a_evidence(tmp_path: Path) -> None:
    digest = run_local_replay(
        _csv(tmp_path), database=tmp_path / "g7a.sqlite", run_id=RUN, account_id=ACCOUNT
    )
    now = datetime(2025, 1, 8, tzinfo=UTC)
    version = "a" * 64
    records = tuple(
        GateEvidence(gate, Finding.PASS, version, digest, now, now + timedelta(days=1))
        for gate in Gate
        if gate is not Gate.R
    )
    review = GateEvidence(
        Gate.R,
        Finding.PASS,
        version,
        "c" * 64,
        now,
        now + timedelta(days=1),
        prerequisite_digest(records),
    )
    assert check_research_evidence(version, (*records, review), now=now) == prerequisite_digest(
        records
    )
    assert next(r.artifact for r in records if r.gate is Gate.G7_A) == digest
