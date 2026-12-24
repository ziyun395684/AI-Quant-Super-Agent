# T12 独立单次宿主运维说明

## 已交付的边界

`scripts/t12_host.py` 是独立的单次命令宿主。每次只处理一个操作，完成即退出。它不提供控制台 HTTP 写入口，不接收任意提示词、密钥、用户 URL 或声称的角色。控制台继续管理 A02，测试按钮仍只执行离线检查。宿主仅用于固定的 A02 合成假设请求，不能用于真实行情、研究任务、交易或后台循环。

授权状态以独立账本、受保护登记、签名和紧停栅栏为准。聊天记录、历史授权、页面启用状态、样例、本机测试公钥均不授予运行权限。没有批准文件时不发送、不预留，预算为零。当前通过的是本机隔离工程验证，真实密钥有效性、出站通路、身份签发系统及服务商账单均未验。

## 账号模式 Host.2

项目负责人已选择用户单次授权和系统独立校验。账号模式只适用于显式登记的 `AQS.T12.Host.2`。原有单用户登记继续按 Host.1 处理。审批失败、用户未签署、系统证据缺失、已选账单缺失，均不能切换模式。工作台登录、连接测试和演示不会批准调用。

1. 在受保护登记中填入 `schema` 和工作台的 `account_id`（32 位小写十六进制）。只登记互不相同的用户 `requester` 与独立系统 `system` 公钥。要求账单核对时另登记 `meter`。其他字段沿用下方表格。签署格式保持兼容，计划内容包含版本。正式身份归属与证据生成服务需现场核实，本仓库不签发正式身份。
2. 仅向独立宿主只读提供这一账号的 `/data/owners/<account_id>/models.sqlite3`、同目录的 `.secrets/role-model-A02.secret` 和受保护的 `/data/.secrets/accounts-v1.secret`。不得挂载整个工作台、其他用户或旧 8770 卷。Windows 本地保护的凭据不假定可跨操作系统搬用。当前离线 Docker 镜像未升级，不能用作账号模式正式宿主。
3. `init` 冻结账号、角色、请求摘要、费用上界、价格版本、密钥代次和有效期。用户核准完整计划后签署 `request`，含单次运行与恢复确认。执行 `submit` 后，系统独立核查就绪条件并签署本次的 `readiness`。宿主在 `approve` 复核全部证据并按审批模式启用一次许可。无需另签 `approve.json`。撤销由用户签署 `stop`。系统身份在其他服务无额外权限。
4. 默认 `PROVIDER_USAGE` 直接验证响应里的输入、输出、总量和缓存拆分。命中数乘命中单价，加未命中数乘未命中单价，再加输出数乘输出单价。单价按每百万 Token 多少分登记，该结果除以一亿即为人民币元。工作台累加后展示八位小数。四级预算按整分向上取整记账，`SETTLED` 只说明本地预算处理完成，`actual_minor` 保持空值。选了 `INDEPENDENT_BILL` 须另验签名账单，才有实际金额并支持 `audit`。计量方式参与授权摘要，禁止执行时更换。
5. 缺失、冲突或超限的回执进入 `UNKNOWN`，保留预留并停机。即使业务决定无效，已验证用量也归入原账号。完成后独立工作进程通过 `account_usage` 重查签署件、审批记录、事件和四级账本，只交付账号、运行号、日期、来源、角色、任务、模型、用量及费率。工作台不接收密钥、原始报文和审批文件。

### 2026-12-24 账号宿主预检

[离线准备记录](../artifacts/v33/T12/ready-261224-2123/FINAL.md)覆盖本机工作台和无网 Docker 演练。两者不共享真实密钥、用户数据库或审批权限。账号侧步骤见[工作台](T34-ACCOUNT-WORKSPACES.md)。保留原 Host.1 卷，不将旧账号绑定给新用户。

