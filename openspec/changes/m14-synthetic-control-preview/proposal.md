## Why

CHAT-UI-18/19 和 AT10 要求将人工指令变为可核对的类型化命令，并区分执行结果和普通文字。

## What Changes

- 将一个固定中文暂停指令解析为精确目标及当前 M04 修订号的合成草稿。
- 只读复核范围及任务状态，拒绝不明确、复合及越权文本。

## Capabilities

### New Capabilities
- `synthetic-control-preview`: 合成暂停指令只读预览。

### Modified Capabilities
- 无。

## Impact

通过 M04 的任务读取接口验证草稿。无群聊监听、网络服务、命令调度写入或执行回执。
