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

from . import test_r1_lab_mission as stock

lab = stock.lab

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


@pytest.fixture
def stock_case(lab, tmp_path, request):
    from poc.data.synthetic_ohlcv import FrozenOHLCVStore
    from poc.scheduler.agent_roster import AgentId

    def mock(req, messages):
        if req.role is AgentId.A02:
            return stock.response({"ref": req.refs[0], "method": "MOMENTUM"})
        if req.role is AgentId.A04:
            return stock.response({"operator": "MOMENTUM", "window": 2})
        return stock.picker("000001")(req, messages)

    prices, volume = getattr(request, "param", ((10, 10.5, 11), 100))
    dates = tuple(day + timedelta(days=7) for day in lab[3])
    with (tmp_path / "data/000001.csv").open("a", encoding="utf8") as out:
        for day, p, lots in zip(dates, prices, (100, 100, volume), strict=True):
            out.write(f"{day.date()},000001,{p},{p},{p},{p},{lots}\n")
    runner = lab[2]("r105", mock, oos_sessions=dates)
    runner.start()
    for _ in range(5):
        state = runner.tick()
    assert state.status == "BACKTESTED"
    journal, control, _, _ = lab
    return (
        journal,
        FrozenOHLCVStore(tmp_path / "bars.db"),
        tmp_path / "events.db",
        state.task_id,
    ), control


def _read_replay(path, sql):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


def test_v33_t25_account_clock_and_pit(stock_case, monkeypatch):
    from poc.replay import lab_stock_replay as event
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister

    args, _ = stock_case
    source = Path(args[0].engine.url.database)
    before = [p.read_bytes() for p in (source, args[1].path)]
    decisions = []
    target, read = event.target_units, SyntheticExperimentRegister.evidence
    result_ref = args[0].load(args[3]).result

    def signal(code, bars, *, decision_time, **kw):
        assert bars[0].available_at < bars[1].available_at == decision_time
        decisions.append(decision_time)
        return target(code, bars, decision_time=decision_time, **kw)

    def evidence(register, digest):
        if digest == result_ref:
            assert len(set(decisions)) == 2
        return read(register, digest)

    monkeypatch.setattr(event, "target_units", signal)
    monkeypatch.setattr(SyntheticExperimentRegister, "evidence", evidence)
    data = event.replay_stock_fixture(*args)["replay"]
    assert data["comparison"] == {
        "status": "EXACT",
        "tolerance_ticks": 0,
        "reason": "SAME_NEXT_CLOSE_INTEGER_TICKS",
    }
    assert data["g7a"] == "NOT_RUN" and data["admission"] == "INELIGIBLE"
    assert data["events"][1]["pending"]["ordinal"] == 2
    assert data["events"][2]["lots"][0]["price"] == 1100
    assert data["window"]["rows"][-1]["cash"] == 8893
    assert _read_replay(args[2], "SELECT consumed FROM synthetic_replay_clock") == [(3,)]
    assert _read_replay(args[2], "SELECT quantity FROM synthetic_positions") == [(1,)]
    assert _read_replay(args[2], "SELECT status FROM m02_synthetic_order_state") == [("MATCHED",)]
    assert before == [p.read_bytes() for p in (source, args[1].path)]


@pytest.mark.parametrize(
    "stock_case,reason",
    [(((10, 10.5, 12), 100), "LIMIT_UP")],
    indirect=["stock_case"],
)
def test_v33_t25_no_phantom_fee_on_rejection(stock_case, reason):
    from poc.replay.lab_stock_replay import replay_stock_fixture

    args, _ = stock_case
    replay = replay_stock_fixture(*args)["replay"]
    assert replay["window"]["fees"] == 0
    assert replay["events"][-1]["rejection"] == reason
    assert _read_replay(args[2], "SELECT status,reason_code FROM m02_synthetic_order_state") == [
        ("REJECTED", reason)
    ]
    assert _read_replay(args[2], "SELECT count(*) FROM synthetic_fills") == [(0,)]


