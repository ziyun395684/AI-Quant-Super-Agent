"""The LAB stock clock, cash account and checkpoint share a caller-owned transaction."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest

from poc.data.synthetic_ohlcv import FrozenOHLCV
from poc.replay.synthetic_ledger import LedgerRejected
from poc.replay.synthetic_matching import SyntheticBar, SyntheticFill
from poc.replay.synthetic_replay_clock import ReplayConflict
from poc.replay.synthetic_runtime import SyntheticReplayRuntime

RUN = "SYNTH-STOCK-RUN"
ACCOUNT = "SYNTH-STOCK-BOOK"
CASH = 10000
START = datetime(2026, 1, 5, 7, tzinfo=UTC)


def bar(day, ticks, volume=100):
    close = Decimal(ticks) / 100
    at = START + timedelta(days=day)
    record = SyntheticBar("SYN_ALPHA", at, at, close, close, close, close, volume)
    return FrozenOHLCV(1, START + timedelta(days=3), at, record, Decimal("0.01"))


BARS = bar(0, 1000), bar(1, 1020), bar(2, 1010, 0), bar(3, 1050)


def order(seq, side, ticks, fee):
    current = BARS[seq - 1]
    return SyntheticFill(
        sha256(current.snapshot_id.encode()).hexdigest(),
        "a" * 32,
        seq - 1,
        "SYN_ALPHA",
        side,
        2,
        Decimal(ticks),
        Decimal(fee),
        current.bar.event_time,
        current.snapshot_id,
    )


BUY = order(2, "BUY", 1020, 4)
SELL = order(4, "SELL", 1050, 6)
FILLS = [None, BUY, None, SELL]


def initialize(runtime, conn):
    conn.execute("BEGIN IMMEDIATE")
    digest = runtime.freeze_stock(conn, RUN, ACCOUNT, CASH, BARS)
    assert len(digest) == 64
    runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, [])


def step(runtime, conn, seq):
    return runtime.advance_stock(
        conn, RUN, seq, BARS[seq - 1], account_id=ACCOUNT, fill=FILLS[seq - 1]
    )


def test_v33_t25_atomic_clock_retry_and_reopen(tmp_path):
    path = tmp_path / "stock.db"
    runtime = SyntheticReplayRuntime(path)
    with closing(runtime._connect()) as conn:
        initialize(runtime, conn)
        assert step(runtime, conn, 1)
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        assert step(runtime, conn, 2)
        runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, FILLS[:2])
        conn.rollback()
    runtime = SyntheticReplayRuntime(path)
    assert runtime.clock.cursor(RUN).virtual_time == START
    assert runtime.ledger.snapshot(ACCOUNT).cash == CASH
    with closing(runtime._connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(ReplayConflict):
            step(runtime, conn, 3)
        assert step(runtime, conn, 2)
        conn.commit()
    runtime = SyntheticReplayRuntime(path)
    assert runtime.ledger.snapshot(ACCOUNT).cash == 7956
    assert runtime.ledger.snapshot(ACCOUNT).positions == (("SYN_ALPHA", 2, Decimal(1022)),)
    valuation = runtime.ledger.value(ACCOUNT, {"SYN_ALPHA": 1020})
    assert valuation.equity == 9996
    assert valuation.net_pnl == -4 and valuation.reconciliation_residual == 0
    with closing(runtime._connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, FILLS[:2])
        assert not step(runtime, conn, 2)
        with pytest.raises(ReplayConflict):
            runtime.advance_stock(conn, RUN, 2, BARS[1], account_id=ACCOUNT, fill=None)
        with pytest.raises(ReplayConflict):
            runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, [None, None])
        assert step(runtime, conn, 3)
        assert step(runtime, conn, 4)
        runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, FILLS)
        conn.commit()
    account = runtime.ledger.snapshot(ACCOUNT)
    assert account.cash == 10050
    assert account.realized_pnl == 50
    assert account.ledger_entries == 2
    assert runtime.clock.cursor(RUN).sequence == 4


def test_v33_t25_stock_cash_rejection_preserves_pending_clock_and_account(tmp_path):
    runtime = SyntheticReplayRuntime(tmp_path / "stock.db")
    with closing(runtime._connect()) as conn:
        initialize(runtime, conn)
        assert step(runtime, conn, 1)
        before = conn.total_changes
        with pytest.raises(LedgerRejected, match="insufficient synthetic cash"):
            runtime.advance_stock(
                conn, RUN, 2, BARS[1], account_id=ACCOUNT, fill=replace(BUY, quantity_lots=20)
            )
        assert conn.total_changes == before
        runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, [None])
        assert step(runtime, conn, 2)
        conn.commit()
    assert runtime.clock.cursor(RUN).sequence == 2
    assert runtime.ledger.snapshot(ACCOUNT).ledger_entries == 1


def test_v33_t25_sealed_stock_cannot_use_ordinary_replay_or_admission(tmp_path):
    runtime = SyntheticReplayRuntime(tmp_path / "stock.db")
    with closing(runtime._connect()) as conn:
        initialize(runtime, conn)
        conn.commit()
    with pytest.raises(LedgerRejected):
        runtime.ledger.apply_fill(ACCOUNT, BUY)
    with pytest.raises(ReplayConflict):
        runtime.clock.advance(RUN, 1, BARS[0].snapshot_id)
    with pytest.raises(ReplayConflict):
        runtime.advance_tick(RUN, 1, BARS[0].snapshot_id, account_id=ACCOUNT)
    with closing(runtime._connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for seq in range(1, 5):
            assert step(runtime, conn, seq)
        conn.commit()
    with pytest.raises(ReplayConflict):
        runtime.completion_digest(RUN, account_id=ACCOUNT)


@pytest.mark.parametrize(
    "corrupt",
    [
        "UPDATE synthetic_replay_clock SET consumed=1",
        "UPDATE synthetic_replay_clock SET plan_digest=lower(hex(zeroblob(32)))",
        "UPDATE synthetic_replay_effects SET payload_digest=lower(hex(zeroblob(32)))",
        "UPDATE synthetic_replay_account_binding SET fill_run_id=NULL",
        "DELETE FROM synthetic_replay_order_effects",
        "DELETE FROM synthetic_accounts",
        "UPDATE synthetic_accounts SET cash='999.00000000'",
        "UPDATE synthetic_accounts SET realized_pnl='1.00000000'",
        "UPDATE synthetic_positions SET average_cost='10.00000000'",
        "UPDATE synthetic_fills SET payload='{}'",
        "UPDATE synthetic_ledger_entries SET fee='0.00000000'",
        "DELETE FROM synthetic_account_cost_policy",
    ],
)
def test_v33_t25_stock_recovery_verifies_every_projection(tmp_path, corrupt):
    runtime = SyntheticReplayRuntime(tmp_path / "stock.db")
    with closing(runtime._connect()) as conn:
        initialize(runtime, conn)
        assert step(runtime, conn, 1)
        assert step(runtime, conn, 2)
        conn.commit()
        # Simulate an out-of-band damaged SQLite copy.
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        assert conn.execute(corrupt).rowcount
        before = conn.total_changes
        with pytest.raises(ReplayConflict):
            runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS, FILLS[:2])
        assert conn.total_changes == before


@pytest.mark.parametrize(
    "bad",
    [
        replace(BUY, fee=Decimal("0.5")),
        replace(BUY, fill_price=Decimal(1021)),
        replace(BUY, ordinal=2),
        replace(BUY, event_time=START),
        replace(BUY, bar_digest=BARS[2].snapshot_id),
        replace(BUY, instrument="SYN_OTHER"),
    ],
)
def test_v33_t25_stock_invalid_fills_are_rejected_before_writing(tmp_path, bad):
    runtime = SyntheticReplayRuntime(tmp_path / "stock.db")
    with closing(runtime._connect()) as conn:
        initialize(runtime, conn)
        assert step(runtime, conn, 1)
        before = conn.total_changes
        with pytest.raises(ReplayConflict):
            runtime.advance_stock(conn, RUN, 2, BARS[1], account_id=ACCOUNT, fill=bad)
        assert conn.total_changes == before
        assert step(runtime, conn, 2)
        with pytest.raises(ReplayConflict):
            runtime.advance_stock(
                conn, RUN, 3, BARS[2], account_id=ACCOUNT, fill=order(3, "SELL", 1010, 6)
            )


def test_v33_t25_stock_transaction_and_visibility(tmp_path):
    runtime = SyntheticReplayRuntime(tmp_path / "stock.db")
    other = SyntheticReplayRuntime(tmp_path / "other.db")
    with closing(runtime._connect()) as conn:
        with pytest.raises(ReplayConflict):
            runtime.freeze_stock(conn, RUN, ACCOUNT, CASH, BARS)
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(ReplayConflict):
            other.freeze_stock(conn, RUN, ACCOUNT, CASH, BARS)
        for bars in (
            (BARS[0], replace(BARS[1], ingested_at=BARS[-1].as_of)),
            (BARS[0], replace(BARS[1], dataset_version=2)),
            (BARS[1], BARS[0]),
            (BARS[0], BARS[0]),
        ):
            with pytest.raises(ReplayConflict):
                runtime.freeze_stock(conn, RUN, ACCOUNT, CASH, bars)
        assert conn.total_changes == 0
        conn.rollback()
        initialize(runtime, conn)
        with pytest.raises(ReplayConflict):
            runtime.verify_stock(conn, RUN, ACCOUNT, CASH + 1, BARS, [])
        with pytest.raises(ReplayConflict):
            runtime.verify_stock(conn, RUN, ACCOUNT, CASH, BARS[:-1], [])
