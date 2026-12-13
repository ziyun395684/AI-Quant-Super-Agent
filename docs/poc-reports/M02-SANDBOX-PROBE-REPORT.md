# M02 / POC-22 容器沙箱配置探针（2026-12-12，Asia/Shanghai）

**实际运行通过的是合成探针，不是Agent沙箱或M02-V。** 本项对应 POC-22 §17.1 候选参数及 SEC-01/02/04/05 的有限场景；当前没有接收任何用户/Agent代码的入口。探针只执行固定仓库脚本。cgroup实测是限值有效下发，不等于 SEC-06–09 的压力/超时验收。

| 验证面 | 观察结果 |
|---|---|
| 身份/权限 | 实际 Linux uid/gid 10001:10001，NoNewPrivs=1，CapEff=0，Seccomp filter mode=2（非自定义策略审查）。 |
| 网络 | Docker `network none`，容器网络命名空间无非loopback接口及IPv4外部路由；未向数据库或公网发包。 |
| 挂载/秘密面 | 实际 `.Mounts` 为空（另有受限tmpfs），镜像无声明卷；已检测常见宿主路径、Docker socket、secret目录均不可见，不代表全量秘密枚举或内核逃逸测试。 |
| 读写 | `/` 的 mount 为只读，根写入实际被拒绝；`/tmp` 可写，真实tmpfs挂载含64 MiB、noexec/nosuid/nodev。把限值改为8 MiB的对照探针确实异常退出1。 |
| 资源配置 | cgroup v2中1 CPU、512 MiB无swap、64个PID。未施加资源耗尽，不授予正式沙箱资格。 |

## 实测命令、版本及保留资源

- Docker Client/Server 29.6.2，Compose v5.3.1，`desktop-linux` / linux amd64 / cgroup 2。最终运行前主机可用2,488,468 KiB（2.37 GiB），本项目MySQL 47.04%、Redis 2.02%。仅访问本项目资源。
- `docker build --network none --pull=false --tag aqs-poc-sandbox-probe:m02-20261212-r2 infrastructure/sandbox-probe` → exit 0；`artifacts/m02-sandbox-probe/final-build.log`。基于当前已固定并本地存在的 `docker.io/library/redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`（B02许可/CVE尚未完整审查）；从scratch取文件系统，防止继承镜像的环境、入口或卷配置。此镜像只作合成探针，不拟作为生产Agent运行镜像。
- `& ./infrastructure/sandbox-probe/run.ps1 | Tee-Object artifacts/m02-sandbox-probe/final-runtime.log` → 外层 exit 0：基线容器 `aqs-poc-sandbox-probe-923a3f3c` 实际exit 0；改限值对照 `aqs-poc-sandbox-probe-19d3127b` 实际exit 1（预期且精确匹配拒绝原因）；两者镜像 `sha256:6149679e236069e9edddb31acdab2dc70fb8652969ad856b56d86a9ad3d1e0eb`，均已退出，保留检查。不用 `--rm`、不挂载或清除任何Docker卷。早期单次基线 `aqs-poc-sandbox-probe-ef7e837d` 也已退出并保留；以修正tmpfs观察表达式且含负对照的最终日志为证。

## 范围与下一步

- 下一步按 POC-22 为独立执行器建立任务级输入/输出白名单、权限与停机契约，做**有硬上限**的CPU、内存、PID、执行时限负向探针并保留结果；数据库可达、盲测/秘密隔离、恶意输入、统一控制断路和实际工作负载仍未经验证。
- 不运行不可信代码，不将本地Bridge例外扩展到沙箱。独立保护身份、分阶段恢复、AT09/11/12完整验收、M02-V和V1.0仍未通过。
