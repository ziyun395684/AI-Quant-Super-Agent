# M10 Synthetic Research Dossier — G-A Slice

## Scope
- Deterministic JSON dossier for a synthetic strategy asset.
- Includes candidate/code digests, lifecycle state/events, bound synthetic review digest, reason codes and export timestamp.
- Revalidates the review manifest digest against the review ledger.
- Explicitly labels synthetic-only, non-qualification and no-live-trading limitations.
- Excludes strategy source bytes and blind raw data.

## Limitations
- The review identity is a fixture ID; no formal independent R or research-grade qualification.
- Lifecycle event chain verification is not yet independently implemented in the asset registry.
- Export is a deterministic provenance bundle, not a signed or tamper-proof release artifact.
- M10-V / AT07 remain open.

## Tests
- `tests/unit/test_m10_synthetic_dossier.py` covers deterministic export, review binding, invalidation and tamper rejection.
