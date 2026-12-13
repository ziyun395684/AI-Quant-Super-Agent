from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.data.synthetic_pit import CloseRevision, PointKey, SyntheticBatch, SyntheticCloseVersion
from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_ledger import LedgerRejected
from poc.replay.synthetic_matching import SyntheticBar, SyntheticLimitOrder, match_limit_order
from poc.replay.synthetic_replay_clock import SyntheticReplayClock
from poc.replay.synthetic_runtime import ReplayRuntimeConflict, SyntheticReplayRuntime

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
ACCOUNT = "SYNTH-RUNTIME"


def make_database(tmp_path):
    database = tmp_path / "runtime.sqlite"
    rows = tuple(
        CloseRevision(
            PointKey("SYNTH-A", BASE + timedelta(minutes=i - 1)),
            BASE + timedelta(minutes=i), BASE + timedelta(minutes=i), 100 + i,
        )
        for i in (1, 2)
    )
    dataset = SyntheticCloseVersion(dataset_version=1, batches=(SyntheticBatch(rows),))
    store = SyntheticSnapshotStore(database)
    ids = tuple(store.save(dataset.freeze((row.key,), as_of=row.available_at)) for row in rows)
    return database, ids


def make_fill(ordinal=1):
    order = SyntheticLimitOrder(
        run_id="0123456789abcdef0123456789abcdef", ordinal=ordinal,
        instrument="SYN_A", side="BUY", quantity_lots=2,
        limit_price=Decimal("10"), submitted_at=BASE,
    )
    bar = SyntheticBar(
        instrument="SYN_A", event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1), open=Decimal("10"),
        high=Decimal("11"), low=Decimal("9"), close=Decimal("10"), volume_lots=10,
    )
    return match_limit_order(order, bar, replay_time=BASE + timedelta(minutes=1),
                             tick_size="0.01", fee_rate="0.001")


def test_tick_and_fill_commit_atomically_and_exact_redelivery_is_noop(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    fill = make_fill()
    assert runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill)
    after = runtime.ledger.snapshot(ACCOUNT)
    assert after.cash == Decimal("79.98000000")
    assert after.positions == (("SYN_A", 2, Decimal("10.01000000")),)
    assert runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill) is False
    assert runtime.ledger.snapshot(ACCOUNT) == after
    assert runtime.clock.cursor("SYNTH-RUN").sequence == 1


def test_failed_fill_rolls_back_clock_and_all_account_effects(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "1")
    runtime.clock.freeze("SYNTH-RUN", ids)
    with pytest.raises(LedgerRejected, match="insufficient"):
        runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=make_fill())
    assert runtime.clock.cursor("SYNTH-RUN").sequence == 0
    snapshot = runtime.ledger.snapshot(ACCOUNT)
    assert snapshot.cash == Decimal("1.00000000")
    assert snapshot.positions == ()
    assert snapshot.ledger_entries == 0


def test_tick_cannot_be_replayed_with_different_fill_payload(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    fill = make_fill()
    runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill)
    other = make_fill(ordinal=2)
    with pytest.raises(ReplayRuntimeConflict, match="different effects"):
        runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=other)


def test_reopen_resumes_clock_and_account_consistently(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    fill = make_fill()
    runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill)
    reopened = SyntheticReplayRuntime(database)
    assert reopened.clock.cursor("SYNTH-RUN").sequence == 1
    assert reopened.ledger.snapshot(ACCOUNT).cash == Decimal("79.98000000")
    assert reopened.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill) is False
    assert reopened.advance_tick("SYNTH-RUN", 2, ids[1], account_id=ACCOUNT) is True


def test_duplicate_order_on_later_tick_rejected(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    fill = make_fill()
    runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill)
    with pytest.raises(ReplayRuntimeConflict, match="already filled"):
        runtime.advance_tick("SYNTH-RUN", 2, ids[1], account_id=ACCOUNT, fill=fill)
    assert runtime.clock.cursor("SYNTH-RUN").sequence == 1


def test_account_switch_rejected(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.ledger.create_account("SYNTH-OTHER", "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT)
    with pytest.raises(ReplayRuntimeConflict, match="account binding"):
        runtime.advance_tick("SYNTH-RUN", 2, ids[1], account_id="SYNTH-OTHER")


def test_future_fill_rejected(tmp_path):
    from dataclasses import replace
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    fill = replace(make_fill(), event_time=BASE + timedelta(minutes=3))
    with pytest.raises(ReplayRuntimeConflict, match="fill time"):
        runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill)
    assert runtime.clock.cursor("SYNTH-RUN").sequence == 0


def test_preexisting_ledger_fill_cannot_advance_replay(tmp_path):
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    fill = make_fill()
    runtime.ledger.apply_fill(ACCOUNT, fill)
    with pytest.raises(ReplayRuntimeConflict, match="outside this tick"):
        runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=fill)
    assert runtime.clock.cursor("SYNTH-RUN").sequence == 0


@pytest.mark.parametrize("mutation", [
    "DELETE FROM synthetic_replay_effects WHERE sequence=1",
    "UPDATE synthetic_replay_effects SET snapshot_id='wrong' WHERE sequence=1",
    "UPDATE synthetic_replay_effects SET payload_digest='invalid' WHERE sequence=1",
])
def test_reopen_rejects_inconsistent_receipt_history(tmp_path, mutation):
    import sqlite3
    database, ids = make_database(tmp_path)
    runtime = SyntheticReplayRuntime(database)
    runtime.ledger.create_account(ACCOUNT, "100")
    runtime.clock.freeze("SYNTH-RUN", ids)
    runtime.advance_tick("SYNTH-RUN", 1, ids[0], account_id=ACCOUNT, fill=make_fill())
    with sqlite3.connect(database) as conn:
        conn.execute(mutation)
    reopened = SyntheticReplayRuntime(database)
    with pytest.raises(ReplayRuntimeConflict, match="receipt"):
        reopened.advance_tick("SYNTH-RUN", 2, ids[1], account_id=ACCOUNT)
    assert reopened.clock.cursor("SYNTH-RUN").sequence == 1
    assert reopened.ledger.snapshot(ACCOUNT).cash == Decimal("79.98000000")
