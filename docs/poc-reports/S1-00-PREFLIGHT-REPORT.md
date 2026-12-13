# S1-00 部署预检查报告

- **日期：** 2026-12-12（Asia/Shanghai）
- **工程：** `D:\quantity\ownerquanty\AI-Quant-Super-Agent\aqs-poc`
- **范围：** S1-00 预检查及部署配置准备。完成后停止；不进入 S1-01。
- **原S1-00结论（2026-12-12执行时）：** PARTIAL / BLOCKED；该阶段当时未部署项目服务。\n- **最新状态（S1-01补充复核，2026-12-12）：** Docker数据盘路径、文件大小、Docker VM文件系统容量/可用空间及宿主盘剩余空间已实测；宿主可用内存已复查；13306、Docker context及独立资源名称已复核。指定官方MySQL镜像已按授权拉取。MySQL安全/许可核验及缺失Alembic仍阻断部署，因此MySQL容器/网络/卷/凭证均未创建；S1-01详情以[S1-01报告](S1-01-MYSQL-REPORT.md)为准。

## 1. 依据和范围控制

已读取工程 `AGENTS.md`、`README.md`、`docs/DECISIONS.md`、`docs/SAD.md`、`docs/POC_PLAN.md`、`docs/DEVELOPMENT_PLAN.md` 和全部现有 S0 报告。未读取 archive。B1 将 MySQL 8.4列为优先验证候选，Redis 为非权威候选；这不是最终技术选型。旧 S0 盘点只作为历史证据，不替代本次当前状态检查。

本S1-00历史快照没有创建环境、安装依赖或拉取镜像。后续S1-01在单独明确授权下拉取了指定MySQL官方镜像；没有创建/启动/停止容器、创建/删除卷或网络、访问旧数据库、下载行情或调用付费API。Docker Engine在S1-00初检中的状态已由后续复查更新。

## 2. Conda / Python 检查

用户已明确选择复用现有 Conda `p311` 环境运行本项目；本轮遵循该选择，不创建 `aqs-poc` 环境、不修改任何 Conda 环境、不安装依赖。

| 实际命令 | 退出码 | 结果 |
|---|---:|---|
| `conda --version` | 0 | conda 25.5.1 |
| `conda env list` | 0 | 有 `base`、`p311`、`p312`；原先没有 `aqs-poc` |
| `Get-Command conda` | 0 | `conda.bat`，`C:\ProgramData\anaconda3\condabin\conda.bat` |
| `Get-Command python` | 0 | PATH 首选是独立安装的 Python 3.12；项目执行明确通过 `conda run -n p311`，未误用 PATH Python |
| `conda run --no-capture-output -n p311 python --version` | 0 | Python 3.11.17 |
| `conda run --no-capture-output -n p311 python -m pip --version` | 0 | pip 26.2.2，位于 `C:\Users\hbq\.conda\envs\p311` |
| `conda list -n p311` | 0 | 成功；既有环境已有较多其他用途包，本轮未安装或更新包 |
| `conda run --no-capture-output -n p311 python -m unittest discover -s tests -v` | 0 | 3 tests passed（环境配置检查2项、smoke test 1项） |

### 环境管理说明

- 当前实际运行方案：继续使用用户指定的既有 `p311`，统一以 `conda run -n p311 ...` 执行；README 原有 Windows 指引已使用 p311。不得修改 base、p312，也不创建重复 `aqs-poc` 环境。
- `p311` 是共享的既有环境且包含大量其他预装包，不是本项目独占隔离环境。当前项目 `pyproject.toml` 的第三方依赖为空，测试使用标准库，因此本次测试无需新增包；后续若出现依赖冲突或需安装包，先报告并单独审批，不擅自安装。
- 当前 `pyproject.toml` 要求 Python `>=3.11,<3.13`；已有 `uv.lock`、`.python-version=3.11` 和 WSL 专用 `.venv`。保留这些既有文件；Windows 运行不使用 WSL `.venv`，也不以 uv 管理第二套运行环境。
- 原隔离环境提案 `conda create -n aqs-poc python=3.11 pip -y` 已被用户本次选择 p311 覆盖，本轮不执行。`environment.yml`/Windows `win-64` 锁文件仅作为未来可复现性方案备选；若决定采用，应先确认 Conda channel、锁文件策略和依赖来源。**本轮未创建 environment.yml/锁文件。**
- 依赖及来源：本次无新增依赖。未来依赖须先确认版本、渠道、许可证和安全信息，再审批安装。
## 3. Docker 基础检查

