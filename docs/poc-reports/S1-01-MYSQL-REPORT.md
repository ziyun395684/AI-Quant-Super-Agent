# S1-01 MySQL专项技术验证报告

- **执行日期：** 2026-12-12（Asia/Shanghai）
- **工程：** `D:\quantity\ownerquanty\AI-Quant-Super-Agent\aqs-poc`
- **阶段结论（最新）：** **S1-01 DB-01–DB-14 自动化验收全部通过（13项pytest用例，执行时间842.66秒）**。按V1.1简化方案使用本地回环端口`127.0.0.1:13306`及普通独立Bridge网络；合法/非法认证、事务、并发、预算、权限、停止重启持久性、隔离逻辑恢复及资源保护均有实测。完整测试矩阵、命令、限界及证据见第14节。此前网络阻塞和未执行结论为历史记录，已由本节更新覆盖。
- **范围：** 2026-12-12根据V1.1授权完成S1-01 DB-01至DB-14实测。未启动Redis、Milvus、Neo4j；未进入S1-02。

## 1. 授权及依据

读取S1执行依据 `D:\quantity\ownerquanty\AI-Quant-Super-Agent\docs\S1 数据库及事件总线技术验证任务.md` 中“指令二：S1-01 MySQL专项测试”，以及工程 `AGENTS.md`、`README.md`、`docs/DECISIONS.md`、`docs/SAD.md`、`docs/POC_PLAN.md`、`docs/DEVELOPMENT_PLAN.md`、既有S1-00报告。用户本轮明确批准S1-01、指定复用 `p311` 覆盖原`aqs-poc`环境要求、允许拉取指定镜像及后续MySQL部署，并禁止修改共享Conda环境、触碰旧资源、启动Redis或进入S1-02。未读取archive，未修改设计基线文档。

由于S1-01前置核验没有全部通过，部署授权的条件未满足。执行到阻断点后停止，不将“已授权”解释为可跳过安全或依赖前置条件。

## 2. 前置检查实测

| 检查项/实际命令 | 退出码 | 实测 |
|---|---:|---|
| `docker context show` | 0 | `desktop-linux`。 |
| `docker version --format ...` | 0 | Client/Engine 29.6.2；Engine `linux/amd64`。 |
| 精确名称 `docker inspect aqs-poc-mysql` / `docker inspect aqs-poc-redis` | 1 / 1 | 两个容器均不存在。只读检查，无副作用。 |
| `docker volume inspect aqs-poc-mysql-data` | 1 | 专用卷不存在。 |
| `docker network inspect aqs-poc-network` | 1 | 专用网络不存在。 |
| `Get-NetTCPConnection -State Listen -LocalPort 13306` | 0 | 无监听行。3306仍由旧容器`mysql`使用；没有连接、停止或修改旧容器。 |
| `Get-CimInstance Win32_OperatingSystem` | 0 | 总可见内存15,735 MiB；检查时可用约2,186 MiB，随后复查约3,168 MiB（宿主负载会变化）。资源不是静态保证。 |
| Docker Desktop settings-store及`Get-ChildItem D:\DockerDesktop\DockerDesktopWSL -Recurse` | 0 | 配置 `CustomWslDistroDir=D:\DockerDesktop\DockerDesktopWSL`；数据盘文件 `D:\DockerDesktop\DockerDesktopWSL\disk\docker_data.vhdx`，当前文件大小49,548,361,728 bytes。 |
| `wsl -d docker-desktop -u root -- df -hT` | 0 | `/mnt/docker-desktop-disk`：约1006.9 GiB容量、40.3 GiB已用、915.4 GiB可用（4%使用）。这是Docker数据盘内可用量；D盘当前另有约64.81 GiB宿主空闲。 |
| `Get-VHD -Path ...docker_data.vhdx` | 1 | Hyper-V cmdlet报告当前账户权限不足。虚拟盘最大可扩展容量未通过此命令取得；但Docker数据文件系统实际容量及可用空间已由上述只读`df`测得。 |
| `conda run --no-capture-output -n p311 python -m pip check` | 0 | `No broken requirements found.` 不代表已安装所有S1要求的依赖。 |
| `conda run --no-capture-output -n p311 python -c ...`读取`importlib.metadata` | 0 | pytest 8.3.3；SQLAlchemy 2.1.9；PyMySQL 1.2.4；Pydantic 2.14.3；**Alembic未安装**。 |
| `conda run --no-capture-output -n p311 python -m pytest tests/unit -q --junitxml=...` | 0 | 1 passed；见[Junit证据](S1-01-evidence/unit-tests.junit.xml)。这是纯单元测试，不是MySQL集成测试。 |

**依赖处置建议（未实施，等待人工批准）：** 仅补装缺失的Alembic；保留SQLAlchemy 2.1.9及其他已安装版本，不升级、不卸载、不更改共享环境其他包。安装前需批准包版本/channel/来源和许可证安全核验；因共享环境与`pyproject.toml`目前第三方依赖为空，不擅自选择版本或安装方式。Alembic获批安装后需再次运行`pip check`与项目单元测试，并锁存实际环境版本。

## 3. 官方镜像拉取与核验

### 拉取前核验

