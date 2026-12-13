# Proposal

## Why

POC-22既有探针只检查Docker配置与限值下发；SEC-06–09需要在受控合成执行中观察实际拒绝或终止。

## What Changes

- 增加独立于既有基线的固定资源负向矩阵，逐项记录内核事件、Docker退出状态及宿主墙钟。
- 加入不触发超时的完成对照。基础隔离或取证不成立时不得判通过。

## Capabilities

### New Capabilities

- `sandbox-resource-verification`：固定合成工作负载的沙箱资源限制实测工具。

### Modified Capabilities

无。

## Impact

覆盖POC-22 SEC-06–09的本地机制，AT12仍为PARTIAL。无业务API、宿主挂载、任意程序入口、盲测数据或生产执行器接线。