- `compose.account-lab.yaml` 仅允许离线检查镜像。使用临时回环、合成签署件和内存临时目录，退出后不保留实验身份。实际服务商、数据出口及付费均未启用。不得将该镜像用于正式运行。
- `compose.account-check.yaml` 是正式账号卷就绪后的只读预检模板，要求完整正式镜像摘要、`T12_OWNER_ID` 和受保护的登记目录。无网络、无执行命令、无持久账本。用 `python -E -s -B -m poc.model_gateway.x02_preparation` 核对唯一账号、A02、密钥代次、端点和受限计划。退出 0 仅为配置匹配，2 为阻断。两者真实预算均为零。当前只完成合成演练和模板解析。
- 以后受控部署 Host.2 时将 `compose.account-volumes.yaml` 作为 `compose.yaml` 的第二个文件。按受保护登记的账号选择独立的 `aqs-t12-account-<id>` 与 `aqs-t12-ledger-<id>`，宿主默认只查状态。两卷须独立预置，不能自动新建或切换账本来恢复额度。保留既有运行权限、签署件收件箱和受限网络要求。
- `prepare_readiness` 把独立运行方已核验的八项证据摘要绑定至已签署的计划和审批，仍需独立签名。用户在 PENDING 撤销时先原子撤销并提升栅栏。仅在能取得非阻塞工作锁、复核原记录与栅栏并确认空闲时返回 STOPPED。忙碌或无法确认时保持 STOPPING，禁止继续派发。
- `delivery_payload` 仅读取已停止的签署账本。系统单独签署用途为 `usage` 的脱敏回执。本机受信工作进程调用 `receive_delivery`，用独立保存的已批准计划核对签名、账号、来源、运行号、日期、费率和上下限，幂等写入对应工作台。调用方不得从待验回执或浏览器取得可信计划。拒绝或存储失败时只补记，不重发请求。

正式运行尚需独立核准的 Linux 依赖包、受保护的同平台账号凭据供应和代次核验、用户与系统签署身份、运行环境和受限出口证明。Windows DPAPI 保护的工作台不能直接挂入 Linux，文件复制也改变代次。禁止导出共享主密钥或放宽只读检查。独立计量保持可选。待条件齐备后另核模型、有效费率、授权次数、时限和费用。

### 离线联验和恢复

隔离夹具可在 `scripts/t12_host.py` 的 `execute` 或 `recover` 同时指定 `--lab-root` 与 `--lab-workspace`。只在停机并关闭执行许可后自动记录用量。投影存储失败返回 `usage_sync=PENDING`，保留调用结果。可通过 `scripts/run_workspace_console.py --root <工作台目录> sync-usage --lab-root <隔离宿主目录>` 单独补记，重复同步同一执行只计一次。此命令不调用模型。正式环境须另外部署受保护的单向接收端，禁止把宿主账本交给工作台。

本机重放可运行 `python -B -m pytest -q tests/unit/test_t12_workspace_sync.py tests/unit/test_t12_account_gateway.py tests/unit/test_x02_user_policy.py tests/unit/test_t12_usage.py`。测试使用临时签名、合成数据和专用回环。真实审批、真实用量和实际费用均未验。回退先停机并保留新账本、统计表和原始收据，禁止把已使用的计划改成旧版重发。

## Host.1 本机离线部署与复查

2026-12-24 已在 Docker Desktop 的 Linux 引擎部署单次只读检查。用户确认尚未配置四方签发和独立账单，本轮只验收本机隔离部署与合成机制。[本次主审](../artifacts/v33/T12/deploy-261224-1931/FINAL.md)记录了执行命令、隔离条件、失败及复验。

