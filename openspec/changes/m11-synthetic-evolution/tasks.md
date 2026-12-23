## 1. G-A 合成版本机制

- [x] 1.1 EVO-L1/L2/L3、AT08：范围分类、L3 始终拒绝、L2 缺证拒绝、回退及并发修订保护 5 项通过，见 `artifacts/m11-synthetic-evolution/targeted.xml`。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 POC-23、EVO-L1/L2/L3、AT08：PARTIAL。责任 M11+M02/M04；受保护工件变更提取、独立审核与基准测试、L3 真实强认证批准、实际部署和回退接线后，验证分类不可规避、升级效益及实际版本回退。当前无真实能力激活。

## 3. 本地策略代码版本、可复用组件与研究迭代切片（2026-12-15，一期）

- [x] 3.3 V3.2 R2-03 / P2-04.1–04.3 本地特征子项：冻结有限特征、编译与登记、重读验证、同动量不同特征导致实际 OOS 成交差异，拒绝未来索引与未冻结特征；见 [验证记录](../../../DEVELOPMENT_PROGRESS.md)。不代表研究级验收。
- [x] 3.4 V3.2 R2-03 / P2-04.2 本地有界重生成：仅冻结范围内窗口错配允许一次修复；违规不重试，耗尽终止；失败及成功尝试留痕，最终工件进入实际回测并归档。135 项受影响测试通过，见 [记录](../../../DEVELOPMENT_PROGRESS.md)。跨协议策略版本血缘及真实模型联验仍不作为本地切片通过证据。

- [x] 3.1 RES-008/RES-009/RES-014 本地切片：新增 `poc/research/local_strategy_registry.py`（AST 静态守卫：允许导入白名单、禁止调用、禁止 dunder 名称/属性、拒绝 NUL 与 >200,000 字节、`validate_strategy_code` 返回规范化代码与 SHA-256；`LocalStrategyRegistry` 三张 SQLite 表；`register_strategy_version` 线性版本链 `v1..vn` + 同代码同备注幂等 + 同代码异备注拒绝 + 父版本校验；`register_strategy_component` `CMP-<12位>` 按名称与代码摘要递增版本；`record_strategy_iteration` `ITR-<12位>` 仅允许相邻版本且校验父版本；版本历史与组件列表 Markdown 渲染）与 `scripts/run_local_strategy.py`（`--print-template`/`--register-version`/`--show-history`/`--register-component`/`--list-components`/`--record-iteration` 恰选其一）；测试 `tests/unit/test_local_strategy_registry.py` 20 项。边界：仅本地静态守卫与不可变快照登记，不含策略执行沙箱、自动测试修复、自动迭代流水线或正式评审；正式补验保持 2.1。

- [x] 3.2 RES-005/RES-006/RES-007 本地确定性切片（2026-12-15）：新增 `poc/research/local_strategy_forge.py`——`design_strategy_logic` 从模式（`breakout`/`reversion`）与阈值/费用/初始资金/回撤上限参数校验后生成确定性策略逻辑描述；`generate_strategy_code` 渲染含 `PARAMETERS`/`generate_signal`/`manage_position`/`check_risk` 的策略代码并通过既有 AST 静态守卫；`evaluate_strategy_function` 使用受限 AST 解释器（不调用 `exec`/`eval`、步数上限、仅白名单纯内置函数）执行生成代码；`run_strategy_self_tests` 运行静态守卫、参数一致性、信号/持仓/风控向量五类自检；`repair_strategy_code` 仅做换行规范化、补末尾换行与 `PARAMETERS` 规范重写，不修复安全或语义缺陷；`forge_strategy` 串接设计→生成/候选→自检→最多一次机械修复，失败如实保留；`register_forged_strategy` 仅允许自检通过代码登记入本地策略注册中心；新增 `scripts/run_local_strategy_forge.py`（模式/参数/候选文件/输出/报告/可选登记，未通过退出码 2）。测试 `tests/unit/test_local_strategy_forge.py` 23 项（含参数化非法规格、双模式生成与自检、行为向量、错误参数/缺接口/不安全代码检测、修复与不可修复边界、受限解释器拒绝不支持语法、Markdown 边界、登记幂等、CLI 生成/修复/错误/登记）。边界：纯本地模板与确定性规则，不调用 AI/模型，不代表正式策略逻辑设计、代码生成或自动修复验收；正式补验保持 2.1。

- [x] V3.3 T33 合成股票 DEV。隔离实验室核对冻结四臂、独立主体和发布凭据。已验证实际提案切换和按版本回滚，禁止推广。待主审。[本地收据](../../../artifacts/v33/T33/dev-261223-1932/result.json)

- [x] V3.3 T33-FIX1 合成股票 DEV。影子包绑定实际前版与直接记忆。任一依据失效后不得启动、继续裁定或发布，独立观察可在回滚后重提。待主审。[本地收据](../../../artifacts/v33/T33/fix1-261223-2010/result.json)

- [x] V3.3 T33-FIX2 合成股票 DEV。长操作二次观测与首次执行时间使用同一事务校验。回拨和漏写拒绝接纳，成功和已确认过期保存最新读数。待主审。[本地收据](../../../artifacts/v33/T33/fix2-261223-2037/result.json)
