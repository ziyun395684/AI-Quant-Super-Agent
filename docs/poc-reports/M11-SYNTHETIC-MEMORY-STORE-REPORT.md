# M11 Synthetic Six-Class Memory Store — G-A Slice

## Scope
- Supports PRD memory classes: WORK, EXPERIMENT, MARKET, STRATEGY, ENGINEERING, HUMAN_DECISION.
- Every record binds source digest, optional experiment digest, creation time, confidence, owner and visibility.
- Visibility modes: SHARED, PRIVATE (owner only), RESTRICTED (A06 fixture role only).
- New memories default to PENDING; only explicitly accepted review becomes VALID and retrievable.
- Rejected review remains REVIEW; invalidation moves record to INVALID and blocks later retrieval.
- Reads enforce point-in-time creation cutoff and visibility.

## Limitations
- Local SQLite fixture only; agent IDs are fixture strings, not authenticated identities.
- Reviewer A06 is not an independently deployed audit service.
- No vector search, relationship graph, real ACL provider or full transitive knowledge-lineage integration.
- This does not satisfy M11-V / AT08.

## Tests
- `tests/unit/test_m11_synthetic_store.py` covers six classes, verification, private/restricted ACL, PIT reads and invalidation.
