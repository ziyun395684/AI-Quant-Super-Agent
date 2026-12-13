"""PIT-bound close marks for synthetic replay; never invent OHLC or volume."""
from decimal import Decimal
from datetime import datetime

from poc.data.synthetic_snapshot_store import SyntheticSnapshotStore
from poc.replay.synthetic_ledger import LedgerRejected, SyntheticAccountLedger, AccountValuation
from poc.data.synthetic_pit import _utc


def frozen_close_marks(store: SyntheticSnapshotStore, snapshot_id: str, *,
                       decision_time: datetime, tick_size: Decimal,
                       instruments: frozenset[str]) -> dict[str, Decimal]:
    if not isinstance(tick_size, Decimal) or not tick_size.is_finite() or tick_size <= 0:
        raise LedgerRejected("positive decimal tick size required")
    cutoff = _utc(decision_time)
    snapshot = store.get(snapshot_id)
    points = snapshot.read(decision_time=cutoff)
    marks = {}
    latest = {}
    for point in points:
        row = point.row
        instrument = row.key.symbol.replace("SYNTH-", "SYN_", 1)
        if instrument not in instruments:
            continue
        if row.ingested_at > cutoff:
            raise LedgerRejected("close not ingested at decision time")
        if instrument not in latest or row.key.event_time > latest[instrument]:
            latest[instrument] = row.key.event_time
            marks[instrument] = point.close_ticks * tick_size
    if set(marks) != instruments:
        raise LedgerRejected("frozen snapshot lacks required marks")
    return marks


def value_frozen_account(ledger: SyntheticAccountLedger, store: SyntheticSnapshotStore,
                         account_id: str, snapshot_id: str, *, decision_time: datetime,
                         tick_size: Decimal) -> AccountValuation:
    """Fixture valuation only; close observations cannot prove OHLC fills."""
    account = ledger.snapshot(account_id)
    instruments = frozenset(symbol for symbol, qty, _ in account.positions if qty)
    marks = frozen_close_marks(store, snapshot_id, decision_time=decision_time,
                               tick_size=tick_size, instruments=instruments)
    return ledger.value(account_id, marks)
