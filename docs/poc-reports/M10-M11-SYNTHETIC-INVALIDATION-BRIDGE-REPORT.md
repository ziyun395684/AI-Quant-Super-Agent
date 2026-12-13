# M10→M11 Synthetic Invalidation Bridge — G-A Slice

## Scope
- Adds explicit asset-to-memory dependency links.
- Writes a durable invalidation outbox intent before changing the asset state.
- Applies the M10 asset invalidation and retries linked M11 memory invalidations idempotently.
- A pending outbox item can be drained after an interrupted operation.
- Conflicting reuse of an outbox event ID is rejected.

## Limitations
- Local SQLite fixture with sequential, retryable cross-module effects; not a single transaction spanning both modules.
- It does not invalidate every derived experiment, strategy, feature or UI cache.
- Agent identity and authorization remain synthetic fixture values.
- No production event bus or M10/M11 formal acceptance.

## Tests
- `tests/unit/test_m10_m11_invalidation_bridge.py` covers propagation, duplicate delivery, recoverable pending intent and event conflict.