### Docker恢复后的复核（2026-12-12，Asia/Shanghai）

以下为本次最新只读快照；与下方“初次预检查”结果冲突时，以本节为准。用户已启动 Docker Desktop；本次没有启动/停止任何容器或进行资源变更。命令退出码均为 0，除非另有说明。

| 实际命令 | 退出码 | 实测结果 |
|---|---:|---|
| `docker version` | 0 | Docker Desktop 4.85.0；Client/Engine 29.6.2；Windows CLI amd64，Engine linux/amd64。 |
| `docker compose version` / `docker context show` | 0 / 0 | Compose v5.3.1；context `desktop-linux`。 |
| `docker ps -a --format ...` | 0 | 共16个容器、2个运行中。`mysql`（镜像 `mysql-local:8.4`）健康运行，发布 `0.0.0.0:3306` 及 `[::]:3306`；`aiquant-workbench` 健康运行，发布 `127.0.0.1:8766`。现有 `yudao-redis` 已停止，配置显示过 `0.0.0.0:6379` 发布，但当前未监听。其余容器状态仅盘点，未操作。 |
| `docker images --digests` | 0 | 共47个镜像、合计约21.78 GB；输出清单已核验。相关本地镜像元数据见后文；未拉取镜像。 |
| `docker volume ls` / `docker network ls` | 0 / 0 | 26个卷、18个网络；均为既存资源。本次没有创建、删除或修改。 |
| `docker system df` | 0 | 镜像21.78 GB；容器184.3 MB；卷16.64 GB；Build cache 11.4 GB。未运行 prune。 |
| `docker stats --no-stream --format ...` | 0 | 当前运行容器：`aiquant-workbench`约95.4 MiB、`mysql`约545.9 MiB；未输出容器环境变量。 |
| `docker info --format ...` | 0 | 12 CPUs；Docker VM可见内存7,990,943,744 bytes（约7.44 GiB）；`DockerRootDir=/var/lib/docker`，OS linux，架构x86_64。该路径是Docker Linux VM内部路径，**不是** Windows虚拟磁盘文件位置或宿主可用空间证明。 |
| `docker image inspect redis:7-alpine --format ...` | 0 | ID `sha256:bb8953020f6597e47d5d699a9910a25d77a69608dbd58e0f722940598ed85fc0`；linux/amd64；39,573,319 bytes；RepoDigest `redis@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`。没有据此推断许可已批准。 |
| `Get-NetTCPConnection -State Listen`筛选3306/6379/13306/16379 | 0 | 仅3306匹配：`::1:3306`、`127.0.0.1:3306`（PID 11736）和`[::]:3306`（PID 4484）。6379、13306、16379无Windows监听结果。Docker发布可能由代理/转发层实现，因此同时以容器端口映射核对。 |
| `Get-PSDrive -PSProvider FileSystem` | 0 | C:可用46,101,532,672 bytes（约42.92 GiB）；D:可用69,590,769,664 bytes（约64.80 GiB）。这些宿主盘数据不能确定Docker VHDX实际位置/空间。 |

**占用及隔离结论：** 3306现由既有容器 `mysql` 发布，且Windows监听存在，严禁连接、停止或复用；本项目计划端口13306/16379当前未见占用。既有Redis容器停止，但旧容器/卷/网络均未触碰。不得将`mysql-local:8.4`视为Docker官方镜像；它是本地标签且无官方RepoDigest的旧镜像候选，不复用其容器或数据卷。