| 实际命令 | 退出码 | 结果 |
|---|---:|---|
| `docker manifest inspect --verbose docker.io/library/mysql:8.4.13.1` | 0 | 请求的 amd64/linux manifest digest 与审批值一致：`sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1`；manifest注记版本8.4.13.1。此前官方元数据给出amd64压缩镜像大小约220.3 MiB。 |
| `wsl ... df -hT`及Windows D盘检查 | 0 | Docker数据文件系统约915.4 GiB可用，宿主D盘约64.81 GiB可用；足以容纳此次约220.3 MiB候选下载，拉取前复核通过。 |

### 实际拉取

执行命令：

```powershell
docker pull docker.io/library/mysql:8.4.13.1@sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1
```

退出码 **0**；Docker返回 `Status: Downloaded newer image`，digest匹配授权值。没有使用 `mysql-local:8.4` 替代。镜像元数据保存于[mysql-image-metadata.json](S1-01-evidence/mysql-image-metadata.json)：Image ID `sha256:1e675fcd2f5817c01d4f8ec4546d34b4508fe7462e333a93ee9a79ef252e9280`，linux/amd64，802,531,703 bytes；RepoDigest匹配授权digest。manifest版本注记为8.4.13.1；因未启动容器，未查询运行时SQL版本。

拉取之后 `docker system df`（退出码0）显示48个镜像、22.58 GB；既有16容器、26卷及其余资源未变更。此次仅新增了授权镜像及本工程报告证据，没有创建网络、数据卷或容器。

## 4. SBOM、许可证及安全核验

| 实际命令 | 退出码 | 实测/限制 |
|---|---:|---|
| `docker scout version` | 0 | Docker Scout CLI v1.23.1。 |
| `docker scout sbom --format spdx --output docs/poc-reports/S1-01-evidence/mysql-8.4.13.1.spdx.json local://docker.io/library/mysql:8.4.13.1@sha256:...` | 0 | 成功索引166个软件包；实际SPDX-2.3清单共167个packages，文件24,872,693 bytes。原始SBOM已保留。Scout同时报告未能删除其Temp目录中的临时归档（文件被占用）；未手工清理任何Docker或临时资源。 |
| `conda run -n p311 python ...`解析SBOM许可字段 | 0 | 167个package中，`licenseDeclared`：58项不是`NOASSERTION`，109项为`NOASSERTION`；`licenseConcluded`：167项全部为`NOASSERTION`。SBOM提供部分声明但未作许可证结论，不能单独证明组件许可合规；完整许可审阅**未完成**。 |
| `docker scout cves --format sarif --output ... local://...` | 1 | 未生成CVEs报告。Scout要求使用Docker ID/email登录；未执行登录、未输入/读取凭证、未调用付费API。安全漏洞扫描**未完成**，不能据此推断无漏洞。 |
| `docker image inspect ... --format ...`（使用不存在的Config.Labels模板键） | 1 | 因该镜像没有`Labels`字段导致模板解析失败；随后用不访问Labels的inspect成功取得ID/平台/digest/大小。只读，无副作用。 |

**判定：** 当时SBOM存在未声明及未判定项，且CVE扫描无法完成，因此原始镜像风险核验未完成。后续补充授权允许在限制条件下进行本地PoC临时风险接受；不代表扫描或许可审查通过。

## 5. S1-01数据库测试矩阵

下表覆盖指令二的DB-01至DB-14。因镜像合规/安全核验未通过且Alembic缺失需等待批准，MySQL容器未启动；所有依赖MySQL的案例均为 **NOT_RUN**，没有虚构或合成“通过”结果。

| ID | 测试 | 状态 | 证据/原因 |
|---|---|---|---|
| DB-01 | 合法及非法认证 | NOT_RUN | 未启动数据库。 |
| DB-02 | 事务提交 | NOT_RUN | 未启动数据库。 |
| DB-03 | 事务回滚 | NOT_RUN | 未启动数据库。 |
| DB-04 | 并发更新/丢失更新 | NOT_RUN | 未启动数据库。 |
| DB-05 | 行级锁/等待 | NOT_RUN | 未启动数据库。 |
| DB-06 | 唯一约束/幂等 | NOT_RUN | 未启动数据库。 |
| DB-07 | 死锁检测/有限重试 | NOT_RUN | 未启动数据库。 |
| DB-08 | JSON字段 | NOT_RUN | 未启动数据库。 |
| DB-09 | 四级预算原子预留、结算、释放；100请求×10轮等指定场景 | NOT_RUN | 未启动数据库；未执行任何虚拟预算账本测试。 |
| DB-10 | 业务状态与Outbox原子提交/回滚、冲突及故障情形 | NOT_RUN | 未启动数据库；未启动Redis。 |
| DB-11 | 普通用户越权修改受保护记录 | NOT_RUN | 未创建数据库身份/表。 |
| DB-12 | 本项目MySQL容器停止、启动及数据持久化 | NOT_RUN | 容器未创建。 |
| DB-13 | 独立PoC测试库逻辑备份及隔离恢复 | NOT_RUN | 数据库未创建；没有产生备份。 |
| DB-14 | 资源占用及压力 | NOT_RUN | 未启动MySQL或压力测试。 |

唯一实际运行的测试为既有单元测试 `tests/unit`：1 passed（详见JUnit证据）。它不覆盖上述数据库测试矩阵。

## 6. Compose安全准备

