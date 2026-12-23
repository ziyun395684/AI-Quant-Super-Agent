## 1. G-A 合成回放时钟

- [x] 1.1 REP-01/02：M05 合成快照序列、同刻排序、游标复开、并发仅推进一次、快照损坏拒绝。4 项本地专项通过，见 `artifacts/m09-synthetic-replay-clock/targeted.xml`。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 POC-19 REP-01/02/08/09/11、AT06：PARTIAL，当前只有合成时钟游标。责任 M09+M05/M07；真实授权快照、模拟成交/账户事务、业务检查点与恢复接线完成后，验证顺序、重投无重复成交、账本恢复、缺行情和复现。
- [ ] 2.2 POC-19 REP-03–07/10/12、AT06/11/12：NOT_RUN。责任 M09+M02/M07/M08；正式市场规则、独立风险与紧停权威、合成以外的授权历史及独立证据就绪后，验证全部阻断及 G7-A 证据范围。真实订单保持关闭。


## 3. Synthetic limit matching G-A slice (2026-12-13)

- [x] 3.1 Add deterministic synthetic-only OHLC limit matching, tick/fee/volume rules and event/availability-time guards. Implementation: `poc/replay/synthetic_matching.py`; tests: `tests/unit/test_m09_synthetic_matching.py`; report: `docs/poc-reports/M09-SYNTHETIC-MATCHING-REPORT.md`. Mark complete only after GitHub Actions reports the focused tests and full unit suite passing. This does not satisfy formal matching/account integration or M09-V.


## 4. Synthetic account ledger G-A slice (2026-12-13)

- [x] 4.1 Add synthetic-only persistent cash/position ledger with atomic fill accounting, idempotency, conflict rejection and recovery tests. Implementation: `poc/replay/synthetic_ledger.py`; tests: `tests/unit/test_m09_synthetic_ledger.py`; report: `docs/poc-reports/M09-SYNTHETIC-LEDGER-REPORT.md`. Mark complete only after CI success. Replay-cursor/account atomic integration and formal M09-V remain outstanding.


## 5. Atomic synthetic replay runtime G-A slice (2026-12-13)

- [x] 5.1 Coordinate frozen replay cursor, tick effect receipt and synthetic account fill/ledger in one SQLite transaction. Exact retry must be a no-op; conflicting retry and insufficient-cash effects must not advance cursor. Implementation: `poc/replay/synthetic_runtime.py`; tests: `tests/unit/test_m09_synthetic_runtime.py`; report: `docs/poc-reports/M09-ATOMIC-REPLAY-RUNTIME-REPORT.md`. Mark complete only after CI success. This does not establish MySQL/distributed atomicity, independent safety fencing or M09-V.


### G-A evidence update