def test_v33_t25_suspension_at_the_execution_boundary(stock_case, tmp_path):
    """The upstream scan excludes zero volume. Exercise the executor on its own clock."""
    from dataclasses import replace

    from poc.replay.lab_stock_replay import StockReplay, target_units
    from poc.replay.stock_events import apply_day, project_day
    from poc.replay.stock_gate import StockGate

    args, _ = stock_case
    run = StockReplay(*args)
    plan = run.plan
    run.close()
    original = plan.snapshots[-1]
    halted = replace(original, bar=replace(original.bar, volume_lots=0))
    snaps = (*plan.snapshots[:2], halted)
    db = tmp_path / "halt.db"
    runtime = SyntheticReplayRuntime(db)
    gate = StockGate(args[0].engine, db)
    last = previous = None
    with gate.transaction(gate.fence()) as tx:
        runtime.freeze_stock(tx.conn, RUN, ACCOUNT, 10000, snaps)
        for sequence, item in enumerate(snaps, 1):
            event, fill = project_day(
                plan.rules, sequence, previous, item, last, target_units, final=sequence == 3
            )
            apply_day(tx, runtime, RUN, ACCOUNT, item, last, event, fill)
            last, previous = event, item.bar
    gate.close()
    assert last["rejection"] == "SUSPENDED"
    assert last["row"]["fee"] == last["row"]["fill_units"] == 0
    assert _read_replay(db, "SELECT status,reason_code FROM m02_synthetic_order_state") == [
        ("REJECTED", "SUSPENDED")
    ]
    assert not _read_replay(db, "SELECT * FROM synthetic_fills")
    assert runtime.ledger.snapshot(ACCOUNT).cash == 10000


def test_v33_t25_stop_blocks_existing_path(stock_case):
    from poc.replay.lab_stock_replay import replay_stock_fixture
    from poc.security.control import OperationBlocked

    args, control = stock_case
    control.stop(actor="test", reason="stop before replay")
    with pytest.raises(OperationBlocked):
        replay_stock_fixture(*args)


@pytest.mark.parametrize("boundary", [1, 2, 3])
def test_v33_t25_restart_before_after_fill_and_stop(stock_case, boundary):
    from poc.replay.lab_stock_replay import StockReplay, replay_stock_fixture
    from poc.security.control import OperationBlocked

    args, control = stock_case
    journal, store, db, task = args
    clean = replay_stock_fixture(journal, store, db.with_name("clean.db"), task)
    run = StockReplay(*args)
    old = run.claim()
    with pytest.raises(ValueError, match="lease"):
        run.claim()
    for n in range(1, boundary + 1):
        assert run.step(old, n)
    assert not run.step(old, boundary)
    with pytest.raises(ValueError):
        run.step(old, boundary + 2)
    before = db.read_bytes()
    stop = control.stop(actor="test", reason="interrupt replay")
    with pytest.raises(OperationBlocked):
        run.step(old, min(3, boundary + 1))
    with pytest.raises(OperationBlocked):
        replay_stock_fixture(*args)
    assert before == db.read_bytes()
    run.close()
    control.acknowledge_stopped(service_id="scheduler", fencing_token=stop.fencing_token)
    control.recover(actor="test", reason="resume test", human_confirmed=True)
    resumed = StockReplay(*args)
    with pytest.raises(OperationBlocked):
        resumed.claim(fencing_token=old.fence)
    new = resumed.claim()
    with pytest.raises(OperationBlocked):
        resumed.step(old, 1)
    for n in range(boundary + 1, 4):
        assert resumed.step(new, n)
    assert resumed.finish(new) == clean
    resumed.release(new)
    resumed.close()
    assert replay_stock_fixture(*args) == clean
    assert _read_replay(db, "SELECT count(*) FROM synthetic_fills") == [(1,)]
    assert _read_replay(db, "SELECT count(*) FROM m02_synthetic_order_intent") == [(1,)]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE lab_stock_checkpoint SET digest='bad'",
        "UPDATE lab_stock_events SET payload=X'7B7D' WHERE sequence=2",
        "UPDATE synthetic_accounts SET cash='0'",
        "DELETE FROM synthetic_ledger_entries",
        "UPDATE m02_synthetic_order_state SET status='RECORDED'",
        "UPDATE synthetic_replay_clock SET consumed=1",
        "DELETE FROM lab_stock_checkpoint",
        "DELETE FROM lab_stock_replays",
    ],
)
def test_v33_t25_corrupt_progress_not_repaired(stock_case, sql):
    from poc.replay.lab_stock_replay import replay_stock_fixture

    args, _ = stock_case
    replay_stock_fixture(*args)
    with closing(sqlite3.connect(args[2])) as db, db:
        assert db.execute(sql).rowcount == 1
    before = args[2].read_bytes()
    with pytest.raises(ValueError):
        replay_stock_fixture(*args)
    assert args[2].read_bytes() == before