为满足“仅启动MySQL时Compose不强制Redis凭证”的要求，对工程 `infrastructure/compose.poc.yaml` 作了最小配置调整：Redis的插值由必填改为默认空值，不提供弱密码；Redis启动命令新增非空密码断言，缺凭证即退出，不会以空密码启动。Redis仍未启动，未创建Redis资源。

静态校验命令：

```powershell
docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet
```

为MySQL必需插值只在当前PowerShell进程设置临时的 `STATIC_VALIDATION_NOT_A_SECRET` 校验占位值，未设置Redis变量，命令退出码 **0**，随后移除临时MySQL变量。使用`--quiet`，未输出解析后的配置/值。**静态解析不等于部署或凭证安全审计。**实际MySQL凭证尚未生成；需要在解除阻塞后使用本地受保护方式提供，严禁进入Git、日志或报告。

## 7. 未执行操作及阶段门禁

- 未创建/启动/停止容器；未创建/删除网络、卷；未运行MySQL服务或集成测试。
- 未生成任何数据库凭证；未安装、升级或卸载Conda包；`p311`未被修改。
- 未连接、读取或更改旧MySQL、旧工作台及其他项目资源；未清理Docker资源；未启动Redis、Milvus、Neo4j。
- 未调用付费API或市场数据服务；未进入S1-02。
- 已拉取镜像（明确授权范围内）。本次可见Docker Scout自身临时文件清理警告；未尝试手工删除临时文件。

## 8. 解除阻塞所需人工事项

1. 批准在既有 `p311` 中仅安装缺失的Alembic（需先选定/核验版本、Conda/pip来源及许可安全信息），或书面确认不要求该依赖并明确允许以现有SQLAlchemy/PyMySQL执行；不得自动升级/卸载其他包。
2. 为Docker Scout提供获批的登录/扫描途径，或批准使用经核验的本地SBOM/CVE扫描工具及其来源；必须完成镜像安全扫描并评估结果。
3. 补齐镜像组件许可判定：SBOM字段统计为`licenseDeclared` 58/167有声明、109/167为`NOASSERTION`；`licenseConcluded` 167/167为`NOASSERTION`。须根据官方MySQL镜像源码、发行物及各组件许可完成审阅；不可将“Docker Official Image”本身视为全组件许可证批准。
4. 解除上述阻塞后，复查资源/13306端口/精确资源名称，并明确继续完成指令二。然后才可本地安全生成MySQL凭证、创建专用卷/网络和启动MySQL，按原DB-01至DB-14标准执行。不得删除PoC数据卷。

**完成本次可安全执行的工作后停止，等待人工及架构评审；不得自动继续部署或进入S1-02。**

## 9. 补充评审与继续执行授权（2026-12-12）

用户已明确批准本阶段继续复用既有 Conda `p311`，无需安装 Alembic；禁止修改任何共享环境依赖。Alembic延期至正式数据库迁移设计阶段。用户允许在本地隔离、仅合成数据的限定条件下临时接受尚未完成的完整CVE及组件许可证审查，但明确这不等于安全/许可证审查通过。原镜像、完整SBOM及元数据保留，不重复拉取、不替换。

### 9.1 无需登录的扫描器及发行组件核查

- 只读检查 `Get-Command trivy,grype,syft,osv-scanner,dockle`：上述扫描器均未安装/不可用；未安装工具、未登录账号、未调用付费服务。Docker Scout仍需账号，故不运行需登录的扫描。
- 保留并检查既有 SPDX SBOM `S1-01-evidence/mysql-8.4.13.1.spdx.json`（167个包）。`licenseDeclared`有58/167项提供非`NOASSERTION`声明，109/167项为`NOASSERTION`；`licenseConcluded`全部167/167项均为`NOASSERTION`。SBOM含MySQL服务器、Oracle Linux 9发行组件及基础工具；部分可识别的声明包括OpenSSL `Apache-2.0`、curl `MIT`、zlib `Zlib`、glibc的多许可证表达式。重要组件 `mysql`、bash、coreutils、dnf、Oracle Linux release等的SBOM声明未判定。该信息仅是SBOM观察，不能代替许可证法律审阅。
- MySQL Community Server 的上游许可应按该精确发行物的官方许可文件确认；当前SBOM对 `mysql` 本身为 `NOASSERTION`，本轮未能从镜像SBOM独立确认精确许可文本。组件级许可证审阅仍是正式部署前待验证事项。
- 未获得可运行的无账号本地CVE扫描器，因此**完整CVE扫描未执行**。没有把“未查询到/未扫描到”表述为“无漏洞”，也不声称安全门禁已通过。授权允许在本地隔离PoC继续的临时风险接受生效；正式工程部署前必须完成组件许可证审阅及完整CVE扫描，并记录其结果。

### 9.2 启动前资源与隔离门禁复查（早期快照，后续已修正）

本小节为较早一次复查记录，当时曾把3 GiB当作启动门槛，并据此暂停。该门槛已被用户2026-12-12补充指令取代：3 GiB是建议值；可用内存至少2 GiB且无明显压力即可启动。实际后续复查及启动结果见第11节和运行证据文件，不应依据本节早期快照作当前状态判断。
### 9.3 早期补充结论（由第11节更新）

本节反映较早的启动前状态；后续已在最新资源门槛下创建并启动PoC MySQL。当前测试结果、阻塞原因与待审批事项以第11节为准。
## 10. 早期执行门禁结论（已被最新授权及第11节覆盖）