- [离线 Compose](../infrastructure/t12/compose.offline.yaml) 只启动 `scripts/t12_inspect.py`。项目名为 `aqs-t12-offline`，容器为 `aqs-t12-offline-inspect-1`。检查完即退出，正常状态是 `exited (0)`。禁止拉取、重启、端口映射和外部网络。检查时控制台需停止使用原卷。四卷均以只读方式挂载，检查程序不会建账、签发或发送请求。
- 本地离线镜像为 `aqs-t12-host:offline-261224-v1`，按 [清单](../artifacts/v33/T12/deploy-261224-1931/261224-v1.json) 内的镜像 ID 锁定。使用已缓存的固定 Python 基础镜像和本项目控制台镜像中的 SQLAlchemy 2.1.9、typing_extensions 4.16.0。组装阶段未启动容器、未挂载数据。当前没有正式 Linux 离线 wheel 包。仅在 Linux 实验配置同时指定 `AQS_T12_LAB_VERIFY=openssl`、`LAB_OFFLINE=1`、`AQS_PROFILE=LAB_OFFLINE` 且无其他宿主标记时调用本机 OpenSSL 验签。失败即拒绝。正式构建仍须按下文验证并安装原固定依赖，禁止将该实验镜像晋升到受控域。
- 只读检查复用原配置卷。专属卷 `aqs-t12-authority` 预留给独立账本，`aqs-t12-registry` 预留给受保护登记，`aqs-t12-inbox` 预留给签署件和计量。仅在首次准备空卷时设置权限。不得重复初始化、删除卷、导入测试签名或写入真实密钥。
- `/etc/aqs-t12/issuers/` 中预留 `requester.pub`、`approver.pub`、`auditor.pub`、`meter.pub` 四个公钥位置，每个为 64 位小写十六进制。仅供离线清点，形状和去重检查最多返回 `PRESENT_UNVERIFIED`。计量目录只检查文件是否存在。两者都不导入登记或下发授权。实际签发身份、保管边界及公钥与正式登记的一致性须在独立环境核对。控制台不能提供这项证明。

复查前按仓库资源门核实本机上下文、镜像 ID、容器和卷所有权，确认当前无人使用配置卷。在项目根目录运行以下只读检查，输出仅含受限元数据。退出 0 只表示检查完成，仍须查看 `authorized`、`state` 及各项缺失状态。

```powershell
$d = 'artifacts/v33/T12/deploy-261224-1931'
& 'C:/Users/hbq/.conda/envs/p311/python.exe' -I -B "$d/observe.py" observe
```

正式出站白名单、计量来源、人员身份、凭据代次、费用和时限等均需另行核实。没有新的单次明确许可时保持断网。停用本次部署只需让检查容器保持退出状态，保留镜像、证据和卷。独立实验仅使用临时回环与临时存储，禁止挂载下表任何文件或卷。

## Host.1 正式宿主的安装与职责

|位置|所有者和约束|
|---|---|
|`/data/model-config.sqlite3`、`/data/model-secrets/`|8770 控制台已有卷 `aqs-local-console-data`，宿主以 UID 10001 只读挂载。不要给宿主挂载行情目录，不要再次录入或复制 API Key|
|`/etc/aqs-t12/registry.json`|管理员单独提供，目录和文件归 root 所有，组和其他用户不可写。拒绝软链接与多链接文件|
|`/var/lib/aqs-t12/`|单独受保护的本机持久卷 `aqs-t12-authority`，UID 10001、目录 0700、数据库 0600。只允许受控宿主访问，保证 SQLite 事务和本地文件锁语义|
|`/run/aqs-t12/`|受保护的签署件收件箱，宿主只读。受理 `request.json`、`readiness.json`、`approve.json`、`stop.json`。各签发方仅能发布自己的文档|
|`/run/aqs-t12/meter/<approval_id>.json`|独立计量方签发的分项账单，目标为原子发布的单一常规文件。只允许该方写入。执行前创建并保护目录|

运行宿主只持有验证公钥。申请人、人工审批人、独立核验方、计量方需要四套分别受保护的身份，禁止共用或代签。登记与签发系统、宿主的文件权限、构建来源、网络隔离和原始证据留存由独立运行环境保障。请勿将审批私钥放到项目、容器、命令行、环境变量或聊天里。

### 部署包

