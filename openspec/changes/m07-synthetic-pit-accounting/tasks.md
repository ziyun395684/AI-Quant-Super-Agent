## 1. G-A 本地合成逐步原型

- [x] 1.1 验证逐步 M05 快照时点、数据版本和顺序，固定下一步成交代理，现金/权益/费用手算对账。7 项专项通过，见 `docs/poc-reports/M07-SYNTHETIC-ACCOUNTING-REPORT.md`。

## 2. 正式补验（截止 M17-V）


- [ ] 2.1 AT04 / POC-16/17、BT-003～014：PARTIAL；一个合成基准，不是双引擎。责任 M07+M05/M06：正式授权数据、历史制度、策略版本和执行前登记就绪后，通过双引擎对照、差异归因、真实市场约束、订单明细与检查点恢复；AT11 TASK-04 一并补验。
- [ ] 2.2 AT04 G1–G5：NOT_RUN；仅两个合成精确指标。责任 M07+M06/M08；在冻结协议、无泄漏 OOS 划分、样本和授权数据、独立审计就绪后补八维评价、金标准指标、压力、滚动稳健性及 DSR/PBO 适用性，不自动确定阈值。

## 3. 合成 G-A 后续切片

- [x] 3.1 Independent batch arithmetic versus sequential fixed close fixture, exact full-result reconciliation and mismatch rejection. CI 49092016845 PASS; formal dual engine remains open.

- [x] 3.2 Require exact dual-path reconciliation in registered experiment execution; version evaluation reference, persist successful reconciliation marker and distinct mismatch failure reason. CI 49092399087 PASS.

- [x] 3.3 Structured mismatch field names persisted atomically with M06 failed outcome; no success evidence. Commit `c9274a8`, CI 49093228493 PASS. Next: verify diagnostic integrity and legacy compatibility. Formal AT04 remains open.

- [x] 3.4 M06 diagnostic immutability and legacy compatibility regression; CI 49093409597 PASS. Formal AT04 remains open.

- [x] 3.5 本地日线驱动固定收盘夹具：`poc/backtest/local_daily_close.py` 的 `build_close_version`/`run_local_close_backtest` 把导出的日线切成逐日 PIT 快照，复用 `accounts_at_next_close` 记账。测试 `tests/unit/test_m07_local_daily_backtest.py` 5 项（含对 `D:\操盘\_bt\data\600000.csv` 2025 上半年真实区间冒烟）。边界：单标的手算夹具，不是双引擎，也不替代 AT04/BT-003～014。

- [x] 3.6 A股日线交易约束切片：`poc/backtest/local_daily_constraints.py` 的 `limit_band`/`limit_prices`（主板10%、创业板/科创板20%、北交所30%、ST 5%，按分四舍五入）/`classify_day`（停牌、涨停、跌停、正常及买卖可行性）/`classify_local_daily`/`TPlusOneInventory`（当日买入次日才可卖，FIFO）。测试 `tests/unit/test_m07_local_daily_constraints.py` 6 项（含真实 CSV 1199 个交易日全部分类）。边界：仅分类与库存约束库，尚未接入撮合/回测循环；历史制度变更、ST 标记、新股无涨跌幅期仍待正式数据与 M07-02。

- [x] 3.7 固定收盘夹具接入 A 股交易约束：`accounts_at_next_close` 增加可选 `eligibility`（每步可买/可卖）；`run_local_close_backtest` 按当日状态传入，涨停/停牌不买、跌停/停牌不卖，受阻止的待成交目标在后续可交易日重试；无约束时默认行为不变。测试 `tests/unit/test_m07_local_daily_backtest.py` 新增 2 项（涨停跳过买入后下一正常日成交、跌停跳过卖出后下一正常日成交），全量 `pytest tests/unit` 628 passed。边界：仍为合成固定夹具；真实制度、期货保证金/换月与 M07-02/AT04 正式验收未通过。

- [x] 3.8 本地日线 walk-forward 样本外评估（BT-007/BT-008 机制切片）：`poc/backtest/local_daily_walk_forward.py` 的 `run_walk_forward` 按滚动窗口（训练 window 选阈值、随后测试 window 只用选中的阈值评分），测试窗口不与训练窗口重叠且不参与选择；`walk_forward_evidence`/`walk_forward_digest` 输出确定性规范化证据（候选 G4 工件）。测试 `tests/unit/test_m07_local_walk_forward.py` 3 项（滚动不重叠且测试收益可复算、未来 bar 不改早折、非法窗口/阈值/不足历史拒绝）；全量 `pytest tests/unit` 633 passed。边界：仅本地固定夹具与合成阈值网格，非正式 G4 门禁或八维评价。

- [x] 3.10 固定收盘夹具接入 T+1 库存：`accounts_at_next_close` 在启用约束（传入 `eligibility`）时用 `TPlusOneInventory` 记账，当日买入的持仓当日不可卖出，未卖出单位保留至后续可交易日；未启用约束时既有行为不变。测试 `tests/unit/test_m07_synthetic_close_accounting.py` 新增 1 项（同日多事件：约束下第 4 步卖出被 T+1 阻止、次日成交，无约束时当日成交）；全量 `pytest tests/unit` 637 passed（2026-12-14，p311）；ruff 通过。边界：仍为合成固定夹具，正式 M07-02/AT04 未通过。

- [x] 3.9 本地全链路接入 walk-forward 证据：`tests/unit/test_local_data_research_loop.py` 在同一 CSV 上运行 `run_walk_forward(train_days=2, test_days=2, thresholds=(650,700,750))` 得到 2 折滚动评估，把 `walk_forward_digest` 作为 G4 工件随 G1–G6/G7-A 一起提交，M10 评审 PASS 并导出档案；仅证明机制接线，不构成正式 G4 门禁。
