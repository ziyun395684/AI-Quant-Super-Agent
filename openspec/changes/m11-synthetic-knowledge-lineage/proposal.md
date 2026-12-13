## Why

AT08、MEM-UI-26 和 MEM-UI-27 要求知识失效沿依赖传播，并在读取时尊重知识可用时点。

## What Changes

- 保存合成知识版本与衍生对象的不可变依赖边。
- 保存失效事件，按指定时点拒绝复用受影响对象并定位待复验的下游记录。

## Capabilities

### New Capabilities
- `synthetic-knowledge-lineage`: 合成血缘、复用时点及传递失效。

### Modified Capabilities
- 无。

## Impact

新增本地 SQLite 机制。正式资源授权、检索服务、复验执行与能力回退另行接线和验收。
