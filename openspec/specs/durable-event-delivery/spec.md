# Capability: durable-event-delivery

## Purpose

提供MySQL权威事件记录与Redis Streams至少一次投递能力，通过事务Inbox和聚合版本检查保障本地业务副作用幂等，并支持从权威记录恢复传输流。

## Requirements

### Requirement: Transactional authority
系统 MUST 在MySQL事务中与业务状态变更一并持久化每个领域事件。Redis MUST NOT 作为权威事件账本。

#### Scenario: Business transaction rollback
- **GIVEN** 业务变更和Outbox事件在同一事务中暂存
- **WHEN** 该事务回滚
- **THEN** 业务变更和Outbox事件均不可见

### Requirement: At-least-once relay
Relay MUST 保留事件，直到MySQL中持久记录其投递状态，并允许崩溃后的安全重投。

#### Scenario: Crash after stream append
- **GIVEN** Stream追加成功但relay未记录发布状态
- **WHEN** 租约过期且另一个relay重试
- **THEN** 投递可以重复，但consumer MUST 至多应用一次业务副作用

### Requirement: Durable idempotent consumption
系统 MUST 在与副作用相同的事务中持久化consumer/event身份，并拒绝对聚合版本缺口执行正常确认。

#### Scenario: Duplicate delivery
- **GIVEN** consumer此前已提交某事件
- **WHEN** 同一事件再次投递
- **THEN** handler MUST NOT 再次应用业务副作用

### Requirement: Rebuild from authority
Redis数据丢失后，系统 MUST 能从MySQL保留的事件重建Stream内容。

#### Scenario: Redis stream loss
- **GIVEN** MySQL中权威Outbox事件仍存在且Stream缺失
- **WHEN** 执行重建
- **THEN** Stream可被重新填充且重复副作用仍受到阻止

### Requirement: Secure local Redis configuration
本地Redis服务 MUST 要求受保护的secret，启用AOF和`noeviction`，仅绑定loopback并保留项目专属命名卷。

#### Scenario: Redis starts only with protected local settings
- **GIVEN** 项目专属secret文件存在
- **WHEN** Redis Compose服务启动
- **THEN** listener MUST 仅loopback可达、要求认证、启用AOF并使用`noeviction`策略
