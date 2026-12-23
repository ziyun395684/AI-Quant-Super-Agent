## Why

POC-19 REP-01/02 要求按历史事件顺序推进，并保持重复输入幂等。先用 M05 合成时点快照验证可续跑的虚拟时钟。

## What Changes

- 冻结合成快照序列与数据版本，在 SQLite 事务中推进时钟游标。
- 按冻结序号识别重复输入、冲突和缺口，并复核下一快照的内容完整性。

## Capabilities

### New Capabilities
- `synthetic-replay-clock`: 固定合成序列冻结、虚拟时钟与重复投递处理。

### Modified Capabilities
- 无。

- T25 开发验收 逐事件回放及停机恢复，接入独立股票回放时钟、受控意图和事务恢复。

## Impact

新增合成回放游标及固定测试。无订单、成交、账户或资格写入。
