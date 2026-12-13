# POC 资源与部署计划（候选）

## 当前容量证据

- Docker daemon: 12 CPU、7.44 GiB RAM。
- Windows 磁盘：D: 可用 64.82 GiB；C: 可用 37.62 GiB。
- Docker 占用：镜像 21.78 GB、容器 184.3 MB、卷 16.64 GB、构建缓存 11.4 GB。不要把可回收量视为授权清理空间。
- WSL Ubuntu: 约 7.4 GiB 可见内存、约 5.8 GiB available；WSL 根 ext4 约 1007 GiB，D: 挂载可用约 65 GiB。工作区代码位于 Windows D:，读写探针通过；未来若重型 I/O 证明性能不足，再由评审决定是否迁至 WSL Linux 文件系统。

## S0/S1候选限制（未执行部署）

- Compose project `aqs-poc`，仅使用其新建的专用命名卷；禁止绑定旧工程卷或业务目录。
- MySQL：1.2 GiB、1.5 CPU、PID 256；只绑 `127.0.0.1:13306`。当前 3306 被另一 MySQL 容器占用。
- Redis：256 MiB、0.5 CPU、PID 128；`maxmemory=128mb`、`noeviction`，不发布宿主机端口。
- 两服务只加入 Compose internal 网络；后续客户端应通过同网络受控测试运行。
- 两个服务合计硬上限约 1.46 GiB/2 CPU；这只是容器限制，不含 Docker/OS/缓冲区开销。当前实际内存余量有限，不建议同时启动更多数据库/向量服务。
- 模型、向量库、Neo4j、行情文件和浏览器前端均不属于 S0部署；大数据/模型缓存不进入 Git。

## 前置条件与人工门禁

启动任何后续 PoC 前：复查端口和剩余资源；评审精确镜像来源/digest/许可证/漏洞；确认 Docker WSL integration 方案（如确有需要）；批准依赖版本及网络来源；明确停止与数据清理策略。未满足前保持 `NOT_RUN`。不得自动进入 S1。
