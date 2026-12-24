# 阻塞及风险台账

## 2026-12-24 · T12 个人模型配置已简化，X-02 真实执行仍待授权

- 本机工作台复用登录和个人 A02 配置，后台完成登记与独立签收。无需普通用户另行执行命令。旧登记只读复用核验通过。
- 证据见 `artifacts/v33/T12/onboard-261224-2315/FINAL.md`。本机离线验收通过，月预算不授予执行许可。真实调用仍需受控执行环境、当期模型和费率核对、独立校验及新授权，维持 WAIT_EXT。

## 2026-12-24 · T12 本机登记、独立签收及无凭据握手已验证

[本机验收](artifacts/v33/T12/enroll-261224-2248/FINAL.md)确认当前超级管理员的 A02 已受控安装，受限出口只做一次无 HTTP 的 TLS 握手。此前本机账号登记与交接缺口已闭合。不要重新初始化或重复安装。

现为 `T12 | X-02 | EXECUTION_GATE_AND_FRESH_AUTH_REQUIRED`。仅安装登记与握手不授权模型访问。执行前仍需新计划绑定签收、独立核验执行路由与停止通路、当期模型与费率及新授权。当前无模型调用、无付费。普通账号的服务器网页交接不在本轮范围。

## 2026-12-24 · T12 正式依赖和本机断网部署已完成

[部署与安全复核](artifacts/v33/T12/host-261224-2224/FINAL.md)确认五个 Linux wheel、独审清单和正式镜像均已就绪。本机四个专属卷已创建，待命宿主只读且断网。历史材料缺口不再阻塞构建。

现为 `T12 | X-02 | SIGNED_CUSTODY_ROUTE_AND_FRESH_AUTH_REQUIRED`。当前账号无受保护的正式登记及安装签收，卷仍为空。需受信用户与系统身份核准实际供应，另核受限出口、停止通路、执行环境、费率与当次授权。真实调用 NOT_RUN，预算零。不要重复配置工作台 A02。

## 2026-12-24 · T12 管理员 A02 已登记，正式构建与现场待核

本人已完成 A02 设置，[两次只读复核](artifacts/v33/T12/precall-261224-2158/main/current-account.log)匹配，无需再次提交凭据。临时账号交接与受限回环已验。正式构建缺少[五个受审 Linux wheel 和独立清单摘要](artifacts/v33/T12/precall-261224-2158/main/wheel-final.log)。基础镜像为 CPython 3.11.18、glibc 2.41、amd64。

后续需核准离线材料、专属卷和账本、用户与独立系统身份、凭据供应、受限路由和签收服务。真实模型和费率尚未验证，授权与费用为零。维持 `T12 | X-02 | ACCOUNT_HOST_AND_FRESH_AUTH_REQUIRED`。

## 2026-12-24 · T12 调用前现场条件未齐

[本机工作台和 Docker 无网预检](artifacts/v33/T12/ready-261224-2123/FINAL.md)通过，可由用户自行登记个人 A02。真实调用仍为 WAIT_EXT。项目本地未备齐正式 Linux 依赖，Windows DPAPI 与文件代次不能直接移交 Linux。需独立核准账号专用供应方式、签署身份、受限路由及单向用量交接，再复核模型、费率和新授权。禁止复用旧 8770 凭据或用实验镜像执行真实请求。

延续签名 `T12 | X-02 | ACCOUNT_HOST_AND_FRESH_AUTH_REQUIRED`。实际请求 NOT_RUN，预算与费用均为零，T18、T40 未放行。

## 2026-12-24 · T12 账号模式真实调用等待新授权和现场条件

[账号模式 DEV 主审](artifacts/v33/T12/byok-261224-2047/FINAL.md)通过。项目负责人已明确独立计量可选，账号版无需四方签发。以下旧阻塞仅保留历史及 Host.1 适用范围。新模式需核准用户和独立系统身份，核实账号专用凭据版本、受保护挂载、单向用量接收端、正式镜像、受限网络、X-01、时段费率和新的单次授权。实际调用 NOT_RUN，保留零预算和停机，无重发。签名 `T12 | X-02 | ACCOUNT_HOST_AND_FRESH_AUTH_REQUIRED`。T18、T40 仍未放行。

## 2026-12-24 · T12 REAL 等待独立签发与计量来源

[本机部署核验](artifacts/v33/T12/deploy-261224-1931/FINAL.md)通过离线只读和合成范围。用户确认尚无四方身份登记和独立账单来源。专用卷已准备，控制台配置未改，密钥代次没有历史绑定。正式镜像、身份和账单来源、受限出站白名单与现场 X-01 均需另行核实。保持停机和零预算，未授权真实调用。签名 `T12 | X-02 | INDEPENDENT_ISSUERS_AND_BILLING_MISSING`。

## 2026-12-24 · T12 REAL 等待独立运行条件

