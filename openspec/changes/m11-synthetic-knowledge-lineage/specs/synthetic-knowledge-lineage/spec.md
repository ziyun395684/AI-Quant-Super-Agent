## ADDED Requirements

### Requirement: 合成知识依赖按可用时点固化
合成血缘 SHALL 只登记已存在且不晚于衍生时点的依赖版本，并保留原始关系。

#### Scenario: 依赖缺失或记录重绑
- **WHEN** 引用未知、未来或自引用的依赖，或者同一版本登记不同的依赖集合
- **THEN** 拒绝登记并保留原记录

### Requirement: 下游复用检验覆盖传递失效
读取可复用性 SHALL 检查所有上游的失效时点，并能列出受单次失效影响的下游。

#### Scenario: 派生对象的间接依赖失效
- **WHEN** 上游存在已经生效的失效事件
- **THEN** 阻断该节点和所有可见下游的复用，保留较早时点的历史关系及未受影响的分支

### Requirement: 本地实验尝试写入六类记忆并可按可见范围检索
本地实验登记结果 SHALL 幂等写入 EXPERIMENT 记忆并保留协议与实验证据摘要，本地检索 SHALL 只返回查询时点可见且已验证的记忆。

#### Scenario: 成功与失败实验尝试写入记忆
- **WHEN** 本地实验协议存在已完成或失败的尝试
- **THEN** 成功尝试以实验证据摘要为摘要、失败尝试保留停止原因并写入 EXPERIMENT 记忆，重复写入幂等；未复核时为 PENDING 不可检索

#### Scenario: 按可见范围检索本地记忆
- **WHEN** 检索者按关键词或类型查询本地记忆
- **THEN** 仅返回该时点可见且 VALID 的共享记忆或本人私有记忆，失效记忆按失效时点过滤，非法 query/limit/类型被拒绝

### Requirement: LAB 私有经验仅绑定原始结果
LAB 同 Mission 的下一轮 SHALL 校验私有归档的归属、来源摘要、内容摘要、状态与七日执行时钟有效期；PENDING 经验不是已验证知识，不触发 L2/L3。已选共享引用 SHALL 在假设派发前复核当前有效性。

#### Scenario: 已失效、过期或篡改的经验
- **WHEN** 下一轮消费的经验已失效、过期、越权或内容摘要变更
- **THEN** 拒绝新的模型调用与任务派发，已完成轮次历史归档仍可重读而不重复执行

#### Scenario: 任务被取消或记忆审核未通过
- **WHEN** 研究任务被取消，或未接受的评审记忆被失效
- **THEN** 取消以独立终态归档且不启动下一轮；未接受的评审不能通过失效变成历史有效知识

### Requirement: Reviewed stock observations govern downstream capabilities
The offline LAB SHALL use the research cutoff, actual review, live execution clock and transitive provenance when selecting an L1 source for an L2 package. A failed experiment SHALL remain inspectable without becoming evidence of success.

#### Scenario: A counterexample, expiry or withdrawal invalidates a dependency
- **WHEN** an upstream observation is no longer valid
- **THEN** pending packages SHALL require review, dependent work SHALL be blocked and published packages SHALL be marked invalid in the same invalidation transaction
- **AND** stale knowledge SHALL NOT authorize a new proposal, even after reopening. An unrelated source remains available.

#### Scenario: A proposal is the first operation to discover expiry
- **WHEN** selecting an observation at or after its own or an ancestor's expiry during a freeze
- **THEN** the LAB SHALL refuse the proposal without a trial and atomically retain the expiry, affected package and work states, and observed execution time across restart
- **AND** a failed propagation write SHALL roll back the entire operation. A valid independent source and its unrelated work SHALL remain usable.
