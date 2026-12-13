# M09 Atomic Replay Runtime — G-A Slice

## Scope
- Adds `SyntheticReplayRuntime` to coordinate the existing frozen synthetic replay clock and SQLite synthetic account ledger.
- Each accepted tick, optional fill, cash/position mutation, append-only ledger row, effect receipt and replay cursor update share one SQLite `BEGIN IMMEDIATE` transaction.
- Exact redelivery is a no-op; a reused tick with different effect payload is rejected.
- Any failed fill rolls back both account mutations and replay cursor advancement.
- Restart/reopen restores the cursor and account from the same database.

## Explicit limitations
- SQLite local fixture only; no MySQL/Redis production integration or distributed transaction.
- Does not yet consume order intents automatically, apply market rules, futures margin, shorting, corporate actions or independent safety service fencing.
- No broker adapter, network route, live order or real-money trading.
- This is a G-A synthetic transaction slice, not M09-V / AT06.

## Tests
- `tests/unit/test_m09_synthetic_runtime.py` covers atomic commit, exact redelivery, rollback on insufficient cash, conflicting redelivery and restart.
