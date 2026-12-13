# M16 发布候选供应链证据

2026-12-12（Asia/Shanghai）。B02 保持开放。范围为当前 Python 和前端锁文件，以及 Compose 固定的 Linux amd64 本地 Redis、MySQL 公开镜像。工具不接触运行容器的挂载、数据卷或业务数据。

| 目标 | 清单和核对 | 许可证据 |
|---|---|---|
| Python 锁 | CycloneDX 1.5，5 个外部包，精确版本集合全部匹配 | SBOM 未填许可。p311 已安装的 4 个精确版本有发行包元数据，PyMySQL、redis-py、SQLAlchemy 为 MIT，typing-extensions 为 PSF-2.0；条件依赖 async-timeout 5.0.1 从公开发行元数据补得 Apache-2.0。 |
| 前端全锁 | CycloneDX，53 个版本化组件，精确集合全部匹配 | 34 MIT、12 MPL-2.0、5 Apache-2.0、1 ISC、1 BSD-3-Clause，均为锁文件声明。 |
| 前端运行依赖 | 忽略开发依赖后为 3 个版本化组件，精确集合全部匹配 | 3 个 MIT。实际浏览器构建产物另验。 |
| Redis | SPDX 2.3，27 个包记录含根记录 | 23 个有 `licenseDeclared` 声明，4 个无。实际 Redis 7.4.12 上游许可为 RSALv2 或 SSPLv1，正式分发及部署适用性待审核。 |
| MySQL | SPDX 2.3，167 个包记录含根记录 | 58 个有 `licenseDeclared` 声明，109 个无。上游 MySQL 8.4.13 Community 源许可包含 GPLv2，镜像组件和正式分发义务仍需逐项核查。 |