| 实际命令 | 退出码 | 结果 |
|---|---:|---|
| `docker version` | 1 | **初次预检查历史结果（已被恢复后复核更新）**：Client 29.6.2 / Windows amd64；连接 Engine named pipe 失败 |
| `docker compose version` | 0 | Docker Compose v5.3.1 |
| `docker context show` | 0 | `desktop-linux` |
| `docker ps -a` | 1 | daemon 不可连接 |
| `docker images --digests --no-trunc` | 1 | daemon 不可连接 |
| `docker volume ls` | 1 | daemon 不可连接 |
| `docker network ls` | 1 | daemon 不可连接 |
| `docker system df` | 1 | daemon 不可连接 |
| `docker stats --no-stream` | 1 | daemon 不可连接 |
| `docker info --format ...` | 1 | daemon 不可连接；返回 CPU=0、内存=0、DockerRootDir/OS/Architecture 空值，属连接失败占位而非真实资源值 |
| `docker image inspect mysql-local:8.4` | 1 | daemon 不可连接 |
| `docker image inspect redis:7-alpine` | 1 | daemon 不可连接 |

以上是Docker启动前的历史失败快照，不代表当前状态。恢复后的本地镜像、容器、卷和网络盘点见本节开头的最新复核。恢复后仍未核验镜像许可证/SBOM。本轮没有清理任何Docker资源。

### 官方镜像元数据

只读执行 `docker manifest inspect --verbose docker.io/library/mysql:8.4`（退出码 0），并查询 Docker Hub 官方 MySQL 页面及 tags API（页面 HEAD HTTP 200，API HTTP 200）；这些请求只取 manifest/元数据，没有拉取镜像层。

- 来源：Docker Hub Docker Official Image `docker.io/library/mysql`；该官方页列出 8.4.13.1/8.4.13/8.4 标签，支持 amd64、arm64v8。
- 当前远端 amd64 候选：MySQL `8.4.13.1`，manifest digest `sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1`。
- arm64/v8 digest：`sha256:2873e8d2292fdea6a376f8abb7b09ec40f9b9a89ceb670c5a876402f74b0e61a`。本机 Docker daemon 的目标平台未能读取；配置采用 amd64 digest 仅因当前 Windows 主机/CLI 显示 amd64，部署前仍须复核目标 Engine 平台。
- Docker Hub tag 元数据 `full_size`：230,992,178 bytes，约 220.3 MiB（amd64）。这是远端 image size 元数据，不是本机实际下载量/新增磁盘占用；已有层缓存未知，下载流量及解压后存储量应以批准拉取后的 Docker 报告为准。没有可靠办法在本轮把缓存影响折算为精确新增空间。
- 许可证：官方页面确认是 Docker Official Image，实际分发的 Community Server 许可及镜像内组件清单尚未针对 digest 下载/检查；拉取审批前应依据对应版本 source、镜像 SBOM及许可证文件完成法务/安全核验，不能把“官方镜像”视为许可证批准。
- Redis：本地 daemon 不可访问，故无法核实已存在 `redis:7-alpine` 的 tag具体补丁版本、平台、ID、digest、大小和许可证。本轮未读取指定 Redis digest 对应的源代码许可文件、镜像内许可证清单或 SBOM，因此不对其许可证作结论。Redis 镜像是否可批准拉取/复用当前仍阻塞。

## 4. 端口、磁盘和资源