[独立宿主工程](artifacts/v33/T12/host-261224-1901/FINAL.md)已通过本机合成验收。未构建或部署真实宿主。需要现场受保护的四方签发身份、受限网络和存储、独立账单来源、当前 X-01 核查及另行明确的单次批准。前序许可不沿用，未发请求。签名 `T12 | X-02 | HOST_PROVISIONING_AND_BILLING`。

**前序发送前检查**

[发送前核验](artifacts/v33/T12/flash-real-261224-1854/FINAL.md)确认已有一次限时限额的用户授权。控制台原配置及密钥文件仍在，公开标识与价格已核对。项目尚未部署独立受控宿主，缺少可信身份、绑定审批、专用通道和独立计量。真实请求未发送，无费用。须完成接入并独立核验后再检查授权范围与时效，不从记录恢复发送。签名 `T12 | X-02 | CONTROLLED_HOST_NOT_DEPLOYED`。

**前序离线记录**

[DeepSeek Flash 离线预检及适配](artifacts/v33/T12/flash-261224-1600/FINAL.md)通过。原配置缺少历史密钥版本绑定记录。预检未改库、未读取密钥内容，无法证明服务方接受已保存的标识或核定实际费率。X-02 REAL 仍为 NOT_RUN。须在另行授权后复核 X-01、密钥版本、服务协议、独立计量及下列运行条件。当前预算为零，不自动更名、切换服务或重试。

[配置及单次受控适配器 DEV 验收](artifacts/v33/T12/config-261224-1520/FINAL.md)已通过，页面检查不会启用真实出口。X-02 REAL 仍为 NOT_RUN。需要独立注册并核验实际服务与模型版本、受控路由、身份、明确的单次用途与期限、资源及金额上限、计量和本机免费证明或账单。未取得运行授权，不发起真实探测，不推进 T18/T40。签名 `T12 | X-02 | WAIT_EXT | REAL_AUTH_AND_HOST`。

**前序 X-01 记录**

[T12 X-01 实机收据](artifacts/v33/T12/x01-261224-0856/result.json)记录合成请求的许可与拒绝、停机、并发及零费用。X-02 未授权，未发起请求。T12 保持 WAIT_EXT，T18、T40 依赖仍不满足。先由主审确认 X-01 证据有效，再取得并核实主体、端点、用途、有效期、数据范围、资源与金额上限及账单或本机免费证明。条件变化后重评，不重发费用或结果不明的请求。B05、B07、B12 保留。独立的 T29 需另行派发。

## 2026-12-23 · W03 T25 限价及批次问题本地复验通过

[首版独立复核](artifacts/v33/T25/fx1-261223-1249/audit/REVIEW-c1.md)发现成交可绑定另一运行。第二版核对真实挂单与回执，错误流水在入账和重启时均被拒绝。F05 已有两次不同依据的修复，F06 一次。仅验证离线单标的、零或一个单位的合成股票回放。真实 G7-A、跨主机故障及物理断电未验。等待主审，T26 未启动。

[本地验收](artifacts/v33/T25/fx1-261223-1249/result.json) · [诊断记录](artifacts/v33/T25/fx1-261223-1249/diagnosis1.md) · [批次交接](artifacts/v33/W03/T25-FIX1/BATCH.md)

## 2026-12-23 · W03 T24 F01 专项已解除

负责人授权专项续修后，主会话在队列端核对实时撤销记录，并在单独恢复研究库后重新同步缺失的否决。旧分库先启动队列或先启动审计库，重绑前回调均由 1 次降至 0 次。回填失败不授予执行权限，重绑后保留历史记录，阻断被否决的任务，无关任务可继续。 仅解除本地合成分库升级的阻塞。未覆盖物理断电、跨主机部署或任意未登记的外部链接库。T25 仍须复核。

[收据](artifacts/v33/T24/special-261223-1227/result.json) · [交接](artifacts/v33/T24/special-261223-1227/HANDOFF.md) · [独立复核](artifacts/v33/T24/special-261223-1227/independent2/REVIEW.md)

## 2026-12-23 · W03 T24–T25 FIX1 · T24 BLOCKED（历史）

旧版审计库与研究库分离时，显式重绑前已否决来源的已领取任务仍能从 CLAIMED 进入 DONE，回调 1 次。仅开队列或先开审计库均可复现。重绑对照为 BLOCKED，回调 0 次。 按 V3.3 §3 和本批 RUNBOOK，F01 已完成两次有差异的修复，达到上限。暂停于 T24，未提交。T25 保留 RECHECK，未启动返修，T26 未启动。 需主审裁定存量分库的升级与启动顺序，明确新处理条件和继续授权。复验需在重绑前阻断旧来源的领取、执行和回调，重绑后保留无关任务及历史记录。下一可选项仍为 T24 F01。

