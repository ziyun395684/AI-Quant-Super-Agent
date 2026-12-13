## Why

POC-23、AT08 和 M11-02 要求系统独立判定进化级别、约束发布并保留回退证据。先验证固定合成版本的切换门禁。

## What Changes

- 按冻结清单差异分类 L1/L2/L3，任何权限或核心变化按 L3 处理。
- 用 SQLite 追加保存合成版本切换和回退，复核候选与当前修订绑定。

## Capabilities

### New Capabilities
- `synthetic-evolution`: 合成进化分级、切换和回退。

### Modified Capabilities
- 无。

## Impact

仅写入合成版本台账，无真实能力部署或人工审批入口。
