## Why

B2.2 允许不等待 M02-V 先交付 M03-01 的离线模型调用契约。SAD §13、resources、POC-09 与 AT09 要求权限、路由、计量、四级预留和未知费用保留不能由供应商适配器绕开。

## What Changes

- T12 X-02 离线工程增加单次 A02 合成请求、纯协议核对和本机独占回环假服务。验证同库审批、停止、零费计量和崩溃后恢复。禁止连接真实服务，整卡保持 WAIT_EXT。

- 增加固定合成用例、MODEL-L0–L4 路由、受信任策略及结构化结果契约。
- 增加报价、按尝试原子认领的预算端口、结果分类及范围隔离缓存。
- 记录 M02/M04/M06 接线、LiteLLM 比较和真实调用的补验前置；不安装供应商 SDK，不读取凭证、不开放网络或付费。

## Capabilities

### New Capabilities
- `offline-model-gateway`: 固定合成夹具模型网关及失败关闭预算边界。

### Modified Capabilities
- 无。

## Impact

新增 `poc/model_gateway` 及合成测试；不改数据库 schema、不接 Agent、API 或真实账单。仅验证模块本地行为；真实费用预算仍为零。