[阻塞收据](artifacts\v33\T24\fx1-261223-1123/result.json) · [独立复核](artifacts\v33\T24\fx1-261223-1123/audit/REVIEW.md) · [本批交接](artifacts\v33\W03\T24-T25-FIX1/BATCH.md)

2026-12-21 W01 A/T09：本线 DEV 39 定向、71 角色回归、188 其它受影响回归通过，无新增本地技术阻塞；真实模型、硬超时、跨库权威及持久响应原件仍未验，T12 保持未授权。T09 仅宿主注入 TEST_TRANSPORT、显式 MOCK，旧真实出口关闭，B05/B07 不解除。[收据](artifacts/v33/T09/T09-20261221/result.json)。待 B/C 独立交接，不冒签集成。

2026-12-21 T08：DEV 原子预算/单次发送许可与旧出口关闭验收通过，15 定向、87 预算相关及182 旧出口回归通过。无新增本地技术阻塞；实际模型、费用和外发授权仍 NOT_RUN，真实适配器接线 T09、REAL T12、HOST T32；MySQL/受保护跨进程权威、真实资费账单和正式身份仍未验证，不解除 B05/B07。SQLite 增量迁移、禁止自动重放和恢复限制见 [出口说明](docs/T08-MODEL-EGRESS.md)，[收据](artifacts/v33/T08/T08-20261221/result.json)。T07 第二轮无候选边界已独立修复，无新增阻塞；原收据保留。

2026-12-21 T07 专项复核（a7f2e88）：独立紧停、归档损坏一致阻断及双轮终态归档缺陷已实际修复，115 回归、24 最终定向通过；无新增环境阻塞，T08 按用户指令保持暂停，正式盲测/审计/真实权限不变。[复核证据](artifacts/v33/REVIEW-a7f2e88/T07/result.json)。

2026-12-21 T06 专项复核（a7f2e88）：字段名/URL 用户名导致的占位符误豁免修复，真实临时 Git 负例与全历史扫描通过；B11 在本地模式扫描范围保持 RESOLVED。[复核证据](artifacts/v33/REVIEW-a7f2e88/T06/result.json)。T08 暂停，正式供应链边界不变。

2026-12-21 T07：限定本地 DEV 入口验收通过，无新增环境阻塞。默认三轮样例仅计划并明确容量未接线；实际运行须预置授权宿主，T17 负责一键构建。GUIDED/APPROVAL 缺人工方向/绑定批准拒绝派发，完整模式联验 T23/T31/T34；真实模型出口 T08/T09、历史数据 T10、正式盲测/审计与资格仍按既有门槛 NOT_RUN。B11/B14 保持 RESOLVED，不扩大 B05/B07/B10 许可。证据见 [T07 收据](artifacts/v33/T07/T07-20261221/result.json)。

2026-12-21 T01–T05 专项复核（535e8c1）：三个业务缺陷已复现并修复，受影响任务全部复验 PASS，详见 [进度](DEVELOPMENT_PROGRESS.md) 顶部。B11 保持 OPEN，T06 依用户指令暂停；未开展正式盲域/审计或外部数据与模型调用，原正式门槛不变。独立盲域 outcome 口径另待正式流程复核，不用宿主单测替代实机验收。

2026-12-21 T05：增强双轮 Mission DEV 验收通过，无新增阻塞；B11 仍 OPEN，按 T06 核实历史扫描。审计、G6 与回放 NOT_RUN，正式准入及 B05/B07 等既有边界不变。证据见 [T05 收据](artifacts/v33/T05/T05-20261221-1447/result.json)。

