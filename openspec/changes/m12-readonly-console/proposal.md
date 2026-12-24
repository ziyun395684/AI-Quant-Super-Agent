## Why

M12 仅依赖 M00。为等待 M02 安全联验时继续独立工作，先接通可运行的只读研究总览，避免把旧原型的合成数字、急停按钮或实时交易状态带入产品。

## What Changes

- T12 明确区分离线配置检查、合成回环及真实模型验证。继续沿用原角色表单和掩码，纠正测试与审计页面的提示。

- 新增项目局部 React/TS/Vite 前端、十大中心导航壳和研发总览只读适配器。
- 用真实 HTTP/WebSocket 合成夹具验证浏览器状态、断线重连和授权撤回的界面行为；不声称已接业务服务。
- 不提供写操作、群聊、券商、实时行情或候选代码入口。

## Capabilities

### New Capabilities
- `readonly-research-console`: 只读控制台导航、研发快照及连接状态。

### Modified Capabilities
无。

## Impact
仅新增 `frontend/` 与浏览器验收；不改变数据库、Docker、Python 环境或 M02 发布约束。
