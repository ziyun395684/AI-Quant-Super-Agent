## Added Requirements

### Requirement: 分阶段紧急停止
系统 MUST 在持久化STOP请求的同一事务推进fencing并立即阻断危险操作；请求提交后状态 MUST 显示STOPPING，不能把请求受理表述为全部服务已停止。

#### Scenario: 停止请求立即封锁
- **GIVEN** 系统处于RUNNING且危险操作持有当前fencing token
- **WHEN** STOP请求事务提交
- **THEN** 状态为STOPPING且旧token危险操作被拒绝

### Requirement: 逐服务停止确认
系统 MUST 使用可信配置的非空必需服务清单，逐服务记录与当前停止轮次绑定的停止回执。只有所有必需服务确认停止后 MUST 进入STOPPED。清单缺失、不一致、服务回执缺失或存储不可用时 MUST 保持危险操作阻断且不得报告STOPPED。

#### Scenario: 服务未确认时不可伪报停止完成
- **GIVEN** 至少一个必需执行服务尚未确认
- **WHEN** 查询全局安全状态
- **THEN** 状态仍为STOPPING且未确认服务可识别

#### Scenario: 全部服务确认后停止完成
- **GIVEN** 当前轮次中每个必需服务均有有效STOPPED回执
- **WHEN** 最后一个服务确认事务提交
- **THEN** 状态变为STOPPED并留下审计证据

### Requirement: 停止轮次隔离
服务回执 MUST 绑定fencing token；重启、重复确认、旧轮次确认或未知服务不得推进当前轮次完成。

#### Scenario: 旧轮次回执不能完成新停止
- **GIVEN** 新STOP请求已推进fencing token
- **WHEN** 服务提交旧token的停止回执
- **THEN** 回执被拒绝且当前轮次继续STOPPING

### Requirement: 完全停止后显式恢复
系统 MUST 仅在当前配置服务全部确认停止、人工显式确认且审计链有效时允许恢复。服务尚未完全停止时恢复 MUST 被拒绝。

#### Scenario: 未全部停止禁止恢复
- **GIVEN** 状态为STOPPING且有未确认服务
- **WHEN** 请求人工恢复
- **THEN** 恢复被拒绝且所有危险操作继续阻断

#### Scenario: 旧库或丢失的安全证据不能自动开放
- **GIVEN** 旧库未显式迁移，或现行清单/本轮记录与预期不一致
- **WHEN** 启动服务或持有旧fence的事务请求危险操作
- **THEN** 危险操作被拒绝；显式旧库迁移开启新一轮STOPPING，不复用旧状态作为证据

#### Scenario: 工作事务已有旧状态快照
- **GIVEN** MySQL工作事务已读到RUNNING的快照但尚未通过事务内守卫
- **WHEN** STOP在权威事务提交，工作事务再调用守卫
- **THEN** 守卫以事务锁读取当前状态并拒绝；无真实事务的AUTOCOMMIT连接同样不得放行