- `infrastructure/t12/Dockerfile` 使用固定摘要的 Python 3.11 基础镜像。宿主依赖按 `infrastructure/t12/requirements.txt` 固定，与 `requirements-test.txt` 中同名依赖一致。来源为 PyPI 相应版本的 Linux 二进制发行包。构建方须独立核验平台、哈希及来源，将已核验的 wheel 集合暂存到隔离构建上下文的 `infrastructure/t12/wheels/`，不得提交。本轮未下载依赖。运行安装步骤禁网且不使用软件源。
- 构建服务必须已有固定基础镜像和本机 BuildKit，并在断网环境执行。可用 `docker build --pull=false --network=none -f infrastructure/t12/Dockerfile -t aqs-t12-host:review .`。执行前先核对上下文、资源、专属卷和网络归属。镜像须经审查并在目标环境以批准的内容摘要登记。
- `infrastructure/t12/compose.yaml` 只声明 `controlled` 配置。需明确提供 `T12_HOST_SHA256`、`T12_REGISTRY_DIR`、`T12_INBOX_DIR` 和 `T12_FILTERED_NETWORK`。不构建、不拉取镜像、默认命令为 `status`，不发布端口。禁止设置自动重启、通用代理或自动执行。专属外部网络须在宿主外强制限制到审批 IP 的 443 端口，复核实际路由、隔离和停机通路。声明外部网络本身不能证明已有过滤。
- Windows 本机回环验收使用 p311。正式宿主路径仅允许隔离 POSIX 非 root 进程，固定控制配置，禁用 LAB 标志。不得把本机测试目录指向用户卷。Linux 控制台密钥须由原有受保护存储提供。旧库缺少历史密钥版本时，核对来源并由独立人员确认当前配置与文件代次，审批固定当前代次摘要，不回写旧库。无法验证就停止。

## Host.1 登记及签名契约

登记是一个严格 JSON 对象。调用方不能通过命令行选择登记位置。使用独立核准的数值，本仓库不内置服务价格或真实公网 IP。

|字段|约束|
|---|---|
|`source`|受控环境为 `CONTROLLED_HOST`，隔离合成为 `TEST_TRANSPORT`。签署件不能跨域使用|
|`model`、`base_url`、`revision`、`timeout_seconds`|与已保存并启用的 A02 原值一致。宿主超时最多 30 秒。受控域仅接受登记的 DeepSeek HTTPS 根路径或 /v1|
|`peer`|可信登记给出的单一规范 IP。真实域要求公网单播，回环域固定 127.0.0.1。拒绝动态解析、代理、跳转和自动重试|
|`rates`|`version` 是价格依据版本。`hit`、`miss`、`output` 是每百万 token 的人民币分，正整数。核对适用币种、时段和价格生效区间，跨时段不签发|
|`limit_fen`|必须等于固定请求按 2048 输入全未命中、输出取原配置值和 256 较小者计算的上界，三项合计后向上取整到分。同时不得超过人工授权上限|
|`valid_from`、`valid_until`|UTC ISO 8601，整个窗口不超过 30 分钟。还必须满足四级账本 UTC 日、月约束|
|`keys`|仅含 `requester`、`approver`、`auditor`、`meter`，各为受信任的 Ed25519 原始公钥，64 位小写十六进制。外部核验各自身份和保管边界|

签名对象仅含 `payload`、`signature`。签名为 128 位小写十六进制。规范输入由以下代码生成，签发方在其独立的信任边界内使用 Ed25519 签署。编码规则以 [验证实现](../poc/model_gateway/x02_signatures.py) 为准。只在受保护的本机通路传递必要字段，不将报告、配置全文、密钥或原始响应外发。

```python
body = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
message = b"AQS.T12.v1\x00" + purpose.encode("ascii") + b"\x00" + body
```

### 单次操作