- 3.1 and 4.1 focused implementation tests are included in GitHub Actions run [49074988292](https://github.com/ziyun395684/AI-Quant-Super-Agent/actions/runs/49074988292): Python 3.11 unit tests PASS; frontend production build PASS. The prior ledger run 49074716285 failed due to fee fixture expectation mismatch; the fixture was corrected and the subsequent run passed.
- 5.1 remains unchecked until the atomic runtime tests pass in CI.



## 6. Guarded OHLCV execution and order lifecycle G-A/G-B slice (2026-12-13)

- [x] 6.1 Remove public unguarded replay execution API; only the guarded entry requires SafetyControl and same physical transaction. Local fixture helper remains private and is not a security boundary. Tests: `tests/unit/test_m09_ohlcv_execution.py`; CI run 49086153771 PASS.
- [x] 6.2 Bind persisted synthetic order lifecycle to the safety authority, immutable terminal evidence and STOP/fence behavior. Implementation: `poc/replay/simulated_order_journal.py`; tests: `tests/unit/test_m02_simulated_order_authority.py`; CI run 49086153771 PASS. This is not broker execution or production safety deployment; AT06/AT11/G7-A remain open.

- [x] 6.3 Verify complete contiguous runtime receipt coverage against frozen plan before replay continuation or redelivery; reject missing receipt, wrong snapshot and malformed digest without advancing cursor. 本地合成回归验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。摘要格式检查 is not cryptographic proof of historical payload integrity.

- CI 49098314422 reported 517 passed and two M04 migration failures; no M09 failures reported. Full batch remains unaccepted until green CI.

## 7. 回放完成摘要作为 G7-A 证据（2026-12-14，本地）

- [x] 7.1 让 M09 回放运行摘要进入准入证据链：`SyntheticReplayRuntime.completion_digest(run_id, *, account_id)` 仅在全部冻结时点已消费、回执连续且账户绑定一致时返回摘要，摘要绑定计划摘要、回执与账户现金/持仓/账本条目；新增测试把该摘要作为 `Gate.G7_A` 工件提交 M10 结构校验。本地验证 2026-12-14（`pytest tests/unit`，p311，550 passed）。不含真实撮合、独立审计或正式 G7-A 判定。

- [x] 7.2 本地日线驱动回放：`poc/replay/local_daily_replay.py` 的 `run_local_replay` 冻结选定交易日的收盘快照、逐日 `advance_tick`（收盘价达到阈值的次日成交）、返回绑定账本的完成摘要；测试 `tests/unit/test_m09_local_daily_replay.py` 7 项（可复现、跨库一致、阈值改变账本、窗口校验、未完成拒绝、G7-A 证据可用）。

- [x] 7.3 本地回放遵守 A 股买入约束：`run_local_replay` 默认 `enforce_constraints=True`，涨停或停牌日不提交买入（停牌另由撮合器零成交量拒绝兜底），正常日行为不变；新增测试 2 项（涨停日不成交且与无信号账本一致、停牌日各路径均不成交），全量 `pytest tests/unit` 626 passed。边界：M07 固定收盘夹具尚未接入约束；T+1 卖出约束在单向买入回放中无效果，接卖出策略时再启用。

- [x] 7.4 本地回放双向成交与卖出约束：`run_local_replay` 在收盘价低于阈值且持有多头持仓时提交卖出（经 T+1 库存 `sellable(day)` 检查，卖出后持仓归零）；跌停或停牌日不卖出并在后续可卖日重试，`enforce_constraints=False` 时忽略涨跌停/停牌但仍遵守 T+1。新增测试 2 项（阈值上下往返买入卖出并实现正盈亏、跌停日延迟卖出：受约束 9.40 vs 不受约束 9.45），受影响测试 23 passed。

- [x] 7.5 本地回放回撤自动暂停：
un_local_replay 新增可选 max_drawdown_pct（正 Decimal 比例）；每日以收盘价估值并跟踪权益峰值，回撤达到阈值后暂停后续订单并保留持仓，None 保持原行为，零/负阈值拒绝。测试 	ests/unit/test_m09_local_daily_replay.py 新增 2 项，共 13 项；仅本地合成回放机制，不替代 M09/AT06 的正式风控与异常策略暂停验收。

## 8. 本地回测与模拟盘表现对比（2026-12-15，本地）

- [x] 8.1 本地回测与模拟盘表现并列对比（SIM-010 本地合成切片）：`poc/replay/local_backtest_replay_comparison.py` 的 `compare_local_backtest_replay` 在同一本地日线 CSV 上分别运行 M07 固定收盘夹具与 M09 回放账本，并列提取成交/费用/收益/权益指标，`comparison_evidence`/`comparison_digest` 确定性摘要，`render_comparison_markdown` 显式声明两套会计口径不同、不构成一致性断言、不是正式 SIM-010 验收。`scripts/run_local_research.py --backtest-replay`（`--replay-database`/`--replay-run-id`/`--replay-account-id`）追加该节。测试 `tests/unit/test_local_backtest_replay_comparison.py` 12 项（两侧指标绑定、摘要确定性与种子/运行敏感、口径边界声明、非法阈值/资金/标识拒绝、CLI 接线）。边界：本地合成机制证据，数值不可直接对等，不构成正式 SIM-010 回测/模拟盘一致性验收或绩效保证。

## 9. 模拟盘自动评价报告（2026-12-15，一期）

- [x] 9.1 模拟盘自动评价报告（SIM-011 本地合成切片，2026-12-15）：新增 `poc/replay/local_replay_evaluation.py`，从本地回放账本自动汇总账户/成交/费用/已实现与未实现盈亏/净盈亏/权益/对账残差（空仓用 flat-account，持仓用 CSV 最后收盘价 closing-marks），复用 TBD-006 非最终门槛给出 SATISFIED/NOT_SATISFIED/UNEVALUATED 结论，输出确定性证据摘要与 Markdown 报告；`scripts/run_local_research.py` 新增 `--replay-evaluation`/`--replay-max-drawdown-pct`，`scripts/run_local_runbook.py` 研究链同步带上；`tests/unit/test_local_replay_evaluation.py` 15 项通过。仅本地合成账本评价，不是正式 SIM-011 验收或真实账户对账。

## 10. V3.2 R2-08S 同股票策略历史回放

- [x] 10.1 P2-06.3 / AT06：受信宿主读取完成任务、冻结版本与非盲 OOS，按合成逐日可用时间执行相同策略、独立现金/持仓/费用会计，与原回测逐行一致。验证两种特征、流动性边界、实际卖出、损坏快照、错任务、重读幂等与结果损坏拒绝。完成结果独立库原子登记，`artifacts/phase2-r208s-final.xml` 85 passed。不是正式 G7-A。
- [ ] 10.2 PARTIAL：M09/M07/M02/M08，真实授权历史及逐时点版本计划、独立运行时/账户/游标和 STOP 原子接线、逐笔恢复及正式 G7-A 未验证。仅合成同收盘可用字段从窗口冻结清单逐日交付；不修改原 PIT 门，不读盲数。B05、受保护运行时及 R2-09 就绪后补验，最迟 M17-V。

## 11. V3.2 R2-08F 同期货策略历史回放

- [x] 11.1 P2-06.3 / AT06：受信宿主 `poc/replay/lab_futures_replay.py` 核验冻结合约及代码/政策摘要，按训练登记选参，读取原非盲 OOS 每日快照与成交限制，重跑原事件会计，逐行对照原双引擎结果及指标；含多空、保证金、费用、滑点。拒绝未完成/额外试验、损坏原账本/快照、对账差异；独立结果库原子登记、幂等重读。`artifacts/phase2-r208f-final.xml` 53 passed；G7-A NOT_RUN。
- [ ] 11.2 PARTIAL：M09/M07/M02/M08，真实合约数据/规则 B12、多合约换月策略、持久逐日账户/时钟/STOP 栅栏及增量恢复、正式 G7-A 均未验证。真实授权规格和独立运行时、R2-09 就绪后补验，最迟 M17-V。当前仅单合约合成非盲、无真实订单。

## 12. V3.3 逐事件股票回放

- [x] T25 逐事件回放及停机恢复 接入独立股票回放时钟、受控意图和事务恢复。仅 DEV 待主审。[复验收据](../../../artifacts/v33/T25/dev-261223-1020/result.json)

- [x] T25 F05–F06 专项。实测买卖限价和拒单零费用，校验挂单与成交的运行编号、序号、时点和快照。按实际成交重建逐日批次，错误写入回滚，拒绝矛盾的恢复与发布。离线 DEV 通过，待主审。[正式测试](../../../tests/unit/test_v33_t25_execution.py) · [证据](../../../artifacts/v33/T25/fx1-261223-1249/result.json)

## 13. V3.3 期货合约回放

- [x] T38 从封存策略与同一交割链逐日执行，校验成交及账本。中断后核对已落档事件、游标及租约，停止、旧规则和否决阻止续跑。合成期货 DEV 范围，待主审。[本地验证](../../../artifacts/v33/T38/dev-261223-2344/result.json)