**B14 — RESOLVED（2026-12-21，V3.3 T02 完成；本地全绿，远端 CI 待本轮推送后核实）**：原推送 `c6e6142` 触发 `ci.yml` run `50638976273`/`50647150422` 失败（exit 2）。直接原因：`Install test dependencies` 只装 pytest/SQLAlchemy/PyMySQL/redis，收集阶段缺 `fastapi`(10) 与 `yaml`(1) 共 11 个 `ModuleNotFoundError`；starlette 1.10 TestClient 还需 `httpx2 as httpx`。补依赖后第二类失败：`validate_security_scan.py` 把合成 key fixture 判为字面量密钥（9 处），shallow clone 无 `.secrets` 目录时 `git check-ignore .secrets` 返回 1。恢复条件已执行：新增统一清单 `requirements-test.txt`（精确 pin 27 包，CI 与本地共用），ci.yml 改用 `pip install -r requirements-test.txt` + `pip check`；合成 fixture 加 `fixture` 标记、负例 URL 加精确 HEAD 豁免、历史部分加 `SYNTHETIC_FIXTURE_HISTORY_ALLOW`、`.secrets/` 判定兼容 shallow clone（均未降低扫描标准）；补 `tzdata==2026.5`。独立干净 p311 venv（`aqs-t02-venv`，未改共享 p311）：`pip check` No broken requirements、`--collect-only` 1517 collected/exit 0、全套 `tests/unit` **1520 passed/0 failed/exit 0**（[JUnit](artifacts/v33/T02/unit-full-final.xml)）；安全扫描本地完整历史 PASS、shallow clone PASS；3 项 `test_v33_t02_*` 一致性测试通过；Ruff 通过。首次推送 `f1a3e6f` 触发 CI run `50650263087`：依赖安装/`pip check` 通过、收集错误归零，但 2 failed/1511 passed/7 skipped —— (1) 进度记录写入的负例 URL 字面量被扫描器判 credential_url（已改写 HEAD 文本 + commit 限定 `HISTORY_FIXTURE_ALLOW` 豁免 f1a3e6f 不可改写历史）；(2) `test_rotated_history_credential_is_absent_from_head` 因 checkout 默认 fetch-depth=1 缺 `d775b34` 提交（按 T02 卡"完整历史扫描"改 `fetch-depth: 0`，未改测试）。二次推送 CI run `50651474367` 降至 1 failed/1512 passed：剩余 `test_rotated_history_credential_is_absent_from_head` 因 `d775b34` 仅在本地 `archive/local-master` 分支、从未推送远端，GitHub 独占 clone 无法解析。第三次修复：测试按提交可达性条件验证轮换前证据，HEAD 干净断言始终执行（不降低标准）；`--single-branch` 模拟 GitHub clone 6 passed、本地完整历史 clone 6 passed。三次推送 `83590fb` 触发 CI run `50651867703` **全绿（conclusion=success；Python 3.11 unit tests 1513 passed/0 failed/7 skipped，Frontend build success）**，B14 完全闭合。CI 不是业务验收信号，不影响 V3.3 排程；下一项为 T01（本轮按用户指令未开始）。

**B13 — RESOLVED（2026-12-20，R2-09 独立盲测安全域实机通过；仅限定合成 worker 容器，正式盲测/G6 仍 NOT_RUN）**：P2-06.2 / G6。恢复条件已满足并完成实机：空闲物理内存 3,957,844 KiB（PowerShell 22:09）/ 3,790,412 KiB（探针 pwsh），高于 2,097,152 KiB 门槛；`docker context show` = desktop-linux，client/server 29.6.2（Docker Desktop 4.85.0）。运行 `PYTHONUTF8=1 C:\Users\hbq\.conda\envs\p311\python.exe scripts/r209_blind_domain_probe.py` → exit 0、PASS（[evidence](artifacts/r209-blind-domain/run-93d4gti7/evidence.json)）。固定镜像 `aqs-poc-blind-worker:r209` = sha256:a43152ed362ebab06cd57c8baf665b11c430a28b9b22b53c6ba78ebf9d8ad3e1。实机证据：worker 容器仅挂 `/aqs-input`、`/aqs-output`、`/aqs-blind`（盲库只读）、network none、只读根文件系统、128MiB/0.5CPU/32PID、cap-drop ALL/no-new-privileges，exit 0 无 OOM 无日志；同镜像 research 探针六项隔离全真（盲目录/盲库/输入/输出/Docker socket 不可见、网络不可达）；**容器内失败仅类别**负面测试（篡改冻结 code）得 NOT_EVALUATED/DATA_REJECTED 且无原始行情/窗口/符号/失败细节泄漏；原子拒重复（换 lineage/protocol/盲集 ID 后二次预留被拒），台账仅一条 COMPLETED 尝试。过程修复两项真实 Docker 问题：Docker 29.6.2 对可写挂载省略 `ReadOnly=false` 导致校验误报（已按字段存在性归一化，不改变只读安全语义）；校验失败前容器未登记清理导致泄漏（已改为创建后立即登记，已清理该一次性容器并确认无 r209 泄漏）。8 项单测重跑 1.90s exit 0（[JUnit](artifacts/phase2-r209-unit.xml)），Ruff check 通过，OpenSpec m08 strict valid。镜像固定 digest 本地已存在、离线构建未联网；未触碰其他项目容器/卷，未停止服务、未删除卷、未用 broad prune。限定范围：这是固定合成 worker 的 LAB 实机隔离，不是正式盲测、不是受保护独立部署、不等于 G6/AT05 通过；正式身份、可信谱系、审计否决不可绕过与生产隔离留二期 M17-V（M08 2.1/2.2）。B13 仅就 R2-09 切片实机阻塞解除，不扩大到其他阻塞。

