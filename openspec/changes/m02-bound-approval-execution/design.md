# Design

## Context

父目录`docs/modules/safety.md`第11、12、20节及SAFE-UI-46/47/48为依据。审批本身不是执行成功证据，安全状态必须 fail-closed。

## Decisions

- 申请绑定使用规范JSON SHA-256摘要，字段至少包括内容、目标对象、变更版本、显式预算上限及UTC到期时间；这些值创建后不可变。
- 审批写入决策人、决策证据和决策时间；无证据不得批准。状态包括PENDING/APPROVED/REJECTED/DEFERRED/EXPIRED。
- 执行状态独立包括NOT_STARTED/RUNNING/SUCCEEDED/FAILED。只有有效、未过期、绑定摘要完全匹配的APPROVED可开始执行；同一审批不可重复启动。实际执行者必须回传执行ID和结果证据；未接入可信执行器时不声称实际系统执行验收。
- 过期或任一绑定字段变化均拒绝执行；不自动重新批准。候选申请的变化必须新建申请。
- 通过应用服务认证身份；申请由授权申请主体提交，决定仅限HUMAN_ADMIN。底层存储类仅为内部组件，不能作为外部接口。

## Risks

SQLite机制测试不证明MySQL并发、安全隔离或审计链防篡改。当前凭证验证仍由宿主注入，B07未解决。审批记录与既有STOP审计链尚未形成统一不可变审计服务。

## Migration

新增独立审批表，幂等建表，不修改既有表；PoC仅测试内存SQLite。生产库迁移不在本切片中。
