# POC-01 环境与资源核查报告

- **日期：** 2026-12-12（Asia/Shanghai）
- **范围：** S0 / POC-01；只读盘点，不修改系统配置、不启动/停止/删除容器，不清理镜像、卷或网络。
- **结论：** **PARTIAL — 基础环境可用；WSL Docker CLI 集成和端口/联网专项仍有未验证项。**

## 实测环境

| 项目 | 观察结果 | 状态/说明 |
|---|---|---|
| Windows | Windows 11 专业版，10.0.26300，64 位 | PASS |
| Windows Python | Python 3.12.6 | 可运行；项目以 WSL Python 3.11 为准 |
| Windows Git | 2.55.0.windows.3 | PASS |
| Node.js / npm | v22.23.1 / 10.9.8 | PASS；S0 未安装前端依赖 |
| Windows `uv` | 未找到 | Windows shell 中 `uv --version` 不可用 |
| WSL | Ubuntu 26.04.1 LTS，WSL 2，内核 6.18.58.1 | PASS；WSL 主目录可读写，D: 项目目录读写探针 PASS，探针已清除 |
| WSL Python / Git | Python 3.14.4 系统版；uv 管理的 CPython 3.11.18 可用；Git 2.53.0 | 项目局部固定 Python 3.11 并创建 `.venv` |
| WSL uv | 0.13.12（`~/.local/bin/uv`） | PASS；仅对当前工程执行 offline lock/sync |
| Docker Desktop | 4.85.0 (235549)，Engine 29.6.2；Docker CLI 29.6.2 | Windows Docker 服务端连接 PASS |
| Docker Compose / Context | Compose v5.3.1 / `desktop-linux` | PASS |
| Docker 可用资源 | 12 CPU；7,990,956,032 bytes（约 7.44 GiB） | 实测 Docker daemon 值 |
| WSL Docker CLI 集成 | WSL 中 `docker version` 提示未在该发行版启用 Docker Desktop 集成 | **NOT_RUN / 环境缺口**；未更改系统设置 |
| 磁盘 | C: 223.33 GiB 总量 / 37.62 GiB 可用；D: 252.37 GiB / 64.82 GiB 可用（NTFS） | PASS；D: 剩余满足轻量 S0/S1 规划，需给数据库数据预留空间 |
| Windows CPU/内存硬件型号 | CIM 返回不可读/空值；未取得可信的型号及物理内存总量 | **NOT_RUN**；不沿用文档历史估值 |

## Docker 既有资源与镜像（只读盘点）

- Docker 磁盘统计：47 images / 21.78 GB；16 containers / 184.3 MB（2 active）；26 volumes / 16.64 GB（11 active）；build cache 11.4 GB。**未清理任何资源。**
- 相关镜像标签：`mysql-local:8.4`（非标准 `mysql:8.4` 标签）；`redis:7-alpine`；`docker.m.daocloud.io/milvusdb/milvus:v2.5.10`；`docker.m.daocloud.io/library/neo4j:5.26-community`；`postgres:16-alpine`。
- 相关既有容器：MySQL（`mysql-local:8.4`）正在运行并健康，映射宿主机 `0.0.0.0:3306->3306/tcp`；Redis、Milvus、Neo4j 相关既有容器当前停止。其他项目工作负载也存在。没有连接任何容器/数据库。
- Compose 候选用 `mysql:8.4`，该精确镜像名在盘点中**未发现**；后续如需拉取或改用现有镜像，须先经评审确认镜像来源、兼容性及许可。本轮未拉取镜像。

## 端口核查

- **3306 冲突：** 活动 MySQL 容器已发布宿主机 3306。禁止新 PoC 使用或连接该既有数据库。
- Compose 候选将 MySQL 映射至 `127.0.0.1:13306`，Redis 不发布宿主机端口，并仅加入内部网络。
- Windows `netstat -ano -p tcp` 本次输出未列出监听行；Docker 的 3306 发布信息是明确冲突证据。由于沙箱中 OS listener 枚举结果不完整，13306、6379、19530、9091、7474、7687、5432、8000、8080、5173、9000、9090 的**完整端口可用性仍标记 NOT_RUN**，启动任何服务前必须重查。

## 网络与授权

网络连通性、授权数据源/模型端点、许可证及账号资格均未验证。没有调用付费 API、没有访问市场数据。该项不影响本地 scaffold，但阻止据此宣称业务网络验收通过。

## 轻量资源建议（候选，不是最终配置）

沿用 POC_PLAN 的隔离草案：单独 Compose 项目 `aqs-poc`；MySQL 1.2 GiB / 1.5 CPU，Redis 256 MiB / 0.5 CPU；Redis 限制 128 MiB 且 `noeviction`；专用命名卷和 internal network；按顺序一次只启动必要组件。当前 Docker 仅约 7.44 GiB 内存，且磁盘存在其他项目资源，建议每一步先核查 `docker stats` 和磁盘、留足余量。S0 没有启动任何数据库。

## 证据命令

主要命令及退出码见同目录 `POC-EXECUTION-LOG.md`。关键命令包括 `wsl --status`、`wsl --list --verbose`、`docker version`、`docker compose version`、`docker context show`、`docker info`、`docker ps -a`、`docker images`、`docker volume ls`、`docker system df`、`Get-Volume`、`netstat -ano -p tcp`、WSL 临时文件读写探针。
