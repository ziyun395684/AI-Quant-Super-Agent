## Added Requirements

### Requirement: 独立证据控制恢复准入
安全控制应用服务 MUST 在授权且人工显式确认后，从受信宿主端口读取当前已停止轮次的独立证据，按完整八项检查、PASS、观察及有效时间校验。申请人 MUST NOT 提供检查结果。

#### Scenario: 缺证据或未全部合格时拒绝
- **GIVEN** 宿主证据不可用，或有缺失、失败、重复、过期、预先采集的检查
- **WHEN** 授权人员请求恢复
- **THEN** 状态保持STOPPED，危险操作继续拒绝

#### Scenario: 独立证据及人工确认均满足
- **GIVEN** 当前轮次STOPPED，八项证据当前有效且合格
- **WHEN** 经过授权的人员显式确认恢复
- **THEN** 权威事务先进入持久化RECOVERING阶段并提交证据摘要审计，危险操作继续拒绝

### Requirement: 分阶段释放后才恢复运行
恢复 MUST 经持久化RECOVERING阶段并逐服务释放确认后才进入RUNNING；任一阶段失败或重启后 MUST 保留RECOVERING及未释放服务，不得直接开放运行。

#### Scenario: 有服务未释放时不得运行
- **GIVEN** 已进入RECOVERING且仍有必需服务未确认释放
- **WHEN** 调用最终恢复或使用旧围栏执行副作用
- **THEN** 拒绝进入RUNNING，副作用与旧新围栏均被拒

#### Scenario: 提升失败或重启后停在RECOVERING
- **GIVEN** 证据与释放均已提交，但写入RUNNING前失败或进程重启
- **WHEN** 系统重新加载控制状态
- **THEN** 状态仍为RECOVERING、未释放服务保持待确认，可继续确认后提升；中止恢复须重新走停机确认

#### Scenario: 恢复审计被篡改
- **GIVEN** RECOVERING阶段的RECOVERY_CHECK审计记录被改写
- **WHEN** 请求提升为RUNNING
- **THEN** 拒绝恢复并报告审计完整性错误

### Requirement: 围栏绑定及原子复核
恢复 MUST 在权威状态锁内重新校验本轮围栏及证据有效性，证据不得跨STOP使用。

#### Scenario: 读取证据期间发生新紧停
- **GIVEN** 宿主开始为轮次A获取证据，此时尚未锁定恢复
- **WHEN** 新的STOP轮次B已完成并收到旧轮次A的恢复证据
- **THEN** 恢复不能开放轮次B且不伪造成功审计
