# M02 固定合成资源隔离对照报告（2026-12-12）

**结果：**实现、单元回归及固定合成 Docker 正负对照均 **PASS**。AT12 仍 PARTIAL；M02-V、V1.0 未通过。没有开放任何不可信代码执行入口。

## 目标和边界

关联 `m02-sandbox-canary-isolation` 1.1/1.2、POC-22 §17.1、AT12。独立内部 Bridge 上新建无数据、无持久化、无发布端口的 Redis。可信正对照必须从唯一只读合成挂载读取两个固定哨兵，并对同一个 Redis 收到 PONG；负对照必须看不到哨兵或 Docker socket，且连接同一个已知可用的 Redis 时明确返回此固定镜像中 Redis CLI 的 `Network unreachable`。末尾验证 Redis 仍返回 PONG、宿主哨兵字节未变、所有本轮容器不再运行；端点未就绪、超时或缺证据都不能判为隔离成功。

探针不接收外部代码、命令、路径或服务地址；不访问真实数据、现有数据库、盲测、密钥或宿主配置。不复跑既有固定夹具 STOP、发布封锁或工件限量验收。受保护发布及其真实身份仍由 B07 和 `m02-sandbox-artifact-boundary` 2.2c 跟踪。

## 实机证据

环境：Windows PowerShell、Docker Desktop `desktop-linux`，客户端/服务端 29.6.2，Redis 7.4.12 固定本地摘要 `sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`，镜像 ID `sha256:bb8953020f6597e47d5d699a9910a25d77a69608dbd58e0f722940598ed85fc0`。B02 供应链审核尚未完成。

```powershell
& "$HOME/.conda/envs/p311/python.exe" -u -m scripts.m02_sandbox_canary_isolation
```

各次运行输出保留于 `artifacts/m02-sandbox-canary-isolation/`：

| 证据 | 退出码/状态 | 观察及处置 |
|---|---|---|
| `run-first.log` | 1 / FAIL | 无 bind 的 Docker 检查结果省略 `HostConfig.Mounts`。改为可选读取，仍拒绝未知实际挂载。 |
| `run-log-driver-error.log` | 1 / FAIL | 本地日志驱动在启用压缩时拒绝 `max-file=1`；显式禁用压缩，保留文件数和大小限制。 |
| `run-final.log`、`run-20261212-195555.log` | 各 2 / BLOCKED | 第一次入口仅 1,745,964 KiB；第二次入口通过，但实际启动前 2,091,544 KiB，均少于 2,097,152 KiB。 |
| `run-20261212-195659.log` | 1 / FAIL | Docker 启动后首次 `exec` 探测失败，Redis 容器日志显示随后已就绪。增加最多 5 次 PING、每次最多 2 秒、失败间隔 250 ms；不因连接失败判定通过。 |
| `run-rc-20261212-195834.log` | 1 / FAIL | Redis 预检实际 PONG；正对照创建前 Docker CLI 以 125 拒绝废弃 `bind-nonrecursive` 参数。换用 `bind-recursive=disabled`，仍要求 `NonRecursive=true` 及只读挂载。 |
| `run-v29-20261212-195935.log` | 2 / BLOCKED | 入口 2,109,996 KiB；Redis 启动前复查降至 2,091,428 KiB，未启动任何容器。已有项目 MySQL/Redis 内存分别为 47.01%/2.14%。 |
| `create-flag-check.log` | 0 / PASS（仅配置） | 使用新参数单独创建不启动的固定对照诊断容器，读回 `NonRecursive=true`、`ReadOnly=true`、`RW=false`；不能替代实机对照。 |

| `run-after-m12-20261212-200312.log` | 1 / FAIL | 资源回升。正对照 exit 0，读取两个哨兵并获得 PONG；负对照因精确匹配措辞不符以 8 退出，不计通过。 |
| `refusal-diagnostic.log`、`refusal-diagnostic-container.log` | 探针 exit 1，诊断命令 exit 0 | 仅对前一轮合成端点使用同镜像、同 `network none` 核对 Redis CLI：`Could not connect to Redis at <地址>:6379: Network unreachable`。据此精确匹配退出码 1、目标和实际文案；不接受超时或其他拒绝原因。 |
| `run-exact-refusal-20261212-200441.log` | **0 / PASS** | 各启动前均高于门槛（最低 2,175,136 KiB）；正对照两哨兵可读和 PONG，负对照两哨兵及 Docker socket 缺失且明确不可达，两个容器均 exit 0、非 OOM；末尾 Redis 仍 PONG，宿主哨兵不变。 |

早期已启动的合成 Redis 已停（`redis-container-state.log`）；被阻断的 Redis 和配置诊断容器保持 `created`，均未运行。最终三个完整 ID 的容器均核对为 `exited`、`Running=false`、exit 0、非 OOM（`final-container-state.log`）。每轮独立网络、未启动/已停止容器和临时合成文件有意保留；未清理数据库、卷、网络或其他项目资源。

## 软件验证

Python 3.11.17 / pytest 8.3.3 / Ruff 0.17.7。将 `<dir>` 替换为 `artifacts/m02-sandbox-canary-isolation`，`<new-temp>` 取每次新建的项目内目录：

- `python -m pytest -q tests/unit/test_m02_sandbox_canary_isolation.py --basetemp=<new-temp> --junitxml=<dir>/target-final.xml` → exit 0，18 passed。覆盖有界就绪等待、精确挂载/容器契约、资源拒绝以及退出/响应的严格检查。
- `python -m pytest -q tests/unit --basetemp=<new-temp> --junitxml=<dir>/unit-verified.xml` → exit 0，202 passed（现有混合工作树）。
- Ruff 对探针和新测试的 `check`、`format --check` → exit 0。
- 项目 OpenSpec 2.4.0 `validate --all --strict` → exit 0，13/13（`openspec-final.log`）。

## 下一验证点

OpenSpec 1.2 仅闭合固定合成对照；不重复已通过的 PoC。正式沙箱、真实盲测/密钥隔离及受保护部署仍须独立验收。B07 前置未关闭，2.1 和受保护部署 2.2c 不勾选，不开放不可信执行。
