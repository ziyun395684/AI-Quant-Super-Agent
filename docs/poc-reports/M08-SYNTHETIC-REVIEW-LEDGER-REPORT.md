# M08 Synthetic Review Ledger — G-A Slice

## Scope
- Adds a deterministic synthetic audit review record with PASS, REJECT and INCONCLUSIVE outcomes.
- PASS cannot carry hard-failure codes; REJECT requires at least one hard-failure code.
- Records bind candidate, reviewer fixture identity, submission digest and evidence digest.
- SQLite append-only review rows are protected by a SHA-256 predecessor chain; exact retry is idempotent and conflicting review-ID reuse is rejected.
- Tampered manifests, deleted chain rows, noncanonical manifests and orphan records are detected.

## Explicit limitations
- This is a local synthetic evidence ledger, not an independent process, identity authority, tamper-proof storage, or blind-data access boundary.
- It does not execute strategies, inspect blind market data, or grant formal research qualification.
- It does not satisfy M08-V / AT05.

## Tests
- `tests/unit/test_m08_synthetic_review_ledger.py` covers decision constraints, persistence, idempotency, conflict and chain tamper detection.