|操作|要求和结果|
|---|---|
|`init`|只允许全新专用账本。核对登记和配置元数据，冻结请求、费率、密钥代次、目的地、身份、唯一运行号和时限。输出待签计划 `plan`，此时处于停机状态，四级额度均为零|
|`submit`|申请人签署 `request`，载荷为完整 plan。受信任的单服务宿主持有独占锁且空闲时确认初始停机，产生 `approval_id`、`plan_digest`、`stopped_at`、`stop_fence`|
|`approve`|检查独立核验和人工批准。签名均有效后按批准额度初始化四级账目，调用既有控制恢复机制切换至审批模式。中断后不得擅自重复启用|
|`execute`|只有重新取得明确真实授权并通过全部运行条件才允许执行。获取工作锁并持久认领单次授权，按四级账本预留，发送前重新核对配置、授权和紧停。只在通道核实及最终授权后，才由受控服务读取原存储的凭据。执行完关闭许可，禁止补发|
|`stop`|审批人签署 `stop`，载荷仅含当前 `run`。停机命令不等待执行锁，原子撤销并提高栅栏。若已在途，不能宣称撤回。STOPPING 表示已受理，STOPPED 才表示确认停止|
|`status`|查询运行号、阶段、控制状态、栅栏和审批号。CLAIMED 表示执行权已消耗，实际结算须看回执|
|`recover`|确认旧进程已停止后，取独占锁核验持久化记录。未派发的预留可取消，派发意图未收妥回执则保持 UNKNOWN，已收妥只允许完成原结算，不依赖密钥文件或计量目录，不发起连接|
|`audit`|只读核对独立账单和已落库的服务回执、事件及账本。迟到账单只作核对线索，不能解除 UNKNOWN 或获得下一次授权|

独立核验方签署 `readiness`。载荷为 `approval_id`、`plan_digest`、`stop_fence`、`observed_at`、`valid_until`、`checks`。观测时间在初始停机完成之后，截止时间与计划一致。checks 要覆盖 [全部八项核验](../poc/security/recovery.py)，每项都要有显式的 `passed` 与可对应到独立保管证据的 `artifact_sha256`。不得凭静态样例签发通过。

人工审批人签署 `approve`。载荷为 `approval_id`、完整 `plan` 和 `audit_digest`，最后一项是 readiness 载荷规范 JSON 的 SHA-256。审批前核实每个字段，特别是身份、版本、费用、签发时间、次数及数据边界。未批准就不发布签署件。需取消时提交对应的签名停机件并执行 stop。

计量方以批准请求及其独立核实的服务调用号、请求/响应摘要、缓存命中和未命中、输入输出量、计价依据、费率版本及实扣，使用 [bill_payload](../poc/model_gateway/x02_meter.py) 形成 `meter` 签署件。批准请求由 `request_for(plan, approval_id)` 重建。必须在限时内由外部可信计量服务原子投递，不能复制模型自报用量冒充独立账单。实际账单原始精度、计价单位和舍入差异必须可核查。服务回执和签名账单任一不匹配都会保留预留并停止。若服务方或现场计量设施无法给出可核对依据，禁止发起验证。

### 故障、回滚和复现

退出码 0 表示命令成功，仍须分别核对 `outcome` 与 `matched`。2 表示命令拒绝或操作未能完成，不能据此推断未产生费用。3 表示未完成正常结算。失败后先查状态，绝不通过删除账本、恢复旧卷、重建运行号或轮换地址重试。没有持久调用记录的中断和签名、账本不一致均需独立核查。紧停后保全账本、签署件、运行标识及审批记录。撤销出站通路，确认无在途请求再替换镜像，保留原卷和未知费用。

离线复现使用 `LAB_OFFLINE=1`、`AQS_PROFILE=LAB_OFFLINE` 和 pytest 临时目录。可运行 `python -B -m pytest tests/unit/test_x02_station.py tests/unit/test_x02_station_edges.py -q`。测试内的签发者均使用一次性合成身份，临时回环只发送固定合成标记，不读取用户密钥。示例和本机证据不能用于真实签发。