| 实际命令 | 退出码 | 结果 |
|---|---:|---|
| 初次检查：`Get-NetTCPConnection ...` | 0 | **历史快照（恢复复核前）**：当时无匹配监听结果；当前结果见上文恢复后复核 |
| `netstat -ano -p tcp`（筛选目标端口） | 0 | 无匹配监听行 |
| `netsh interface ipv4 show excludedportrange protocol=tcp` | 0 | 返回的排除范围不含 3306、6379、13306、16379 |
| `netsh interface ipv6 show excludedportrange protocol=tcp` | 0 | 返回的排除范围不含目标端口 |
| `Get-PSDrive -PSProvider FileSystem` | 0 | C: 46,126,321,664 bytes 可用（约42.96 GiB）；D: 69,590,794,240 bytes 可用（约64.79 GiB） |

初次检查结果已由本报告第3节“Docker恢复后的复核”更新。当前3306被现有容器占用；13306/16379当前Windows listener未见占用，且恢复后Docker资源清单未显示本项目容器。部署审批后启动前仍须重新检查。不得连接、停止或关闭占用端口的旧进程/容器。

Docker VM内资源已在恢复复核中测得（12 CPU、约7.44 GiB内存、`/var/lib/docker`），但Windows宿主侧Docker虚拟磁盘文件实际位置及其剩余容量仍未核实；C/D空闲空间不能替代Docker数据盘空间。

## 5. Compose 候选配置与静态校验

已更新 `infrastructure/compose.poc.yaml`（仅配置文件，不部署）：

- Compose 项目名 `aqs-poc`；容器名 `aqs-poc-mysql` / `aqs-poc-redis`；`restart: "no"`。
- MySQL 使用官方 `docker.io/library/mysql:8.4.13.1` amd64 digest；绑定 `127.0.0.1:13306:3306`，独立命名卷 `aqs-poc-mysql-data`；utf8mb4、`utf8mb4_0900_ai_ci`、InnoDB buffer pool 512M；1.5 CPU、1200 MiB、PIDs 256。
- Redis 暂以 `docker.io/library/redis:7-alpine` 为未核验候选；绑定 `127.0.0.1:16379:6379`，独立命名卷 `aqs-poc-redis-data`；AOF、maxmemory 128mb、noeviction；0.5 CPU、256 MiB、PIDs 128。密码由要求存在于受保护本地配置的 `AQS_REDIS_PASSWORD` 环境变量提供，运行入口在容器 tmpfs 写受限权限认证配置并取消 shell 环境变量后启动 Redis。MySQL 使用必须提供的 `AQS_MYSQL_ROOT_PASSWORD`、`AQS_MYSQL_PASSWORD` 环境变量。Compose 文件不包含实际密码或弱示例密码；本轮未创建 `.env`/密码。
- 独立 internal 网络 `aqs-poc-network`；健康检查（MySQL启动宽限30秒、Redis 10秒，各间隔10秒、超时5秒、重试12次）；日志 json-file 上限 MySQL 10 MiB×3、Redis 5 MiB×3。未挂旧目录、旧卷或 Docker Socket。
- **差异**：原草案无固定容器名、无 Redis 端口/认证、网络/卷名未固定、无 healthcheck、restart、日志限制；现已补齐。原 Compose 使用 `mysql:8.4` 浮动 tag，现按当前远端 amd64 manifest 锁定补丁 tag+digest。Redis仍是待核验 tag，未伪称已锁定。

实际静态验证：在当前 PowerShell 进程临时设置三个仅用于解析的 `STATIC_VALIDATION_PLACEHOLDER_ONLY` 值，执行 `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet`，**退出码 0**；随后立即移除这些进程级临时变量。使用 `--quiet`，未输出解析后的环境值。该命令只校验 Compose 配置，不需要连接 daemon，也没有创建或启动资源。Secret/环境变量真实值仍须由人工在本机受保护配置中另行准备。

## 6. 资源评估与人工审批清单

### 准备申请审批的资源（未创建）

