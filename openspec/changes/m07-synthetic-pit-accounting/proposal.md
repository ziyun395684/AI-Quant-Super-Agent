## Why

AT04、POC-16/17 与 PRD BT-003/005/012/013 要求在相同假设下可复核会计及执行时点。先用 M05 快照验证受限合成逐步基准，不提前开放执行器。

## What Changes

- 新增固定合成单品种的现金/一单位持仓基准，逐决策校验时点及快照内容。
- 计算固定合成费用、逐点现金和权益以及精确总收益率和最大回撤。

## Capabilities

### New Capabilities
- `synthetic-pit-accounting`: 单路径合成逐点时点及资金对账基准。

### Modified Capabilities
- 无。

## Impact

仅本地纯 Python 夹具和 M05 公共快照接口。没有代码执行器、真实订单、数据源、实盘、高精度撮合或资格授予。
