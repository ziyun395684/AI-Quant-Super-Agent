# POC 基础设施资源盘点

**盘点时间：** 2026-12-12（Asia/Shanghai）。只读盘点；未连接任何数据库、未启动/停止/删除容器，未清理镜像/卷/网络。

## Docker daemon

- Docker Desktop 4.85.0 (235549)；Engine/Client 29.6.2；Compose 5.3.1；context `desktop-linux`。
- Engine 报告 12 CPU、7,990,956,032 bytes 内存（约 7.44 GiB）。
- `docker system df`：images 47 / 21.78 GB；containers 16 / 184.3 MB；volumes 26 / 16.64 GB；build cache 11.4 GB。可回收数字仅记录，不代表允许清理；本任务未清理。

## 候选数据服务资源

| 组件 | 发现的镜像 | 发现容器状态 | 本轮动作 |
|---|---|---|---|
| MySQL | `mysql-local:8.4` | 既有容器运行、健康，发布 3306 | 仅盘点；禁止复用其数据卷/业务库 |
| Redis | `redis:7-alpine` | 既有容器停止 | 仅盘点 |
| Milvus | `docker.m.daocloud.io/milvusdb/milvus:v2.5.10` | 既有 standalone 停止；相关 etcd/minio 镜像存在 | 仅盘点 |
| Neo4j | `docker.m.daocloud.io/library/neo4j:5.26-community` | 既有容器停止 | 仅盘点 |
| PostgreSQL | `postgres:16-alpine` | 相关容器停止 | 仅盘点 |

精确镜像名 `mysql:8.4` 未发现；存在的是 `mysql-local:8.4`，不能仅凭 tag 推断其构建来源或许可兼容性。PoC Compose 保持 POC_PLAN 的候选镜像，不在 S0 拉取或更改。

## 端口与隔离

- 活动 MySQL 发布宿主机 TCP 3306，明确冲突；未连接该服务。
- 候选 Compose 绑定 `127.0.0.1:13306`，Redis 无宿主机端口；服务在 Compose internal 网络。
- 候选项目名 `aqs-poc`，卷为项目作用域的 `mysql_data` / `redis_data`。完整宿主机端口监听检查尚未证实，其他端口均需在服务启动前重查。
- WSL Docker CLI 无法联系 Docker Desktop；Windows Docker CLI 可用。未调整 Docker/WSL 配置。

## 候选资源策略

见 `POC-RESOURCE-PLAN.md`。所有未来测试卷必须是新建的项目专用卷，不引用任何现有卷名；启动前再次核验端口、实际镜像 digest/来源/许可、剩余内存及磁盘，并取得评审许可。
