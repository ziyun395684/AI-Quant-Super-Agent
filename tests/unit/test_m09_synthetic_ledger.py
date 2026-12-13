from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from poc.replay.synthetic_matching import SyntheticBar, SyntheticLimitOrder, match_limit_order
from poc.replay.synthetic_ledger import LedgerConflict, LedgerRejected, SyntheticAccountLedger

BASE = datetime(2026, 1, 2, 9, 30, tzinfo=UTC)
ACCOUNT = "SYNTH-ACCOUNT"


def make_fill(side="BUY", ordinal=1, limit="10", open_price="10", fee="0.001", qty=10):
    order = SyntheticLimitOrder(
        run_id="0123456789abcdef0123456789abcdef", ordinal=ordinal,
        instrument="SYN_A", side=side, quantity_lots=qty,
        limit_price=Decimal(limit), submitted_at=BASE,
    )
    bar = SyntheticBar(
        instrument="SYN_A", event_time=BASE + timedelta(minutes=1),
        available_at=BASE + timedelta(minutes=1), open=Decimal(open_price),
        high=Decimal("11"), low=Decimal("9"), close=Decimal("10.5"), volume_lots=100,
    )
    return match_limit_order(order, bar, replay_time=BASE + timedelta(minutes=1),
                             tick_size="0.01", fee_rate=fee)


def test_buy_fill_updates_cash_position_and_append_ledger(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    fill = make_fill()
    assert ledger.apply_fill(ACCOUNT, fill)
    snapshot = ledger.snapshot(ACCOUNT)
    assert snapshot.cash == Decimal("899.90000000")
    assert snapshot.positions == (("SYN_A", 10, Decimal("10.01000000")),)
    assert snapshot.ledger_entries == 1


def test_sell_fill_reduces_position_and_realizes_profit(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    ledger.apply_fill(ACCOUNT, make_fill())
    sell = make_fill(side="SELL", ordinal=2, limit="10.5", open_price="10.5")
    assert ledger.apply_fill(ACCOUNT, sell)
    snapshot = ledger.snapshot(ACCOUNT)
    assert snapshot.cash == Decimal("1004.79500000")
    assert snapshot.positions == (("SYN_A", 0, Decimal("0E-8")),)
    assert snapshot.realized_pnl == Decimal("4.79500000")
    assert snapshot.ledger_entries == 2


def test_exact_fill_redelivery_is_idempotent(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    fill = make_fill()
    assert ledger.apply_fill(ACCOUNT, fill) is True
    assert ledger.apply_fill(ACCOUNT, fill) is False
    assert ledger.snapshot(ACCOUNT).ledger_entries == 1


def test_fill_identity_cannot_be_reused_for_different_account(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    ledger.create_account("SYNTH-OTHER", "1000")
    fill = make_fill()
    ledger.apply_fill(ACCOUNT, fill)
    with pytest.raises(LedgerConflict):
        ledger.apply_fill("SYNTH-OTHER", fill)


def test_insufficient_cash_rejects_without_partial_writes(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "50")
    with pytest.raises(LedgerRejected, match="insufficient"):
        ledger.apply_fill(ACCOUNT, make_fill())
    snapshot = ledger.snapshot(ACCOUNT)
    assert snapshot.cash == Decimal("50.00000000")
    assert snapshot.positions == ()
    assert snapshot.ledger_entries == 0


def test_sell_more_than_position_rejects_without_partial_writes(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    with pytest.raises(LedgerRejected, match="exceeds"):
        ledger.apply_fill(ACCOUNT, make_fill(side="SELL"))
    assert ledger.snapshot(ACCOUNT).ledger_entries == 0


def test_account_creation_is_idempotent_only_for_same_initial_cash(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "account.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    assert ledger.create_account(ACCOUNT, "1000").cash == Decimal("1000.00000000")
    with pytest.raises(LedgerConflict):
        ledger.create_account(ACCOUNT, "2000")


def test_account_survives_reopen(tmp_path):
    database = tmp_path / "account.sqlite"
    ledger = SyntheticAccountLedger(database)
    ledger.create_account(ACCOUNT, "1000")
    fill = make_fill()
    ledger.apply_fill(ACCOUNT, fill)
    reopened = SyntheticAccountLedger(database)
    assert reopened.snapshot(ACCOUNT) == ledger.snapshot(ACCOUNT)


def test_partial_exit_allocates_buy_fee_and_flat_account_reconciles(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "partial.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    ledger.apply_fill(ACCOUNT, make_fill())
    ledger.apply_fill(ACCOUNT, make_fill(side="SELL", ordinal=2, limit="10.5", open_price="10.5", qty=4))
    partial = ledger.snapshot(ACCOUNT)
    assert partial.realized_pnl == Decimal("1.918")
    assert partial.positions == (("SYN_A", 6, Decimal("10.01")),)
    ledger.apply_fill(ACCOUNT, make_fill(side="SELL", ordinal=3, limit="10.5", open_price="10.5", qty=6))
    flat = ledger.snapshot(ACCOUNT)
    assert flat.realized_pnl == flat.cash - flat.initial_cash == Decimal("4.795")


def test_mark_to_market_reconciles_net_equity(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "value.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    ledger.apply_fill(ACCOUNT, make_fill())
    value = ledger.value(ACCOUNT, {"SYN_A": "10.5"})
    assert value.market_value == Decimal("105")
    assert value.equity == Decimal("1004.9")
    assert value.unrealized_pnl == value.net_pnl == Decimal("4.9")
    assert value.reconciliation_residual == 0


@pytest.mark.parametrize("marks", [{}, {"SYN_A": "0"}, {"SYN_A": "10", "SYN_B": "10"}])
def test_invalid_marks_rejected(tmp_path, marks):
    ledger = SyntheticAccountLedger(tmp_path / "marks.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    ledger.apply_fill(ACCOUNT, make_fill())
    with pytest.raises(LedgerRejected):
        ledger.value(ACCOUNT, marks)


def test_flat_valuation_requires_no_marks(tmp_path):
    ledger = SyntheticAccountLedger(tmp_path / "flat.sqlite")
    ledger.create_account(ACCOUNT, "1000")
    ledger.apply_fill(ACCOUNT, make_fill())
    ledger.apply_fill(ACCOUNT, make_fill(side="SELL", ordinal=2, limit="10.5", open_price="10.5"))
    value = ledger.value(ACCOUNT, {})
    assert value.net_pnl == value.realized_pnl == Decimal("4.795")
    assert value.unrealized_pnl == value.reconciliation_residual == 0
