## Why

POC-18 AUD-06 与 AUD-UI-029 要求记录同一研究谱系的样本暴露并识别重复使用。B2.2 允许先以固定合成标识验证登记及重叠判断。

## What Changes

- 增加合成数据及反馈暴露的本地追加台账，按研究谱系和稳定序列识别重叠日期区间。
- 按提交和候选版本冻结固定合成代码、参数、依赖及评价协议的 SHA-256，拒绝验证改写后的提交（AUD-04）。
- 记录正式盲测接线需要的独立身份、存储、可信样本映射和隔离执行前置。

## Capabilities

### New Capabilities
- `synthetic-blind-exposure`: 合成样本暴露的追加登记和重叠查找。
- `synthetic-audit-submission`: 固定合成候选的冻结提交及摘要校验。

### Modified Capabilities
- 无。

- T24 开发验收 共同错误与否决穿透，独立复算冻结股票试验并传播审计否决。

## Impact

仅新增本地合成 SQLite 机制和测试。没有盲测数据、授权接口、执行器或资格写入。
