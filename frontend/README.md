# AQS 只读研究控制台（M12 本地切片）

在工程根目录执行：

```powershell
Set-Location frontend
npm ci --ignore-scripts --no-fund --no-audit
npm run build
npm run dev
```

开发服务只绑定 `127.0.0.1`，打开命令输出的本地地址。没有部署同源后端时，总览显示「研发快照不可用」，不会显示演示数字。

编译后用已有 Microsoft Edge 运行本地验收：`npm run test:e2e`。它会临时绑定 `127.0.0.1:15684`、启动真实 HTTP/WebSocket 合成数据夹具及 Vite 预览，退出即停止。夹具不是业务服务，也不打包到 `dist/`。

## 候选接线契约（正式部署待验）

- `GET /api/v1/dashboard/overview`：JSON 对象，包含 `revision`、`researchProjects` 和 `activeExperiments`，均为非负安全整数。`revision` 应在同一权限及统计范围内单调递增；至少一项非零时才显示有统计数据；有效双零是空结果。401/403 时界面清除快照；其他失败不伪装为空。
- `WS /api/v1/dashboard/events`：客户端不发送业务消息；`{"type":"overview.invalidated","revision":3}` 仅使客户端重新 GET。授权拒绝时，已建立的 WebSocket 应以 1008、4401 或 4403 关闭。拒绝握手的 HTTP 状态不对浏览器 WebSocket API 可见，不可单靠 UI 推断身份状态。
- API 和订阅都必须在服务端验证身份、资源权限及订阅周期内的撤销。浏览器状态不是授权，也不提供控制命令、模型动作、盲测或交易入口。