此前关于“等到可用内存达到3 GiB才启动”及“容器/凭证尚未创建”的描述均为历史状态，已被用户最新资源保护要求和后续实际执行取代。当前容器及数据库测试状态以第11节为准。
## 11. 2026-12-12补充授权后的实际执行（覆盖此前的资源门槛结论）

### 授权与资源门槛

依用户最新指令，宿主可用内存3 GiB仅为建议；至少2 GiB且无明显压力即可启动，MySQL仍限制1200 MiB；并发初始Worker为4；宿主可用内存持续低于1 GiB暂停压力测试。此规则覆盖本报告早先“必须达到3 GiB才启动”的结论。检查时宿主可用内存约2,527–3,482 MiB，D盘约63.04 GiB可用，Docker context为`desktop-linux`，13306无监听进程，目标MySQL容器、卷、网络均为本PoC独立资源。资源门槛通过。未启动Redis、Milvus、Neo4j；未操作旧MySQL或其他容器。

### MySQL容器实际状态

- 镜像：`docker.io/library/mysql:8.4.13.1@sha256:d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1`
- 容器：`aqs-poc-mysql`，`running/healthy`，restart策略`no`。
- 限制：1.5 CPU、1,258,291,200 bytes（1200 MiB）、256 PIDs。
- 专用命名卷`aqs-poc-mysql-data`挂载至`/var/lib/mysql`；网络`aqs-poc-network`为`internal=true`。
- Secret文件位于忽略目录`.secrets/`，ACL已限制；报告及证据不记录凭证。
- 当前运行容器统计约452 MiB；同一时间旧工作台约96 MiB、旧MySQL约546 MiB（只读观察）。

### 阻塞事实及命令证据

已检查容器配置：`HostConfig.PortBindings`记录`127.0.0.1:13306`，但Docker运行态`NetworkSettings.Ports`为`{"3306/tcp":[]}`；`docker ps`仅显示`3306/tcp`，`docker port aqs-poc-mysql`没有映射，Windows对`127.0.0.1:13306` TCP探测失败且无监听进程。Docker内部地址`172.31.0.2:3306`的TCP探测曾返回可连接，但后续经p311/PyMySQL执行协议连接与`SELECT VERSION()`时连接被WinError 10054重置；Windows路由表也没有到该Docker子网的路由。因此它不是可用MySQL端点，未用于测试。移除internal网络隔离以恢复端口发布又会改变禁止外连的安全条件。因此本轮不擅自改网络安全设计，也不以内部地址替代已批准端点。

`conda run --no-capture-output -n p311 python -m pytest tests/integration --collect-only -q`：退出码1。导入`conftest.py`时连接`127.0.0.1:13306`遭WinError 10061；失败发生在数据库初始化/DDL之前，故该次pytest未创建测试数据库、账户或表，也未运行测试用例。另一次无DDL的p311/PyMySQL协议探测连接`172.31.0.2:3306`退出码1（WinError 10054连接重置），故不能将早先TCP探测记为数据库连通。

对本PoC容器执行了授权范围内的停止/启动及强制重建以重新应用现有Compose配置（命令退出码均为0，命名卷保留，未删除数据）；端口映射仍未生效，容器保持healthy。`docker compose ... config --quiet`退出码0。详细原始、脱敏证据见[S1-01运行阻塞证据](S1-01-evidence/20261212-runtime-blocker.md)。

### DB测试矩阵（截至本次停止）

| 编号 | 状态 | 说明 |
|---|---|---|
| DB-01–DB-14 | **NOT_RUN** | 测试用例未开始；测试收集在数据库连接阶段失败。不得将连接探测、容器健康或资源检查记为DB测试通过。 |

### 风险与待审批事项

- **阻塞：** Compose配置的loopback端口没有进入Docker Desktop运行态映射，Windows Conda测试进程不能按已批准端点连接。
- **需人工/架构确认：** 选择如何在维持`internal=true`外连隔离和已批准宿主访问边界的同时提供测试连通性。需要人工/架构确认可接受的测试连通性方案；当前Docker Desktop运行态既未发布loopback端口，Docker内部IP的MySQL协议连接也失败。不得未经确认移除网络隔离、开放局域网监听或增加代理容器。
- **临时风险接受仍有效但有限：** 仅合成数据、仅本地隔离PoC；CVE完整扫描和主要组件许可证审查仍未完成，不能称作审查通过。SBOM统计维持已纠正数据：167包中`licenseDeclared`有58项已声明、109项`NOASSERTION`；`licenseConcluded` 167项全部`NOASSERTION`。
- **范围结束：** 本次在DB测试开始前停止。未进入S1-02；Redis、Milvus、Neo4j未启动。数据库容器当前保留运行以待评审，独立数据卷、镜像及凭证均保留。
### 11.1 最新资源复核及p311协议探测补充（10:48–10:50，2026-12-12）

最新宿主可用物理内存约3,317–3,375 MiB（超过强制2 GiB线；3 GiB为建议），D盘余量约63.04 GiB；端口13306仍无监听；Docker context `desktop-linux`；PoC MySQL healthy，约452 MiB，限制仍为1200 MiB/1.5 CPU/256 PIDs，专用卷保留。符合用户更新后的资源保护要求，DB压力测试如能开展应先用4 workers，持续低于1 GiB立即暂停。

