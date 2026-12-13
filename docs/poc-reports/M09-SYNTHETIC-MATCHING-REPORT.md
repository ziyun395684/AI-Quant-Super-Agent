# M09 Synthetic Limit Matching — G-A Slice

## Scope
- Adds a deterministic OHLC limit-order matcher for synthetic historical replay fixtures only.
- Supports BUY/SELL limit orders, all-or-none fills, volume sufficiency, tick rounding, fee calculation and deterministic fill identity.
- Enforces order submission time < bar event time, bar availability <= replay clock time, and exact instrument match.
- No broker adapter, live market-data access, network route, market order, partial fill, queue priority, or production account ledger is provided.

## Validation
- Automated tests: `tests/unit/test_m09_synthetic_matching.py`.
- CI is the authoritative execution environment for this commit; results must be read from GitHub Actions before marking this slice PASS.
- Synthetic fixture evidence is not real-market validation and does not satisfy M09-V / AT06.

## Known limitations
- OHLC bars cannot establish intrabar path or queue position. The matcher uses a deliberately simple deterministic touch rule.
- All-or-none volume check is not a realistic order-book model.
- This matcher must remain isolated from any real broker order route.