**B12 — BLOCKED_EXTERNAL（2026-12-18，R2-04 真实期货路径）**：P2-05.2 / BT-001/002/003/004/005/006/012。合成两合约及独立会计对照通过（[JUnit](artifacts/phase2-r204-accept.xml)），但未获得可核验且获授权的到期合约链、对应结算行情/日历、历史乘数/最小价位/保证金/手续费及交易限制。主连仅探索，真实合约入口不开放。M05/M07 得到完整授权及历史规则核验后补验真实合约及双路径，最迟 M17-V；不阻塞 R2-05F 的独立合成评价及股票路径。关联 M07 OpenSpec 3.21。

**B11 — RESOLVED（2026-12-21，T06 本地历史凭证模式扫描）**：非浅仓库 248 个可达提交、756 个当前跟踪文件，11 条规则，扫描 exit 0。13 个精确历史规则/路径/提交组合（15 个匹配），其中 12 个合成/负例组合及 1 个 B03 已轮换凭证；原出处与当前缺失已核对。取消当前树路径豁免，历史全哈希精确限定、检查所有匹配，浅历史拒绝；未来同路径/同规则追加后删除仍被识别。证据：[T06 收据](artifacts/v33/T06/T06-20261221/result.json)。保留原 B11 发现记录如下，仅关闭本地模式扫描阻塞，不代表正式供应链/发布或实际外部访问许可。历史记录（2026-12-17，2026-12-21 CI 复核后曾保持 OPEN）：[R1-09 全量报告](artifacts/phase2-r109-full.xml) 的 `test_offline_security_scan_passes` 在既有 HEAD `2d4f2a0` 的测试文件内容与历史中命中凭证模式。尚未逐项确认来源/性质，不标误报、不放宽扫描、不改历史；它不改变 LAB 双轮的离线机制证据，但阻塞仓库全量全绿及正式安全验收。M02/M16 安全/发布负责人核准测试夹具或凭证处置后复验，最迟 M17-V；本轮未打印凭证值。**2026-12-21 复核意见（CI）：B11 保持 OPEN，尚未逐项核实；以下问题登记到 T06，不由 T01 处理。** 将 `scripts/validate_security_scan.py` 中历史凭证扫描豁免范围过大的问题登记到 T06：现有历史豁免（`SYNTHETIC_FIXTURE_HISTORY_ALLOW`、`HISTORY_FIXTURE_ALLOW` 等）必须限制到已核实的具体历史记录（精确 commit + 精确路径/规则），禁止对任何未来新增提交生效；T06 实施时须先把豁免收敛到已核实条目并补回归，防止新增提交被历史豁免覆盖。

> 一期/二期范围（2026-12-14 用户决定）：一期为个人使用，目标是可开发、可进行量化研究并支持多 Agent 交流协作；企业级治理与正式验收项统一延后到二期，不再作为一期阻塞理由。二期范围包括：B02 正式供应链/许可、B05 正式数据授权与再分发、B07 受保护身份、B10 证据工件边界审核、M10 任务 2.1/2.2 正式补验、M16 正式发布/灾备、M17-V 正式总验收及下表中所有“正式 NOT_RUN/PARTIAL”补验项。一期仅保留阻止个人使用与多 Agent 协作开发的技术/环境阻塞。

