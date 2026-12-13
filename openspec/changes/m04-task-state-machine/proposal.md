## Why

M04-01 需要独立于 Agent 框架与执行器的确定性任务状态机（PRD §5.4/AUT-010/011、SAD §5、POC-08/10）。先验证暂停、退避、检查点和过期租约边界，再连接存储与事件。

## What Changes

- 新增纯任务状态转移模块，保持任务完成与实验评价、资产准入分离。
- 定义拒绝过时修订、跨任务或过期租约提交、无界重试等行为。

## Capabilities

### New Capabilities
- `task-state-machine`: 任务生命周期和租约内的检查点/完成规则。

### Modified Capabilities
- 无。

## Impact

新增 Python 纯规则、合成 SQLite 日志与确定性测试；复用 M01 Outbox 接口，无新依赖、运行入口、正式 schema 迁移或对 M02 权威的替代。
