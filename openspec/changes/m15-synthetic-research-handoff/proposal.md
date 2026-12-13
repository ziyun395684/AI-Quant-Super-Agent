## Why

M15-02 和 POC-24 要求先验证合成研发流程。先贯通持久化任务、实验、审计冻结、回放时钟和准入预检，验证中断和不合格路径。

## What Changes

- 在 M04 租约下，从持久 M06/M07 固定实验结果交接任务终态。
- 对照冻结协议、审计提交、回放和 G3/G7-A/R 证据进行合成预检。

## Capabilities

### New Capabilities
- `synthetic-research-handoff`: 合成研发记录的跨模块交接和证据核对。

### Modified Capabilities
- `synthetic-replay-clock`: 读取完全消费的精确回放计划并重验快照内容。

## Impact

使用现有合成 SQLite、固定会计基准和门禁引用。从真实独立证据来源、订单和资格授权的接线继续保持隔离。