- 镜像：`docker.io/library/mysql:8.4.13.1@sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1`（amd64；远端约220.3 MiB）；`docker.io/library/redis:7-alpine`（digest/大小未知，需先核验，现不建议批准拉取）。新增磁盘使用量尚不能精确估计，需先恢复 daemon 并检查存储位置/可用空间、缓存和卷增长计划。
- 容器：`aqs-poc-mysql`、`aqs-poc-redis`。
- 网络：`aqs-poc-network`（internal）。
- 数据卷：`aqs-poc-mysql-data`、`aqs-poc-redis-data`（新建、专用；不是任何旧卷）。
- 端口：仅 loopback `127.0.0.1:13306` 和 `127.0.0.1:16379`。
- 限制：MySQL 1.5 CPU / 1200 MiB / PIDs 256；Redis 0.5 CPU / 256 MiB / PIDs 128。合计容器硬限制2 CPU / 1456 MiB，不含 Docker/OS/文件缓存开销。当前无法判断可用内存是否足够。
- Conda方案：按用户确认复用已有 `p311`（Python 3.11.17），本轮测试通过；不新建环境、不安装依赖、不修改 p311。`environment.yml`/`conda-lock` win-64 锁文件未创建，项目当前第三方依赖为空。
- 故障测试计划（未执行）：仅对本项目容器运行 `docker stop aqs-poc-mysql` 后 `docker start aqs-poc-mysql`，以及 Redis 对应操作；核验恢复/健康状态。开始前需单独审批停止/启动与数据保留窗口，不触及其他容器。

### 回滚候选命令与影响（本轮未执行）

- `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml down`：移除本项目容器及网络，保留命名数据卷。
- `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml down -v`：会删除本项目两个命名卷及其中全部数据，破坏性操作，必须单独明确审批；不得将其作为默认回滚。
- 拉取镜像后如需清理镜像，应按精确 image ID 单独评审；不得使用全局 prune，不影响其他 Docker 资源。
- 配置回滚仅回退本工程 `infrastructure/compose.poc.yaml` 版本，不改旧工程/旧资源。

## 7. 阻塞 / 待确认

1. Docker Windows宿主侧虚拟磁盘文件的实际路径及可用空间尚未实测；`/var/lib/docker`仅为Linux VM内路径，C/D剩余空间不等于Docker可用空间。部署审批前需确认Docker Desktop磁盘配置/后端VHDX位置与剩余空间。
2. Redis本地镜像的来源/RepoDigest/平台/大小已实测，但许可证、镜像SBOM及安全信息未核验；在完成核验前不批准拉取或复用。
3. MySQL目标使用官方镜像候选已核验远端manifest；本地`mysql-local:8.4`是本地未签官方digest的镜像（ID `sha256:44f450428818aac0d99c3148ceaac00b4f58d4f5d0f13df4d05ab26a6929a577`，linux/amd64，809,879,194 bytes，RepoDigests为空），禁止复用。官方镜像对应版本许可、SBOM和安全扫描仍待审批。
4. 3306由旧容器 `mysql` 占用；项目候选端口13306/16379空闲快照不构成未来部署保证，启动前必须重查。不得停止/连接旧容器。
5. MySQL/Redis本地受保护凭证配置、文件ACL/Secret管理方式待确认；不得将凭证写入Git或日志。
6. Conda channel、`environment.yml`/锁文件提交策略、依赖许可证/安全核验待评审。
7. 卷数据保留期限、增长上限和是否允许最终清除待确认。
8. Docker资源快照为12 CPU、约7.44 GiB VM内存；容器硬限制合计2 CPU/1456 MiB，但未测宿主空闲内存和VM保留开销，不据此宣称资源审批通过。
## 8. 明确未执行 / 阶段门禁

未创建 Conda 环境；未安装 Python/Conda依赖；未创建凭证配置；未拉取镜像；未创建、启动、停止或删除容器；未创建/删除卷和网络；未连接旧数据库；未进行故障测试；未调用付费API；未进入S1-01。完成本预检查后停止，等待人工及架构评审。



## 9. S1-01补充复核（覆盖本报告中已过期的当前状态描述）

