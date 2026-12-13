# M02 / POC-22 沙箱资源限制实机验收（2026-12-12，Asia/Shanghai）

**SEC-06–09 在固定合成程序范围内 PASS；AT12 保持 PARTIAL，非 M02-V 或 V1.0 验收。** 先前的配置探针未重复执行；本切片验证内核限流、进程创建拒绝、实际 OOM 与宿主超时终止。没有运行不可信代码、尝试逃逸或接入真实数据／业务入口。

| 场景 | 实际观测 | 结果 |
|---|---|---|
| SEC-06 CPU | 0.10 CPU，cgroup `nr_throttled` 从 3 增至 7（+4），退出 0，未发出终止 | PASS |
| SEC-07 内存 | 32 MiB、无 swap；打印分配开始标记后退出 137，Docker `OOMKilled=true`，未发出宿主终止 | PASS |
| SEC-08 PID | 六个槽位已满，第七个创建被拒，`pids.events:max` 从 0 增至 1，`spawn_status=-1`，探针退出 0 | PASS |
| SEC-09 到期 | 宿主 2,000 ms 时限；确认容器仍运行且已开始后，在 2,260 ms 发出 SIGKILL，2,587 ms 确认 wait 返回 137；`OOMKilled=false`，自然结束标记未出现 | PASS |
| SEC-09 对照 | 同一控制器、同一时限内 466 ms 退出 0；没有发出 kill | PASS |

## 命令与证据

- Windows PowerShell 7.6.9；`desktop-linux`，Linux x86_64、cgroup v2，Docker Client/Server 29.6.2，Compose v5.3.1。最终每个用例的宿主可用内存在 2,413,484–2,450,320 KiB，项目 MySQL/Redis 均低于 75%；任何门槛失败不得开始下一用例。
- `docker --context desktop-linux build --network none --pull=false --tag aqs-poc-sandbox-resource-probe:m02-20261212-r1 infrastructure/sandbox-probe/resources` → exit 0；`artifacts/m02-sandbox-resources/final-build.log`（SHA-256 `ce13e70f778935568be686fe7d139ca3af073884bd3ad700d333f976b7fb6f56`）。固定基础镜像 `docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`，仅已批准的合成 PoC 范围（B02 OPEN）。最终探针镜像 `sha256:9f16a9cc3328d7c3ac1f61313cd98b9a7a640b8e18386eeb7478daa9ed31142c`。
- `pwsh -NoLogo -NoProfile -File infrastructure/sandbox-probe/resources/run.ps1` → exit 0，5 个实机用例通过；`artifacts/m02-sandbox-resources/final.log`（SHA-256 `e80d023b691bb00fcd84fd44bbfaba4922c21be62787793ca939b4cfcb14e300`）。日志含每个容器 ID、起动前隔离、退出原因及耗时。固定程序有迭代、分配次数、子进程数和等待时间上限，顺序运行。全部本次容器已退出，没有删除；先前未能启动的对照保留为 Created。没有挂载或移除任何卷，也没有改动数据库或其他项目资源。
- `attempt-1.log` exit 1：Docker 镜像元数据省略 `Volumes` 键，取值修正为允许缺省；没有创建容器。`attempt-2.log` exit 1：Docker `local` 日志驱动拒绝压缩和单文件并用；明确关闭压缩并保留日志大小/数量上限。`attempt-3.log` exit 1：CPU、内存、PID 通过后宿主可用内存降至 2,019,980 KiB，按规程未启动余下用例。复测在未放宽门槛下通过，最终结果不合并失败批次。
- OpenSpec `m02-sandbox-resource-enforcement` 记录本地验收工具，不写入生产能力基线或归档。

## 余项

任务绑定的只读输入、独立输出及其导出校验，数据库/秘密不可达的专门对照，审计与独立紧停接线，控制服务失联仍拒绝以及生产威胁模型均未验收。下一步实现任务级授权与停机契约，继续只使用合成数据，不开放不可信代码入口。B07 仍 OPEN，独立控制、真实恢复检查及模拟订单端到端未通过。
