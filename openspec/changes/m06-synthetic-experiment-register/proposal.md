## Why

AT02、PRD RES-004/009/010/012、BT-013 与 LAB-034/035 要求冻结预注册并保留所有尝试（含失败）。以 M05 本地合成快照先验证台账契约，不等待真实执行器。

## What Changes

- 新增固定合成预注册与追加式尝试/终态，绑定评价、策略、参数及已存在的快照。
- 保留失败、取消和未完成记录；仅接受精确重投，不覆盖同 ID 的异载荷。

## Capabilities

### New Capabilities
- `synthetic-experiment-register`: 本地合成预注册、尝试及结果的不可变账本。

### Modified Capabilities
- 无。

## Impact

新增 Python/SQLite 库和本地测试。无执行入口、指标伪造、资格授予、数据导出、依赖或共享配置改动。