| ID | 状态 | 事项 | 处理 |
|---|---|---|---|
| B01 | RESOLVED（PoC DB13范围） | PoC测试库整库逻辑恢复 | 2026-12-12：aqs_poc_test全部14表恢复到独立schema；表/列结构、逐表行数一致。非实例级/正式灾备，证据见M01报告与忽略目录artifacts/db13/ |
| B02 | DEFERRED（二期范围，2026-12-14 用户决定） | 发布物漏洞处置和许可审核 | 已完成固定镜像 SBOM 与扫描；直接同源复扫：Redis 扩展候选 37→5、0 Critical/High 且隔离回归通过；MySQL 无 Shell 候选 53→28、0 Critical/9 High，启动/恢复仍待补测。剩余发现、许可证及实际发布物仍待审核。见 `docs/poc-reports/M16-SUPPLY-CHAIN-REPORT.md`，M16-V/M17-V 前关闭。 |
| B03 | RESOLVED | 上传含测试密码 | 2026-12-12 M00：仅轮换本项目三身份；新认证验证通过；秘密未输出或跟踪；数据卷保留。2026-12-14 全历史扫描（`docs/SECURITY-SCAN-REPORT.md`）仅发现一处已轮换旧测试凭证字面量，位于本地归档分支 `archive/local-master` 的 `d775b34` 中 `docs/poc-reports/S1-01-evidence/mysql-connectivity-check.py`，不在当前 develop HEAD；不改写历史，旧值保持失效。 |
| B04 | OPEN | 研发工作台 V1.0 原始全文、完整版本/附件清单缺失；11份模块规格已从本地原始资料恢复并核验哈希（见 `docs/modules/README.md`） | M06 仅按现有权威 PRD/SAD 实施并标注来源；取得原文后核对未编号条款及版本差异，不伪称已恢复全文 |
| B05 | OPEN（本地日线数据已获口头授权；正式授权/再分发部分为二期范围，不阻塞一期） | 模型/数据授权、评价阈值未确认 | 免费合成机制先行；真实验证/准入不得虚报。2026-12-14 用户告知 `D:\操盘\_bt\data` 的 A 股日线可用于本地开发，见 `docs/DATA-SOURCES.md`；来源/许可/版本/PIT 口径与再分发仍未确认，不据此解除 B05。2026-12-14 本地切片：`poc/data/synthetic_quality.py` 已完成合成批次八维质量评价、硬性否决与隔离/版本化重评（`m05-synthetic-pit-snapshots` 任务 1.3、`tests/unit/test_m05_synthetic_quality.py` 7 项）；`poc/data/local_daily.py` 的 `evaluate_local_daily` 已接入本地腾讯日线导出并生成质量报告（任务 1.4、`tests/unit/test_m05_local_daily_ingestion.py` 8 项）。用户 2026-12-14 晚明确先使用腾讯日线数据、整系统完成后再按需补充数据源：本地开发阶段不再因数据源缺失阻塞；正式数据授权/再分发许可与多源补充仍待后续，不替代正式准入（2.1 保持 OPEN）。2026-12-15 补充：TBD-006/007/009/016 已有非最终默认提案 `poc/research/provisional_evaluation_defaults.py`（显式非最终、可覆盖、复用数据层单一来源），仅供本地合成研究，正式阈值/权重/方法仍待决策，B05 不因此解除。 2026-12-15 进一步补充：四项参数可经 `config/evaluation_defaults.json` + `scripts/run_local_research.py --eval-config` 配置覆盖（内建默认值已写好，后期改配置即可）；仅为本地合成研究配置，正式决策仍待人工确认，B05 不因此解除。 |
| B06 | RESOLVED | OpenSpec安装及兼容性 | 项目本地固定 @fission-ai/openspec 2.4.0；Codex初始化、doctor及schema验证通过 |
| B07 | DEFERRED（一期范围外，用户 2026-12-14 决定） | 受保护身份源/凭证生命周期及人工强认证方案未定 | 一期不进行实盘自动化交易、不开放真实订单/真实资金/对外生产 API，用户明确「一期不用这样，可以不考虑身份问题」。当前仅交付可信宿主认证器接口和权限策略；`SafetyControl` 底层写入口默认封闭、`SafetyControlApplication` 作为唯一写入边界已实现并测试（`m02-recovery-evidence` 任务 3.6）。依赖真实身份源/强认证/受保护部署的正式验收（M02-A 3.2、2.2c 等）在一期保持 NOT_RUN/不堵塞本地合成与模拟开发，不冒充通过；若后续进入实盘自动化、真实订单/资金、生产部署或对外 API，须重新激活并确认凭证签发/撤销/轮换/强认证/审计与本地接管方案。 |
| B08 | RESOLVED（本地固定 STOP 联验范围） | 既有轮次 Docker STOP/发布受 2 GiB 主机内存门槛限制 | 历史三次 exit 2（2,083,944 / 1,816,048 / 2,014,156 KiB），均未启动；2026-12-12 续跑临启动 2,735,972 KiB、exit 0，同容器 SIGKILL 与 SQLite 零发布实机通过。后续启动仍重查资源；受保护独立部署另由 B07 及 OpenSpec 2.2c 跟踪。 |
| B09 | RESOLVED（项目本地工具依赖树范围；仍需随上游更新复核） | 固定 OpenSpec CLI 依赖安全告警 | 2026-12-13：在 `.tools/openspec/package.json` 固定 CLI `@fission-ai/openspec@2.4.0`，并以 npm overrides 精确固定传递依赖 `tar@8.1.8`，锁文件提交候选已重建。`npm ls` 确认覆盖生效；`npm audit --json` 为0漏洞；CLI `--version` 仍为2.4.0；项目严格验证26/26通过。此为本地工具链依赖树缓解，不等于CLI上游声明已修复，也不替代完整发布物/B02供应链审核；后续升级 CLI 时重新审查 override 与兼容性。2026-12-14 复核：`package-lock.json` 中 `node_modules/tar` 为 8.1.8，`npm audit --json --prefix .tools\openspec` 为 0 漏洞（high 0），B09 维持 RESOLVED（本地工具依赖树范围）。|
| B10 | DEFERRED（二期范围，2026-12-14 用户决定；本地 S1-01 证据已提交核验） | develop 中 S1-01 的15个证据文件与 OpenSpec 中21条已勾选任务的忽略产物引用不可移植 | 2026-12-13：在独立本地 develop worktree 从原 master 工作区逐个恢复报告引用的15个文件；常见凭证模式扫描未命中、15/15 SHA-256 与源文件一致，报告本地链接扫描由15处缺失降为0；另发现26个OpenSpec变更中21条已勾选任务引用的 `artifacts/` 文件/目录不在 develop 跟踪快照（已勾选任务不能因此自动视为正式验收）。该批本地工件位于原 master 工作区的忽略目录；尚未逐份完成敏感信息与许可复核，故不复制、不解除忽略、不提交。原 master 工作区未修改。此次均仅本地未提交，远端仍未修复；仓库维护/M01及对应变更负责人。提交前需工件边界审核、决定必要且安全的可追踪证据形式，并在干净快照复核；不得将历史 PoC 证据表述为当前重跑或正式验收。 2026-12-14：远端仓库已由用户删除，上述15个 S1-01 证据文件已提交至本地 develop abd809；剩余范围仅为 21 条已勾选任务引用的忽略产物工件边界审核，提交前仍需逐份敏感信息与许可复核，B10 保持 OPEN。|
历史网络阻塞已由报告第14节解决，不再重开。新增记录含影响任务、尝试、证据、替代方案、恢复条件。

