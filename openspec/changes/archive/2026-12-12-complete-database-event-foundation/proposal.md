# Proposal: M01 关系库与事件总线基础能力

## Why
现有MySQL S1-01只验证DB01–14机制，DB13范围仅为单记录JSON隔离恢复；Redis与Outbox relay尚未启动。后续M02及业务模块依赖可恢复、可去重的权威事件路径。

## What Changes
- 建立MySQL权威Outbox与Redis Streams投递边界；Redis不可替代MySQL事件记录。
- 引入租约式relay、失败重试、Inbox事务幂等和聚合版本缺口处理。
- 为Redis设置受保护密码、AOF及`noeviction`；服务仅回环监听，复用本项目网络/命名卷。
- 补充DB13整库逻辑导出/隔离恢复演练，并覆盖EVT-01–16。
- 声明并锁定工程实际运行依赖。

## Capabilities
- `durable-event-delivery`: 至少一次消息投递、权威记录、幂等消费及从MySQL重建。

## Out of Scope
真实市场数据、付费服务、生产安全认证、真实订单、未确认的预算/性能阈值，以及其他项目容器/网络/数据卷。

## Risks
至少一次投递允许Redis中有重复消息；必须由Inbox阻断重复副作用。Redis数据丢失时从MySQL重放。数据库故障/Redis不可用不得删除或提前确认权威事件。整库恢复成功不等于生产灾备RPO/RTO验收。
