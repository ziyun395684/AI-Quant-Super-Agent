# Proposal

## Why

M02是模型调用、Agent调度和不可信代码执行前置的安全底座。当前项目尚无可供业务调用的原子预算账本或独立紧急停止执行门；既有预算集成测试为局部测试辅助，不能替代可复用实现。

## What Changes

- 新增全局月度、全局日度、项目、任务四级预算账户、幂等预留、已知费用结算及未知费用保留能力，不设置未确认的预算金额；账户未配置时拒绝新增付费预留。
- 新增与普通Agent流程解耦的确定性运行控制状态及fencing token，危险副作用必须在同一数据库事务内校验当前运行令牌。
- 保持真实付费、模型凭证访问及真实订单通路关闭；本变更仅使用合成金额和本地测试。

## Capabilities

### New Capabilities
- `atomic-budget-control`: 四级预算原子预留、幂等、防超支和费用未知保护。
- `independent-safety-control`: 独立紧停状态与fencing校验，控制危险操作准入。

### Modified Capabilities
无。

## Impact

新增`poc/budget`及`poc/security`确定性服务和测试；使用既有SQLAlchemy/p311及MySQL测试服务，不增加依赖、不改共享环境。沙箱隔离、完整审批绑定/恢复协议、预算与资源联查及生产级独立部署仍需后续M02工作，当前不得标记为完成。