为验证之前TCP探测是否代表MySQL可用，运行一次只读p311/PyMySQL `SELECT VERSION()`，直接对Docker内部IP `172.31.0.2:3306` 连接。退出码1，WinError 10054连接重置；Windows路由表亦无到`172.31.0.0/16`的路由。该路径并非可用的数据库协议连接。综合端口发布失效及此结果，DB-01至DB-14仍为`NOT_RUN`。具体实测命令与退出结果见同目录证据文件。

**结束状态：** 保留`aqs-poc-mysql`运行且healthy、原数据卷和网络以待人工评审；不停止其他项目资源、不删除PoC卷、不启动其他数据库。不进入S1-02。当前须先由人工/架构评审批准一个同时满足宿主p311测试连通性、127.0.0.1访问边界及容器无外网主动访问的方案，再继续已授权S1-01测试；本轮没有实施未经批准的网络/端口架构变更。
## 12. S1-01 第一阶段：轻量 TCP 代理方案核查（2026-12-12）

### 12.1 边界与执行状态

本次仅执行网络连通性修订方案 V1.0 的第一阶段。**未拉取代理镜像、未创建/启动代理、未修改运行中 MySQL 容器或网络、未停止/重启任何容器；未操作其他项目资源；未进入 S1-02。** MySQL 原网络 `aqs-poc-network`（`internal=true`）和数据卷 `aqs-poc-mysql-data` 保持原样。Docker 只读检查显示 PoC MySQL 仍运行且 healthy。Windows PowerShell 执行；本阶段未运行 Python，故未调用 p311。

### 12.2 本地代理镜像检查与选型

只读清单命令 `docker images --digests --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.Digest}} {{.Size}}'`（退出码 0）中未发现 HAProxy、Nginx stream 或 socat 代理镜像。存在 `alpine:3.20` / `alpine:latest`，但它们不是已核验的 TCP 代理组件；未以临时容器试跑或检查其可执行能力，未将其认定为可复用可信代理。因此建议使用 Docker Official Image `docker.io/library/haproxy`，但**须经评审批准拉取**。

候选固定为 `docker.io/library/haproxy:3.4.9-alpine3.25@sha256:adf4835176024452290aa3da19651f056fa9ac81957269b2b267e04d2fc4cf2e`（linux/amd64）。只读远端检查 `docker manifest inspect --verbose docker.io/library/haproxy:3.4.9-alpine3.25` 退出码 0；精确摘要与 amd64 平台来自 manifest。压缩层合计 **20,585,315 bytes（约19.63 MiB）**，不含传输开销、manifest/config 和解压后的 Docker 存储开销。`docker image inspect docker.io/library/haproxy:3.4.9-alpine3.25` 退出码 1，说明该候选不在本地；未发生 pull。

候选 manifest 标明 Docker Official Image、上游 `docker-library/haproxy` 源码修订 `83d9010d84ce2a3e35f741449f7722ea83a7f4a3` 和 Alpine 3.25 基础镜像。未在本次摘要提取中核实 SBOM/provenance 附属声明；**未下载或审阅 SBOM，也未执行 CVE 扫描**。只读获取与该修订绑定的官方 Dockerfile（HTTP 200）确认创建 UID/GID 99 `haproxy` 并以该用户运行；候选以 `user: 99:99` 固定。HAProxy 上游 LICENSE 只读检查返回 HTTP 200，说明核心程序为 GPL v2、可导出头文件为 LGPL；Alpine 及其全部发行组件的许可证仍须待镜像获批拉取后通过 SBOM逐组件核验，且不把主程序许可证推及整个镜像。候选大小、摘要、平台、来源及本地缺失状态见证据 [tcp-proxy-image-preflight.txt](S1-01-evidence/tcp-proxy-image-preflight.txt)、[tcp-proxy-manifest-34.json](S1-01-evidence/tcp-proxy-manifest-34.json) 、[tcp-proxy-official-dockerfile-check.txt](S1-01-evidence/tcp-proxy-official-dockerfile-check.txt) 和 [tcp-proxy-license-check.txt](S1-01-evidence/tcp-proxy-license-check.txt)。

### 12.3 最小候选配置与安全边界

为保持正式 Compose 不变，本轮将候选 overlay 与 HAProxy 固定配置仅保存为证据草案，而未改写 `infrastructure/compose.poc.yaml`：

- [tcp-proxy.compose.candidate.yaml](S1-01-evidence/tcp-proxy.compose.candidate.yaml)：移除 MySQL 自身的 host port；新增代理服务；只将 `127.0.0.1:13306` 映射到代理 3306；代理加入既有数据库网络及新建候选访问网络。两个网络均配置 `internal: true`。
- [tcp-proxy.haproxy.cfg](S1-01-evidence/tcp-proxy.haproxy.cfg)：唯一 frontend 监听 3306，唯一 backend 固定为 `mysql:3306`，无运行时可变目标、通用代理或 IP 转发配置。
- 代理候选为固定 digest 的官方 HAProxy 镜像，UID/GID `99:99`、只读根文件系统、`no-new-privileges`、`cap_drop: ALL`、不授予 capabilities、无特权模式、无 Docker Socket/凭证挂载；CPU `0.25`、内存 `128 MiB`、PIDs `64`、有限日志并禁用自动重启。配置只读挂载，不含数据库密码。
- MySQL 仍只连接原 `aqs-poc-network`，其专用数据卷定义未改。新访问网络设 `internal=true`，减少该网络的外部路由能力；宿主机发布仍为 loopback-only。

