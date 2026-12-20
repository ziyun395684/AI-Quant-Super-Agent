## Why

M05-01 必须在接入真实历史源前验证时点安全、缺失隔离和修订不改写历史证据（AT03、POC-15 DATA-01/03/04/05/08/10，DATA-UI-43/44/45）。

## What Changes

- 新增固定合成收盘点原始批次、版本化时点选择和完整输入快照。
- 禁止读取未来事件或未来可用修订；缺失和隔离不填充；快照按内容寻址并验证读回。
- V3.2 R2-02：在 LAB 股票研究协议中绑定主备数据质量、交易日历隔离规则及仅引用的盲窗清单；盲测执行留 R2-09。

## Capabilities

### New Capabilities
- `synthetic-pit-snapshots`: 固定合成数据时点查询、显式质量否决及快照复现。

### Modified Capabilities
- 无。

## Impact

仅本地 Python/SQLite，未接数据供应商、盲测库、正式准入、API 或执行器；不增加项目依赖。
