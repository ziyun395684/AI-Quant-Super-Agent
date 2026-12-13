# M08 Synthetic Audit Coordinator — G-A Slice

## Scope
- Coordinates frozen synthetic candidate submission, G1–G6/G7-A evidence, blind-exposure overlap records and append-only review ledger.
- Requires all seven evidence gates, a consistent frozen version and exact G7-A replay digest.
- PASS is recorded only when every gate is current and passing and no blind-window overlap is recorded.
- Nonpassing or expired evidence yields INCONCLUSIVE.
- Recorded blind exposure yields REJECT with a hard-failure code.
- Review records bind candidate, reviewer fixture ID, submission and evidence digests.

## Limitations
- The reviewer ID is a synthetic fixture identity, not an authenticated independent reviewer.
- Exposure ledger is local and synthetic; it does not hold or protect blind market data.
- A PASS is only a synthetic review record; this service grants no research qualification.
- No independent deployment, identity provider, protected blind storage or MySQL transaction.
- M08-V / AT05 remain open.

## Tests
- `tests/unit/test_m08_synthetic_audit_service.py` covers pass, G7 mismatch, missing gate, nonpassing/expired evidence, blind overlap, artifact mismatch and non-qualification boundary.
