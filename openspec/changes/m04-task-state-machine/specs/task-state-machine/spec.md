## ADDED Requirements

### Requirement: 拒绝过期及错误任务租约
任务状态机 SHALL 仅接受与当前任务、Worker、租约代次及修订匹配的未过期 Worker 更新。

#### Scenario: 过期后重新领取
- **WHEN** 旧租约到期并发生退避和重新领取
- **THEN** 旧租约不能提交，合法旧检查点保留，新租约可继续执行

### Requirement: 暂停和有限恢复
任务状态机 SHALL 保留暂停前已提交的检查点及退避，恢复不直接完成任务；取消和终态不得重新领取。

#### Scenario: 达到尝试上限
- **WHEN** 当前尝试失败或到期且重试已耗尽
- **THEN** 状态变为失败终态，不再发新租约

### Requirement: 合成快照与事件事务一致
合成任务日志 SHALL 在同一事务中按旧修订更新快照并追加不含凭证的 Outbox 事件。

#### Scenario: 并发写入或 Outbox 失败
- **WHEN** 两个写入者使用同一修订号，或者状态写入后 Outbox 失败
- **THEN** 最多一个并发事务提交；事件失败时快照和事件均不提交
