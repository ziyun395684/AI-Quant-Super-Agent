## ADDED Requirements

### Requirement: LAB 样本内冻结的特征绑定到实际策略版本
股票 LAB 的 A04 SHALL 只从冻结允许集选择 `CLOSE_DELTA` 或 `OPEN_DELTA`，仅用当前及前一交易日已可知快照。代码、规格、编译器及自检须通过登记版本重读验证后方可运行。

#### Scenario: 更换受限特征改变下一收盘成交
- **WHEN** 同一动量策略的当前收盘高于昨日收盘却低于昨日开盘，且合法订单能于下一收盘成交
- **THEN** 以昨日收盘为参考的版本买入，以昨日开盘为参考的版本不买入；不同工件摘要能重现上述差异，未知特征或冻结范围外特征拒绝

### Requirement: 股票 LAB A04 仅对受限窗口错配允许一次重生成
A04 SHALL 保持冻结假设和数据，不接受任意源码或越界特征。仅当合法结构的算子和特征在冻结范围内且窗口不符时，才允许用相同训练证据和有限原因码进行一次重生成；在原租约及安全栅栏下保存每次结果。

#### Scenario: 合法重生成后登记并执行
- **WHEN** 第一次返回仅窗口错配而第二次符合协议且自检通过
- **THEN** 记录错配和成功两次，登记最终工件，回测只加载经验证的工件

#### Scenario: 安全违规或重复错配
- **WHEN** 请求含越界特征或代码字段，或重生成后仍窗口错配
- **THEN** 终止且不登记可执行工件；前者不重生成，两种情况均保留已发生的尝试证据

### Requirement: 根据冻结清单差异确定合成进化级别
合成门禁 SHALL 按实际清单差异分类，权限或核心差异必须升格至 L3。

#### Scenario: 候选同时更改能力和权限
- **WHEN** 受信合成清单的能力和权限摘要均改变
- **THEN** 分类为 L3，并拒绝通过本地入口激活

### Requirement: 版本切换与回退附证及留痕
合成台账 SHALL 核对当前修订和候选摘要，保存每次切换与回退，拒绝需要独立测试但缺证的 L2。

#### Scenario: 恢复已激活版本
- **WHEN** 已激活的历史版本及当前修订具有匹配的合成证据
- **THEN** 追加回退记录，保留此前的切换历史

### Requirement: 本地策略代码版本、可复用组件与研究迭代登记
本地策略注册中心 SHALL 保存不可变策略代码版本、可复用组件版本与相邻版本研究迭代记录，并在登记前对策略代码执行静态安全校验；不安全、超大或缺少接口的代码 MUST 拒绝登记，策略版本链 MUST 线性递增，相同代码与备注 MUST 幂等返回既有记录，冲突载荷 MUST 拒绝。

#### Scenario: 登记策略版本并记录迭代
- **WHEN** 同一策略依次登记 `v1`、`v2` 并记录 `v1→v2` 研究迭代
- **THEN** 版本保持线性父版本链且迭代历史可渲染，重复提交相同代码与备注幂等返回既有记录

#### Scenario: 拒绝不安全或越界代码
- **WHEN** 代码缺少必需接口、导入非白名单模块、调用禁用函数、使用 dunder 名称/属性或超过大小上限
- **THEN** 拒绝登记且不写入任何版本或组件记录

### Requirement: 本地确定性策略逻辑设计、代码生成与自检修复
系统 SHALL 从已校验的模式与参数确定性生成策略逻辑描述及接口完备的策略代码，并在不执行原生 `exec`/`eval` 的受限解释器中运行静态守卫、参数一致性与信号/持仓/风控向量自检；未通过自检时仅允许做换行、末尾换行与 `PARAMETERS` 规范重写等机械修复，安全或语义缺陷 MUST 保持失败并如实报告。仅自检通过的代码可登记入本地策略注册中心，结果 MUST 标注不调用 AI/模型且非正式 RES-005/006/007 验收。

#### Scenario: 生成代码并通过全部自检
- **GIVEN** 合法的模式与阈值/费用/初始资金/回撤参数
- **WHEN** 运行本地策略锻造
- **THEN** 生成代码通过静态守卫与五类自检，重复运行代码与摘要一致，且可幂等登记为策略版本

#### Scenario: 机械修复与不可修复失败
- **WHEN** 候选代码参数与设计不一致或含 CRLF/缺末尾换行，或含非白名单导入/缺失接口
- **THEN** 前者按规范参数与换行修复后重跑自检，后者不被修复且如实报告未通过自检

### Requirement: Isolated stock capability review and rollback
The offline LAB SHALL restrict proposals to bounded research methods, freeze their scope, source, hypothesis and predecessor before trials, and separate the author, test operator and independent judge by authenticated subject and credential. Synthetic results SHALL NOT authorize promotion to a real service, permission changes or a core change.

#### Scenario: A complete paired rehearsal changes proposal ordering
- **WHEN** a reviewed observation supports a preregistered method, the four synthetic arms and controls reconcile, and the paired result meets the frozen development criterion
- **THEN** an authorized release SHALL change the actual isolated proposal ranking and retain the prior version, test and decision references
- **AND** an authorized rollback of that revision SHALL restore the earlier ranking on identical input after restart.

#### Scenario: Missing evidence or failed regression
- **WHEN** an actor reviews its own proposal, a sample fails, a control or budget is inconsistent, or the switch and review history disagree
- **THEN** the system SHALL refuse the unsupported transition or use, preserve the trial evidence and never increase the allowed resources.

#### Scenario: A frozen comparison loses its predecessor
- **WHEN** the active predecessor loses its evidence after a successor freezes against it, even if the successor uses a different valid observation
- **THEN** the LAB SHALL persist the predecessor dependency, require revalidation of frozen, tested and judged successors, and prevent a new trial or further transition
- **AND** authorized rollback SHALL preserve the option to submit the independent observation against the restored baseline.

#### Scenario: Execution time advances during a long operation
- **WHEN** a shadow trial, judgment, publication or active recommendation samples the execution clock again
- **THEN** the LAB SHALL accept equal or advancing observations only, recheck live evidence at completion and atomically retain that time with success or confirmed invalidation
- **AND** a regressing clock, failed write or ordinary failure SHALL roll back the operation without an accepted step, version change or recommendation. Reopening SHALL respect the committed observation.
