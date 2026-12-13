# M10 Synthetic Strategy Asset Registry — G-A Slice

## Scope
- Adds immutable candidate identity bound to candidate and code digests.
- Lifecycle states: CANDIDATE, SYNTHETIC_REVIEWED, ARCHIVED, INVALIDATED.
- Promotion to SYNTHETIC_REVIEWED requires a persisted PASS from the synthetic M08 review ledger and binds its manifest digest.
- REJECT/INCONCLUSIVE reviews cannot promote an asset.
- Invalidated assets cannot be reviewed or resurrected; archived assets cannot be promoted.
- Append-only lifecycle events with idempotent event IDs and conflicting reuse rejection.

## Limitations
- A synthetic review is not a formal independent R approval or production qualification.
- This registry does not issue trading permission or live-order capability.
- SQLite fixture only; downstream invalidation propagation to memory, backtests and UI remains open.
- M10-V / AT07 remain open.

## Tests
- `tests/unit/test_m10_synthetic_registry.py` covers lifecycle, review binding, rejection, invalidation, immutability and idempotency.
