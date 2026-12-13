## Why

B02 和 AT12 要求审核即将运行的依赖及镜像。先建立与锁文件和本地镜像摘要可对账的供应链证据。

## What Changes

- 为 Python、前端开发/构建与运行依赖生成 CycloneDX 清单。
- 为 Compose 固定的 MySQL 与 Redis 公共镜像生成 SPDX 清单，复核许可、缺失元数据与漏洞扫描范围。

## Capabilities

### New Capabilities
- `supply-chain-evidence`: 对特定发布候选的清单、来源和扫描证据登记。

### Modified Capabilities
- 无。

## Impact

报告及 OpenSpec 验收记录。仅忽略目录保存扫描工具、数据库和机器可读产物，不改共享环境、容器或版本锁。
