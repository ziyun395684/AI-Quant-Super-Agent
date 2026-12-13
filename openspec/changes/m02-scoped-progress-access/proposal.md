## Why

角色允许「查看授权研究进度」不等同于任意项目可读。M02-01 需证明按资源拒绝，不能等待 B07 的生产身份选型才验证机制。

## What Changes

- 通过受信宿主注入已角色门控的身份解析器，仅读取精确授权的合成项目进度计数。
- 缺失、跨项目、旧凭证引用、撤销、过期及权威不可用均不返回数据。
- 不加入 HTTP、授权管理、身份发行、盲测或代码执行入口。

## Capabilities

### New Capabilities
- `scoped-progress-access`: 合成项目进度的精确资源门禁。

### Modified Capabilities
无。

## Impact
新增本地 SQLite 只读适配器与夹具。现有权限矩阵、数据库、Docker 卷及生产部署保持不变。
