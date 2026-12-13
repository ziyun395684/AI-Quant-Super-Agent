---
name: quant-research
description: 当Agent发现研究机会、形成假设、预注册实验、选择股票或期货研究对象、设计因子/策略并组织实验时使用。
---

# Quant research workflow

## Research discipline
Treat every strategy idea as a falsifiable hypothesis, not a recommendation. The system researches domestic equities and domestic futures using authorized historical data. V1 focuses on autonomous research and historical replay; real-time simulation and live trading are outside scope.

## Steps
1. Define market, instruments, frequency, holding horizon, signal availability time, execution assumption, benchmark, costs, and intended use.
2. Register the hypothesis and experiment plan before inspecting holdout results. Record all attempted variants, parameter searches, exclusions, and failures.
3. Verify data licensing, point-in-time availability, corporate actions, delisted securities, futures contract identity, roll rules, trading calendars, and survivorship/look-ahead risks.
4. Build a simple baseline and a falsifiable null hypothesis before complex models.
5. Separate training, validation, out-of-sample, and blind audit datasets. Track exposure; never tune against blind results.
6. Use deterministic seeds and immutable data/code/parameter snapshots. Every result must be reproducible from artifact hashes.
7. Include realistic transaction costs, slippage, liquidity/capacity assumptions, and market-specific constraints.
8. Report negative and failed experiments. Do not cherry-pick winners or hide multiple testing.
9. Route candidates to deterministic evaluation and independent audit; this skill cannot grant strategy qualification.

## Output contract
Research brief, hypothesis, preregistration, data snapshot references, strategy version, experiment ledger, baseline comparison, limitations, and next falsification test.

## Hard limits
No real-money trading, no personalized investment advice, no fabricated market data, and no claim of profitability from synthetic or insufficient samples.