2026-12-15 一期 runbook 批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；口径 A 的「无端到端 runbook」实际缺口由 `docs/LOCAL-RESEARCH-RUNBOOK.md` 与 `scripts/run_local_runbook.py` 闭合（纯本地工程交付，非验收结论）。

2026-12-15 SIM-011 模拟盘自动评价批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；该切片的正式验收仍留二期。

2026-12-15 RES-011 本地研究结果自动分析批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；分析仅基于本地登记库与 TBD-006 占位门槛，正式评价口径、真实模型分析与自动研究决策仍留二期。

2026-12-15 RES-002/RES-003 本地研究课题与假设登记批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地人工课题登记与规范化重复检查，不调用模型，语义相似度/正式立项仍留二期。

2026-12-15 RES-008/RES-009/RES-014 本地策略代码版本、可复用组件与研究迭代批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地静态守卫与不可变快照登记，不含策略执行沙箱、自动测试修复、自动迭代流水线或正式评审，相关能力仍留二期。

2026-12-15 DAT-001–004 本地多数据源配置批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项（B05 正式数据授权/再分发仍 OPEN）；仅本地 CSV 方言配置、主备回退与交叉校验，真实供应商采集、Bronze/Silver/Gold 分层与 DAT-008 完整故障切换验收仍留二期。

2026-12-15 BT-010 本地交易成本压力测试批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地手续费倍数压力与零费用反事实，不含滑点、冲击成本，正式 DEL-006/BT-010 验收仍留二期。

2026-12-15 RES-005/RES-006/RES-007 本地策略锻造批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；纯本地确定性模板与受限 AST 解释器，不调用 AI/模型，正式策略设计/代码生成/自动修复与真实沙箱执行仍留二期。

2026-12-15 DAT-005/DAT-006 本地字段/代码映射与增量摄取批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地 CSV 表头/代码映射与本地导出增量摄取，真实供应商自动采集、交易日历/退市/历史成分、期货合约映射及正式 DAT-005/006 验收仍留二期。
2026-12-15 DEL-001/DEL-002/DEL-003/DEL-009 本地策略研究档案交付文档批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；档案仅重述本地注册版本与静态参数，正式交付档案审核、真实研究交付与独立审定仍留二期。
2026-12-15 BT-006 本地合成合约换月批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地双合约日线的换月机制切片，真实期货合约、交易所规则/日历、保证金、合约乘数与连续合约拼接及正式 BT-006 验收仍留二期。
2026-12-15 RES-001 本地研究假设模板候选批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；纯本地模板填充，不调用 AI/模型、不验证假设，AI 自主生成假设与预注册流程仍留二期。
2026-12-15 DEL-010 本地复现说明批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地文件指纹与环境记录，正式环境安装步骤、依赖许可核验与跨环境复现验收仍留二期。
2026-12-15 按角色模型 API 配置页批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；密钥仅本地 DPAPI 用户级保护，正式 KMS/轮换/吊销审计与受保护身份仍留二期（B07），真实模型调用接线与动态路由待下一批。
2026-12-16 按角色模型调用接线批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本地按角色配置调用 OpenAI 兼容端点（mock 测试），自动降级/费用预算接线、正式 KMS/身份、真实外部授权与正式验收仍留二期。
2026-12-16 模型配置最近调用记录批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅只读展示本地非敏感审计摘要，费用估算/完整账单、正式审计合规与受保护身份仍留二期。
2026-12-16 本机 Docker Compose 运行封装批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅本机个人使用封装（仅回环发布、只读根文件系统、非 root、命名卷），容器内无 DPAPI 使用 `0600` 文件回退、控制台无身份认证（B07）、正式发布/备份恢复演练/供应链验收与 KMS 仍留二期。
## B2.2 M02 延后验收索引（一期范围外，统一移至二期；最终截止二期 M17-V）
下列只列未关闭范围；一期为个人使用，不做实盘自动化交易、不开放真实订单/资金/生产 API，下列正式验收项统一在二期重新激活，不阻塞一期开发与多 Agent 协作交付。既有通过/失败的原始路径保留在 [`M02-ACCEPTANCE-DIAGNOSIS.md`](docs/poc-reports/M02-ACCEPTANCE-DIAGNOSIS.md) 的同名编号，不复跑不受影响的旧批次。