def test_v33_t25_stale_lease_and_mid_fill_rollback(stock_case, monkeypatch):
    from poc.replay import lab_stock_replay as event

    args, _ = stock_case
    run = event.StockReplay(*args)
    now = datetime.now(UTC)
    monkeypatch.setattr(event, "_now", lambda: now)
    old = run.claim(ttl=timedelta(seconds=1))
    run.step(old, 1)
    run.step(old, 2)
    now += timedelta(seconds=2)
    with pytest.raises(ValueError, match="lease"):
        run.step(old, 3)
    lease = run.claim()
    with pytest.raises(ValueError, match="lease"):
        run.step(old, 3)
    with pytest.raises(ValueError):
        run.finish(lease)
    with monkeypatch.context() as patch:
        advance = SyntheticReplayRuntime.advance_stock

        def interrupted(*args, **kw):
            assert advance(*args, **kw)
            raise RuntimeError("interrupted")

        patch.setattr(SyntheticReplayRuntime, "advance_stock", interrupted)
        with pytest.raises(RuntimeError, match="interrupted"):
            run.step(lease, 3)
    assert _read_replay(args[2], "SELECT consumed FROM synthetic_replay_clock") == [(2,)]
    assert _read_replay(args[2], "SELECT status FROM m02_synthetic_order_state") == [("RECORDED",)]
    assert not _read_replay(args[2], "SELECT * FROM synthetic_fills")
    assert run.step(lease, 3)
    assert run.finish(lease)["replay"]["window"]["fees"] == 7
    run.release(lease)
    run.close()


def test_v33_t25_common_ledger_error_cannot_match_itself(stock_case, monkeypatch):
    from poc.replay.lab_stock_replay import StockReplay

    args, _ = stock_case
    apply = SyntheticReplayRuntime._apply_fill

    def miss_fee(conn, account_id, fill, **kw):
        apply(conn, account_id, fill, **kw)
        conn.execute(
            "UPDATE synthetic_accounts SET cash='8900.00000000' WHERE account_id=?", (account_id,)
        )

    with closing(StockReplay(*args)) as run:
        lease = run.claim()
        run.step(lease, 1)
        run.step(lease, 2)
        monkeypatch.setattr(SyntheticReplayRuntime, "_apply_fill", staticmethod(miss_fee))
        with pytest.raises(ValueError, match="cash"):
            run.step(lease, 3)
    assert _read_replay(args[2], "SELECT consumed FROM synthetic_replay_clock") == [(2,)]
    assert not _read_replay(args[2], "SELECT * FROM synthetic_fills")


def test_v33_t25_pinned_code_invalidated_before_order(stock_case):
    from poc.replay.lab_stock_replay import StockReplay

    args, _ = stock_case
    with closing(StockReplay(*args)) as run:
        lease = run.claim()
        run.step(lease, 1)
        with closing(sqlite3.connect(args[0].engine.url.database)) as db, db:
            assert (
                db.execute("UPDATE local_strategy_versions SET message=?", ("0" * 64,)).rowcount
                == 1
            )
        with pytest.raises(ValueError, match="version"):
            run.step(lease, 2)
    assert not _read_replay(args[2], "SELECT * FROM m02_synthetic_order_intent")


def test_v33_t25_explain_incompatible_trade(stock_case, monkeypatch):
    from poc.replay import lab_stock_replay as event

    args, _ = stock_case
    monkeypatch.setattr(event, "target_units", lambda *a, **kw: 0)
    with pytest.raises(ValueError, match="at 2: next_target, tolerance=0"):
        event.replay_stock_fixture(*args)
    assert not _read_replay(args[2], "SELECT * FROM lab_stock_replays")
    assert not _read_replay(args[2], "SELECT * FROM synthetic_fills")


def test_v33_t25_live_stop_after_audit_freeze(lab, tmp_path, monkeypatch):
    from poc.audit import lab_stock_review
    from poc.audit.synthetic_review import SyntheticReviewLedger
    from poc.data.synthetic_ohlcv import FrozenOHLCVStore
    from poc.research.local_strategy_registry import LocalStrategyRegistry
    from poc.research.synthetic_experiment_register import SyntheticExperimentRegister
    from poc.security.control import OperationBlocked

    env = stock._f1_setup(lab, tmp_path)
    archive = stock._f1_runner(lab, env, "frozenstop", stock._t03_mock).run()["archives"][0]
    journal, control, _, _ = lab
    source = tmp_path / "tasks.db"
    reviews = SyntheticReviewLedger(tmp_path / "review.db")
    replay = lab_stock_review.replay_stock_fixture
    counts = []

    def interrupt(*args, **kw):
        control.stop(actor="test", reason="stop after frozen copy")
        try:
            return replay(*args, **kw)
        finally:
            path = args[2]
            for table in ("m02_synthetic_order_intent", "synthetic_fills"):
                rows = []
                if path.exists() and _read_replay(
                    path, f"SELECT name FROM sqlite_master WHERE name='{table}'"
                ):
                    rows = _read_replay(path, f"SELECT * FROM {table}")
                counts.append(len(rows))

    monkeypatch.setattr(lab_stock_review, "replay_stock_fixture", interrupt)
    with pytest.raises(OperationBlocked):
        lab_stock_review.review_stock_archive(
            journal,
            SyntheticExperimentRegister(source),
            LocalStrategyRegistry(source),
            FrozenOHLCVStore(tmp_path / "bars.db"),
            reviews,
            archive,
            now=datetime.now(UTC),
        )
    assert counts == [0, 0] and reviews.verify() == 0