许可来源为 [async-timeout 5.0.1 发布元数据](https://pypi.org/project/async-timeout/5.0.1/)、[Redis 7.4.12 许可证](https://github.com/redis/redis/blob/7.4.12/LICENSE.txt)、[Redis 版本许可说明](https://redis.io/legal/licenses/) 和 [MySQL 8.4.13 上游许可证](https://github.com/mysql/mysql-server/blob/mysql-8.4.13/LICENSE)。

## 采集命令及证据

- `uv 0.13.14` 执行 `uv export --cache-dir artifacts/m16-supply-chain/uv-cache --python <p311-python.exe> --locked --offline --no-dev --no-emit-project --format cyclonedx1.5 --quiet --output-file artifacts/m16-supply-chain/python-runtime.cdx.json` 退出 0。首次默认缓存无写权限退出 2，使用项目缓存恢复。
- `npm 10.9.8` 分别执行 `npm --prefix frontend sbom --package-lock-only --sbom-format cyclonedx` 和增加 `--omit dev` 的同命令，退出 0，证据 `frontend-full.cdx.json`、`frontend-runtime.cdx.json`。[npm SBOM 官方说明](https://docs.npmjs.com/cli/v10/commands/npm-sbom/)
- `docker image inspect` 对 Compose 两个摘要引用分别确认 `linux/amd64`。Redis 仓库摘要为 `7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`，镜像 ID 为 `bb8953020f6597e47d5d699a9910a25d77a69608dbd58e0f722940598ed85fc0`。MySQL 仓库摘要为 `d749cff259216c79bc22f77d1f1cbbe8a4673cfa22d9ad810fa4119b03e183e1`，镜像 ID 为 `1e675fcd2f5817c01d4f8ec4546d34b4508fe7462e333a93ee9a79ef252e9280`。
- `Docker Scout 1.23.1` 执行 `docker scout sbom --format spdx --platform linux/amd64 --output <证据文件> local://<固定镜像引用>`，两个目标均退出 0。MySQL 采集前主机可用内存 2,604,432 KiB。产物 `redis.spdx.json`、`mysql.spdx.json`，内容哈希和锁哈希见 `artifacts/m16-supply-chain/input-output-sha256.json`。[Docker Scout SBOM 官方说明](https://docs.docker.com/reference/cli/docker/scout/sbom/)
- `python scripts/m16_verify_supply_chain_evidence.py artifacts/m16-supply-chain` 退出 0，验证五份库存的范围，输出锁及清单哈希至 `verified-inventory.json`。删除夹具清单中的一个 Python 组件后，命令按预期退出 1 并指出缺少一项。镜像身份由上述 Docker 只读查验提供，脚本只核对 SPDX 结构与组件存在。

## 漏洞查询

- 将 Python 和前端全锁的 58 个公开版本化 PURL 提交至 OSV `POST /v1/querybatch`，退出 0。收到 58 个结果，无分页且未返回匹配公告。查询及响应分别为 `osv-queries.json`、`osv-results.json`。该结果仅覆盖这次查询的公开包版本。[OSV API 官方说明](https://google.github.io/osv.dev/post-v1-querybatch/)
- `docker scout cves --exit-code --format sarif --output artifacts/m16-supply-chain/redis.cves.sarif sbom://artifacts/m16-supply-chain/redis.spdx.json` 退出 1，要求账户登录，未执行镜像漏洞查询。保持免登录权限边界。[Docker Scout CVE 官方说明](https://docs.docker.com/reference/cli/docker/scout/cves/)

### 2026-12-13 镜像扫描补验

使用按上游发布 SHA-256 `24e19d6378782d2da343b80c632e342bcdd3bd1bf44e415a0ff81cf85ce1043a` 核验的 Grype 0.122.1。`grype db status -o json` 退出 0，确认本地库 `v6.1.10` 有效，构建时间 `2026-12-12T06:22:59Z`，上游归档 SHA-256 `2d4bbda8d937495a62940a73ccc7a7f960424fa2067ca081289f533424c5fddf`。扫描禁用自动数据库更新。 [Grype 发布资产](https://github.com/anchore/grype/releases/expanded_assets/v0.122.1) · [Grype 数据库元数据](https://grype.anchore.io/databases/v6/latest.json)

初次 `grype sbom:<输入> --output json --file <输出>` 两个目标均退出 0，发行版缺失警告使结果不能完整覆盖系统包。按 SBOM 中的 `alpine-release` 和 `oraclelinux-release` 包版本分别用 `--distro alpine:3.22`、`--distro ol:9` 重扫，两次退出 0。退出码表示命令正常结束。 [Grype CLI](https://oss.anchore.com/docs/reference/grype/cli/)

| 镜像 | 显式发行版扫描匹配 | 处置状态 |
|---|---|---|
| Redis | 1 Critical。Alpine zlib `1.3.2-r1`，扫描报告修复版本 `1.4-r0` | 待验证候选镜像修复与适用性，见 `redis.grype-distro.json`。 [Alpine 公告](https://security.alpinelinux.org/vuln/CVE-2026-4738) |
| MySQL | 119 条，5 Critical、51 High、52 Medium、6 Low、5 Unknown | 包含 RPM、Python 和 Go 组件。Go 缺符号，按模块级匹配，实际适用性待复核。详见 `mysql.grype-distro.json`。 |

上述报告按扫描匹配计数。B02 继续开放，须处置镜像发现、核对发行许可并复扫实际发布产物。

### 2026-12-13 固定修补候选

`docker buildx imagetools inspect --raw` 核对公开标签的 Linux amd64 内容。Redis `7.4.12-alpine3.22` 的平台摘要为 `sha256:e4ee3e03ce8f75471f40937a7c6b2b0e500390b6812fcdf5cb32c01295ded446`，配置摘要与现有固定 Redis 完全一致。MySQL `8.4.13.1-oraclelinux9` 的平台摘要就是现有固定摘要。 [Redis 官方标签](https://hub.docker.com/_/redis/) · [MySQL 官方标签](https://hub.docker.com/_/mysql?tab=tags)

| 直接图像扫描目标 | Grype 匹配 | 结论 |
|---|---|---|
| 原 Redis Alpine | 37 条，1 Critical、21 High、13 Medium、2 Low | 保留直接图像扫描 `redis-alpine-direct.grype.json`。该目录级编目与先前 Docker Scout 转交 SPDX 的范围不同。 |
| 同版 Redis Bookworm | 263 条，2 Critical、57 High，其余 204 条 | Debian 12.15。使用固定平台摘要 `sha256:db5f4f7bb77caf012de2902f3b4667ff020a9e6b67e4216a027b58f72ba90eb4`，记录于 `redis-bookworm.grype.json`。未采用此候选。 |
| Redis Alpine，仅修补 zlib | 36 条，21 High、13 Medium、2 Low | 使用同一 Grype 数据库，唯一移除的匹配是 `CVE-2026-4738`，未新增匹配。报告 `redis-zlib-candidate.grype.json`。 |
| 原 MySQL Oracle Linux | 53 条，2 Critical、19 High、28 Medium、4 Low | `mysql-direct.grype.json` 直接定位两条 Critical 到 MySQL Shell 的 Python 组件 `cryptography`、`certifi`，同时保留 RPM 高严重度匹配。现有仓库启动和备份使用 `mysqladmin`、`mysqldump`，后续须专门验证 Shell 依赖和独立候选。直接扫描与 SPDX 计数差异不作为免除其余发现的依据。 |

Grype 直接镜像及注册表命令使用 `docker:<本地固定摘要或镜像ID>` / `registry:<固定公开摘要>`、`--platform linux/amd64 --output json --file <报告>`，自动更新关闭，四项均退出 0。修补候选由 `infrastructure/release-candidates/redis-zlib/Dockerfile` 在同一官方 Alpine 基础图像安装 `zlib=1.4-r0`，构建退出 0，候选镜像 ID `sha256:4d32d7ad13c1dfd3f601318c277e9a01a931d63c6c897c1bc55e2f3983f1dfad`。 `smoke.sh` 在无网络、只读根文件系统及临时 `/data` 中通过认证、AOF 重启、Stream 接管和 `noeviction` 回归，退出 0，见 `redis-zlib-smoke.log`。现有 Compose 固定摘要和运行实例不变。 [Alpine zlib 包](https://pkgs.alpinelinux.org/package/v3.22/main/x86_64/zlib)

`Dockerfile.base-packages` 在同一 Alpine 基础图像中固定升级 zlib、BusyBox 及 OpenSSL 的六个包。首次内存预检 1,753,360 KiB，退出 2，未构建。重新预检 2,123,420 KiB 后，`docker buildx build --load --platform linux/amd64 --pull=false --no-cache --file infrastructure/release-candidates/redis-zlib/Dockerfile.base-packages` 加独立 tag 和 iidfile 构建退出 0。新镜像 ID `sha256:5058d3627a6f2a69418cb0e08722632e74172932cc9c0af24e0438235c16e514`。 [Alpine BusyBox 包](https://pkgs.alpinelinux.org/package/v3.22/main/x86_64/busybox) · [Alpine OpenSSL 包](https://pkgs.alpinelinux.org/package/v3.22/main/x86_64/libssl3)

同一 Grype 0.122.1 / DB `v6.1.10` 以 `--platform linux/amd64 --output json --file artifacts/m16-supply-chain/redis-base-packages-candidate.grype.json` 直接扫描该本地镜像，退出 0，5 条匹配（3 Medium、2 Low，0 Critical/High）。按命名空间、公告 ID 与包名对账，原 37 条减至 5 条，没有新增公告与包的组合。JSON SHA-256 为 `2593b3e14c0eaec278635598ba49c5c5be8bd0ed230a090d84db500cc29db7ac`。脱网重用同一 `smoke.sh`，内存 2,242,460 KiB，退出 0，见 `redis-base-packages-smoke.log`。仅为本地候选，尚需处理余下发现、完整服务集成和许可审核。

MySQL 无 Shell 候选基于 `infrastructure/release-candidates/mysql-without-shell/Dockerfile`，构建前主机可用内存 2,209,056 KiB。`docker buildx build --load --platform linux/amd64 --pull=false --no-cache` 使用独立上下文、新标签及 iidfile，退出 0。依赖检查 `rpm -e --test mysql-shell` 通过后只移除该 RPM，保留 `mysqld`、`mysql`、`mysqladmin`、`mysqldump`，四条版本检查均为 8.4.13。镜像 ID `sha256:f29a956fa6d81f3f892fba8729b950604dc9a65cc8bbc0da3ace24dfe75e8de9`。

同一 Grype 0.122.1 / DB `v6.1.10` 直接扫描候选，退出 0，53→28 条匹配（0 Critical、9 High、19 Medium），按公告和包名对账没有新增匹配。剩余 High 均定位于 `openssl`、`openssl-libs`、`gnutls`、`libzstd`、`zstd`。`mysql-no-shell-candidate.grype.json` SHA-256 为 `69be20f454895853521e80b17a6e93d7f463640e666849dc246b27aac1d86247`，RPM 尚待处置。

无网络、只读根、临时内存数据目录的启动/逻辑备份回归首次运行退出 1。合成夹具将客户端密码环境继承到初始临时服务，引发初始化认证冲突，见 `mysql-no-shell-smoke.log`。已把密码作用域收窄到测试客户端，并使用最终服务 PID 加 SQL 检查就绪。重试前可用内存 1,579,540 KiB，资源门槛退出 2，容器未启动，修正后的运行回归尚未通过。当前 Compose、现有数据卷和运行镜像未切换。

在候选运行补测时可用内存升至 3,350,736 KiB，修正夹具实际退出 0，健康检查、合成建库、mysqldump、恢复读回和安全停止全部通过，见 `mysql-no-shell-smoke-final.log`。候选仍未接入 Compose。

基于 Oracle Linux 官方 ELSA 修补包 SHA-256，构建 `Dockerfile.base-packages`。普通 BaseOS 包均按公告固定下载并安装。候选镜像 ID `sha256:590c62a781f41d6cf5014952679577f1ecf62179290cbff716132844a1badc67`，构建和四个 CLI 版本检查退出 0。Grype 复扫从 28 条降到 24 条，0 Critical、5 High、19 Medium，未新增公告。剩余 High 属于 gnutls、openssl/openssl-libs 及其待核验发行通道，候选报告 `mysql-base-packages-candidate.grype.json` SHA-256 `2192022ba6dbc45c590a8f1be26c9ff4f30d84c7877adb132a12ee9346d23ea2`。候选运行回归尚待补测，现有部署未变。