| 原编号 | 状态与证据范围 | 缺失能力、责任及补验触发 |
|---|---|---|
| AT09 / POC-20 BUD-01–04（正式） | 本地四级事务/PASS；正式 NOT_RUN，见诊断 AT09 表 | M02/M03 在四级权威、持久独占调用认领和出站授权接线后补业务并发、重投与账本一致性。 |
| AT09 BUD-05–07、AT11 TASK-03 | PARTIAL：四级 UNKNOWN 合成证据及离线网关端口；正式调用 NOT_RUN | M03+M02 在 B05/B07、独立授权、真实账单权限及批准预算就绪后补取消、调用崩溃与对账；见 `m03-offline-model-gateway` 2.2。M02 的 POC-20 实际 InnoDB 1213 已独立补验 PASS（合成 schema），见预算 OpenSpec 1.4a；不关闭取消与崩溃联验。 |
| AT09 BUD-08 | PARTIAL：合成 cgroup PASS，循环 NOT_RUN | M04 调度循环识别、独立熔断、持久暂停与检查点就绪后补验。 |
| AT11 / POC-21 TASK-01/02/06/07/08/09/10 | PARTIAL（个别 NOT_RUN）；诊断 TASK 表、M01 Outbox、M04 纯状态机；本地异常隔离/自动重分配见 `m04-task-state-machine` 12.1，本地合成 Worker 执行器见 13.1，本地定时循环入口见 14.1 | M04+M01/M02/M06 在真实任务事务、执行租约、业务副作用、独立控制接线后补领取、失联、并发栅栏、投递去重和停机重启。 |
| AT11 TASK-04/05 | 04 NOT_RUN、05 固定工件 PASS/正式 NOT_RUN | M07 回测恢复就绪后补 04；M02/M06 正式工作位和发布口就绪后补 05。 |
| AT11 SAFE-UI-49/50/52、2.2c、AT12 SEC-12/13 | PARTIAL/BLOCKED；本地固定停机与独立证据验证，合成重鉴权见进度 | M02 在 B07/独立证据源及受保护进程就绪后补分阶段恢复、失联与并发出口；M04/M06/M09 在实际出口接线后联验。 |
| AT11 / REP-10 | 本地订单意图台账 PASS、正式 BLOCKED | M09+M02 在 B07 及全部历史模拟订单出口接同一停机权威后补验；无真实订单。 |
| AT12 / POC-22 SEC-01–11/14 | PARTIAL/正式 NOT_RUN；诊断 SEC 表留固定基线、资源、工件和哨兵证据 | M02+M03/M04/M06 于受保护沙箱、身份/秘密、实际工具/代码/工件出口与独立审批就绪后按编号联验；对应权限通过前不开放。 |
| AT05/AT12 盲测和独立审计 | PARTIAL；现有合成隔离、控制审计非盲测验证 | M08 在独立存储、身份、数据与执行器接线后补访问拒绝、结果隔离、证据留存与审核。 |
| AT12 SEC-15、AT13 发布与灾备 | 库恢复局部 PASS；系统级 NOT_RUN | M16 在发布物、SBOM/CVE（B02）、完整备份及恢复演练就绪后补验；由 M17 汇总裁定，不预签。 |
| AT10 / M14-01 真实审批、真实 Worker 执行回执与盲测隔离 | 本地 G-A 切片已验（执行回执/异常通知/定期报告任务 1.10–1.12、本地聊天审批入口闭环 1.13、本地任务执行与回执触发循环 1.14、服务内定时循环入口 1.15、A00 自然语言规划与本地研究执行闭环 1.16，均本地合成/本地数据）；M14-V NOT_RUN | M14+M02/M04 在真实身份审批入口、独立真实后台 Worker 实际执行与受保护盲测数据隔离就绪后补验；一期仅本地合成。 |

2026-12-16 模型配置调用记录分页批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；分页仍只读展示本地非敏感审计摘要，费用估算/完整账单/导出/正式审计合规与受保护身份仍留二期。

2026-12-16 模型配置角色卡片折叠批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；折叠仅改善页面浏览，不改变凭证保护、调用路由、审计或二期身份/费用/正式验收范围。

2026-12-16 调用记录迁移独立页批次：无新增阻塞，未解除任何 OPEN/DEFERRED 项；仅页面位置拆分，审计接口、数据表、分页与非敏感摘要边界不变，费用估算/导出/正式审计合规仍留二期。
