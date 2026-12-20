## Why

现有本地股票研究可执行固定回测，但未形成由一次启动驱动、消费上一轮结果的自主研究。V3.2 R1-00～09 先验 L1 股票日线闭环。

## What Changes

- 复用 AQS 控制、任务、行情、实验与档案设施，接通有界、可验证的两轮 CLI 研究。
- 阶段输入和输出绑定实际计算证据；归档失败、NO_OP 和停止，缺关卡拒绝研究级准入。

## Capabilities

### New Capabilities

- `autonomous-research-lab`：离线股票日线两轮自主研究闭环。

### Modified Capabilities

无；已有模块增强按对应模块变更记录。

## Impact

涉及 M02/M03/M04/M05/M06/M07/M11/M15；新路径限 LAB_OFFLINE，不开真实模型、付费、盲域、实盘或正式准入。R2/R3/X 不在本变更验收范围。
