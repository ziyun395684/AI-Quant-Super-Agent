# M12 只读研究控制台 — 限定验收（2026-12-12）

依据 D02/D04/D08、`UI_UX_SPEC`、dashboard 和 POC-24。React/TS/Vite 真实编译；旧原型只作视觉参考，业务数据不复制。M12-01 部分完成，M12-02 本切片落实；正式接线及 M12-V 未验收。

环境：Windows、Node 22.23.1、npm 10.9.8，已装 Microsoft Edge 158.0.4370.61；React/React DOM 19.3.1、Vite 8.4.2、ws 8.23.2（MIT），TypeScript 5.9.3、Playwright 1.66.0（Apache-2.0），React 类型声明（MIT）。包仅位于 `frontend/`，来自 npm 公共注册表，锁文件含精确版本及完整性摘要，不运行安装脚本。未完成漏洞/供应链审核，不改变 B02。

在 `frontend/` 实际执行：

| 命令 | 结果 | 证据（相对于项目根） |
| --- | --- | --- |
| `npm ci --ignore-scripts --no-fund --no-audit` | exit 0，按锁安装 | `artifacts/m12-readonly-console/npm-ci.log` |
| `npm run build` | exit 0，TS 严格应用类型检查及生产构建 | `artifacts/m12-readonly-console/build.log` |
| `npm run test:e2e` | exit 0，9 passed（14.6 秒） | `artifacts/m12-readonly-console/e2e-final.log`、`e2e.xml`（同目录） |

覆盖：1920×1080、2560×1440、3840×2160、390×844 无水平溢出/键盘导航/返回。实际 HTTP 延迟、空、403、503、非法 JSON 结构、用户重试。实际 WebSocket 断连、重连补拉、重复事件并为一次 GET、主动权限拒绝后清除数据且不重连、旧修订拒绝。使用生产构建和仅在测试内运行的回环合成夹具，不能据此宣称真实授权源、数据库统计、十大中心业务、POC-24 或 V1.0 通过。

首次 npm `--prefix` 调用在当前 PowerShell 包装下指向根目录并以 ENOENT 退出；改为进入 `frontend/` 再运行，随后按锁重装和验收通过。浏览器日志提示 `NO_COLOR` 被 `FORCE_COLOR` 覆盖，不影响结果。

## 重连同步与撤权回归（2026-12-12）

WebSocket 握手成功后在成功补读前保持「正在同步快照，现有数据可能过期」。同一 transport 的补读代际隔离：新通知或断开使旧操作失效，撤权立即清除原快照。同步失败与传输断开分别显示，不把旧快照称作当前数据。

同版本环境 `frontend/` 内实际执行 `npm run build`（exit 0）和 `npm run test:e2e`（exit 0，11 passed / 21.2 秒）；日志和 JUnit 见 `artifacts/m12-refresh-guard/`，JUnit 通过 `PLAYWRIGHT_JUNIT_OUTPUT_FILE` 区分历史结果。新增两项实际 Edge/回环 HTTP/WS 测试：服务持有重连 GET，验证握手不取消过期提示；持有期间收到 4403，验证随后释放响应不会恢复数据。仍仅证明合成服务机制，不关闭 M12-V、AT10 或 B07。

## 快照 503 有限补读（2026-12-12）

复现缺口：通道保持连接而权威 GET 暂时失败时，重复的同修订号仍被正确去重，但此前没有自动补读；服务恢复后，要等待新通知或手动重读才会恢复。保留去重和授权门禁，在线补读的 502/503/504 最多重试两次（500 ms、1000 ms）。初次 GET 与格式/修订错误不自动重试。权限拒绝或通道失效立即停止旧任务，不将错误转为零或旧指标。

同版本 Windows / Edge 158.0.4370.61 / Playwright 1.66.0。`frontend/` 实际执行 `npm.cmd run build`、`npm.cmd run test:e2e`，均 exit 0，最终 14 passed（24.9 秒）。通过 Vite 生产构建和实际回环 HTTP/WS 合成服务验证：单次 503 在同一连接恢复；持续 503 共 3 次尝试并停止；503 后 403 立即清指标、关连接且不再请求。后两项推进浏览器时钟，核对真实服务端请求数。日志和 JUnit：`artifacts/m12-snapshot-retry/build.log`、`e2e-final.log`、`e2e-final.xml`（设置 `PLAYWRIGHT_JUNIT_OUTPUT_FILE`）。项目局部 OpenSpec 2.4.0 `validate m12-readonly-console --strict` exit 0。M12-V、AT10、正式授权快照/事件服务保持未验收。

## 通知先于快照投影的有限追平（2026-12-12）

事件通知要求修订 2，但同一权威 GET 可暂时只返回修订 1。旧行为保守拒绝，却不会补读，且重复事件已去重，导致投影即使追平也无法恢复。现在，结构有效且未低于最后接受修订、但低于已知通知修订的快照会被丢弃，复用 500/1000 ms 有界重试。低于最后接受修订的响应仍直接拒绝。该变更不增添授权规则，不修改初次 GET 行为。

Windows / Node 22.23.1 / npm 10.9.8 / Edge 158.0.4370.61 / Playwright 1.66.0。于 `frontend/` 实际运行：

| 命令 | 结果 | 证据（`artifacts/m12-revision-catchup/`） |
|---|---|---|
| `npm run build`（修复前） | exit 0 | `build-before.log` |
| `npm run test:e2e -- --reporter=list --output=<artifacts>/repro-playwright --grep 'lagging snapshot\|persistent snapshot lag'`（修复前） | exit 1，2 项按预期复现：既无法追平，也未进入有界补读 | `repro.log`、`repro-playwright/` 截图与 trace |
| `npm run build`（修复后） | exit 0 | `build.log` |
| `npm run test:e2e -- --reporter=list,junit --output=<artifacts>/playwright`（设置 `PLAYWRIGHT_JUNIT_OUTPUT_FILE`） | exit 0，16 passed，0 skipped（31.4 秒） | `e2e.log`、`e2e.xml` |

实际 Edge + 回环合成 HTTP/WS 证明：晚一拍的快照不渲染，不用重新连接或等重复通知即可达到修订 2；持续晚到最多三次总尝试，清除指标并显示同步失败；历史断线、修订回退及撤权测试继续通过。正式授权快照、业务事件与服务部署仍未验证；不改变 M12-V、AT10 或 V1.0。