本节为2026-12-12根据S1-01授权完成的最新实测，保留上文S1-00原始记录作为历史快照；若上文与本节描述当前状态不一致，以本节及[S1-01 MySQL报告](S1-01-MYSQL-REPORT.md)为准。没有改写产品设计文档。

| 检查项/实际命令 | 退出码 | 最新结果 |
|---|---:|---|
| `docker context show`; `docker version` | 0 | Docker context `desktop-linux`；Docker Engine 29.6.2，`linux/amd64`，daemon可用。 |
| `Get-NetTCPConnection -State Listen -LocalPort 13306` | 0 | 无监听；旧MySQL仍仅作为既存资源保持不动，未连接或操作。 |
| `docker inspect aqs-poc-mysql`; `docker inspect aqs-poc-redis`; `docker volume inspect aqs-poc-mysql-data`; `docker network inspect aqs-poc-network` | 1 / 1 / 1 / 1 | 专用容器、卷、网络名称均未被占用。 |
| `Get-CimInstance Win32_OperatingSystem` | 0 | 宿主总可见内存约15,735 MiB；复查时可用约3,168 MiB（动态值）。 |
| Docker Desktop设置及 `Get-ChildItem D:\DockerDesktop\DockerDesktopWSL -Recurse` | 0 | 数据VHDX路径 `D:\DockerDesktop\DockerDesktopWSL\disk\docker_data.vhdx`，当前文件约49,548,361,728 bytes。 |
| `wsl -d docker-desktop -u root -- df -hT` | 0 | Docker数据文件系统约1006.9 GiB总量、915.4 GiB可用；Windows D盘约64.81 GiB可用。`Get-VHD` 因当前权限不足退出1，未取得虚拟盘最大扩展容量；并不影响上述文件系统可用量实测。 |
| `conda run --no-capture-output -n p311 python -c ...`（查询已安装包版本） | 0 | pytest 8.3.3、SQLAlchemy 2.1.9、PyMySQL 1.2.4、Pydantic 2.14.3；Alembic缺失。`pip check`退出0，无已安装依赖冲突。环境未修改。 |
| `docker manifest inspect --verbose docker.io/library/mysql:8.4.13.1`; `docker pull docker.io/library/mysql:8.4.13.1@sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1` | 0 / 0 | 拉取前复核批准digest和amd64/linux平台；后按授权拉取。实际镜像ID/元数据及SBOM见S1-01报告及其evidence。不得使用`mysql-local:8.4`替代。 |
| `docker scout cves ...` | 1 | Docker Scout扫描因需要Docker ID登录未完成；未登录、未调用付费API。SBOM生成成功。经重新统计167个包：`licenseDeclared`有58项非`NOASSERTION`、109项为`NOASSERTION`；`licenseConcluded`为167项全部`NOASSERTION`。完整许可证审阅及镜像安全扫描未完成。 |

**当前未部署状态及阻塞：** 因CVEs扫描未完成、SBOM许可归属未判定，且p311缺少指令依赖Alembic（安装前需人工批准版本/来源），停止部署。未创建PoC容器、网络、数据卷或凭证；未运行DB-01至DB-14。Redis检查延期到S1-02且本轮未启动。具体阻塞和证据见S1-01报告。S1-00旧文中“未拉取MySQL镜像”“Docker daemon不可达”“虚拟磁盘位置/剩余空间尚未实测”等仅指S1-00当时状态，现由本补充复核覆盖。

### SBOM许可证统计勘误（2026-12-12）

重新直接解析`S1-01-evidence/mysql-8.4.13.1.spdx.json`中167个package：`licenseDeclared`有58项提供非`NOASSERTION`声明、109项为`NOASSERTION`；`licenseConcluded`全部167项为`NOASSERTION`。此前“包许可字段均为NOASSERTION”的概括不准确，现已更正。具体版本声明并不等同于审阅/验证后的许可结论；完整许可证审核仍未完成。