这些是配置静态属性，并非运行时安全验收。需待人工批准部署后才能实测：Windows loopback 可达、PyMySQL认证与 `SELECT VERSION()`、非法凭证拒绝、MySQL egress 阻断、代理仅连唯一后端、无 LAN 公网监听、数据卷不变及资源监控。也需确认 Docker Desktop 对“internal 网络上的已发布 loopback 端口”实际转发行为；Compose 静态校验不能证明该拓扑可连通。

### 12.4 Compose 静态校验

实际命令（退出码 **0**）：

```powershell
docker compose -p aqs-poc -f infrastructure/compose.poc.yaml -f docs/poc-reports/S1-01-evidence/tcp-proxy.compose.candidate.yaml config --quiet
```

该检查仅解析基础 Compose 与未应用的候选 overlay，没有执行 `up/create/pull/build/run`。另用同一文件组合执行 `config --format json`（退出码 **0**），仅筛选端口、网络、卷和安全属性保存，未保存或输出凭证。有效配置确认 MySQL `ports` 为空，代理只发布 `127.0.0.1:13306 -> 3306/tcp`；MySQL 仍只连接 `aqs-poc-network`、仍挂载逻辑卷 `mysql_data`（物理名称保持 `aqs-poc-mysql-data`）；数据库网络及候选访问网络均为 internal。详见 [tcp-proxy-compose-config-check.txt](S1-01-evidence/tcp-proxy-compose-config-check.txt)、[tcp-proxy-compose-effective-check.txt](S1-01-evidence/tcp-proxy-compose-effective-check.txt) 和 [tcp-proxy-compose-effective-summary.json](S1-01-evidence/tcp-proxy-compose-effective-summary.json)。**HAProxy 配置语法未能由镜像内二进制校验**，因为镜像未拉取；此项待审批后验证。静态 Compose 成功不代表代理可运行、宿主端口可达或隔离验收通过。

### 12.5 回滚提案（本轮未实施）

如经批准实施后代理验收失败：仅停止 PoC 代理服务；回退本项目 Compose 变更及代理挂载/候选访问网络配置；恢复实施前保存的 Compose 文件；在不删除卷的前提下按审批方案恢复 MySQL 原服务配置。**保留** `aqs-poc-mysql-data`、官方 MySQL 镜像、认证凭证和已有测试证据；不运行 `down -v`、不做全局清理、不碰其他项目资源。由于目前只存在未应用的候选文件，当前无需执行回滚。

### 12.6 当前结论与待审批事项

**第一阶段完成，第二阶段未获授权且未实施。** 当前不存在本地可核验复用的专用代理镜像；提出的 HAProxy 官方镜像固定 digest 候选尚未下载，CVE 与完整镜像组件许可证尚未审查。待人工及架构评审：批准或否决该确切镜像及预估约19.63 MiB压缩下载；确认两个 `internal=true` 网络发布 loopback 端口在 Docker Desktop 的运行可行性；审阅安全配置及回滚步骤。批准前禁止拉取镜像、部署代理、改动运行中 MySQL网络。DB-01 至 DB-14 仍全部 `NOT_RUN`；本任务完成后停止。




## 13. 2026-12-12 S1-01 第二阶段实施门禁复核（因代理出站限制阻塞，未部署）

### 13.1 评审结论

**按用户第6项停止条件，本次未拉取HAProxy、未运行镜像内配置语法检查、未创建访问网络/代理容器、未修改运行中的MySQL网络或Compose正式配置。** 原因是当前约束组合下，无法在不修改Windows全局防火墙/路由或Docker系统配置的前提下，证明普通Bridge访问网络（`internal=false`）可对代理实施“可验证地禁止任意出站访问”。

