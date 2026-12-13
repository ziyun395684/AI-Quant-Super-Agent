# M09 Synthetic Account Ledger — G-A Slice

## Scope
- Adds a SQLite-backed synthetic-only cash and long-position ledger.
- Applies a validated synthetic fill atomically to fill identity, account cash, position, realized P&L and append-only ledger entry.
- Exact fill redelivery is idempotent; reuse of a fill ID with different payload/account is rejected.
- BUY consumes available cash; SELL requires an existing long position. Weighted-average cost is used for positions.
- All writes run under SQLite `BEGIN IMMEDIATE` with foreign keys enabled.

## Explicit exclusions
- No futures margin, short selling, corporate actions, financing, tax, FX, market-rule validation, broker adapter, network order route or real-money capability.
- The ledger is not yet committed atomically with `SyntheticReplayClock.advance`; replay cursor + account effects still require a single authoritative transaction for formal acceptance.
- This does not satisfy M09-V / AT06.

## Validation
- Focused tests: `tests/unit/test_m09_synthetic_ledger.py`.
- GitHub Actions result is authoritative; do not mark PASS until the run reports success.
