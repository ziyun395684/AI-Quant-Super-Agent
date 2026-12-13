# Design: M01 关系库与事件总线基础能力

## Context
M00已通过。MySQL 8.4现有S1-01测试报告通过，但DB13仅恢复单条记录。Redis本机候选镜像为`redis:7-alpine`，本地内容版本7.4.12/digest `sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`；完整SBOM/CVE/许可证审查尚未完成，仅用于本地合成PoC。

## Architecture
- MySQL Outbox为事件权威来源，业务变更与事件在同一事务提交。
- Relay用短租约领取未发布事件，投递Redis Stream后标记发布。崩溃可导致重复发布，消费者Inbox在同一业务事务内阻止重复副作用。
- Redis使用密码、AOF、`noeviction`及专属持久卷；密码从只读secret文件加载，不写Compose明文或普通环境变量。
- 聚合版本单调检查：重复/旧版本幂等忽略；版本缺口保留待处理并从Outbox补齐；非法/超限事件进入失败登记，不静默ACK。
- 重建以MySQL为准，支持Stream丢失后按稳定事件ID重放；不因Redis确认而删除Outbox历史。

## Failure Handling
Redis停止/拒收时保留MySQL事件并退避重试；relay租约到期后可被其他worker接管。成功投递但MySQL未标记时允许重复投递。Inbox与业务副作用需在同一数据库事务。PoC故障测试仅触及`aqs-poc`专属服务，保留命名卷。

## Verification
使用p311及本机专属MySQL/Redis；合成1000事件对账、重复投递/消费、服务停启、Redis数据清空后的重放和并发处理。DB13另行导出全部专属测试库表并恢复到全新隔离schema，对账表结构、行数及摘要。所有未实际执行场景保持NOT_RUN/PARTIAL。