Docker官方文档说明：Docker Desktop容器出站通过NAT及`com.docker.backend.exe`代理到宿主网络；其限制VM/容器网络的官方建议是对该backend进程应用Windows Defender Firewall或企业防火墙规则。此类主机范围防火墙规则超出本次授权。Bridge网络的`enable_ip_masquerade=false`仅表示关闭IP masquerading；官方文档未将它定义为对所有目标/协议的出站拒绝机制，不能据此宣称满足本任务安全验收。参考：[Docker Desktop Networking](https://docs.docker.com/desktop/features/networking/)；[Docker bridge network driver](https://docs.docker.com/engine/network/drivers/bridge/)。因此没有把测试有限的若干外部地址失败误判为全面出站隔离通过。

要继续需架构/人工选择并授权一种可验证的边界：例如允许为`com.docker.backend.exe`配置并验收专用Windows防火墙出站规则（会触及宿主机全局防火墙，当前明确禁止），或批准另一种具备明确网络策略/出站拒绝能力的受控方案；不能在当前约束内自行选用、安装或启用。

### 13.2 实际只读状态核查

命令及退出码已原样记录于 [tcp-proxy-egress-gate.txt](S1-01-evidence/tcp-proxy-egress-gate.txt)：

| 检查 | 结果 |
|---|---|
| `docker context show` | exit 0；`desktop-linux` |
| `docker ps --format ...` | exit 0；PoC MySQL `aqs-poc-mysql` 为healthy，未发现PoC代理；旧工作台与旧MySQL仅读取状态，未操作 |
| `docker network inspect aqs-poc-network ...` | exit 0；当前仍为bridge、`Internal=true`，只连接`aqs-poc-mysql` |
| `docker volume inspect aqs-poc-mysql-data ...` | exit 0；原命名卷存在，未改动 |
| `docker image inspect <获批HAProxy Digest>` | exit 1；镜像本地不存在，**没有拉取** |
| `docker container inspect aqs-poc-tcp-proxy ...` | exit 1；代理容器不存在 |

本次证据核查未输出环境变量、密码或其他凭证。MySQL原镜像、认证凭证和数据卷未更换或删除；没有执行其他项目容器/网络/卷操作。候选Compose草案仍是先前阶段文件，访问网络仍标为`internal=true`；因无法通过出站门禁，未将其改成`internal=false`，也未将草案误报为本次已验证配置。

### 13.3 本轮验收状态

| 项目 | 状态 | 说明 |
|---|---|---|
| 固定Digest镜像拉取 | `NOT_RUN` | 因出站限制前置门禁不满足，未产生镜像副作用 |
| HAProxy配置语法检查 | `NOT_RUN` | 镜像未拉取，未启动检查容器 |
| Compose候选静态校验（`internal=false`新拓扑） | `NOT_RUN` | 未生成/校验未获安全批准的候选部署 |
| 代理部署、loopback端口、p311认证、非法凭证拒绝 | `NOT_RUN` | 未部署 |
| MySQL外网隔离、代理出站阻断/唯一目标限制 | `NOT_RUN` | 原MySQL仍在internal网络；代理未部署，无法完成新拓扑实测 |
| 数据卷完整性 | `PASS`（只读存在性核查） | 原卷仍存在；本轮未做写入/恢复型检查 |
| pytest collection fixture修复 | `NOT_RUN` | 被网络安全门禁阻断；`conftest.py`未修改 |
| DB-01至DB-14 | `NOT_RUN` | 依授权须待连通与安全验收全部通过后执行 |

原SBOM及此前未完成的组件许可证/CVE审查事项均保留。本轮没有发现新镜像风险，因为没有获取镜像，也没有宣称镜像安全审查通过。

### 13.4 回滚与停止点

本轮未发生部署变更，不需要回滚。MySQL现有容器保持运行；原internal网络、命名数据卷、镜像、凭证和历史证据均保留。本轮没有执行`compose up/down`、`pull`、`create`、网络连接变更、卷删除、全局清理或防火墙/路由/Docker系统设置修改。

**当前停止在S1-01第二阶段出站隔离门禁。** 等待人工及架构评审对可接受的出站控制机制作出明确决策并授权后再继续；不启动Redis、Milvus、Neo4j，不进入S1-02，不修改已确认产品设计。

## 14. V1.1授权下S1-01最终执行结果（2026-12-12）

本节为本报告的最新且最终执行状态；第1–13节中标注为早期、阻塞或“未执行”的历史结论仅保留审计轨迹，不再代表当前状态。仅按用户批准的V1.1简化方案执行：MySQL使用普通独立Bridge网络及仅绑定回环地址的端口发布；不实施HAProxy，不要求额外重复审批。本地PoC临时风险接受仅适用于合成数据及当前隔离容器，不构成生产安全/许可证审查通过。

### 实际命令与运行结果

| 命令/操作 | 退出码 | 实际结果 |
|---|---:|---|
| `conda run -n p311 python -m pytest tests\integration --collect-only -q` | 0 | 收集13项集成用例，0.04秒；收集期间不连接数据库。 |
| `conda run -n p311 python -m pytest tests\integration -q --junitxml docs\poc-reports\S1-01-evidence\db-01-14-junit-final.xml` | 0 | **13 passed、0 failed、0 skipped，842.66秒（14分02秒）**。完整脱敏输出见[pytest日志](S1-01-evidence/db-01-14-pytest-final.log)，逐例结果见[JUnit](S1-01-evidence/db-01-14-junit-final.xml)。 |
| `docker inspect aqs-poc-mysql`、`docker network inspect aqs-poc-network`、`docker port aqs-poc-mysql 3306/tcp` | 0 | 测试后MySQL仍为running/healthy；网络Driver为bridge且`Internal=false`；端口只映射`127.0.0.1:13306`；CPU 1.5、内存1,258,291,200 bytes（1200 MiB）、PIDs 256。 |
| `docker volume inspect aqs-poc-mysql-data` | 0 | 原项目命名数据卷仍存在；未删除或清理任何Docker资源。 |
| 对`docs/poc-reports/S1-01-evidence/`执行本地凭证字符串扫描（不打印凭证） | 0 | 未发现root、应用或测试用户凭证值出现在证据文件中。 |

原S1-01 `CREATE USER` fixture 的驱动SQL中，字面host通配符`%`与PyMySQL参数占位符冲突；已将驱动SQL字面通配符转义为`%%`。测试收集不连接数据库；fixture secret包装对象的repr固定为`<redacted>`。DB-11另修正为先成功认证并读取`CURRENT_USER()`，再断言更新因MySQL权限错误1142/1143被拒绝，避免把认证错误误判为权限隔离；单项复测日志见`db11-privilege-authenticated.log`。本次全套复跑已包含该修正。p311实测Python 3.11.17、SQLAlchemy 2.1.9、PyMySQL 1.2.4、pytest 8.3.3、Pydantic 2.14.3；Alembic未安装。共享环境依赖未变更。修复见`tests/integration/conftest.py`和`tests/integration/test_mysql.py`。

### DB-01至DB-14测试矩阵

| 编号 | 实际验证 | 结果 | 证据/说明 |
|---|---|---|---|
| DB-01 | 正确用户认证查询成功；错误口令认证被MySQL拒绝（1045） | **PASS** | 集成用例`test_db01_valid_and_invalid_authentication`；另见`mysql-connectivity-check.py`。 |
| DB-02 | 事务提交后完整记录可读 | **PASS** | `test_db02_commit_and_db03_rollback`。 |
| DB-03 | 注入异常后回滚且无残留记录 | **PASS** | 同上。 |
| DB-04 | 4个worker并发乐观更新，无丢失更新，最终余额/版本均为100 | **PASS** | `test_db04_optimistic_concurrency_no_lost_updates`。 |
| DB-05 | 行锁阻塞竞争写入，释放锁后竞争写入完成 | **PASS** | `test_db05_row_lock_wait_and_release`。 |
| DB-06 | 重复幂等键触发唯一约束拒绝 | **PASS** | `test_db06_unique_constraint_and_idempotency`。 |
| DB-07 | InnoDB死锁受害事务被检测并在限定重试内完成；数据操作一致 | **PASS** | `test_db07_deadlock_detection_and_bounded_retry`。 |
| DB-08 | 嵌套JSON及数组写入后结构一致读回 | **PASS** | `test_db08_json_roundtrip`。 |
| DB-09 | 四级预算，4 workers × 100请求 × 10轮；逐轮33成功、67拒绝、预留9900 cents、余额100 cents；另测各级单独限额、幂等、部分结算、取消释放、注入故障全回滚 | **PASS** | 预算机器证据`budget-1270af0575334a86a6329917c540d3d3.json`；pytest用例通过。 |
| DB-10 | 业务状态和Outbox同事务提交/回滚；故障注入、事件ID及聚合版本唯一冲突均不留下部分业务记录 | **PASS** | `test_db10_business_state_and_outbox_atomicity`。Redis事件投递属于S1-02，未测试。 |
| DB-11 | 普通账户对受保护审计记录的未授权更新被拒绝 | **PASS** | `test_db11_regular_user_cannot_change_protected_audit_record`。 |
| DB-12 | 写入合成持久化记录，停止并重新启动**仅本项目**MySQL容器，等待healthy后读回值一致 | **PASS** | `test_db12_container_stop_restart_preserves_data`；测试后容器仍运行健康。 |
| DB-13 | 将独立PoC测试库中`test_accounts`的一条合成记录逻辑导出为JSON，在同MySQL实例的新隔离数据库建schema并恢复，字段对账一致 | **PASS（限定范围）** | `logical-backup-053a4bcf44d54123820d3321758909ce.json`；证明逻辑记录导出/隔离恢复链路。**不等同于整库/全表备份、mysqldump演练或灾备恢复验证**，这些仍属未验证事项。 |
| DB-14 | 起始4 workers，因初始可用内存≥3 GiB扩至8 workers；完成200次并发数据库更新；401次内存/容器监控采样；未触及1 GiB保护线 | **PASS** | `resource-b25b0638806344e39b5d0be726d899b7.json`：宿主可用内存最小3059 MiB、最大4931 MiB，状态`COMPLETED`；MySQL观测内存峰值约477.2 MiB/1.172 GiB限制。 |

### 最终资源、安全及边界结论

- Docker镜像、容器、命名网络、命名卷及本地凭证沿用已核验的`aqs-poc`专属对象；测试前后数据卷存在。DB-12仅对`aqs-poc-mysql`执行受控stop/start。没有操作旧MySQL、旧工作台或其他项目资源。
- MySQL运行版本为8.4.13；项目宿主端口监听地址为`127.0.0.1:13306`，没有对局域网地址发布。网络使用本地独立普通Bridge，具备出站能力，这是V1.1批准的合成数据PoC临时风险接受；未作系统级防火墙/路由修改。
- 测试只使用合成数据，没有真实资金、生产/敏感业务数据或付费API。Redis、Milvus、Neo4j均未启动。
- 资源测试期间宿主可用内存最低3059 MiB，远高于1 GiB暂停阈值；本项目MySQL限制未变。未见因测试触发的资源保护暂停。
- 许可证及CVE审查仍按前文登记为待验证：SBOM为167个组件，`licenseDeclared`有58项声明、109项`NOASSERTION`，`licenseConcluded`为167项`NOASSERTION`；本次授权的临时风险接受不代表审查通过。正式部署前须完成完整组件许可证及安全风险核验。

### 状态汇总及停止点

- **PASS：DB-01至DB-14（13个pytest用例覆盖14个编号；DB-02/03共用一个用例）。**
- **FAIL：无。**
- **BLOCKED：无。**
- **NOT_RUN：无（S1-01范围内）。**
- **未验证/风险接受：** 全库备份及灾难恢复、完整CVE/许可证审查、普通Bridge外连风险（仅本地PoC临时接受）。
- 当前S1-01已完成，现停止等待人工/架构评审。**不进入S1-02，不启动Redis、Milvus或Neo4j。**


