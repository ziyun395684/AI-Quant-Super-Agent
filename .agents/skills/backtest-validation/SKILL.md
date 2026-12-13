---
name: backtest-validation
description: 当开发、运行、审查快速回测/事件驱动回测、策略绩效指标、统计显著性、稳健性、容量或过拟合检查时使用。
---

# Backtest validation workflow

## Core rule
A high return is not evidence of a valid strategy. Validate data timing, execution semantics, costs, accounting, statistical reliability, and reproducibility before interpreting performance.

## Required checks
1. **Point-in-time:** signal uses only information available at decision time; enforce publication/availability timestamps and immutable snapshots.
2. **Universe integrity:** include historical constituents and delisted securities where data permits; document survivorship limitations.
3. **Execution:** separate signal time from order/ fill time; model realistic fills, slippage, fees, liquidity, limits, halts, lot sizes, and futures margin/contract rolls as applicable.
4. **Accounting:** reconcile positions, cash, fees, realized/unrealized PnL, equity curve, and corporate-action adjustments.
5. **Dual engine:** use vectorized engine for screening and event-driven engine for detailed validation; compare only under equivalent assumptions and explain differences.
6. **Metrics:** calculate Sharpe, Sortino, Calmar, max drawdown, profit factor, tail risk/CVaR and the approved eight-dimensional score with explicit conventions. Do not invent missing thresholds.
7. **Statistical reliability:** assess sample size, dependence, non-normality, multiple testing, Deflated Sharpe Ratio and PBO where method assumptions apply. Explain when a metric is not applicable.
8. **Robustness:** walk-forward/OOS, parameter stability, regime slices, perturbation, bootstrap/stress tests, and capacity/turnover analysis.
9. **Leakage tests:** include known-bad future-data fixtures and ensure the pipeline rejects them.
10. **Reproducibility:** store code hash, parameters, data snapshot, engine version, random seed, and environment.

## Acceptance
Golden-accounting fixtures reconcile within declared tolerances; no future-data leakage; all attempted experiments recorded; no blind-set tuning; all limitations and metric definitions visible. This skill cannot override independent audit veto or grant eligibility.
