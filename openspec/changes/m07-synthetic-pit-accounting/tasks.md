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

- [x] 3.11 本地稳健性与费用压力重跑切片：`poc/backtest/local_daily_robustness.py` 的 `run_local_robustness` 对同一本地日线 CSV 重跑阈值敏感性（基准/减半/加倍）与费用倍数（1/2/5）场景，`robustness_evidence`/`robustness_digest` 输出确定性证据，`render_local_robustness_markdown` 生成含边界声明的 Markdown 节；`scripts/run_local_research.py --robustness` 把该节追加到复盘报告。测试 `tests/unit/test_local_robustness.py` 5 项。边界：本地合成机制证据，非正式 DEL-006 稳健性/压力验收，不自动判定合格阈值。

- [x] 3.9 本地全链路接入 walk-forward 证据：`tests/unit/test_local_data_research_loop.py` 在同一 CSV 上运行 `run_walk_forward(train_days=2, test_days=2, thresholds=(650,700,750))` 得到 2 折滚动评估，把 `walk_forward_digest` 作为 G4 工件随 G1–G6/G7-A 一起提交，M10 评审 PASS 并导出档案；仅证明机制接线，不构成正式 G4 门禁。

- [x] 3.12 本地 walk-forward CLI 与复盘报告节：`poc/backtest/local_daily_walk_forward.py` 新增 `render_walk_forward_markdown`（训练/测试窗口起止、选定阈值、训练/测试收益、样本外折数、平均测试收益、正收益折数、样本外证据摘要）；`scripts/run_local_research.py` 新增 `--walk-forward`、`--train-days`、`--test-days`、`--thresholds`，报告追加该节并输出样本外证据摘要（`tests/unit/test_m07_local_walk_forward.py` 新增 2 项，共 5 项通过，2026-12-15 本地验证；仅本地合成机制证据，不是 BT-007/BT-008 正式验收）。

- [x] 3.13 本地阈值参数搜索（BT-009 本地合成切片）：`poc/backtest/local_daily_analysis.py` 新增 `run_local_parameter_search` 在同一本地日线固定收盘夹具上按阈值网格逐点重跑，按总收益率降序（同收益取更小阈值）机械排序，`parameter_search_evidence`/`parameter_search_digest` 输出确定性规范化证据，`render_parameter_search_markdown` 生成含边界声明的 Markdown 节；`scripts/run_local_research.py --parameter-search` 追加该节并打印证据摘要；机械首位阈值仅报告、不自动采纳或修改冻结协议。测试 `tests/unit/test_local_parameter_bootstrap.py`（参数搜索 7 项，含基准阈值与直接夹具一致、排序/证据/渲染与非法输入）。边界：本地合成机制证据，不是正式 BT-009 参数搜索/敏感性验收。

- [x] 3.14 本地蒙特卡洛重采样（BT-011 本地合成切片）：`poc/backtest/local_daily_analysis.py` 新增 `run_local_bootstrap` 对夹具日权益收益按非负固定种子做有界重采样（上限 10000 次），输出 5%/50%/95% 分位、正收益样本数与基准总收益率，`bootstrap_evidence`/`bootstrap_digest` 输出确定性证据，`render_bootstrap_markdown` 生成含边界声明的 Markdown 节；`scripts/run_local_research.py --bootstrap`/`--bootstrap-seed`/`--bootstrap-samples` 追加该节并打印证据摘要。测试 `tests/unit/test_local_parameter_bootstrap.py`（重采样 7 项，含确定性/种子敏感、分位有序、非法种子/样本数拒绝）。边界：本地合成机制证据，不是正式 BT-011 验收或收益预测。

- [x] 3.15 本地交易成本压力测试（BT-010 本地合成切片，2026-12-15）：新增 `poc/backtest/local_cost_stress.py`——`run_local_cost_stress` 对同一本地日线导出的固定收盘夹具按手续费倍数（默认 `0,1,2,3,5,10`，含零费用反事实）逐点重跑，记录每档单次费用、成交节点、累计手续费、总收益率、最大回撤与相对 ×1 基准收益变化；`profitable_multipliers`/`max_profitable_multiplier`/`first_unprofitable_multiplier` 汇总盈亏临界倍数；`cost_stress_evidence`/`cost_stress_digest` 输出 `aqs-local-cost-stress-v1` 规范化证据与摘要；`render_cost_stress_markdown` 输出含边界声明、压力结论与对照表的 Markdown 节；`scripts/run_local_research.py --cost-stress`/`--cost-multipliers` 追加报告节并打印成本压力证据摘要。测试 `tests/unit/test_local_cost_stress.py` 8 项（与直接夹具一致与零费用反事实、默认网格与摘要稳定、证据规范 JSON、摘要对费用/网格敏感、三种盈亏结论分支、非法输入与短历史拒绝、Markdown 边界与表格、CLI 追加与倍数校验）。边界：仅覆盖单次手续费维度，不含滑点、冲击成本，不是正式 DEL-006/BT-010 验收。

- [x] 3.16 本地合成合约换月机制（BT-006 本地合成切片，2026-12-15）：新增 `poc/backtest/local_rollover.py`——`simulate_contract_rollover` 对旧/新两个合约的本地日线序列校验序列类型、严格按可用时点递增、单合约固定、两合约不同，换月信号在指定决策日收盘观察（决策日须为两合约共同交易日），在下一共同交易日收盘平旧开新（跳过仅一侧有数据的交易日）；仅使用执行日及之前数据，追加更晚 bar 不改变结果与摘要；输出决策日/执行日、决策日与执行日双方收盘、价差、换月前现金净变化、两腿费用与扣费后净现金变化（本地夹具价格×单位口径，未乘合约乘数）；`rollover_evidence`/`rollover_digest` 输出 `aqs-local-rollover-v1` 规范化证据与摘要；`render_rollover_markdown` 输出含边界声明的中文 Markdown 与证据摘要；新增 `scripts/run_local_rollover.py`（`--old-csv`/`--new-csv`/`--decision-day`/`--units`/`--fee-per-leg`/可选 `--output`，坏 CSV 或换月拒绝退出码 2）。测试 `tests/unit/test_local_rollover.py` 13 项（决策日收盘/下一共同收盘执行与金额、跳过非共同交易日、最后共同日/非共同日/非法日期拒绝、未来 bar 不改变结果、非法序列/混合约/乱序/重复/同合约/单位与费用参数拒绝、证据规范 JSON 与摘要敏感、Markdown 边界与数值、CLI 标准输出/写文件/错误分支）。边界：仅本地合成/本地导出双合约日线的换月机制切片，不含真实期货合约、交易所日历、保证金、合约乘数、多合约连续拼接或 BT-006 正式验收。
