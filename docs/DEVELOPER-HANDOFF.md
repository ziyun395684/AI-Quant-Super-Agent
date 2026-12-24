# AI Quant Super Agent — 开发接管检查点

## 最新接管检查点（2026-12-24 T12 本机受控宿主已断网部署）

[复核与重放](../artifacts/v33/T12/host-261224-2224/FINAL.md) · [收据](../artifacts/v33/T12/host-261224-2224/result.json) · [独审](../artifacts/v33/T12/host-261224-2224/independent/DEPLOY.md) · [运维说明](T12-CONTROLLED-HOST.md)

五个 Linux 依赖和受审清单已在本地就绪。正式镜像由 `43d150f` 的 42 个文件及五个公开包构建。待命容器 `aqs-t12-standby-host-1` 退出 2 符合预期，禁止将其当常驻服务自动重启。账号四卷只读、空置。实跑 92 项通过，另验 X-01、缺登记阻断、临时合成凭据跨平台交接和用量回环。

下一项仍是 T12 X-02。复用已配置的 8788 A02，当前无需重新录入。尚需受信身份登记、实际凭据受控安装与独立签收、受限路由和停止机制核准。当期模型、费率与新授权须在执行前核实。REAL 为 WAIT_EXT，未使用真实密钥或调用模型。不要沿用临时身份、历史许可或实验镜像。

## 上一检查点（2026-12-24 T12 管理员已完成 A02 配置）

[主审与重放](../artifacts/v33/T12/precall-261224-2158/FINAL.md) · [主收据](../artifacts/v33/T12/precall-261224-2158/result.json) · [独立复核](../artifacts/v33/T12/precall-261224-2158/independent/REVIEW.md)

8788 的 superadmin 已激活，A02 登记经两次只读核对匹配，无需再次录入或询问密钥。补齐合成账号受限交接、双方代次及独立签收、正式依赖核验。主审去重 242 项通过，含独审 14 项。V4 无网回环容器已退出，保留现有工作台。

T12 REAL 仍为 WAIT_EXT。正式构建等待[受审材料](../infrastructure/t12/WHEEL_PRECHECK.md)，随后核验[现场身份、受限网络和账号专用供应](T12-CONTROLLED-HOST.md)。本轮仅合成交接，没有取得任何真实供应或实际调用许可，禁止自动重试。下一步仍为 T12。

## 上一检查点（2026-12-24 T12 个人配置与宿主预检）

[主审与命令](../artifacts/v33/T12/ready-261224-2123/FINAL.md) · [收据](../artifacts/v33/T12/ready-261224-2123/result.json) · [独立复核](../artifacts/v33/T12/ready-261224-2123/independent/REVIEW-V3.md)

本机 8788 工作台已初始化，当前用户可自行注册并在 A02 保存个人密钥，见[本机操作](T34-ACCOUNT-WORKSPACES.md)。不要重复初始化或使用旧 8770 的配置卷。V3 无网络容器已退出。定向与受影响回归含浏览器及独审去重 321 项通过，原撤销确认失败已复验通过。

T12 REAL 仍为 WAIT_EXT。用户未授权外发或付费。Windows 个人配置不会自动部署到 Linux，正式依赖、独立受保护账号供应、身份、受限网络及用量服务仍待现场核实。实际请求前重新核定价格和授权范围。不得用实验回环或旧批准代替。下一步仍为 T12，停止等待。

## 上一检查点（2026-12-24 T12 账号模式，本机 DEV 通过）

[主审与重放](../artifacts/v33/T12/byok-261224-2047/FINAL.md) · [收据](../artifacts/v33/T12/byok-261224-2047/result.json) · [宿主契约](T12-CONTROLLED-HOST.md) · [工作台说明](T34-ACCOUNT-WORKSPACES.md)

Host.2 绑定用户单次签署和系统独立校验，按冻结方式估算或另验独立账单。原单用户 Host.1 不自动切换。已完成账号工作台用量隔离、只读审计、未知费用保留与幂等补记。866 项去重通过。未部署新镜像、迁移 8770 配置或使用真实服务。独立计量和四方签发不再是新账号模式的前置项。T12 REAL 等待现场条件及新的明确授权，停在此处。

## 2026-12-24 T34 多用户研究工作台，本机 DEV 通过

[启动说明](T34-ACCOUNT-WORKSPACES.md) · [主审与命令](../artifacts/v33/T34/accounts-261224-2018/FINAL.md) · [收据](../artifacts/v33/T34/accounts-261224-2018/result.json) · [独审](../artifacts/v33/T34/accounts-261224-2018/independent/REVIEW.md)

项目负责人选择 A 方案。新工作台使用独立本机目录，管理员由项目负责人首次运行时在本机初始化。普通注册需确认管理员可见范围。模型配置按账号隔离，不回显密钥。管理员跨账号只读查阅策略、演化、回测、研究快照、配置和已归档用量。测试临时服务已关闭，未创建持久管理员。禁止直接开放公网。旧控制台、真实模型授权与期货等待条件均未变化。

## 2026-12-24 T12 本机 Docker 隔离部署通过

[主审与命令](../artifacts/v33/T12/deploy-261224-1931/FINAL.md) · [收据](../artifacts/v33/T12/deploy-261224-1931/result.json) · [独审](../artifacts/v33/T12/deploy-261224-1931/independent/REVIEW.md) · [运维说明](T12-CONTROLLED-HOST.md)

本机离线检查容器已退出，重启仍只做元数据检查。原 8770 控制台保持退出，A02 配置和密钥未改动。准备了空账本卷、公钥和计量收件目录。合成签名仅在独立临时夹具使用。用户确认没有正式签发及计量接入，T12 REAL 继续 WAIT_EXT。禁止将实验镜像或合成身份用于真实请求。正式运行须另行核实构建、签发身份、出站过滤、独立计量、凭据版本和现场 X-01 等条件，取得新的明确授权。

## 2026-12-24 T12 独立受控宿主，离线主审通过

[主审与重放](../artifacts/v33/T12/host-261224-1901/FINAL.md) · [收据](../artifacts/v33/T12/host-261224-1901/result.json) · [独审](../artifacts/v33/T12/host-261224-1901/independent/REVIEW.md) · [部署及签署契约](T12-CONTROLLED-HOST.md)

独立进程复用 A02 配置格式，验证外部签署件和独立费用，按单次许可控制连接及紧停。真实控制台和原密钥均未改动。T12 REAL 仍为 WAIT_EXT。现场须准备可信签发、受限通路、专用卷和可核对的独立账单，验证 X-01 适用性，另获单次运行许可。不得沿用旧授权或自动重试。

## 2026-12-24 T12 DeepSeek Flash 真实调用前核验

[发送前检查](../artifacts/v33/T12/flash-real-261224-1854/FINAL.md) · [收据](../artifacts/v33/T12/flash-real-261224-1854/result.json)。原 A02 的模型名与官方信息一致，已核对费率。已有用户限时限额许可，未部署独立受控宿主，无法绑定审批和核对真实账单。T12 REAL 仍为 WAIT_EXT，未发请求，未发生费用。下一步需补齐独立审批、受控连接、计量和停机，复核授权是否有效。禁止据此记录自动调用。

## 2026-12-24 T12 DeepSeek Flash 离线适配，DEV 主审通过

[本轮交接](../artifacts/v33/T12/flash-261224-1600/FINAL.md) · [收据](../artifacts/v33/T12/flash-261224-1600/result.json) · [独审](../artifacts/v33/T12/flash-261224-1600/independent/REVIEW.md) · [预检及费用规则](T08-MODEL-EGRESS.md)

已只读核对 Docker 控制台的 A02 配置。保留模型原值和现有 API Key 存储，未读取密钥内容。旧配置缺少密钥版本记录。仅在合成环境验证专用请求、独立费率、单次授权、费用核对及异常停止。配置匹配不证明真实模型和密钥可用。未外发，未付费，未安装真实宿主。

T12 REAL 仍为 WAIT_EXT。下一步须另行授权并复核 X-01、实际模型标识和协议、独立受控路由、身份和凭据版本、用途与期限、资源和费用上限、独立计量及账单。未满足条件前不发送真实请求，不推进 T18、T40。

## 2026-12-24 T12 配置与受控测试，DEV 主审通过

[本轮交接](../artifacts/v33/T12/config-261224-1520/FINAL.md) · [收据](../artifacts/v33/T12/config-261224-1520/result.json) · [独审](../artifacts/v33/T12/config-261224-1520/independent/REVIEW.md) · [调用边界与恢复](T08-MODEL-EGRESS.md)

页面复用角色配置和本机密钥存储。离线测试只核对已保存修订，A02 另跑独占合成回环。独立宿主适配器通过审批、受控传输、用量、费用与恢复的合成联验。真实宿主未安装，真实 X-02 未运行。T12 保持 WAIT_EXT。不得从页面、已有密钥或环境标志推断已授权。下一步仅在另行授权和独立核验后验证一次 A02 无行情调用。

## 2026-12-24 T32 本机合成 HOST 内部通过，待主审

[交接与复算](../artifacts/v33/AUTO-HOST32/T32/BATCH.md) · [收据](../artifacts/v33/T32/host-261224-1035/result.json) · [独审](../artifacts/v33/T32/host-261224-1035/independent/REVIEW.md) · [现场曲线](../artifacts/v33/T32/host-261224-1035/watch.svg)

只在新建隔离实例上运行原生 MissionWorker 与回环假端点。11 组故障及对照核账通过。发送后无持久回执保留 UNKNOWN，禁止重发。停机项目已 STOPPED，控制面为 STOPPING。有效的连续观察仅取 [host-261224-1254](../artifacts/v33/T32/host-261224-1254/observation/timeline.jsonl) 的 181 个空闲样点。两个不完整实例单列，不重入旧工作目录。本批止于 T32 等主审。未验真实模型、收费、正式盲窗、72 小时或 M17-V。T12 仍 WAIT_EXT，T41 旧冻结不移用。

## 历史接管检查点（2026-12-24 T29-FIX1，本机合成 HOST 内部通过，待主审）

[交接及命令](../artifacts/v33/AUTO-HOST32/T29-FIX1/BATCH.md) · [收据](../artifacts/v33/T29/fix1-261224-1004/result.json) · [登记独审](../artifacts/v33/T29/fix1-261224-1004/independent/REVIEW.md) · [现场独审](../artifacts/v33/T29/fix1-261224-1004/independent-host/REVIEW.md)

仅修复 [F01](../artifacts/v33/REVIEW-HOST32-T29-e0994a2/REVIEW.md)。在预留事务内核实实际 UTC 日期，再沿用完整申报窗口核对既有曝光。主审 6 例通过，独审 30 个新库，5 个新容器全部清理。禁止再消费样例或重试不确定曝光。登记覆盖修正与开发会话均为 2/2，资源诊断保守按 30/30 分钟记，已恢复达标。保留全部历史限额。仅交主审，T32 未启动。T12 仍 WAIT_EXT，正式盲窗、G6 和 R 未验。

## 历史接管检查点（2026-12-24 T29，主审退回 F01）

[交接及重放](../artifacts/v33/AUTO-HOST32/T29/BATCH.md) · [收据](../artifacts/v33/T29/host-261224-0923/result.json) · [容器记录](../artifacts/v33/T29/host-261224-0923/live02/events.jsonl) · [独审](../artifacts/v33/T29/host-261224-0923/independent3/REVIEW.md)。[X-01 主审](../artifacts/v33/REVIEW-HOST32-T12-X01-db9f36e/REVIEW.md)通过，T12 仍为 REAL / WAIT_EXT。

T29 用 MissionWorker 和不同身份的 V2 解释器实测。正常、错误输入和实例中断三组分别完成、失败、冻结。研究方仅获正常和拒绝两项的状态与结论。独立审计明细留本机。严禁复用已消费的样例或重试未知曝光。只验证合成环境，未做物理断电、正式盲测、G6 或 R。主审后再决定 T32，本会话停止。

## 历史接管检查点（2026-12-24 T12 X-01，内部通过，待主审）

[T12 交接](../artifacts/v33/AUTO-HOST32/T12-X01/BATCH.md) · [收据](../artifacts/v33/T12/x01-261224-0856/result.json) · [实机记录](../artifacts/v33/T12/x01-261224-0856/host/report.json) · [独立复核](../artifacts/v33/T12/x01-261224-0856/independent/REVIEW.md)

仅在 LAB_OFFLINE 下核验本机合成出口。两次独立实测每次均有 4 笔零费用结算、2 次取消和 2 次 UNKNOWN。重定向未跟随，停机后无新增收件。定向 19 和受影响回归 216 项通过。真实模型、数据、费用及 X-02 均未启用。整卡 REAL / WAIT_EXT，T18 保持关闭。等待主审，不自动接续 T29、T32。

T41 的工具验收保留于原版本。本次新增脚本及变更测试等使旧工程证据不适用于当前输入，未重签。保留 B12 和既往诊断上限。

## 历史接管检查点（2026-12-24 T41-FIX1，离线 DEV 内部通过，待主审）

[主审 F01](../artifacts/v33/REVIEW-8892bd3/REVIEW.md) 已按受控输入清单和内容双重核验修复。原样复现 3 通过、1 失败。开发独立副本 13 个修改和 8 个删除均拒绝，恢复后通过。最终提交验收入口见[本轮交接](../artifacts/v33/AUTO-T41/T41-FIX1/BATCH.md)、[新收据](../artifacts/v33/T41/fix1-261224-0216/result.json)及[操作手册](AUTONOMOUS-RESEARCH-RUNBOOK.md)。须使用完整干净检出及配套本地证据。

本轮实跑 81 项，复用 3,358 项，阶段合计 3,439 项。B12、历史失败和限额保留。F01 修正与开发会话已用尽，完整范围 PARTIAL。无外部访问及真实验收授权，等主审。

## 历史接管检查点（2026-12-24 T41，离线 DEV 内部通过，待主审）

基于 [T39-FIX1 主审结论](../artifacts/v33/REVIEW-848be4e/REVIEW.md) 完成 T41。按[操作手册](AUTONOMOUS-RESEARCH-RUNBOOK.md) 从同一交付版本重放。收据留在本地忽略目录，缺失或不一致时不可推断通过。核对[本次收据](../artifacts/v33/T41/dev-261224-0137/result.json)、[独审](../artifacts/v33/T41/dev-261224-0137/independent/REVIEW.md)和[提交版交接](../artifacts/v33/AUTO-T41/T41/BATCH.md)。验收脚本不修改任务状态。

离线阶段 3,409 项中本轮实跑 66 项，按用例去重复用 3,343 项。双市场只验证合成机制，完整范围 PARTIAL。真实探索和持续时长未验，增量不可评价，零研究级授予。B12、历史失败和累计诊断保留。等待本批主审，无后续任务授权。

## 历史接管检查点（2026-12-24 T39-FIX1，离线 DEV 内部通过，待主审）

按 [05d7723 主审](../artifacts/v33/REVIEW-05d7723/REVIEW.md) 修复 F01、F02。受控任务仍禁止执行，授权查询保留已核验的期货归档、证据和真实消耗。经验不可比时在读取前终止转移，首轮仍可查。只读复核 4 份本轮修复前失败库，摘要未变。

[交接](../artifacts/v33/AUTO-T41/T39-FIX1/BATCH.md) · [收据](../artifacts/v33/T39/fix1-261224-0117/result.json) · [独审](../artifacts/v33/T39/fix1-261224-0117/independent/REVIEW.md) · [诊断](../artifacts/v33/T39/fix1-261224-0117/DIAGNOSTICS.md)。阶段实跑 88 项，复用 3,295 项，另实跑主审 7 项。两项均已用 2/2 次修正和 2/2 开发会话，累计诊断 14、13 分钟。未触发真实路径，B12 保持。停止等主审，未启动 T41。

## 接管检查点（2026-12-24 T39，离线 DEV 内部通过，待主审）

基于 [T38 主审通过](../artifacts/v33/REVIEW-e7d2092/REVIEW.md) 的 e7d2092，在同一 Mission 服务按市场接通期货冻结协议、真实合成逐日账本、风险、独立复算、非盲回放、失败归档和跨轮记忆。移仓净亏改变次轮题目与信号，对照组未改题。无数据直接停止。异库同名任务不能借用账本或经验。中断前已消费的试验或回放不补发。

[复核入口](../artifacts/v33/AUTO-T41/T39/BATCH.md) · [收据](../artifacts/v33/T39/dev-261224-0033/result.json) · [内审](../artifacts/v33/T39/dev-261224-0033/independent/REVIEW.md) · [诊断](../artifacts/v33/T39/dev-261224-0033/DIAGNOSTICS.md)。本机实跑 2,636 项，另复用 732 项。原浅克隆及硬链接夹具失败保留，在沙箱外同机补验通过。中断核账和跨域归属各完成 1 次修正。T36、T38 旧根因额度保持。B12 不变。等待主审，未启动 T41。

## 接管检查点（2026-12-24 T38-FIX1，离线 DEV 通过，待主审）

已按 [dbc5541 主审](../artifacts/v33/REVIEW-dbc5541/REVIEW.md) 处理 F01–F03。M08 两表预留回读确认后才允许计算，G6 从授权窗口解析执行结果并校验完整副本，时区等价的收据使用同一权威摘要。故障解除后首次合法执行可用，已完成预留的失败和中断不重复曝光。

实跑 313 项通过，另核验复用 174 项。[复验入口](../artifacts/v33/AUTO-T41/T38-FIX1/BATCH.md) · [独立内审](../artifacts/v33/T38/fix1-261224-0015/independent/REVIEW.md) · [收据](../artifacts/v33/T38/fix1-261224-0015/result.json)。仅合成临时测试库，正式 R 为空。B12 保留，T38 开发会话及签发修正额度均已满。停止等待主审，未启动后续任务。

## 最新接管检查点（2026-12-24 T38，离线 DEV 通过，待主审）

基于 [T36 主审通过版本](../artifacts/v33/REVIEW-ecd5ff8/REVIEW.md) 扩展独立期货复核、回放及准入测试库。使用 `SyntheticRAdmissionAuthority.provision_futures` 配置本机临时库和分角色权限，`SyntheticAdmissionPipeline.open_futures` 重开同一冻结研究。先独立复核，再回放、校验门槛和单次曝光。重新核验逐关依据与审计否决。非盲项目只得到 INCONCLUSIVE 或 REJECT，完整合成链也无正式 R。

[本轮交接与复验命令](../artifacts/v33/AUTO-T41/T38/BATCH.md) · [本地收据](../artifacts/v33/T38/dev-261223-2344/result.json) · [独立内审](../artifacts/v33/T38/dev-261223-2344/independent/REVIEW.md)。定向 21 项、受影响回归 446 项全部通过，未复用历史用例。B12 和历史诊断限额保持。未验证生产隔离、正式盲窗或真实市场。停等主审，T39 需另行派发。

## 最新接管检查点（2026-12-23 T36-FIX1，离线 DEV 通过，待主审）

已处理 [d8a4ba1 主审](../artifacts/v33/REVIEW-d8a4ba1/REVIEW.md) 的 F01、F02。共享账本在写入事务内调用校验，期货分支核对冻结候选、完整阶段、排名、阶段窗口和序列化结果。新协议冻结各折报价摘要，原无该依据的期货记录仍可读取，不回填、不续写。股票回放未改。

[本轮收据](../artifacts/v33/T36/fix1-261223-2325/result.json)实跑 176 项通过，另复用 36 项。[独审](../artifacts/v33/T36/fix1-261223-2325/independent/REVIEW.md)含三候选平局和合法执行失败。诊断累计 12/30 分钟、差异修正及开发会话各 2/2。若同根因复发应停报。仅本地合成 DEV，等待主审。最终提交及重放命令见[返修交接](../artifacts/v33/AUTO-T41/T36-FIX1/BATCH.md)。

## 最新接管检查点（2026-12-23 T36，合成期货离线 DEV 通过，待主审）

从 `develop@5a7111a` 开始。本次入口为 [futures_experiment.py](../poc/backtest/futures_experiment.py) 的 `register_futures` 和 `evaluate_futures`。先在专用临时库登记合成面板及试验计划，执行时同库重验。双向策略以一手为上限，隔离合约历史，夜盘按明示日历归属，计价与费用统一使用整数分。外层失败保留曝光。单窗 `run_futures_window` 只用于机制核对。原单合约与股票入口保留。

[收据与失败记录](../artifacts/v33/T36/dev-261223-2250/result.json)覆盖 614 个去重用例，全部为本轮实跑。[独审](../artifacts/v33/T36/dev-261223-2250/independent/REVIEW.md)核对异规格合约的手算、市场隔离和试验边界。旧策略运行文件格式差异无新增。B12、历史诊断及真实路径限制保留，未授资格。下一步由主会话复核 T36。后续任务须另行派发。最终版本、入口与诊断见[交接](../artifacts/v33/AUTO-T41/T36/BATCH.md)。

## 最新接管检查点（2026-12-23 T34-FIX1，离线 DEV 通过，待主审）

T34-FIX1 只处理主审 `89e0d93` 退回的两个显示问题。到期后即使窗口仍有排队记录，当前卡点也显示批准已过期。重连和手动刷新时重新核验独立档案，区分缺失、失败和有效档案，迟到的旧响应不得覆盖新结果。后台安全门、时钟、租约、预算和停止回执均未修改。

[本轮收据](../artifacts/v33/T34/fix1-261223-2215/result.json)记录主审原脚本从两项失败转为全部通过。新构建通过，真实回环浏览器 6 项、原浏览器回归 48 项、独审只读差异用例 1 项、Python 受影响回归 32 项通过。按分级授权核对并复用 `89e0d93` 离线单元阶段其余 3,225 项，跨四项 253 项中本轮重跑 22 项，复用 231 项。仅限本机合成股票 MOCK。未推送，保留原有格式和冷启动风险。最终版本、诊断和主审入口见[返修交接](../artifacts/v33/AUTO-T34/T34-FIX1/BATCH.md)。

## 最新接管检查点（2026-12-23 T34，离线 DEV 通过，待主审）

T33-FIX2 已获[主审通过](../artifacts/v33/REVIEW-0aef649/REVIEW.md)。T34 从 develop `0aef649` 接入本机最小控制台，复用单一公共群聊。命令行、页面和 API 读取同一任务，独立进程结算，独立控制服务核对权限、版本、模式和停止回执。指导方向限登记范围，审批限单窗，失效、缺行情和拒绝均保留真实状态。T26 对照单列。合成股票 alpha 关页后完成两轮，10 次 MOCK 均结算，费用 0，未授权真实研究、部署或正式资格。

[收据](../artifacts/v33/T34/dev-261223-2109/result.json)记录定向 7 项、受影响回归 407 项（含定向）、独审 9 项、构建与浏览器 3 项联测及 48 项原回归通过。沙箱 Edge 启动和夹具失败保留，[诊断](../artifacts/v33/T34/dev-261223-2109/DIAGNOSTICS.md)含历史限额与格式基线。最终 SHA、阶段全量和复核入口见[批次交接](../artifacts/v33/AUTO-T34/T34/BATCH.md)。仅本机离线 DEV，待主审，未推送。本批到此停止。

## 最新接管检查点（2026-12-23 T33-FIX2，离线 DEV 通过，待主审）

T33-FIX2 只处理 a97d28a 主审退回的 F02。影子实验、裁定、发布和活动推荐在接纳结果前复查执行时间与来源。等时允许，回拨拒绝，成功及已确认到期原子保存最新时间，普通失败或漏写整笔回滚。新增 6 项主审原例从 3 过 3 败转绿，合并原 5 项共 11 项通过。定向 51 项含新回归 16 项、旧日志 5 项、受影响回归 349 项、独立内审 24 项均通过。F02 已用完两次修复额度。仅本机离线合成股票 DEV，无真实增益资格，未推送，未进入 T34。待主审。

[任务收据](../artifacts/v33/T33/fix2-261223-2037/result.json) · [交接与复验](../artifacts/v33/AUTO-T34/T33-FIX2/BATCH.md)

## 最新接管检查点（2026-12-23 T33-FIX1，离线 DEV 通过，待主审）

T33-FIX1 只处理 8274b6e 主审退回的 F01、F02。后续包同时记录本次记忆和实际比较前版。前版失效后，即使直接记忆仍有效，也不能启动影子试验或继续裁定与发布。回滚后独立经验仍可重提。冻结提案首次发现直接或上游过期时，拒绝建包并持久保留失效、依赖阻断及执行时钟。传播故障整笔回滚。原探针由 3 过 2 败转为 5 过，定向 35 项含新增 14 项、旧日志 5 项、调度撤销 3 项、受影响回归 349 项、独立内审 12 项均通过。仅离线合成股票 DEV，未证明真实增益或推广。待主审，未推送，未启动 T34。

[任务收据](../artifacts/v33/T33/fix1-261223-2010/result.json) · [交接与复验](../artifacts/v33/AUTO-T34/T33-FIX1/BATCH.md)

## 最新接管检查点（2026-12-23 T33，离线 DEV 通过，待主审）

T33 接入现有 T20 评审记忆、T24 否决、T27 冻结对照与 T31 工作进程样例。仅在隔离合成库切换两种预置提案排序方法。逐笔核验影子试验与独立裁定，来源失效使待处理包进入复查、已发布包停用。相同输入下回滚后恢复旧提案。T30 证据撤销联验通过。既有合成样例三个区块中仅一个差异非零，不能证明真实增益，禁止推广。定向 21 项、旧日志 5 项、配对对照 3 项、受影响回归 349 项（含两项追加故障测试）、独审 9 项均通过。未进行真实调用、盲测或正式升级。待主审，未推送，未启动 T34。

[任务收据](../artifacts/v33/T33/dev-261223-1932/result.json) · [交接与复验](../artifacts/v33/AUTO-T34/T33/BATCH.md)

## 最新接管检查点（2026-12-23 T31-FIX2，离线 DEV 通过，待主审）

T31-FIX2 仅返修 F03。未派发任务显式恢复后保留等待重新领取的阶段，核对原事件和任务修订。正常释放或租约到期后仍先暂停，再次显式恢复不消耗尝试。缺损的任务关联无法借去重再次执行。主审新增 4 项由 2 败 2 过转为全过，连同先前 12 项共 16 项均通过。新增正式测试 14 项、独审 21 项、受影响回归 397 项通过，覆盖有重叠。仅本机合成股票 LAB_OFFLINE、SQLite、零费用 MOCK。旧空阶段继续阻断，未迁移历史记录。F03 保守计两次修复，已无追加额度。保留 M02 冷启动风险。未推送，停止等主审。

[任务收据](../artifacts/v33/T31/fix2-261223-1906/result.json) · [交接与复验](../artifacts/v33/AUTO-T34/T31-FIX2/BATCH.md)

## 最新接管检查点（2026-12-23 T31-FIX1，离线 DEV 通过，待主审）

T31-FIX1 仅修复 F01、F02。共享会话在写事务内按完整持久项目清单核对领取、释放与恢复。未派发工作仍受两次执行上限约束，已落档工作经显式恢复和原核验后仅确认一次，不再消耗或重置尝试次数。主审原样 12 项由 7 过 5 失败转为全过，新增正式测试 12 项、独审 9 项、受影响回归 383 项通过。仅本机合成股票 LAB_OFFLINE、SQLite 和零费用 MOCK。保留旧 M02 冷启动风险与诊断累计。停止等待主审，未推送。

[任务收据](../artifacts/v33/T31/fix1-261223-1811/result.json) · [交接与复验](../artifacts/v33/AUTO-T34/T31-FIX1/BATCH.md)

## 最新接管检查点（2026-12-23 离线 DEV T31，待主审）

持久调度、唤醒与受控恢复。仅本机 LAB_OFFLINE 合成股票、隔离 SQLite 与 MOCK。登记时冻结授权与窗口，事件按版本顺序消费。虚拟七天研究任务和请求零增量，同一 Mission 随后完成 4 轮，36 个研究任务、20 次 MOCK、费用 0。跨进程重开先暂停，只有显式恢复且账实一致才可继续。双项目轮流获得执行机会，达到各自预算后停止。最终调度 23 项、原生 6 项、进程 4 项，受影响回归及独立内审见收据。保留控制测试缓存目录首跑失败、M02 历史冷启动风险和 4 个旧格式差异。未验长期实机、真实模型或资产资格。已停等 T31 主审，不启动其他任务。

[任务收据](../artifacts/v33/T31/dev-261223-1715/result.json) · [批次状态及复验命令](../artifacts/v33/AUTO-T34/T31/BATCH.md)

## 最新接管检查点（2026-12-23 离线 DEV T30 FIX1，待主审）

F01 关联记忆失效事务。在 b893c5e 上复现主审 10 项中的 4 项失败。共用传播路径在提交前核对每条应失效记忆及其事件，异常整笔回滚。已失效项、历史截止和 outbox 保持原语义。修复后主审原件 10 项、定向 88 项、31 文件回归 420 项（含定向）、独立内审 16 项全部通过。静默漏写累计两次修复，额度已用尽。限合成股票，无正式资格。待 T30 主审，未启动其他任务。

[任务收据](../artifacts/v33/T30/fix1-261223-1657/result.json) · [批次状态及复验命令](../artifacts/v33/AUTO-T34/T30-FIX1/BATCH.md)

## 最新接管检查点（2026-12-23 离线 DEV T30，待主审）

股票证据裁定与失效传播。封存协议、分区、版本和时效逐门核对。隔离测试库原子记录独立 R 与资产绑定，证据过期、撤销和审计否决阻止复用并传播到关联记忆。沿用 T26 合成股票闭环，无 G6 的档案仍为候选。定向 72 项、42 文件回归 541 项（含定向）、独立复验 12＋6 组通过。失败档、候选档、完整测试档已重开核对。零正式资格，未执行盲测、真实调用或推送。等待主会话主审，未启动其他任务。

[任务收据](../artifacts/v33/T30/dev-261223-1611/result.json) · [批次状态及复验命令](../artifacts/v33/AUTO-T34/T30/BATCH.md)

## 最新接管检查点（2026-12-23 W03 T27 FIX1，待主审）

F04 账实核验与 F05 封存信号。训练、验证和外层逐日核对三个账户。错账保留耗费并中止，统计和经验仅使用与同步封存及账本一致的结果。新增 15、原定向 10、主审 8、受影响回归 170 项通过，独审另核 591 份账户和 12 组故障。三块合成主样 C−B 为 −1/6000、D−C 为 −1/750，无真实增益结论。最终联验见批次交接，停等主审。

[任务收据](../artifacts/v33/T27/fix1-261223-1454/result.json) · [批次状态及复验命令](../artifacts/v33/W03/T26-T27-FIX1/BATCH.md)

## 最新接管检查点（2026-12-23 W03 T26，待主审）

F02 评价归属和 F03 任务暂停。按原试验和账本核对评价，领取、逐日和发布在同一授权锁内校验，过期回滚。新增 6、原定向 9、主审 7、受影响回归 150 项通过，独立复核 15 个场景。费用两轮净 −4、+16，否决阻断回放，G6 未运行。全局停止旧根因未复发。T27 待返修。

[任务收据](../artifacts/v33/T26/fix1-261223-1454/result.json) · [批次状态及复验命令](../artifacts/v33/W03/T26-T27-FIX1/BATCH.md)

## 最新接管检查点（2026-12-23 W03 T24，待主审）

F01 共享拒绝原因兼容性。已有审计否决的非盲提交同时报告否决及不能通过的原因，保持判定顺序和账本内容。主审与新增定向 4 项、原回归 62 项通过，独立复核 10 个拒绝场景。仅合成股票 DEV，T26、T27 待返修。

[任务收据](../artifacts/v33/T24/fix1-261223-1454/result.json) · [批次状态及复验命令](../artifacts/v33/W03/T26-T27-FIX1/BATCH.md)

## 最新接管检查点（2026-12-23 W03 T27，待主审）

四组预注册研究对照。T26 本地提交 e5bdb5e。T27 固定四组可见信息、成本、切分和上限，按 T21 登记计算，先封存四组选择再逐块评分。费用、失败与缺失保留原分母。首块无经验，后两块 D 按已完成结果实际换规则。种子 2707 的三块合成数据，主比较 C−B 为 −1/6000，D−C 为 −1/750，均按初始权益计。相同工件逐笔一致，六组差为零。额外注入的异常对照冻结结论。

定向 10、提案与统计 75、受影响回归 329 项通过。独立复核核对 48 份协议和 198 次计算。仅 SYNTHETIC_PIPELINE_ONLY，无显著性、真实增益或资产资格结论。本地单项提交后的同一 HEAD 联测和阶段全量见批次交接。自动授权止于此，停等主审。

[任务收据](../artifacts/v33/T27/dev-261223-1327/result.json) · [批次状态及复验命令](../artifacts/v33/W03/T26-T27/BATCH.md)

## 最新接管检查点（2026-12-23 W03 T26，待主审）

股票非盲研究闭环。基线 fd546a2 的 T24、T25 已获主审通过。T07 新增 run_stock 与 stock_report 和三组离线 CLI。评价、A07、独立非盲核算、逐日回放和 A09 共同绑定同一候选，原档保持不变。候选净 +16，缺 G6 不准入。费用侵蚀净 −4 触发新窗口换方法。审计否决阻断回放并使旧资产、记忆及两项待办失效。

定向 9 项、候选及 CLI 16 项通过。旧回归 894 项通过，另 1 项硬链接用例在授权的 Windows 隔离环境复验通过。独立复核核对 48 个图节点和 16 个任务均终态。STOP 同根因按两次记录，到限不再重试。仅 LAB_OFFLINE 合成股票和 MOCK，未做真实盲测、准入或远端 CI。自动批次下一项为 T27，完成后等待主审。

[任务收据](../artifacts/v33/T26/dev-261223-1327/result.json) · [批次状态及复验命令](../artifacts/v33/W03/T26-T27/BATCH.md)

## 最新接管检查点（2026-12-23 W03 T25 返修，待主审）

T24 已通过专项主审，基线 `b0952c9568e222d9a47fb6faf8331fa82c97c231`。本次只改 T25。F05 先阻断越限成交，独立复核发现成交运行标识与挂单脱离后再次修正。F06 从已落账的交易重建逐日批次，回滚错误写入，拒绝恢复和发布错误历史。离线定向、受影响回归、交界及原主审反例均已通过。F05 两次修复机会已用尽，若同一根因再现按 §3 停止并报告。

[交接与最终 SHA 联验](../artifacts/v33/W03/T25-FIX1/BATCH.md) · [测试收据](../artifacts/v33/T25/fx1-261223-1249/result.json) · [独立复核](../artifacts/v33/T25/fx1-261223-1249/audit/REVIEW.md)。等待主审明确放行 T26，未启动下一项。未推送。

## 最新接管检查点（2026-12-23 W03 T24 专项 DEV 通过）

负责人授权专项续修后，主会话在队列端核对实时撤销记录，并在单独恢复研究库后重新同步缺失的否决。旧分库先启动队列或先启动审计库，重绑前回调均由 1 次降至 0 次。回填失败不授予执行权限，重绑后保留历史记录，阻断被否决的任务，无关任务可继续。专项两版共覆盖 108 项定向测试和 197 项回归。最终版复测受影响的 48 项定向、146 项回归、9 项主审探针及 3 组旧库对照，独立复核 8 组通过。仅离线合成股票 DEV。 由可信宿主用原有研究库绑定恢复撤销记录。禁止根据审计内容猜测或打开其他库。T25 仍为 RECHECK，下一项按主审 F05、F06 返修。两项联审通过前不启动 T26。未推送。

[收据](../artifacts/v33/T24/special-261223-1227/result.json) · [交接](../artifacts/v33/T24/special-261223-1227/HANDOFF.md) · [独立复核](../artifacts/v33/T24/special-261223-1227/independent2/REVIEW.md)

## 历史检查点（2026-12-23 W03 T24–T25 FIX1 · T24 BLOCKED）

基线 develop bdde78ce94314374e65e62d6a69677543761c043。候选 H 工作树未提交，禁止当作验收完成。旧版审计库与研究库分离时，显式重绑前已否决来源的已领取任务仍能从 CLAIMED 进入 DONE，回调 1 次。仅开队列或先开审计库均可复现。重绑对照为 BLOCKED，回调 0 次。 按 V3.3 §3 和本批 RUNBOOK，F01 已完成两次有差异的修复，达到上限。暂停于 T24，未提交。T25 保留 RECHECK，未启动返修，T26 未启动。 需主审裁定存量分库的升级与启动顺序，明确新处理条件和继续授权。复验需在重绑前阻断旧来源的领取、执行和回调，重绑后保留无关任务及历史记录。下一可选项仍为 T24 F01。

[阻塞收据](artifacts\v33\T24\fx1-261223-1123/result.json) · [独立复核](artifacts\v33\T24\fx1-261223-1123/audit/REVIEW.md) · [本批交接](artifacts\v33\W03\T24-T25-FIX1/BATCH.md)

## 历史检查点（2026-12-23 W03 T25 DEV）

T25 逐事件回放及停机恢复 接入独立股票回放时钟、受控意图和事务恢复。定向 55、受影响回归 681 项通过，内部独立复核通过。仅合成股票 DEV，待主审。 T24、T25 按同一 HEAD 复验后交主审。 本批不启动 T26，不推送。

[交接及重放](../artifacts/v33/T25/dev-261223-1020/HANDOFF.md) · [批次记录](../artifacts/v33/W03/T24-T25/BATCH.md)。本机忽略目录留证，缺少工件时不可独立核验。

## 历史检查点（2026-12-23 W03 T24 DEV）

T24 共同错误与否决穿透 独立复算冻结股票试验并传播审计否决。定向 54、受影响回归 598 项通过，内部独立复核通过。仅合成股票 DEV，待主审。 按批次授权继续 T25 独立时钟与账户恢复。 本批不启动 T26，不推送。

[交接及重放](../artifacts/v33/T24/dev-261223-1020/HANDOFF.md) · [批次记录](../artifacts/v33/W03/T24-T25/BATCH.md)。本机忽略目录留证，缺少工件时不可独立核验。

## 历史检查点（2026-12-23 W03 T23 FIX1）

T23 F02 联测、F03–F05 阻断失效派发并核对图预算、实时族额度和失败归档。定向 117、受影响回归 968 项通过，内部独立复核通过。仅合成股票 DEV，待主审。 本批交主审前以统一 HEAD 做阶段复验。 本批不启动 T24，不推送。

[交接及重放](../artifacts/v33/T23/fx1-261223-0843/HANDOFF.md) · [批次记录](../artifacts/v33/W03/T20-T23-FIX1/BATCH.md)。本机忽略目录留证，缺少工件时不可独立核验。

## 历史检查点（2026-12-23 W03 T22 FIX1）

T22 F02 冻结外层评分时的族计数并校验预留顺序。定向 72、受影响回归 178 项通过，内部独立复核通过。仅合成股票 DEV，待主审。 T23 复核 F02 交界，修复中断、归档和干跑预算。 本批不启动 T24，不推送。

[交接及重放](../artifacts/v33/T22/fx1-261223-0843/HANDOFF.md) · [批次记录](../artifacts/v33/W03/T20-T23-FIX1/BATCH.md)。本机忽略目录留证，缺少工件时不可独立核验。

## 历史检查点（2026-12-23 W03 T21 FIX1）

T21 F01 按上海股票收盘会期冻结和核对所有用途区间。定向 64、受影响回归 180 项通过，内部独立复核通过。仅合成股票 DEV，待主审。 T22 冻结评价时的试验族计数并保持实时额度核验。 本批不启动 T24，不推送。

[交接及重放](../artifacts/v33/T21/fx1-261223-0843/HANDOFF.md) · [批次记录](../artifacts/v33/W03/T20-T23-FIX1/BATCH.md)。本机忽略目录留证，缺少工件时不可独立核验。

## 历史检查点（2026-12-23 W03 T20 FIX1）

T20 F06、F07 同步过期依赖与归档拒绝原因。定向 60、受影响回归 234 项通过，内部独立复核通过。仅合成股票 DEV，待主审。 T21 修复保留会期跨时区重入。 本批不启动 T24，不推送。

[交接及重放](../artifacts/v33/T20/fx1-261223-0843/HANDOFF.md) · [批次记录](../artifacts/v33/W03/T20-T23-FIX1/BATCH.md)。本机忽略目录留证，缺少工件时不可独立核验。

## 历史检查点（2026-12-23 W03 T20）

恢复仪表盘对已审核共享记忆的只读访问，基线 748e8b0。本地 DEV 及内部独立复核通过，28 项定向、134 项受影响回归通过。重点复核共享边界、撤销时点与订阅更新。 T23 依赖复验通过，保留原收据。批次阶段回归与最终状态见 BATCH.md，止于本批待主审，T24 未启动。

[交接与提交](../artifacts/v33/T20/t20fix-261223-0129/HANDOFF.md) · [收据](../artifacts/v33/T20/t20fix-261223-0129/result.json) · [批次记录](../artifacts/v33/W03/T20-T23/BATCH.md)。仅 LAB_OFFLINE，未覆盖正式审计或 REAL。本地证据未随 Git 分发，缺失时标记不可独立核验。

## 历史检查点（2026-12-23 W03 T23）

十角色受限运行图与失败归档，基线 4702c7b。本地 DEV 及内部独立复核通过，81 项定向、1074 项受影响回归通过。重点看紧停、旧派发、记忆撤销、A09 最后调用失败、同族额度与契约夹具边界。 本批止于 T23。阶段回归后统一交主审，T24 未启动。

[交接与提交](../artifacts/v33/T23/t23-261223-0101/HANDOFF.md) · [收据](../artifacts/v33/T23/t23-261223-0101/result.json) · [批次记录](../artifacts/v33/W03/T20-T23/BATCH.md)。仅 LAB_OFFLINE，未覆盖正式审计或 REAL。本地证据未随 Git 分发，缺失时标记不可独立核验。

## 历史检查点（2026-12-23 W03 T22）

八维股票评价、压力实算与硬风险停止，基线 0e45e17。本地 DEV 及内部独立复核通过，66 项定向、444 项受影响回归通过。重点复核 20% 的逐窗边界、原始压力账本、限额后的零新增及交易制度缺失。 按夜间授权继续 T23，T22 等待统一主审。

[交接与提交](../artifacts/v33/T22/t22-261223-0053/HANDOFF.md) · [收据](../artifacts/v33/T22/t22-261223-0053/result.json) · [批次记录](../artifacts/v33/W03/T20-T23/BATCH.md)。仅 LAB_OFFLINE，未覆盖正式审计或 REAL。本地证据未随 Git 分发，缺失时标记不可独立核验。

## 历史检查点（2026-12-23 W03 T21）

跨轮试验账本与外层单次评分，基线 da419df。本地 DEV 及内部独立复核通过，53 项定向、89 项受影响回归通过。重点核对选参翻转、保留时段跨 Mission、失败后消费与跨库失配。 按夜间授权继续 T22，T21 等待统一主审。

[交接与提交](../artifacts/v33/T21/t21-261223-0042/HANDOFF.md) · [收据](../artifacts/v33/T21/t21-261223-0042/result.json) · [批次记录](../artifacts/v33/W03/T20-T23/BATCH.md)。仅 LAB_OFFLINE，未覆盖正式审计或 REAL。本地证据未随 Git 分发，缺失时标记不可独立核验。

## 历史检查点（2026-12-23 W03 T20）

研究记忆、权限与多代失效，基线 262f8b1。本地 DEV 及内部独立复核通过，52 项定向、582 项受影响回归通过。重点核对直接父档纠错、已领取任务失效与 A00 决策依据。 按夜间授权继续 T21，T20 等待统一主审。

[交接与提交](../artifacts/v33/T20/t20-261223-0022/HANDOFF.md) · [收据](../artifacts/v33/T20/t20-261223-0022/result.json) · [批次记录](../artifacts/v33/W03/T20-T23/BATCH.md)。仅 LAB_OFFLINE，未覆盖正式审计或 REAL。本地证据未随 Git 分发，缺失时标记不可独立核验。

## 历史检查点（2026-12-23 W03 T19 第二次专项修复）

基线 `develop@b9a34e2`。[主审](../artifacts/v33/REVIEW-b9a34e2/REVIEW.md)保留 T19-02 至 T19-05 关闭。本轮仅修复 T19-01A、01B、01C，DEV 本地通过，等待主审复验。[交接与提交 SHA](../artifacts/v33/T19/fix2-20261222-233626/HANDOFF.md) · [收据](../artifacts/v33/T19/fix2-20261222-233626/result.json) · [内部复核](../artifacts/v33/T19/fix2-20261222-233626/audit/REVIEW.md)

1. 在项目根用 p311 运行 `python tools/aqs_v33/check_plan.py --receipts --task T19`，再按交接核对提交与独立复核清单。证据在本地忽略目录，缺失时须标注不可独立核验。
2. [对账与回放](../artifacts/v33/T19/fix2-20261222-233626/validate.log)验证未知发送保留预留、只读查账及故障停止。[独立核账](../artifacts/v33/T19/fix2-20261222-233626/final-db.log)覆盖 11 个合成库。冻结 v7 与实时对账分开展示，旧档不补造缺失用量。
3. 137 项定向及 582 项回归通过。3 份存量文件整文件格式检查未过。仅限合成股票，未做进程崩溃、真实调用、正式审计、全库或远端 CI。下一步仅为 T19 主审复验，禁止自动进入 T20、REAL 或推送。

## 历史检查点（2026-12-22 W03 T19 第一次专项修复）

**T19-01 至 T19-05 本地 DEV 与内部复核通过，停在 T19 等待主审。** 基线 `develop 02ed922`。[主审问题单](../artifacts/v33/REVIEW-02ed922/REVIEW.md) · [本地交接与最终提交号](../artifacts/v33/T19/fix1-20261222-225736/HANDOFF.md) · [验收收据](../artifacts/v33/T19/fix1-20261222-225736/result.json) · [初审](../artifacts/v33/T19/fix1-20261222-225736/audit/REVIEW.md) · [增量复核](../artifacts/v33/T19/fix1-20261222-225736/audit/FINAL.md)

1. 在项目根使用 p311 运行 `python tools/aqs_v33/check_plan.py --receipts --task T19`。本地忽略目录中的证据未随 Git 分发，缺原件时须标注不可独立核验。检查器的下一项建议不等于授权。
2. 核对 [原样探针与旧档重放](../artifacts/v33/T19/fix1-20261222-225736/confirmed/validate.log)和[独立源码清单](../artifacts/v33/T19/fix1-20261222-225736/audit/crosscheck-231738196740.json)。99 项定向、978 项受影响回归通过，另复查其中 111 项。整文件格式检查仍有 4 份基线文件未通过。
3. 探索轮 v6 使用独立传输证据及实际持有上限。v5 可回放，缺失的传输事实标为未知。旧训练记录保留在原域，未推断持有约束。跨标的来源不参与行为匹配，训练收据失败不进行样本外计算，缺原语仅提出申请。
4. 仅限合成股票 DEV，实际外发与费用均为 0。未执行 REAL、正式审计、盲测、全库或远端 CI。T20、远端推送、合并均需另行授权。

## 历史检查点（2026-12-22 W03 T19 初版，后续主审 RECHECK）

**T19 本地 DEV 通过，等待主审查会话复核。** 本轮基线为 `develop` 的 `c89aa6f`。可从[交接报告](../artifacts/v33/T19/t19-20261222-220643/HANDOFF.md)、[证据收据](../artifacts/v33/T19/t19-20261222-220643/result.json)与[内部复核](../artifacts/v33/T19/t19-20261222-220643/audit/REVIEW.md)进入。提交号见本地报告。T20 未授权，禁止自动启动。T12/T18 REAL、远端推送及合并仍须另行授权。

- AUTONOMOUS_V2 由宿主开启探索或在授权池超过提名限制时自动启用。CLI 使用 `--explore`。v5 记录扫描、选择、同窗训练行为、消耗和来源。旧路径与旧档保留。
- 61 项新测试通过。受影响回归 1,023 项通过，含 Windows 原始硬链接用例的本机补跑。131 项重验与该集合重叠。内部独立复核在最终源码上只读回放 36 份原始归档并拒绝 6 份错误副本。
- 两条合成训练路径均亏损。仅确认可执行、可证伪与可对账。AI 增量、真实表现、正式审计、盲测、持续运行和研究级资格均未验证。本地证据目录不随 Git 传送。

## 历史检查点（2026-12-22 W02 第四次专项修复）

**T17 本地 DEV 已通过主审，当前停在 W02。** [验收收据](../artifacts/v33/T17/W02FIX6/result.json) · [主审报告](../artifacts/v33/REVIEW-6bdd9a4/REVIEW.md) · [开发交接原件](../artifacts/v33/W02FIX6/HANDOFF.md)

1. 本地 `develop` 已快进集成 `codex/w02fix6` 的业务提交 `6bdd9a4ad225f0151bad2395d8a651027d96cc15`，直接父提交为 `495b3cb`。第三次专项主审通过 F07，本次关闭 F08。开发交接中待复验的 Windows 用例和待集成事项已完成。未推送。
2. [7 个原反例与 6 组双轮复验](../artifacts/v33/T17/W02FIX6/receipts.json)覆盖 A05 失败摘要、A02/A04 拒绝响应和预算分支。历史归档已丢失的原始字节或用量无法追补。原始全量 2287 通过、4 失败。4 项 Windows 测试在同一提交的本机环境全部通过，见[分批对账](../artifacts/v33/T17/W02FIX6/batches.json)。9 个基线文件仍待格式整理。
3. 在项目根以 p311 运行 `python tools/aqs_v33/check_plan.py --receipts` 核对排程和本地工件。证据保存在 Git 忽略目录，其他工作树缺失原件时需注明无法独立核验。W01、W02 共 16 项本地通过，其中 DEV 15 项、HOST 1 项。W03 首项 T19 等待项目负责人授权。T12/T18 REAL 须另行授权，未开展正式盲测或审计。

## 历史接管检查点（2026-12-22 W02 第三次专项修复）

**第三次专项主审通过 F07，F08 转入第四次专项。** [第二次专项主审](../artifacts/v33/REVIEW-79835ff/REVIEW.md) 对 `79835ff43fc0775e420ad7bbb787d9d161c6bf83` 给出 RECHECK。本次业务提交 `495b3cb4347baad23447c3fdea1331e49ced7d88`，仅修 F07、F08 和直接关联问题。T13、T17 当时使用 `W02FIX5-20261222-193713` 的本地 DEV 收据。W03 继续暂停，未启动 T19，T12/T18 REAL 未执行。

1. 从[本次交接](../artifacts/v33/W02FIX5/20261222-193713/HANDOFF.md)和[独立复核](../artifacts/v33/W02FIX5/20261222-193713/release/independent/REVIEW.md)进入。[全量 JUnit](../artifacts/v33/W02FIX5/20261222-193713/release/integration/full.xml) 共 2229 项通过。[命令与摘要](../artifacts/v33/W02FIX5/20261222-193713/release/verification.json)保留红测、重测与限制。旧证据保持只读。
2. 核对[同题两次执行及 SQLite](../artifacts/v33/W02FIX5/20261222-193713/release/integration/business.log)。完整训练摘要相同则 A02 停止，摘要不同才带前次执行引用和原因复验。去重停止记录无阶段，单包的外部来源另需对账。旧 v3 不补造归属，历史串档 beta 保持拒绝。
3. 复核有效修订后缺 OOS、无效修订、主动停止、主机拒绝和预算中止。用 [主审原脚本副本](../artifacts/v33/W02FIX5/20261222-193713/release/review/verify.py) 和 [70 项专项 JUnit](../artifacts/v33/W02FIX5/20261222-193713/release/integration/targeted.xml) 核对必要及禁止证据，检查失败回执、父工件和快照。
4. 仅 LAB_OFFLINE 合成 STOCK、隔离 SQLite、MOCK 和受控 TEST_TRANSPORT。未运行真实模型、实盘、盲测、正式审计或研究级验收。九个既有格式问题保留。无 push、PR 或 main 合并。

## 历史接管检查点（2026-12-22 W02 第二次专项修复，后续主审 RECHECK）

**停在 W02，等待主审查。** 本地开发基线 `67bc6f7314242957b3e9f095fb3c5f9783bc6f8e`，业务代码 `3ef153eb7a03a7b0db6c7f1f7c647d48c82eab38`。本次覆盖 T13 选题、T14 单位契约、T15 冻结与风控、T17 双轮与回放。T16 只跑离线护栏，原 HOST 证据不变。未推送、未合并 main，未运行 T12/T18 REAL 或启动 T19。

1. 先核对 [独立复核](../artifacts/v33/W02FIX4/E/review-3ef153eb.md) 和 [最终全量 JUnit](../artifacts/v33/W02FIX4/integration/full-release.xml)。最终独立复核覆盖 10 个探针和 5 项入口测试，额外 140 个变异全部拒绝，全量 2159 通过。Ruff check 通过，额外格式预检有 9 个基线文件待处理。测试阶段及早期失败均保留在 [验证明细](../artifacts/v33/W02FIX4/integration/verification.json)。
2. 对照 [双轮轨迹](../artifacts/v33/W02FIX4/integration/actual-release/trace.json) 同目录的 r1.json、r2.json。进入 A05 的标的是第 3 个候选 000003。对照同一批训练数据上第 3 个时点的退出信号及受限目标，再查第 4 个时点的实际持仓。收益率来自不同窗口。用 `replay_frozen_round(second, parent=first)` 核对跨轮关系，单独回放第二轮不证明父档真伪，外部摘要另行比对。
3. 复核整手抹平微小变更时的 INEFFECTIVE_REVISION、未授权特征在训练前拒绝、未回测时只允许实际完成的阶段、零成交原因及旧档限制。实际命令与环境见 [开发进度](../DEVELOPMENT_PROGRESS.md) 和 [专项交接](../artifacts/v33/W02FIX4/integration/HANDOFF.md)。收据仅本地存放，缺失时不可宣称已独立核验。
4. 本地机制通过。无真实订单、真实模型、生产、盲测、正式审计、真实双轮、研究级资格或有效市场结论。计划检查器的就绪提示不授予开发权限。

## 历史接管检查点（2026-12-22 W02 专项修复复核闭环 PASS）

本地 develop 代码已合入到 `e083245e0bc321ed127299b480f8ceecb68d7636`（W02 专项修复 T15/T16/T17；本记录文档另提交）；未 push。用户暂停 W03 后授权专项修复：T15 仓位超限减持、封存/OOS 重验冻结假设与搜索范围、OOS 输入冻结与先认领试验/失败登记、持有期最严格上限、`claim_start` 防在途重复（`48b23a8`、`cdda328`；T15 定向 19）；T16 共同交易日不足拒绝反例并保留原 HOST 证据（`f2fed55`；定向 9、整文件 17，B05 仍 OPEN）；T17 一键临时环境 CLI/workspace、实际回测亏损 `BACKTEST_LOSS` 驱动第二轮、仅改反馈原因反事实、mission binding 持久化 pipeline、冻结回放传 `hypothesis`/`scope`、archive schema v2 与 pre-feedback/`59d2ce1` 形状 legacy 兼容（`77a692c`、`17414d5`、`59d2ce1`、`636f160`、`e083245`；T17 定向 26）。最终受影响 5 文件 85 passed/73.42s，完整 `tests/unit` **2026 passed/468.88s**（p311/3.11.17，[日志](../artifacts/v33/W02FIX3/integration/full-unit.log) 与 XML），Ruff check 通过（未做批量 format）。独立只读复核 `review-t13-t16` 最终 **PASS，无 BLOCKER/MAJOR**；3 项 MINOR/兼容边界已记录：无 evaluation 的失败轮仍校验角色输出且无归档输出的已结算 A02 旧档案不支持回放、scope 持有期 E2E 为 monkeypatch 防御性回归、无 evaluation+非 None feedback 拒绝仅有探针验证。证据见 `artifacts/v33/W02FIX{,2,3}/`；仅合成/授权只读数据、MOCK/TEST_TRANSPORT，零真实付费模型/实盘/外发/下载；T12/T18 未启动，W03 保持暂停，完成后停止等待用户复核；用户未跟踪 `接手文档.md` 始终保留。

## 历史接管检查点（2026-12-22 W02 完成）

本地 develop 已合入 W02 全部已验证成果（HEAD `1712d64`；T17 修复 `004f6f3`、T15 `4c5ff8e`、T14 `47e9ccf`、T13 `5696461`、T16 `d0c4321`）；未 push。W02 完成 T13→T14→T15→T17 DEV 与 T16 HOST：T13 假设契约与五阶段关联（78 定向）、T14 受限 StrategySpec.v2 与注册算子（56 定向）、T15 封存策略工件/独立宿主仓位限制/账本与绑定防复用（14 定向）、T16 本机授权腾讯日线只读盘点与固定基准（32/37 接受、全局统一 2023-10-09 切分、离线 8/整文件 16 通过、B05 仍 OPEN/EXPLORATORY/NONE）、T17 显式 `AUTONOMOUS_V2` 9 节点自主实验链/轮二修复/冻结重放零传输（20 定向、任务服务 15）。独立审查发现的问题均已修复；最终树独立复核 `review-t13-t16` 结论 **PASS，无遗留 BLOCKER/MAJOR/MINOR**；最终完整 `tests/unit` 2010 passed（419.56s，p311/3.11.17）、OpenSpec strict 29 passed、Ruff check 19 文件通过、`check_plan.py --receipts` exit 0（DEV 15/32、HOST 1/4，建议 T19）。证据见 `artifacts/v33/W02/integration/` 与各 T13–T17 收据；仅本地合成/已授权本机数据、MOCK/TEST_TRANSPORT，零真实付费模型/实盘/外发/下载，G6/G7/独立复核/盲测 NOT_RUN/INELIGIBLE。下一步 T19 等待用户指令；不自动进入 W03，未 push/PR/CI/merge main；用户未跟踪 `接手文档.md` 始终保留。

## 历史接管检查点（W01 I 集成候选，等待 C 独立复核）

A T09 / B T10、T11 局部 PASS，冻结提交已合入 I；原 develop 保持 BASE，未推送，未开启 T12/T13。仅在完整回归及 C 对精确候选 SHA 放行后快进。

## 历史接管检查点（2026-12-21 V3.3 T11 完成，优先于下方历史记录）

T11 DEV PASS（B 线）：新增 `poc/backtest/stock_daily_execution.py`，旧合成会计保持不变。受限策略视图只暴露特征价与可见时点，原始价在严格晚于可见时点的下一收盘成交，仅 `NEXT_CLOSE_V1` 开放；显式 `MarketRules` 缺参数拒绝，缺机构成本/复权依据标 `EXPLORATORY`。支持 T+1、停牌、单边涨跌停、拒单/部分成交、最低佣金、手数单位、分红送转与挂单；现金/固定持有/简单规则三基线同口径，事件与批量引擎逐日核对，首个差异日期/字段可报告。F3 金标准 10026/9966/10000/9993 分，次开/次收反例与无同日成交验证。12 定向（16 deselected）、116 受影响回归、Ruff 与 OpenSpec m07/全量 strict 通过；红测收集错误 1。[T11 收据](../artifacts/v33/T11/T11-20261221/result.json)。仅本地合成机制，真实制度、机构成本/复权依据、盲测/OOS 与正式 AT04 未验；不推送、不合并。B 线停在 T11，等待 A 集成；T09 由 A 线处理。

## 历史接管检查点（2026-12-21 V3.3 T10 完成，已被上方 T11 更新）

T10 DEV PASS（B 线）：授权本地 CSV 与冻结日历构建可追溯研究池，保留原始代码/市场前缀/时区/成分资格/来源/修订及 Bronze/Silver/Gold 引用；按日与标的流式分片、稳定归并去重，坏源与源冲突进入显式分母。33 标的、305 合成交易日、同日修订、重复、停牌、退市、未来加入、坏源与对照冲突覆盖；分片重排与追加未来数据不改变早期候选及 PIT 摘要。2 定向、148 受影响回归、Ruff 与 OpenSpec strict 通过（2026-12-21 B 树）。[T10 收据](../artifacts/v33/T10/T10-20261221/result.json)。未扩真实数据/正式授权/盲测/OOS 权限；T09 仍由 A 线处理，B 线下一项 T11（本地合成日线撮合与基准），不推送、不合并。T11 已获用户明确授权在 T10 通过后继续。

## 历史接管检查点（2026-12-21 W01 A 树 T09 局部完成）

手工 W01 接管，BASE `ebe66212b506ba4ba68a3e7eee10e11f09ae9c84`，原 develop 保留 T01–T08。A/T09 DEV PASS，39 定向、71 路由、188 其它受影响回归，Ruff/OpenSpec 通过。[T09 收据](../artifacts/v33/T09/T09-20261221/result.json)。五角色统一版本化契约，经 CallGate 的 TEST_TRANSPORT 与 LAB MOCK 明确分离；严格授权引用、配置摘要、单次安全修复计量、工件摘要，零外发；真实模型/硬超时/持久保护工件 T12 NOT_RUN。A 冻结，仅等待 B T10/T11 和 C 精确 I SHA 复核，不启动 T12/T13、不推送。本树的局部 PASS 不是 develop 的集成状态。协调目录 `D:\AQS_V33_Parallel\run\notes`。

## 历史接管检查点（2026-12-21 V3.3 T08 完成，已被上方 T10 更新）

T07 无候选提前返回边界独立提交 `1e8d3e0`，113 回归通过。T08 DEV PASS：同一文件 SQLite 权威库原子预留及单次发送意图、UNKNOWN 保留风险不重发、独立收据结算；默认旧模型真实出口均关闭。15 定向、87 预算/控制、182 角色/群聊回归通过（87 含定向），Ruff 与 OpenSpec strict 通过。[T08 收据](../artifacts/v33/T08/T08-20261221/result.json)，[迁移及恢复说明](T08-MODEL-EGRESS.md)。未调用真实模型、未验证 MySQL/正式身份/实机硬故障；下一项 T09（真实适配器与 Mock 分离、零外发联调），等待用户指令与复核，不推送、不合并。

## 历史接管检查点（2026-12-21 T06/T07 专项复核）

基线 a7f2e88：四项独立复核缺陷实际修复。T06 3 红测失败、52 回归、全历史扫描通过；T07 5 服务红测失败、115 受影响回归、24 最终定向通过。独立紧停不依赖研究配置、证据损坏一致 BLOCKED、双轮 NO_OP/CANCELLED 完整归档且重复无副作用；凭证只按值分类。原历史证据保留，[T06 复核](../artifacts/v33/REVIEW-a7f2e88/T06/result.json)、[T07 复核](../artifacts/v33/REVIEW-a7f2e88/T07/result.json)。T08 暂停，等待用户明确指令；两项独立本地提交，不推送。

## 历史接管检查点（2026-12-21 V3.3 T07 完成）

T07 DEV PASS：严格 MissionSpec.v33、独立宿主注册、只读干跑/未消费窗口、持久预算/配置摘要/控制版本、新 CLI 兼容旧调用。实际 V2 单轮无聊天研究 BACKTESTED，4 Mock 调用、6 tick、零费用和资产；132 定向、19 旧 CLI 回归、5 最终控制复验（含于定向）通过。GUIDED/APPROVAL 缺实际绑定拒绝、默认三轮样例计划提示容量未接线；完整模式及 T17 一键运行仍待后续。正式 G6/G7 NOT_RUN，B11/B14 保持 RESOLVED。[T07 收据](../artifacts/v33/T07/T07-20261221/result.json)。下一项 T08，等待用户指令，不自动推送。

## 历史接管检查点（2026-12-21 V3.3 T06 完成）

T06 PASS，B11 本地历史凭证模式扫描阻塞 RESOLVED。完整可达历史 248 commits、756 跟踪文件，精确 13 个历史处置组合、当前路径豁免 0，扫描 exit 0；真实新增同路径/规则命中及删除后的历史命中均拒绝，浅历史拒绝。5 专项、48 扫描/配置回归（含专项）、136 夹具回归、Ruff 通过；原始证据及历史保留。T05 训练示例已修正。见 [T06 收据](../artifacts/v33/T06/T06-20261221/result.json)。正式资格/发布及外部访问未扩大，不推送；下一项 T07，等待用户指令。

## 历史接管检查点（2026-12-21 T01–T05 专项复核修复）

用户暂停 T06，基线 `535e8c1`。T01/T03/T04/T05 已重新验收 PASS（T02 不受影响）。实际多失败原因亏损+回撤 39/161，第二轮默认/强制 SELECT 调用由各 4 降至 0；原生实际 +0.06% vs 1% 阈值正确 BELOW_TARGET/RECORD_ONLY；训练滚动评分与 OOS 独立充分性、标签1/持有上限2、结构最少5根、实际交易间隔与不充分 NOT_EVALUATED 修复。旧三间隔盈利夹具保留为负例，新合法两间隔对照 +0.06%；两轮真实亏损→反转成功复验。51 专项、228 受影响回归、另 16 会计通过；原历史证据保留，新收据见 [任务表](../MASTER_TODO_V3_3.md) 与 [进度](../DEVELOPMENT_PROGRESS.md)。B11 仍 OPEN，T06 未开始，正式 G6 等 NOT_RUN；本轮独立本地提交，暂不推送。等待用户指令。

## 历史接管检查点（2026-12-21 V3.3 T05 完成）

**T05 已 PASS（DEV / LAB_OFFLINE）。** 实际增强 CLI 双轮：首轮亏损触发 MOMENTUM→REVERSION，两个真实 OOS 往返、逐笔对账；仅改变首轮 OOS 的盈利对照触发 MODEL_DECLINED / NO_OP，第二候选集不变。双轮授权日历隔离及最少有效折守卫、round_evidence 索引、STOP/过期/篡改拒绝、重复启动不增加试验。7 项定向、91 项受影响回归（含定向），Ruff 与 OpenSpec strict 通过。[收据](../artifacts/v33/T05/T05-20261221-1447/result.json)。仅 MOCK、零费用、零资产，审计/G6/回放 NOT_RUN；R2-11S 未整体通过。无新增阻塞，B11 仍 OPEN。下一项 **T06：查清 B11 并守住测试证据边界**，等待用户指令，不自动推送/合并。

## 历史接管检查点（2026-12-21 V3.3 T04 完成）

**T04 已 PASS（DEV / LAB_OFFLINE）。** 分离机会占用、A02 实际假设、策略与实验身份；同证据重复提案不派发新协议，独立进程竞争仅一个有效任务，新证据复验带父引用，旧档只读不重签。统一 V1 规格、窗口 2、真实 OPEN_DELTA 语义及有界机械修复。定向 11 passed，受影响回归 168 passed（含定向），Ruff check/format、OpenSpec strict、盲 worker 标准库导入通过。[收据](../artifacts/v33/T04/T04-20261221-1428/result.json)。不重宣告正式盲测或 G6，未启动 Docker、未调用真实模型。下一项 **T05：把增强评价接进同一次双轮 Mission**，等待用户指令；不自动推送/合并。

## 历史接管检查点（2026-12-21 V3.3 T03 完成）

**V3.3 T03（修复三日滚动验证退化）已 PASS。** `lab_stock_evaluation.py` 新增版本化 V2 评价（6 日拟合、1 日隔离、5 日独立验证、步长 5、2 日信号、次收盘成交）与不可变 `FoldPlan`（`build_fold_plan`/`verify_fold_plan`，`plan_digest` 绑定依赖推导）；`lab_stock_backtest.py`、`lab_archive.py`、`lab_stock_review.py` 同版计划生成/复核/审计，篡改计划被 REJECT。V2 评价把 `run_status`、`sample_sufficiency`、`admission_decision` 三项分开报告；旧 `LAB_STOCK_EVAL_V1` 逐字保留复现且标为仅会计样例。验证：F2 108 组合无 V2 通过、F3 四例命中手算值、交易受阻/未平仓/末根建仓、追加未来行情不改历史信号、零折与子试验预算（6 折×3=18 次）。定向 `-k v33_t03` 12 passed，回归 167 passed，Ruff 通过。证据 `artifacts/v33/T03/T03-20261221-1220/result.json`，详见 [进度](../DEVELOPMENT_PROGRESS.md) 顶部。本地独立 Commit（未推送）。下一项按计划 **T04**（统一假设、指纹与实际策略身份）；依赖 T01/T03/T04 的 T05 尚需 T04。

## 历史接管检查点（2026-12-21 V3.3 T01 完成，已被上方 T03 更新取代）

**V3.3 T01（统一失败语义，恢复第二轮选题）已 PASS。** 新增纯函数适配层 `poc/research/feedback_semantics.py::normalize_feedback`，把旧码与增强评价码统一为版本化 `FeedbackV2`（causes/allowed_actions/stop_reason 等，安全/否决优先，矛盾码拒绝）；`lab_mission._feedback` 只读派生语义、不改归档字节，取消 `evaluation_config` 的旧路径标 `LEGACY_FIXTURE`（仅作历史路由对照，不计 V3.3 有效两轮），增强路径标 `V33_ENHANCED`。`scripts/run_autonomous_research.py::_mock` 消费版本化语义：增强路径在 `RETURN_HARD_LINE → BELOW_OR_EQUAL_CASH` 且有合法下跌候选时第二轮真正 `SELECT`/`REVERSION` 并归档；无 `failure_semantics` 或 schema 不符保持 fail-closed NO_OP。模型有界上下文（≤1600 字节）经 `bounded_feedback`/`bound_context` 分级裁剪，完整摘要留在归档。验证：定向 `-k v33_t01` 11 passed，三套回归 92 passed，Ruff 通过；B11 保持 OPEN（T06 已登记 `validate_security_scan.py` 历史豁免范围过大的收敛要求）。CI 复核确认 T02 通过。证据 `artifacts/v33/T01/T01-20261221-1035/result.json`，详见 [进度](../DEVELOPMENT_PROGRESS.md) 顶部。未 commit/push。下一项按计划 **T03**（修复三日滚动验证退化）；依赖 T01 的 T05 还需 T03/T04。

## 历史接管检查点（2026-12-21 V3.3 T02 完成，已被上方 T01 更新取代）

**V3.3 T02（让干净环境收集并运行全套测试）已 PASS，用户调整顺序优先执行、未开始 T01。** 新增统一测试依赖清单 `requirements-test.txt`（精确 pin，CI 与本地共用），`ci.yml` 改为 `pip install -r requirements-test.txt` + `pip check`；独立干净 p311 venv（`aqs-t02-venv`，未改共享 p311）全套 `tests/unit` 1520 passed/0 failed、零收集错误，安全扫描本地与 shallow clone 均 PASS，B14 闭合；3 项 `test_v33_t02_*` 一致性测试通过。首次推送 `f1a3e6f` 的 CI run `50650263087` 仍 2 failed（文档负例 URL 字面量误报 + checkout 浅克隆缺历史提交），已二次修复：改写文档字面量、commit 限定历史豁免、checkout 改 `fetch-depth: 0`；二次推送 CI run `50651474367` 降至 1 failed（旋转凭证测试的旧提交 `d775b34` 仅存本地 archive 分支、远端不可达），第三次修复为按提交可达性条件验证、HEAD 干净断言不变；GitHub 独占 clone 与本地完整历史 clone 均 6 passed。三次推送 `83590fb` 的 CI run `50651867703` **全绿（1513 passed/0 failed/7 skipped，前端 success）**，B14 闭合。下一项回到 T01（本轮按指令未开始）。证据见 [进度](../DEVELOPMENT_PROGRESS.md) 顶部 `artifacts/v33/T02/`。

## 历史接管检查点（2026-12-20 研发前整理，已被上方 T01/T02 更新取代）

**排程已正式切换至 [MASTER_TODO_V3_3.md](../MASTER_TODO_V3_3.md)：唯一研发排程，43 项初始 PENDING，下一项 T01（统一失败语义，恢复第二轮选题），尚未开始。** 本轮只做研发前专项整理，未开发新业务功能、未进入 T01。任何 AI 开发智能体按 [START_HERE.md](../START_HERE.md) → [AGENTS.md](../AGENTS.md) → V3.3 §1–3/当前任务卡/§8 → 本文件 → [进度](../DEVELOPMENT_PROGRESS.md) → [阻塞](../BLOCKERS.md) → [验收](../ACCEPTANCE_CRITERIA.md) 接管；无需历史聊天记录。

- 整理结果：V2/V3/V3.1、B1 开发计划、B2.1/B2.2 安装说明、导入报告、迁移占位 README 已归档至 `docs/archive/`；`MASTER_TODO_V3_2.md` 原位保留为历史状态，§0/§4.5/§16 的自动执行与接管提示词已失效；`DS_START_HERE.md` 已改为通用 [START_HERE.md](../START_HERE.md)；旧 `AGENTS.md` 全文归档于 `docs/archive/AGENTS-legacy-V2-V3_2.md`。
- 安全边界：一次只做一项、完成即停；默认 LAB_OFFLINE、零费用、合成数据；禁止真实模型/实盘/自动提交推送；禁止 reset/clean/覆盖未提交成果。详见 [AGENTS.md](../AGENTS.md)。
- 已知未修复：CI 非绿（依赖缺失 + 安全扫描误报），见 [BLOCKERS.md](../BLOCKERS.md) B14；修复前不以 CI 判定业务验收。`.github/aqs-queue.json` 为历史非权威 fixture，不触发、不修改。
- 下方 V3.2 及更早段落均为历史证据，保留原始状态与时间，不能据此选任务或宣告验收通过。

## 历史接管检查点（V3.2 R2-09，2026-12-20；已被上方 V3.3 切换取代）

**R2-09 独立盲测安全域（P2-06.2 / G6）已按单项完成实机：PASS_SLICE（LAB_OFFLINE 固定合成 worker 容器），B13 解除；正式盲测/G6/AT05 仍 NOT_RUN。** 用户已取消连续十项自动开发节奏；每次只开发一个切片，按原验收条件完成、测试、记录后停止，遇阻塞说明原因并停止，不擅自跳到其他项、不恢复旧批量 goal。**本轮到此停止，下一项静待用户指令，不自动开始 R2-10S/F 或其他任务。**

### 2026-12-20 R2-09 实机结果（最新）
- 前置：空闲内存 3,957,844 KiB（PowerShell）/ 3,790,412 KiB（探针 pwsh）≥ 2,097,152 KiB；context desktop-linux、client/server 29.6.2；固定 digest 本地存在，无运行 `aqs-poc-*` 容器；保留专属卷与 canary 网络。
- 实机：`PYTHONUTF8=1 C:\Users\hbq\.conda\envs\p311\python.exe scripts/r209_blind_domain_probe.py` → exit 0 / PASS，镜像 `aqs-poc-blind-worker:r209` = sha256:a43152ed362ebab06cd57c8baf665b11c430a28b9b22b53c6ba78ebf9d8ad3e1；证据 [evidence.json](../artifacts/r209-blind-domain/run-93d4gti7/evidence.json)，无 r209 容器泄漏。
- 覆盖：worker 只读盲库/受限挂载/资源与网络限制/受控输出；同镜像 research 探针六项隔离全真；**容器内失败仅类别**（篡改输入→NOT_EVALUATED/DATA_REJECTED、无原始数据泄漏）；原子拒重复（换标签二次预留被拒、台账一条尝试）。修复 Docker 29.6.2 省略可写挂载 `ReadOnly=false` 的校验误报及失败前容器未登记清理的泄漏；两项均在探针脚本 `scripts/r209_blind_domain_probe.py`，未改生产 worker 语义。
- 质量：8 单测 1.90s exit 0（[JUnit](../artifacts/phase2-r209-unit.xml)）；Ruff check 通过；OpenSpec 2.4.0 m08 strict valid；未重跑历史通过测试、未 commit/push、未碰其他项目资源。
- 边界：固定合成 worker 的 LAB 实机隔离，不是正式盲测/受保护部署，不等于 G6/AT05 通过；正式身份/谱系/审计否决/生产隔离留二期 M17-V（M08 2.1/2.2）。历史 2026-12-19 段落中“BLOCKED/实机未运行”为当时状态，已被本段取代。

### 接管顺序与保护边界
- 直接在现有本地工程 `D:\quantity\ownerquanty\AI-Quant-Super-Agent\aqs-poc` 接续，先 `git status --short`；大量 V3.2 成果尚未提交，属于必须保留的现有工作。禁止 reset/clean、重新 clone 覆盖、自动 commit/push/PR/CI。
- 先读 [AGENTS](../AGENTS.md)、[V3.2 §4.3 调度表](../MASTER_TODO_V3_2.md#43-可执行切片表唯一当前调度与状态入口)、[最新进度](../DEVELOPMENT_PROGRESS.md)、[阻塞台账](../BLOCKERS.md)、[验收标准](../ACCEPTANCE_CRITERIA.md) 和对应 OpenSpec/技能。V2 及下方旧接管入口仅为历史；不能据此切换任务或宣告验收。
- 默认 LAB_OFFLINE、合成夹具、零费用、禁止真实模型传输及实盘订单。正式身份、独立盲测、审计、研究资格等不得以本地机制或 Mock 冒充；不读秘密文件，不碰其他项目容器及数据卷。

### 已完成与未完
- R1-00～09：LAB 离线双轮闭环已通过；R2-01 PARTIAL（独立审计/风险/回放 DAG 未补验）；R2-02、03、04、05S、05F、06、07S、07F、08S、08F 共十个 R2 切片为 PASS_SLICE，均仅限定 LAB 验收。R2-09 BLOCKED（机制实现/单测完成，容器实机未运行）；R2-10S/F 依赖 09，不能提前宣告 G6/R 准入。R2 后续、R3/X 状态以 V3.2 表为准。
- 最近 R2-08F：`poc/replay/lab_futures_replay.py` 与原冻结单合约双会计逐日对账，53 passed / 29.20s / exit 0（[JUnit](../artifacts/phase2-r208f-final.xml)），Ruff 和 M09 OpenSpec strict 通过。真实合同规格 B12、多合约换月、正式 G7-A、持久时钟与恢复待 M09 11.2；不重新运行无变化的历史通过测试。
- O-01～05 均已到点评估：O-01/03/04 保留原生，O-02 原生描述性统计、正式有效试验族待验（PARTIAL），O-05 仅参考；没有导入 vendor。正式验收仍未完成，历史 B11 凭证模式扫描、B12 真实期货规格均保留。

### R2-09 恢复与验收
- 2026-12-19 本轮新增 `poc/security/blind_execution.py`、`poc/security/blind_worker.py`、`infrastructure/blind-worker/Dockerfile`、`scripts/r209_blind_domain_probe.py`、`tests/unit/test_r209_blind_domain.py`；单测 8 passed / 0.74s / exit 0（[JUnit](../artifacts/phase2-r209-unit.xml)），Ruff 通过。固定合成盲执行域（一次性/原子预留、只读盲库、受控结果、同镜像研究探针）已落地，但探针在资源门禁测得空闲 1,701,360 KiB，低于 2,097,152 KiB 后打印 BLOCKED 并停止，未构建镜像、未启动容器；随后复测 1,812,976 / 1,839,560 KiB 仍不足。B13 未解除；不能以单测或静态检查替代容器实机负面测试。Docker desktop-linux 29.6.2 正常，原固定 canary 所需 aqs-poc-mysql/redis 未运行。
- 首先只读执行 `(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory`、`docker context show`、`docker --context desktop-linux version`、`docker --context desktop-linux ps --format '{{.Names}} {{.Status}}'`；确认空闲至少 2 GiB（建议3 GiB）、项目专属镜像/资源/负载符合 AGENTS。禁止降低门槛、停止别的项目服务、删除卷或使用 broad prune。低于门槛直接记录阻塞并停止本项；内存满足后先运行 `python scripts/r209_blind_domain_probe.py`。
- 复用 `poc/security/synthetic_blind_exposure.py`、`poc/audit/synthetic_review_service.py`、`scripts/m02_sandbox_canary_isolation.py` 的现有边界和探针；它们尚不能证明独立盲域已接线。R2-09 的机制实现已包含独立合成盲数据域、研究域不可读、受限工件/执行、资源及网络出口约束、类别化输出、原子拒重复污染；剩余缺口是真实容器负面隔离、受控输出和拒重复的实机证据。必须实际负面隔离测试，不以配置检查冒充实机。只用合成数据，保留 G6 拒绝，直至实际验收成立。
- 环境：Windows PowerShell；Python `C:\Users\hbq\.conda\envs\p311\python.exe`；`$env:PYTHONUTF8='1'`，pytest 使用独立 `--basetemp "$env:TEMP\aqs-r209-<unique>" -p no:cacheprovider --junitxml=artifacts/phase2-r209-<scope>.xml`；Ruff `.tools\uv\bin\uvx.exe --offline ruff`；OpenSpec `.tools\openspec\node_modules\.bin\openspec.cmd`（2.4.0）。不改共享环境。验收后同步 V3.2 状态、进度、B13、相关 OpenSpec，记录实测命令、退出码和剩余限制；单项结束即停止。

## 历史接管：V3.2 自主量化研发（2026-12-17）
先看 [V3.2 调度表](../MASTER_TODO_V3_2.md#43-可执行切片表唯一当前调度与状态入口) 和 [R1-00 基线](AUTONOMOUS-BASELINE.md)，再核对工作树、最新进度与 [跨模块 OpenSpec](../openspec/changes/phase2-autonomous-research/tasks.md)。一期未正式验收；企业级治理继续后延，下方旧排程只作历史记录。R1-01/02 已通过 LAB 单任务与离线角色契约验收，见 [进度](../DEVELOPMENT_PROGRESS.md)。R1-03 合成股票时点扫描和固定回测对账已通过。R1-04 已接通离线 Mission 启动、选题和去重。R1-05 已接通 A02 假设、A03 非盲切分及协议冻结。R1-06 已接通 A04 仅用训练数据自检并冻结受限策略。R1-07 已完成冻结策略驱动的合成交易与单次非盲 OOS。R1-08 已接通原生 M06 评价和成败归档：终态额外一次 `tick` 发布，可用 [CLI](../scripts/run_autonomous_research.py) 的 `archive` 子命令回读。O-01 选原生有界摘要，不导入 AgentQuant。R1-09 已通过 L1 离线机制：A00 同 Mission 消费首轮档案，切换方法或停止，见下方命令与 [全量及分项证据](../DEVELOPMENT_PROGRESS.md)。O-05 已评估为参考，不安装 RD-Agent。下一步 X-01：先做独立真实调用门的注入传输否决/原子预算机制，不接真实端点；R2-01 是独立可推进支线。真实模型门禁仍须 X-01/X-02。开源 O-01～05 按 V3.2 到点评估，记录选择和验证，不阻塞主链。

### 股票 LAB 双轮命令

在预配置、安全状态为 RUNNING 的 LAB SQLite 库与独立快照库上，用授权合成 CSV 候选池运行。四组时窗分别传入三个带时区的历史收盘时点；第二轮训练必须严格晚于第一轮 OOS。`--symbols` 是候选范围，不是某轮的指定标的。

```powershell
python -m scripts.run_autonomous_research run --mock --database $db --snapshots $snapshots `
  --root $syntheticCsvRoot --mission $mission --fence $fence --symbols 000001 000002 `
  --sessions $train1A $train1B $train1C --as-of $train1C --oos-sessions $oos1A $oos1B $oos1C `
  --second-sessions $train2A $train2B $train2C --second-oos-sessions $oos2A $oos2B $oos2C
```

命令返回模型档位、各轮档案及接续结果。Mock 可根据首轮结果继续或 `NO_OP`；重复执行不重做已完成研究。`INCOMPLETE/TICK_LIMIT` 不是通过，长驻执行和崩溃对账仍留 R3。复现实例见 [CLI 对照用例](../tests/unit/test_r1_lab_mission.py#L172)。

## 一期 / 二期范围决定（2026-12-14 历史记录）
- **一期（个人使用，当前开发目标）**：做一个个人可用的量化研究系统，并且系统本身能进行开发、支持多 Agent 交流协作。
  - 一期重点：多 Agent 交流协作（M04 任务状态机/讨论/群聊/唤醒/分派交接/执行回执/暂停恢复 + M14 公共群聊 + M12/M13 控制台）；个人量化研究（M05 本地数据/PIT → M06 实验登记 → M07 回测/样本外 → M09 回放 → M11 记忆 → 研究报告/导出）；所需本地工具链与模型接入（默认预算 0，不自动付费）。
  - 保留安全底线：不做实盘自动化交易、不开放真实订单/真实资金/对外生产 API、不自动产生真实费用、不伪造测试/数据/结果、凭证不入库。
- **二期（企业级治理与正式验收，统一 DEFERRED）**：受保护身份/凭证生命周期/MFA（B07）、正式独立审计部署、正式研究级/正式资格（M10 2.1/2.2）、B02 正式供应链/许可、B05 正式数据授权/再分发、B10 证据工件边界审核、M16 正式发布/灾备、M17-V 正式总验收、AT07/AT12/AT13 正式项。一期不实现、不作为阻塞理由、不勾选“通过”；后续进入实盘/真实订单/生产部署/对外 API 时再激活。
- 管理入口：`AGENTS.md`、`MASTER_TODO_V2.md` 顶部已同步该范围与一期优先顺序。

日期：2026-12-13。开发分支 develop；整理前审核基准 HEAD 94801d825dfd70d3fd6a672c42409b034ba73521；最后业务代码 a80fb5c328c749451c8f3acf4ce6f71b26788f91，CI [49099064585](https://github.com/ziyun395684/AI-Quant-Super-Agent/actions/runs/49099064585) 成功。后续仅文档修改。原会话最后数轮未产生代码修改，无待上传的会话代码补丁；不代表用户本地工作树已检查。

## 接管顺序
- clone/checkout develop（不要从 main 初始化重做），检查 git status、实际目录和 HEAD。保留历史及用户本地修改。
- 读取 AGENTS.md、MASTER_TODO.md、DEVELOPMENT_PROGRESS.md、BLOCKERS.md、ACCEPTANCE_CRITERIA.md、docs/DECISIONS.md、docs/PRD.md、docs/SAD.md、docs/DEVELOPMENT_PLAN.md、docs/ACCEPTANCE.md、docs/POC_PLAN.md、docs/DEVELOPMENT_POLICY.md、docs/PRD-REQUIREMENT-TRACE-INDEX.md、对应 OpenSpec 与项目 Skills。
- 原始编号索引与 PRD 中 196 个唯一编号一致（含16项TBD），但仅为初步映射，非验收清单完成证明。Git 基线缺少 docs/modules/，但已从本地原始资料目录恢复11份模块文件并核对SHA-256；研发工作台V1.0原始全文、附件与未编号条款仍待核实；不凭空补造。原型 prototypes/aqs-high-fidelity-v2.0.html 已归档，视觉参考，不是真实业务数据。

## 实际状态
M00/M01 限定 PoC 验收通过；M02–M16 仍有未完成项；M17-V 未通过。最近 M04 迁移修复、M09 回执覆盖、M08/M10 代码摘要绑定与审计链、M10/M15 证据包校验、M10/M11 失效恢复均已有 CI 通过的合成切片。完整候选身份绑定、独立审计部署、正式业务接线仍未验。旧进度中的 CI pending 以实际运行结果为准。队列 .github/aqs-queue.json 已确认包含与较新合成代码切片重叠的旧排队任务，仅为非权威规划器，不作为验收依据。

## 本次仓库核查与恢复边界
- 2026-12-13 GitHub 读取：develop 整理前 HEAD 94801d825dfd70d3fd6a672c42409b034ba73521；默认 main，另有 source-import；main/develop 已分叉，禁止自动合并。递归树共469个被跟踪文件，OpenSpec 25个开放变更、1个已归档；开放变更具有 proposal/design/tasks/specs 基本文件，但当时未逐个执行CLI验收。当前固定CLI全量结构验证结果见下方续跑记录。
- 原始 `docs/modules/` 在 develop、main 和 source-import 分支树中均未找到；`resources.md`、`safety.md`、研发工作台 V1.0 全文及未知附件的恢复范围见 [`SPECIFICATION-GAPS.md`](SPECIFICATION-GAPS.md)。不能编造正式规格。
- 唯一 PRD 编号静态对账：`docs/PRD.md` 196个，索引196个，集合完全一致，包含16项TBD；并不证明未编号条款、SAD、缺失模块全文及原始验收均已映射。
- 本次工具限制：GitHub connector 可读写私有仓库，但独立终端 `git ls-remote https://github.com/...` 失败（`Could not resolve host: github.com`），故未建立可运行的完整工作树；Python/Node/CLI/OpenSpec严格校验、全量链接与凭证扫描、`git status` 均 NOT_RUN。最后业务 CI 49099064585 只针对 a80fb5c。
- 目录与命令：当前仓库根目录即工程根；Python 3.11，`python -m pytest tests/unit -q`；`cd frontend && npm ci && npm run build`（TypeScript检查+Vite构建）；`python scripts/validate_skills.py`；OpenSpec通过 `.tools/openspec` 的固定2.4.0 CLI按 change 严格校验；Docker前仅在审查服务/数据隔离后执行 `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet`。真实MySQL集成测试需先检查隔离夹具，不触碰生产或现有重要数据。
- 安全：文件名层面未发现直接命名为凭证/备份的跟踪文件；**内容和全Git历史秘密扫描尚未完成**，不得描述为无风险。

## 已完成批次（2026-12-15，一期）：SIM-011 模拟盘自动评价报告
- 范围：`openspec/changes/m09-synthetic-replay-clock` 任务 9.1 + spec Requirement；PRD SIM-011；PRD 追踪/审计由「未实现」改为「已验证（本地合成）」，统计 30/96/52/2/16 → 31/95/52/2/16。
- 实现：新增 `poc/replay/local_replay_evaluation.py`——从本地回放账本自动汇总成交笔数、费用、已实现/未实现盈亏、净盈亏、权益与对账残差（空仓 flat-account / 持仓 CSV 最后收盘价 closing-marks），复用 TBD-006 非最终门槛（`--replay-max-drawdown-pct`，缺省 UNEVALUATED），确定性 `replay_evaluation_digest` 与 Markdown 报告；`scripts/run_local_research.py` 新增 `--replay-evaluation`/`--replay-max-drawdown-pct`；`scripts/run_local_runbook.py` 研究链带上该节；`docs/LOCAL-RESEARCH-RUNBOOK.md` 同步。
- 测试：`tests/unit/test_local_replay_evaluation.py` 15 项通过（空仓/持仓估值、门槛通过/不通过/未判定、自定义门槛、非法输入、digest 确定性、报告渲染、CLI 接线）；ruff format/check 通过；PRD 对账通过；`openspec validate m09-synthetic-replay-clock --strict` valid；全量单测见 DEVELOPMENT_PROGRESS。
- 边界：仅本地合成回放账本自动评价与非最终门槛，不是正式 SIM-011 验收、真实账户对账或收益保证；未 commit/push。

## 已完成批次（2026-12-15，一期）：本地研究端到端 runbook
- 范围：`openspec/changes/m10-synthetic-research-evidence` 任务 10.1 + spec Requirement；MASTER_TODO_V2 M15-01；一期口径 A（个人可用）收尾，PRD 无对应需求编号。
- 实现：新增 `scripts/run_local_runbook.py`（预检 → 主研究链全套开关 → 协议横向对比 → 失败归档 → 逐步产物核验 → 运行清单报告；`--dry-run`/`--verify-only`/`--out-dir`/`--eval-config`；确定性 `runbook_digest` 与边界声明）；新增 `docs/LOCAL-RESEARCH-RUNBOOK.md`（环境、CSV 格式、一条命令跑通、分步可复制命令、产物清单、配置变体、故障排查、多 Agent 协作/控制台手工章节、验证命令）。
- 测试：`tests/unit/test_local_research_runbook.py` 17 项通过（含从空目录端到端跑通、dry-run 不执行、verify-only 稳定且区分模式、失败传播、摘要稳定与产物敏感、文档/命令对账）；CLI 冒烟已验证六类产物；ruff format/check 通过；`openspec validate m10-synthetic-research-evidence --strict` valid；全量单测见 DEVELOPMENT_PROGRESS。
- 边界：只覆盖本地合成与本地日线研究链路，不接真实订单/资金/费用，不构成 Mxx-V / AT01–13 正式验收；PRD trace/audit 状态与统计 30/96/52/2/16 不变；未 commit/push。

## 已完成批次（2026-12-15，一期）：TBD 评价参数可配置化（默认值已写好，后期改配置）
- 范围：`openspec/changes/m10-synthetic-research-evidence` 任务 9.2 + spec Scenario；TBD-006/007/009/016；MASTER_TODO_V2 M05-01/M15。
- 实现：`config/evaluation_defaults.json` 提供四项默认参数供后期覆盖；`poc/research/provisional_evaluation_defaults.py` 新增 `EvaluationConfig`/`load_evaluation_config`/`config_digest`（缺字段回退默认、未知字段拒绝、范围校验）；`poc/data/synthetic_quality.py` 的 `evaluate_quality` 与 `poc/data/local_daily.py` 的 `evaluate_local_daily` 支持注入八维权重与准入/探索阈值（默认 None 用原常量，向后兼容）；`scripts/run_local_research.py --eval-config`/`--quality` 端到端生效，报告标注配置来源与摘要。
- 测试：`tests/unit/test_evaluation_config.py` 15 项 + `tests/unit/test_provisional_evaluation_defaults.py` 17 项 + 数据质量回归 32 项通过；CLI 冒烟验证自定义配置摘要变化、非法配置退出码 2；PRD 对账与 ruff 通过；`openspec validate m10-synthetic-research-evidence --strict` valid；全量单测见 DEVELOPMENT_PROGRESS。
- 边界：默认值仅为本地合成占位，正式阈值/权重/方法仍待人工决策；TBD 状态保持待决策、统计 30/96/52/2/16 不变，不构成正式评价口径、资格或验收结论。

## 已完成批次（2026-12-15，一期）：TBD 待决策评价参数非最终默认值提案
- 范围：`openspec/changes/m10-synthetic-research-evidence` 任务 9.1 + spec Requirement；TBD-006/007/009/016；MASTER_TODO_V2 M05-01/M15。
- 实现：新增 `poc/research/provisional_evaluation_defaults.py`，为策略评价阈值、八维权重、数据质量阈值、综合评分归一化提供显式非最终（`PROVISIONAL=True`/`IS_FINAL=False`）、可覆盖、确定性摘要的本地默认参数；八维权重与质量阈值复用 `poc/data/synthetic_quality.py` 单一来源。
- 测试：`tests/unit/test_provisional_evaluation_defaults.py` 17 项通过；PRD 对账 4 项通过；ruff format/check 通过；`openspec validate m10-synthetic-research-evidence --strict` 通过；全量单测见 DEVELOPMENT_PROGRESS。
- 边界：正式决策仍待人工确认，TBD 状态保持待决策，统计 30/96/52/2/16 不变；不是正式评价口径、资格或验收结论。

## 已完成批次（2026-12-15，一期）：M09/M07 回测与模拟盘表现并列对比
- 范围：`openspec/changes/m09-synthetic-replay-clock` 任务 8.1；原始需求 SIM-010 本地合成部分；MASTER_TODO_V2 M09-01/M07-03；一期个人量化研究主线。
- 实现：`poc/replay/local_backtest_replay_comparison.py` 的 `compare_local_backtest_replay` 在同一本地日线 CSV 上分别运行 M07 固定收盘夹具与 M09 回放账本，并列提取成交数、费用、收益/净盈亏、期末权益与持仓，`comparison_evidence`/`comparison_digest` 确定性摘要，`render_comparison_markdown` 显式声明两套会计口径不同、不构成一致性断言、不是正式 SIM-010 验收；`scripts/run_local_research.py --backtest-replay` 及 `--replay-database`/`--replay-run-id`/`--replay-account-id` 追加报告节。
- 验证：`tests/unit/test_local_backtest_replay_comparison.py` 12 项、PRD 对账 16 项通过；ruff format/check 通过；全量单测见 DEVELOPMENT_PROGRESS.md 本批记录。
- 文档：`m09` spec 新增 Requirement「本地回测与模拟盘表现并列对比」+3 Scenarios、tasks 8.1；trace index/audit SIM-010 改为已验证（本地合成）、统计 29/97/52/2/16 → 30/96/52/2/16；MASTER_TODO_V2、AGENTS、本交接同步。未 commit/push。
- 边界：本地合成机制证据；回测为整数分币固定费用、回放为 NET_V2 十进制费率撮合，数值不可直接对等或相减解释，不构成收益预测、绩效保证或真实账户对账。

## 已完成批次（2026-12-15，一期）：M07 本地参数搜索与蒙特卡洛重采样收尾
- 范围：`openspec/changes/m07-synthetic-pit-accounting` 任务 3.13（BT-009）/3.14（BT-011）；MASTER_TODO_V2 M07-03；一期个人量化研究主线。
- 实现：`poc/backtest/local_daily_analysis.py` 的 `run_local_parameter_search`（阈值网格逐点重跑、机械排序、确定性证据/摘要）与 `run_local_bootstrap`（固定种子日收益重采样、5/50/95 分位、正收益样本数、确定性证据/摘要）；`scripts/run_local_research.py --parameter-search`/`--bootstrap`/`--bootstrap-seed`/`--bootstrap-samples` 追加报告节；`tests/unit/test_local_parameter_bootstrap.py` 14 项。机械首位阈值仅报告、不自动采纳；非法阈值/种子/样本数拒绝。
- 验证：`tests/unit/test_prd_evidence_audit.py` + `test_local_parameter_bootstrap.py` 18 passed；ruff format/check 通过；`openspec validate m07-synthetic-pit-accounting --strict` 通过；全量单测结果见 DEVELOPMENT_PROGRESS.md 本批记录。
- 文档：`m07` spec 新增 Requirement「本地参数搜索与蒙特卡洛重采样」+3 Scenarios、tasks 3.13/3.14 勾选；trace index/evidence audit BT-009/BT-011 改为已验证（本地合成）、统计 29/97/52/2/16；MASTER_TODO_V2 M07-03、AGENTS、本交接同步。未 commit/push。
- 边界：本地合成机制证据，不是正式 BT-009/BT-011 验收或收益预测。

## 已完成批次（2026-12-15，一期）：M04 立项前自动检索历史研究经验
- 范围：`openspec/changes/m04-task-state-machine` 任务 11.2；原始需求 AUT-003；MASTER_TODO_V2 M04-01。
- 实现：`poc/research/local_research_plan.py` 新增 `prior_research_memories(memory_database, topic, *, actor="A00", as_of=None, limit=5)` 与 `render_prior_research`；按主题检索已验证本地实验记忆（仅 `MemoryType.EXPERIMENT`，排除未验证/越权可见性/非实验；记忆库不存在返回空且不建文件）；`scripts/run_local_plan.py --memory-database` 在创建计划前打印“相关历史研究：…”；`tests/unit/test_local_research_plan.py` 13 项通过（2026-12-15 本地），ruff/OpenSpec 校验通过，全量 769 passed（78.11s）。
- 文档：`m04-task-state-machine` spec 新增 Requirement「立项前检索历史研究经验」+2 Scenarios、tasks 11.2；trace index/audit AUT-003 更新为已验证（本地合成），统计 27/99/52/2/16；MASTER_TODO_V2、DEVELOPMENT_PROGRESS、AGENTS 同步。
- 未 commit/push。下一批继续一期 READY 薄切片（多 Agent 协作与个人量化研究主线）。

## 已完成批次（2026-12-15，一期）：M04 本地研究计划自动生成与任务依赖
- 范围：`openspec/changes/m04-task-state-machine` 任务 11.1；原始需求 AUT-004；MASTER_TODO_V2 M04-01。
- 实现：`poc/research/local_research_plan.py` 的 `build_local_research_plan(topic)` 由清洗后的研究主题确定性生成七步顺序计划（`RESEARCH-<topic_key>-data/protocol/backtest/walk-forward/robustness/report/review`，每步携带 `WorkType` 且仅依赖前一步）；`create_local_research_plan(journal, topic, *, now, priority, max_attempts, lease_duration, retry_delay, depends_on)` 经 `SyntheticTaskJournal.create(depends_on=...)` 写入不可变依赖边并幂等复用既有任务，支持将首步挂接到既有前置任务；`scripts/run_local_plan.py` 提供 CLI；非法主题、时间、依赖被拒绝。
- 测试：`tests/unit/test_local_research_plan.py` 10 passed（2.88s，p311）；`ruff format/check` 通过；`openspec validate m04-task-state-machine --strict` 通过；全量 `pytest tests/unit -q` 见下方本批记录。
- 边界：确定性规则计划，不调用模型、不自动执行 Worker；模型自由生成方案与正式审批仍属后续/二期；未 commit/push（按 V2 本地开发规则）。
- 下一批：继续一期个人量化研究/多 Agent 协作 READY 薄切片（如 M04 结论自动建任务接线、M15 报告覆盖多协议综合展示、M09/M10 本地状态查询等）。

## 已完成批次（2026-12-15，一期）：M14 聊天任务恢复与取消指令本地切片
- 原始需求：AUT-011（暂停/恢复/取消缺失的聊天指令侧）、CHAT-006（管理指令覆盖）。
- 实现：`poc/chat/command_gateway.py` 新增确定性 `恢复任务 <任务ID>`（`Action.RESUME`，`CMD-L1`）与 `取消任务 <任务ID>`（`Action.CANCEL`，`CMD-L1`），经宿主范围回调校验后写入本地 M04 任务日志并回写 `SYSTEM` 控制卡片（命令/操作/风险/任务引用）；终态或非法状态返回失败卡片且不修改任务。
- 测试：`tests/unit/test_m14_chat_commands.py` 14 passed；`ruff format/check` 通过；定向测试通过；`openspec validate m14-public-chat-core --strict` 通过；全量 `pytest tests/unit -q` 756 passed（75.95s，2026-12-15）。
- 文档：OpenSpec m14 spec 新增「聊天管理指令的任务恢复与取消」Requirement + 2 Scenarios，任务 1.3 补充 1.9 并新增已勾选 1.9；`docs/PRD-REQUIREMENT-TRACE-INDEX.md` AUT-011/CHAT-006 更新；`docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md` 两行更新；`MASTER_TODO_V2.md` M14-01 追加本地切片。
- 未 commit/push（按 V2 本地开发规则）。

## 已完成批次（2026-12-15，一期）：M14 聊天自然语言只读查询本地切片
- 范围：`openspec/changes/m14-public-chat-core` 任务 1.8（CHAT-007/CHAT-008 本地合成部分）。
- 实现：`poc/chat/command_gateway.py` 支持 `查询进度`/`查看进度`/`查询研发进度` 与 `查看实验`/`查询实验`/`查看策略及历史实验`，按范围回调统计任务状态并汇总/列示本地实验登记库协议与尝试终态，回执为 `SYSTEM` `CMD-L0` 控制卡片；`poc/chat/public_chat_service.py` 增加 `research_database`；`scripts/run_chat_service.py` 增加 `--tasks-database`/`--research-database`。
- 测试：`tests/unit/test_m14_chat_commands.py` 13 passed；ruff 通过；`openspec validate m14-public-chat-core --strict` 通过；全量 `pytest tests/unit -q` 755 passed（72.70s，退出码 0，2026-12-15）。
- 未 commit/push。

## 已完成批次（2026-12-15，一期）：M11 本地实验入记忆与关键词检索
- 范围：`m11-synthetic-knowledge-lineage` 任务 6.1/6.2；原始需求 MEM-002/AUT-003 本地合成部分；MASTER_TODO_V2 M11-01/M11-03。
- 实现：`poc/memory/synthetic_store.py` 新增 `search_visible`；`poc/memory/local_research_memory.py` 将本地实验登记的成功/失败尝试幂等写成 EXPERIMENT 记忆（协议摘要与实验证据摘要/停止原因、完成时间，A06 本地夹具复验）；`scripts/run_local_memory.py` 提供 remember/search 子命令；检索遵守时点、可见性、复验与失效规则。
- 测试：`tests/unit/test_m11_local_research_memory.py` 6 passed（2.14s）；M11 定向 27 passed（3.04s）；`ruff format/check` 通过；`openspec validate m11-synthetic-knowledge-lineage --strict` 通过。
- 下一批：M04 遗留本地切片、M14 审批回执联验或 M17-V 一期本地总验收核查。

## 已完成批次（2026-12-15，一期）：M07 walk-forward CLI 与复盘报告节
- 范围：BT-007/BT-008 本地合成切片；`m07-synthetic-pit-accounting` 任务 3.12；MASTER_TODO_V2 M07-03。
- 实现：`poc/backtest/local_daily_walk_forward.py` 新增 `render_walk_forward_markdown`（窗口起止、选定阈值、训练/测试收益、样本外折数、平均测试收益、正收益折数、样本外证据摘要）；`scripts/run_local_research.py` 新增 `--walk-forward`、`--train-days`、`--test-days`、`--thresholds`，报告追加该节并输出样本外证据摘要。
- 测试：`tests/unit/test_m07_local_walk_forward.py` 5 passed（1.55s）；`ruff format/check` 通过；未 commit/push。
- 下一批：M11 记忆/血缘本地接线或 M04 8.1/9.2 剩余本地切片。

## 已完成批次（2026-12-15，一期）：M13 回测评价中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.15；原始需求 UI-06 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/evaluation`（读取本地实验登记库 `COMPLETED` 尝试，校验结果证据摘要与字节一致、解析总收益率/最大回撤/手续费，按总收益率降序排名；缺失库或表返回空且不建文件，证据缺失/损坏/格式非法返回 503）；`frontend/src/{contract.ts,useEvaluation.ts,main.tsx}` 回测评价页展示排名、收益、回撤、手续费、版本、点数与期间。
- 测试：`tests/unit/test_m12_dashboard_service.py` 13 passed（3.03s）；Playwright 38 passed（38.5s，含 evaluation.spec 2 项）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：M04 8.1/9.2 或 M11 记忆血缘本地接线。

## 已完成批次（2026-12-15，一期）：M13 独立安全中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.14；原始需求 UI-14 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/safety`（读取 `safety_control_state` 单例、`safety_operation_mode` 运行模式与最近 50 条 `safety_control_audit`，校验状态/模式枚举、令牌/修订非负整数与文本，非法行返回 503；缺失库/表返回空且不建文件）；`frontend/src/{contract.ts,useSafety.ts,main.tsx}` 独立安全页展示控制状态、运行模式与审计记录。
- 测试：`tests/unit/test_m12_dashboard_service.py` 12 passed（2.96s）；Playwright 36 passed（36.0s，`safety.spec.ts` 2 项 + 既有 34 项）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：回测评价中心本地只读接入，或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 资源与预算中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.13；原始需求 UI-12 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/resources`（读取 `aqs_budget_accounts` 四级预算账户与 `aqs_budget_circuits` 熔断记录，校验层级/范围/金额/版本，非法行返回 503；缺失库/表返回空且不建文件）；`frontend/src/{contract.ts,useResources.ts,main.tsx}` 资源与预算页展示限额/已用/预留（分→元）与熔断告警。
- 测试：`tests/unit/test_m12_dashboard_service.py` 11 passed（2.74s）；Playwright 34 passed（37.8s，`resources.spec.ts` 2 项 + 既有 32 项）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：回测评价/独立安全中心本地只读接入，或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 历史回放中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.12；UI-08 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/replay`（读取 `synthetic_accounts` 资金汇总与 `synthetic_ledger_entries` 成交，校验金额/方向/数量格式，非法行返回 503；缺失库/表返回空且不建文件）；`frontend/src/{contract.ts,useReplay.ts,main.tsx}` 历史回放页展示账户汇总与买入/卖出成交明细。
- 测试：`tests/unit/test_m12_dashboard_service.py` 10 passed（2.57s）；Playwright 32 passed（34.5s，`replay.spec.ts` 2 项 + 既有 30 项，`console.spec.ts` 回退占位链接改为尚未接线的「回测评价」）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：回测评价/资源与预算/独立安全中心本地只读接入，或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 独立审计中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.11；UI-07 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/audit`（按哈希链顺序读取 `synthetic_reviews`/`synthetic_review_chain`，校验前驱哈希与条目哈希，链损坏或清单无效返回 503；缺失库返回空且不建文件；缺失表返回空）；`frontend/src/{contract.ts,useAudit.ts,main.tsx}` 独立审计页展示结论中文标签、候选、审计角色、原因码、硬失败与时间。
- 测试：`tests/unit/test_m12_dashboard_service.py` 9 passed（2.61s）；Playwright 30 passed（34.5s，`audit.spec.ts` 2 项 + 既有 28 项）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：其余中心页本地只读接入（回测评价/历史回放/资源与预算/独立安全），或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 记忆与进化中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.8；UI-11 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/memory`（`SyntheticMemoryStore.list_visible` 过滤未验证/私有/受限）；`frontend/src/{contract.ts,useMemory.ts,main.tsx}` 记忆页。
- 测试：`tests/unit/test_m12_dashboard_service.py` 6 passed（2.51s）；Playwright 24 passed（32.2s）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：M13 其余中心页本地只读接入（研究资产/历史回放/数据中心），或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 策略资产中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.10；UI-09 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/assets`（合成资产当前状态、摘要、复核 ID、更新时间）；`frontend/src/{contract.ts,useAssets.ts,main.tsx}` 策略资产页。
- 测试：`tests/unit/test_m12_dashboard_service.py` 8 passed（2.49s）；Playwright 28 passed（33.4s）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：其余中心页本地只读接入（回测评价/独立审计/历史回放），或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 数据中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.9；UI-10 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`/api/v1/dashboard/data`（冻结 PIT 快照列表，校验内容 ID 与清单格式，损坏返回 503）；`frontend/src/{contract.ts,useData.ts,main.tsx}` 数据中心页。
- 测试：`tests/unit/test_m12_dashboard_service.py` 7 passed（2.86s）；Playwright 26 passed（32.1s）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：其余中心页本地只读接入（研究资产/历史回放/回测评价/独立审计），或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M13 工作台中心本地只读接入
- 范围：`m12-readonly-console` 任务 1.7；UI-05 本地合成部分；MASTER_TODO_V2 M12-01/M13-01。
- 实现：`poc/dashboard/overview_service.py` 新增只读 `/api/v1/dashboard/research`；`frontend/src/useResearch.ts`、`contract.ts` 的 `parseResearchSnapshot`、`main.tsx` 研究工作台页（加载/空/不可用/无权/就绪与重新读取）。
- 测试：`tests/unit/test_m12_dashboard_service.py` 5 passed in 2.61s；Playwright 22 passed in 29.1s（`research.spec.ts` 2 项 + 既有 20 项）；`npm run build` 通过；`ruff format/check` 通过；`openspec validate m12-readonly-console --strict` 通过。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：其余中心页本地只读接入（回放/资产/记忆/数据），或 M11 记忆血缘本地接线、M04 8.1/9.2。

## 已完成批次（2026-12-15，一期）：M14 批量管理指令人工确认与执行回执
- 范围：`m14-public-chat-core` 任务 1.7（1.3 缩窄保留开放）；CHAT-006/CHAT-009 本地合成部分；MASTER_TODO_V2 M14-01。
- 实现：`poc/chat/command_gateway.py`——`所有/全部任务` 暂停/查询/调优先级落库 `chat_pending_commands` 并回待确认 `control_card`；`确认命令 CMD-xxx` 按范围回调过滤后逐任务展开执行并逐条回执；`取消命令`、重复处理、未知命令不改任务并回失败/已取消卡片；`poc/scheduler/task_journal.py` 新增 `list_tasks`。
- 测试：`tests/unit/test_m14_chat_commands.py` 10 passed in 3.63s；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full53 -p no:cacheprovider` → 727 passed in 63.82s（exit 0）；`ruff format/check` 通过；`openspec validate m14-public-chat-core --strict` 通过；`tests/unit/test_prd_evidence_audit.py` 4 passed。
- 未 commit/push（按 V2 本地开发规则）。
- 下一批：M14 1.2/1.3 剩余（真实审批与真实执行回执依赖 M02/M04 本地接线）、M12 中心页接线（数据/记忆/研究等中心只读 API 接入前端）、M04 8.1/9.2 本地切片、M11 记忆血缘本地接线。

## 已完成批次（2026-12-15，一期）：M15/M06 本地失败研究归档报告

- 需求：RES-012 本地合成部分；`openspec/changes/m15-synthetic-research-handoff` 任务 4.6、`m06-synthetic-experiment-register` 任务 3.5。
- 实现：`SyntheticExperimentRegister.protocol_ids()`；`render_local_failure_archive_report` 归档失败/取消尝试及登记诊断；`scripts/run_local_research.py --failures`。
- 验证：`tests/unit/test_local_failure_archive.py` 4 项；`ruff format/check`；全量 752 passed（69.93s）。
- 边界：本地合成夹具/本地登记库；不构成真实研究归档或 M15-V。

## 已完成批次（2026-12-15，一期）：M15 本地多协议实验横向对比

- 需求：RES-013 本地合成部分；`openspec/changes/m15-synthetic-research-handoff` 任务 4.5。
- 实现：`poc/research/local_research_report.py` 的 `render_local_research_comparison` 汇总指定冻结协议的终态尝试并按总收益率降序输出；失败/取消/未结束尝试单列不补指标；`scripts/run_local_research.py --compare` 可不传 `--csv`。
- 验证：`tests/unit/test_local_research_comparison.py` 4 passed；`ruff format/check`；`openspec validate m15-synthetic-research-handoff --strict`；全量 748 passed（73.26s）。
- 边界：本地合成夹具与本地 CSV；不构成真实多项目对比、正式资格或 M15-V。

## 已完成批次（2026-12-15，一期）：本地稳健性与费用压力重跑切片

- 新增 `poc/backtest/local_daily_robustness.py`：`run_local_robustness` 在同一本地日线 CSV 上重跑基准、阈值减半/加倍、费用 ×2/×5 场景；`robustness_evidence`/`robustness_digest` 确定性规范化证据；`render_local_robustness_markdown` 输出带本地边界声明的 Markdown 节；非法阈值/费用倍数拒绝，历史不足沿用夹具拒绝。`scripts/run_local_research.py --robustness` 把该节追加到复盘报告并打印稳健性摘要。
- 证据：`tests/unit/test_local_robustness.py` 5 项、`tests/unit/test_local_research_report.py` 5 项、PRD 证据审计 4 项通过；全量 `pytest tests/unit -q`（p311，`--basetemp %TEMP%\aqs-pytest-full52`，`-p no:cacheprovider`）→ 724 passed / 112.26s / exit 0；ruff format/check 通过；`openspec validate m07-synthetic-pit-accounting --strict` valid。
- 文档：`m07-synthetic-pit-accounting` spec/tasks 3.11、trace index 与 evidence audit 的 DEL-006 部分（本地合成）、`MASTER_TODO_V2.md` M07-03 局部 G-A、`DEVELOPMENT_PROGRESS.md`、`AGENTS.md` 已同步。
- 边界：本地合成机制证据，不是正式 DEL-006 稳健性/压力验收，不自动判定合格阈值；未 commit/push。

## 已完成批次（2026-12-15，一期）：本地研究复盘报告与 CLI

- `poc/research/synthetic_experiment_register.py` 增加只读 `protocol()` 查询；新增 `poc/research/local_research_report.py`（`render_local_research_report`）：只从本地实验登记库读取冻结协议、尝试终态与经摘要校验的结果证据，输出确定性 Markdown（协议引用与快照数；尝试列表；完成尝试含数据版本、配置、节点数、期间、手续费、总收益率、最大回撤、期末现金/持仓/权益与交易事件表；失败尝试含原因及诊断摘要；未结束尝试不补指标）；未知协议、损坏或不支持证据拒绝生成。
- 新增 `scripts/run_local_research.py`：`--csv` 本地腾讯日线 CSV → 冻结/登记/运行固定收盘夹具 → 写出复盘报告（默认 `artifacts/reports/<protocol_id>.md`），支持 `--start/--end`（YYYY-MM-DD 按上海收盘 15:00 解释或 ISO 时间）与配置参数。
- 证据：`tests/unit/test_local_research_report.py` 5 passed（p311）；全量 `pytest tests/unit -q`（p311，`--basetemp %TEMP%\aqs-pytest-full50`，`-p no:cacheprovider`）→ 719 passed / 103.63s / exit 0；ruff format/check 通过；`openspec validate m15-synthetic-research-handoff --strict` valid；PRD 证据审计 4 passed；未 commit/push。
- 边界：本地个人使用复盘报告，合成夹具/本地 CSV，不构成正式资格、完整稳健性/压力测试报告或 M15-V；自动触发与完整交付报告未实现。

## 已完成批次（2026-12-15，一期）：M14 唯一公共群聊本地核心

- `poc/chat/public_chat.py`：单房间 `QUANT-PUBLIC` 公共群聊核心，宿主解析 `Sender`（`agent`/`human`/`system`），消息按房间序号持久化；支持 `text` + 十一类结构化卡片（最小字段校验、文本不得带卡片）、对象引用（`(object_type, object_id, strategy_version)` 去重与版本绑定）、@指定与 @所有 提及解析及定向分发（发送者不自发）、研究议题与消息计数/状态、已读状态与未读、按关键词/Agent/项目/策略版本/实验/类型/议题/执行状态/重要程度/时间窗口组合检索，以及同事务 `chat.message.posted` Outbox 事件。
- 证据：`tests/unit/test_m14_public_chat.py` 8 项（2.91s，p311）；全量 `pytest tests/unit -q`（p311，`--basetemp %TEMP%\aqs-pytest-full43`，`-p no:cacheprovider`）→ 693 passed / 97.47s / exit 0；ruff check/format 通过；OpenSpec `m14-public-chat-core` 严格校验通过（任务 1.1；1.2 真实 Chat Service/WS/前端与权限过滤、1.3 自然语言指令与审批回执联验保留开放）。仍为本地 SQLite 机制，不涉及模型调用、真实身份源或真实部署。

## 已完成批次（2026-12-15，一期）：M14 本地 Chat Service 与 WS 事件网关

- `poc/chat/public_chat_service.py`：`create_app(...)` 用 FastAPI 包装 `PublicChat`，提供房间/成员/消息分页/发送/议题/议题详情/检索/未读/已读端点（`/api/chat/*`）；发送者由服务端固定为本地人类成员 `HUMAN-LOCAL`，请求模型 `extra="forbid"` 拒绝自报 `sender_id`；`/ws/events` 建立时返回 `chat.room.ready` 当前游标，之后从 `aqs_outbox_events` 增量推送 `chat.message.posted`，重连不重放历史。`scripts/run_chat_service.py` 用于回环地址启动（默认 127.0.0.1:8765，`artifacts/public-chat.sqlite3`）。
- 证据：`tests/unit/test_m14_public_chat_service.py` 6 项通过（5.00s，p311）；全量 `pytest tests/unit -q`（`--basetemp %TEMP%\aqs-pytest-full44 -p no:cacheprovider`）→ 699 passed / 97.11s / exit 0；ruff check/format 通过；OpenSpec `m14-public-chat-core` 新增任务 1.4 已勾选并严格校验通过。
- 依赖：使用 p311 已装 FastAPI 0.163.2（MIT）、uvicorn 0.54.0（BSD-3-Clause）、websockets 17.4（BSD-3-Clause），未新装包；`pyproject.toml`/`uv.lock` 尚未声明，需在远端环境同步前补声明。
- 边界：本地机制，前端群聊窗口、权限过滤、重连去重、命令执行与回执仍属任务 1.2；未涉及真实身份源/真实部署/真实订单。

## 已完成批次（2026-12-15，一期）：M14 前端公共群聊窗口与 M04 结论入群

- 后端：`PublicChat` 新增 `message(message_id)` 与 `messages(latest=True)`/`before_sequence` 分页（互斥校验）；`poc/scheduler/discussion_chat.py` 的 `publish_conclusion` 把闭合讨论由总指挥发布为 task_card（discussion/task 引用、@ 参与者、按引用幂等；无任务草稿发文本+discussion 引用）。
- 前端：`frontend/src/chat.ts`、`useChat.ts`、`ChatPanel.tsx` 悬浮公共群聊（跨中心保持打开与草稿、最新页/加载更早、WS 事件按序号补拉去重、卡片字段展示、只提交正文由服务端定身份）；`main.tsx`、`style.css` 接入；`frontend/test/fixture-server.mjs` 提供合成聊天 HTTP/WS 夹具，`frontend/test/chat.spec.ts` 4 项。
- 证据：`tests/unit/test_m04_discussion_chat.py` 5 项、`tests/unit/test_m14_public_chat_service.py` 14 项组内通过；全量 `pytest tests/unit -q`（p311，`--basetemp %TEMP%\aqs-pytest-full45 -p no:cacheprovider`）→ 703 passed / 95.97s / exit 0；`npm run build` 通过，`npx playwright test` 20 passed（45.8s）；ruff format/check 通过；`m14-public-chat-core` 新增任务 1.5 已勾选、`m04-task-state-machine` 新增任务 10.1 已勾选，严格校验通过。

## 已完成批次（2026-12-15，一期）：M14 聊天管理指令到类型化任务操作

- `poc/chat/command_gateway.py`：`parse_commands` 确定性解析 `创建任务/调整任务/暂停任务/查询任务`（支持 `P0–P6` 与中文优先级名，`；`/`;`/换行分隔复合指令先全量解析，任一失败整体拒绝）；`LocalChatCommandGateway.handle` 仅接受宿主验证的人类消息，逐操作调用范围回调并在本地 M04 任务日志执行创建/调优先级/暂停/查询，回写 `SYSTEM` 的 `control_card`（命令 ID、操作 ID、风险 `CMD-L0/L1`、任务与来源消息引用、执行状态）；`所有/全部任务` 批量指令返回 `pending` 待人工确认且不做变更。
- `poc/chat/public_chat_service.py`：`create_app(..., tasks_database=...)` 可选接入本地任务日志并在人类文本消息提交后自动执行管理指令；未配置时行为不变。
- 证据：`tests/unit/test_m14_chat_commands.py` 7 项通过（6.72s，p311）；全量 `pytest tests/unit -q`（p311，`--basetemp %TEMP%\aqs-pytest-full46 -p no:cacheprovider`）→ 710 passed / 105.55s / exit 0；ruff check/format 通过；`m14-public-chat-core` 新增任务 1.6 已勾选、1.3 缩窄保留开放，严格校验通过。
- 边界：确定性规则解析（非模型自由语义）、本地任务日志合成执行；审批绑定、真实后台执行回执与盲测权限过滤仍开放（任务 1.2/1.3）。

## 已完成批次（2026-12-15，一期）：M12 本地只读总览网关

- 代码：`poc/dashboard/overview_service.py`、`scripts/run_dashboard_service.py`；测试：`tests/unit/test_m12_dashboard_service.py` 4 项通过（5.48s）。
- 功能：`/api/v1/dashboard/overview` 从本地研究 SQLite 返回真实计数与单调修订号；`/api/v1/dashboard/events` 在变化时推送 `overview.invalidated`；同一 loopback 源可挂载聊天 API 与 `frontend/dist`。
- OpenSpec：`openspec/changes/m12-readonly-console/` 任务 1.6 已勾选，2.1 缩窄保留（正式授权与其余中心未接）。
- 边界：无鉴权本地运行；其余九中心页面仍为导航壳。

## 下一批（未实施）

- 一期多 Agent 交流协作：只读控制台/中心页接线本地研究数据（research/data/memory 等中心）、审批与执行回执联验（CHAT-009）、自然语言查询研发状态（CHAT-007 本地规则切片）；个人量化研究主线继续按本地数据→实验→回测→回放→记忆→报告推进 READY 薄切片。

## 已完成批次（2026-12-14）：M02 分阶段安全恢复
M02-01/M02-A、SEC-010/011/012、AT11/12、SAFE-UI-49/50/52 的机制部分已实现并本地验证：`control.py` 新增持久化 `RECOVERING` 与 `safety_service_release_ack`，`begin_recovery`（证据摘要入哈希链审计、推进围栏、写待释放回执）→`confirm_released`（逐服务围栏确认）→`finalize_recovery`（全部释放才 RUNNING）；`abort_recovery` 重入 STOPPING 要求新停止确认；重启保持 RECOVERING；`application.py` 支持中断续跑并三处重验授权。证据：`tests/unit/test_m02_phased_recovery.py` 6 项、`pytest tests/unit` 531 passed、MySQL 5 项、全量 `tests/integration` 35 passed、Ruff 变更文件通过、OpenSpec `m02-recovery-evidence` 严格校验通过（任务 3.5；3.2 保留 B07/真实证据源/部署部分）。仍为合成证据与本地 PoC，AT11 保持 PARTIAL。

## 已完成批次（2026-12-14）：本地日线回放回撤自动暂停
- `poc/replay/local_daily_replay.py` 新增 `max_drawdown_pct`：按收盘价估值跟踪峰值权益，回撤达阈值后暂停后续订单并保留持仓；测试 2 项，全量 647 passed；OpenSpec `m09-synthetic-replay-clock` 7.5。正式风控与实时行情仍开放。

## 已完成批次（2026-12-14）：运行中任务检查点迁移动态全局模式
- 新增 `poc/scheduler/mode_migration.py` 的 `ModeCheckpointGate`：安全检查点写入当前全局模式修订号（`Task.mode_revision`），紧急停止立即阻断；测试 `tests/unit/test_m04_mode_checkpoint.py` 3 项，全量 645 passed；OpenSpec `m04-task-state-machine` 9.2 与 `m02-global-operation-mode` 2.1 记录本地切片。受保护身份与正式 AUT-013 接线仍开放。

## 已完成批次（2026-12-14）：M04 有界研究讨论
M04-01/CHAT-UI-11/26/AGT-008 的机制部分已实现并本地验证：`poc/scheduler/discussion.py` 提供声明议题/目标/结束条件与参与身份的讨论会话，单次上限五轮、每轮上限八条发言；每轮无新增证据或重复既有结论即阻断并交回总指挥，阻断后继续发言被拒绝；A00 闭合结论、按十身份路由生成结构化任务草稿、审计方发言保留为分歧；SQLite 四表持久化并在同事务追加 `synthetic.discussion.*` 有序事件。证据：`tests/unit/test_m04_task_discussion.py` 9 项、`pytest tests/unit` 540 passed、Ruff 变更文件通过、OpenSpec `m04-task-state-machine` 严格校验通过（任务 7.1；8.1 保留定向分发/费用记账/实际建任务/人工干预接线）。仍为纯本地合成机制。

## 已完成批次：M04 七级优先级与幂等去重（2026-12-14）

- `poc/scheduler/task_state.py`：新增 `Priority`（TASK-P0 安全 → P6 后台优化，对应 `docs/modules/resources.md:727-776`）与 `Task.reprioritize`（终态任务拒绝调整）。
- `poc/scheduler/task_journal.py`：`create(priority=…, dedupe_key=…)` 校验优先级与幂等键，同一未完成工作的重复创建复用既有任务（不新增行/事件）；`aqs_synthetic_task_dedupe` 记录键到任务映射；`claim_next(worker_id, now)` 按优先级再就绪时间领取且自动跳过依赖未成功、额度耗尽的候选；`set_priority` 仅接受 `AgentId.A00`，CAS 后追加 `synthetic.task.priority_changed` 事件；旧快照缺 `priority` 时按“进行中研发”读取。
- 验证：`tests/unit/test_m04_task_priority.py` 6 项；M04 相关 48 passed；全量 `pytest tests/unit` 546 passed（p311，32.72s，`--basetemp %TEMP%\aqs-pytest-full4 -p no:cacheprovider`）；ruff format/check 通过。仍为本地 SQLite 合成机制，无真实 Worker、预算联动或跨模块调度公平性。

## 已完成批次：M09 回放完成摘要接入 G7-A 证据（2026-12-14）

- `poc/replay/synthetic_runtime.py`：新增 `completion_digest(run_id, *, account_id)`。复验冻结计划摘要后，要求全部时点已消费、回执序号 1..N 连续、账户绑定一致，再对计划摘要/版本/回执/账户现金、已实现盈亏、持仓、账本条目数取 SHA-256；未完成、账户不符或回执缺口一律拒绝。
- 证据：`tests/unit/test_m09_m10_replay_admission.py` 4 项；全量 `pytest tests/unit` 550 passed（p311，39.72s）；ruff format/check 通过；OpenSpec `m09-synthetic-replay-clock` 任务 7.1、严格校验通过。该摘要已可作为 `Gate.G7_A` 工件提交 M10 结构校验，但 M15 交接的 `replay_digest` 仍来自回放时钟，切换需后续显式改装；正式 G7-A 判定与真实撮合仍开放。

## 已完成批次：M15 交接绑定 M09 运行时完成摘要（2026-12-14）

- `poc/research/synthetic_research_handoff.py`：`SyntheticResearchHandoff` 新增成对参数 `runtime`/`replay_account`；配置后 G7-A 工件必须等于回放运行完成摘要（绑定计划、回执与账户账本），仅时钟计划摘要被拒；未配置时保持旧契约。
- 证据：`tests/unit/test_m15_synthetic_research_handoff.py` 8 项；全量 `pytest tests/unit` 551 passed（p311，35.77s）；ruff 通过；OpenSpec `m15-synthetic-research-handoff` 任务 3.6、严格校验通过。默认接线仍接受计划摘要，正式统一留待 M15-V。

## 已完成批次：M08 审计绑定回放运行时 + M09 缺行情阻断（2026-12-14）

- M08：`poc/audit/synthetic_review_service.py` 的协调器可成对绑定 `runtime`/`replay_account`；`review(..., replay_run_id=...)` 时 G7-A 由运行时完成摘要派生，调用方摘要不符/回放未完成/未登记一律拒绝。测试 `tests/unit/test_m08_audit_runtime_g7a.py`。
- M09：`poc/replay/synthetic_runtime.py` 的 `advance_tick` 在携带成交时要求冻结快照含该标的行情点，缺失即阻断并整体回滚。测试 `tests/unit/test_m09_replay_missing_market_data.py`。
- 证据：全量 `pytest tests/unit` 560 passed（p311，72.75s）；ruff 通过；OpenSpec `m08-synthetic-blind-exposure` 6.1、`m09-synthetic-replay-clock` 8.1，strict 校验通过。

## 已完成批次：M05→M09→M08→M10→M15 合成贯通（2026-12-14）

- 新增 `tests/unit/test_synthetic_research_loop.py`：冻结 PIT 快照驱动回放运行时（含成交）→ 完成摘要经审计协调器派生 G7-A → M10 晋升 → M15 档案导出；覆盖回放未完成、调用方摘要绕过两个反例。
- 证据：全量 `pytest tests/unit` 563 passed（p311，39.11s）；ruff 通过；`m15-synthetic-research-handoff` 任务 4.1 + spec 场景，strict 校验通过。合成接线证据，不构成资格或 M15-V。

## 已完成批次：M02 全局运行模式权威（2026-12-14）

- `poc/security/control.py` 新增持久化全局模式（全自主研发/人工指导/人工审批）、生效范围、修订号与 `MODE_CHANGE` 审计；`poc/security/application.py` 的 `switch_global_mode` 仅人工管理员可调且须显式确认。
- 新增 OpenSpec 变更 `m02-global-operation-mode`（任务 1.1 已完成，2.1 效果级拦截与任务迁移待受保护身份/部署）。
- 证据：`tests/unit/test_m02_operation_mode.py` 6 项；全量 `pytest tests/unit` 569 passed / 45.45s；ruff 与 strict 校验通过。M04 任务 9.2 仍需在模式效果拦截与任务迁移就绪后补验。

## 已完成批次：M02 预算预警与低优先级限制（2026-12-14）

- `poc/budget/ledger.py` 增加 75% 预警、90% 受限、100% 耗尽三档状态与 `usage()` 查询；受限层级拒绝低优先级预留并继续允许高优先级工作；零额度直接报告耗尽。
- 新增 OpenSpec 任务 `m02-independent-control-budget` 5.1（已勾选）与对应 Scenario；`openspec validate --strict` 通过。
- 证据：`tests/unit/test_budget_usage_states.py` 6 项；全量 `pytest tests/unit` 575 passed / 36.46s。熔断后的任务停止与安全状态保存（BUD-012）待独立控制接线。

## 已完成批次：M02 预算耗尽熔断与恢复（2026-12-14）

- `poc/budget/ledger.py` 新增 `aqs_budget_circuits`：结算使任一级达到上限即写熔断行，熔断期间拒绝所有新预留；人工把上限提高到已用额度之上后关闭熔断（相等不关闭）；`circuit()` 供控制台查询。
- 新增 OpenSpec 任务 `m02-independent-control-budget` 5.2 与三个 Scenario；strict 校验通过。
- 证据：`tests/unit/test_budget_circuit.py` 5 项；全量 `pytest tests/unit` 580 passed / 41.55s；MySQL 预算集成 3 passed / 102.22s。自动任务停止与通知仍待独立控制接线。

## 已完成批次：M02 研发成本归因（2026-12-14）

- `poc/budget/ledger.py` 新增 `attribution(tier, *, since, until)`，按层级与范围键汇总窗口内已确认费用；未结算预留与结果未知费用不计入。
- 新增 OpenSpec 任务 `m02-independent-control-budget` 5.3 与两个 Scenario；strict 校验通过。
- 证据：`tests/unit/test_budget_attribution.py` 3 项；全量 `pytest tests/unit` 583 passed / 48.86s；MySQL 预算集成回归 3 passed / 100.78s。BUD-010 效率评价仍需真实研究指标。

## 已完成批次：M02 审批模式付费调用拦截（2026-12-14）

- `poc/security/paid_call.py` 的 `PaidResearchGate.authorize` 组合全局模式权威、绑定批准账本与预算账本：审批模式必须引用已批准、未过期、额度覆盖的绑定批准，随后才做原子预留。
- OpenSpec `m02-global-operation-mode` 任务 2.2 勾选，新增「审批模式拦截付费调用」Requirement（3 Scenario）；strict 校验通过。
- 证据：`tests/unit/test_m02_paid_call_mode.py` 6 项；全量 `pytest tests/unit` 589 passed / 49.71s。真实订单/L3 升级拦截与任务迁移仍在 2.1。

## 已完成批次：M05 本地日线数据接入（2026-12-14）

- 用户提供 `D:\操盘\_bt\data` 日线数据（见 `DATA-SOURCES.md`）；新增 `poc/data/local_daily.py` 把导出的日线 CSV 冻结为 PIT 快照，日线在当日 15:00 收盘后才可用。
- OpenSpec `m05-synthetic-pit-snapshots` 任务 2.0 勾选并新增「本地日线导出接入为 PIT 快照」Requirement（3 Scenario）；strict 校验通过。
- 证据：`tests/unit/test_m05_local_daily_ingestion.py` 5 项（含真实文件冒烟）。正式 DATA-01–09 授权/日历验收仍在 2.1/2.2（B05）。

## 已完成批次：M07 本地日线驱动固定收盘夹具（2026-12-14）

- `poc/backtest/local_daily_close.py` 把 `D:\操盘\_bt\data` 的日线 CSV 切成逐日 PIT 快照并交给既有收盘夹具，成交只在下一次收盘，价格按分币整数刻度。
- OpenSpec `m07-synthetic-pit-accounting` 任务 3.5 勾选、新增「本地日线可直接驱动固定收盘夹具」Requirement（2 Scenario）；strict 校验通过。
- 证据：`tests/unit/test_m07_local_daily_backtest.py` 5 项（含真实 CSV 区间冒烟）。正式双引擎与 AT04/BT-003～014 仍在 2.1。

## 已完成批次：M06 本地日线登记实验（2026-12-14）

- `poc/research/local_daily_experiment.py` 把本地日线区间冻结成 M06 协议输入，登记协议与尝试后运行 M07 固定收盘夹具，完成结果以证据摘要写回同一登记库；重复请求幂等，参数冲突拒绝。
- OpenSpec `m06-synthetic-experiment-register` 任务 3.3 勾选、新增「本地日线可登记为一次可复跑的研究尝试」Requirement（2 Scenario）。
- 证据：`tests/unit/test_m06_local_daily_experiment.py` 4 项（含真实 CSV 区间冒烟）。正式研究资格与八维评价仍在后续任务。

## 下一批（未实施）

用户要求（2026-12-14）：按 `MASTER_TODO.md` 顺序逐项执行，每项完成且单元测试通过后才进入下一项，遇阻塞直接反馈原因、不得跳项。当前 `MASTER_TODO.md` 仓库整理区行19（PRD 196 项逐项对账）与行20（凭证/全历史、配置与供应链安全扫描，见 `docs/SECURITY-SCAN-REPORT.md`）均已完成；下一项为行21（M02–M17 正式集成、可靠性、安全和发布验收；M17-V 仍未通过），受 B02/B04/B05/B07 及正式验收能力缺失阻塞，按用户顺序执行要求须报告阻塞原因、不得跳项。此前关键路径：M09→M08→M10→M15 合成业务接线与 M04 回归闭合中可独立交付的薄切片，逐项核对 `MASTER_TODO`、`docs/PRD-REQUIREMENT-TRACE-INDEX.md` 与对应 OpenSpec tasks；不重复已通过的 551 单元/35 集成测试，除非受影响回归。AUT-013 三种自主运行模式（`m04-task-state-machine` 任务 9.2）与 M04-01 余额项依赖 M02 全局模式权威与受保护身份，保持开放。B02/B04/B05/B07 仍阻断正式发布与受保护身份部署，不阻断独立合成开发。

## 硬约束与工作方式
D01–D10 优先：十 Agent、十大中心、唯一公共群聊、六类动态流；V1 授权历史数据与历史回放、G1–G6+G7-A+R，G7-B/G8 延期；禁止真实交易，默认付费预算 0，独立安全/审计不可绕过。B02/B04/B05/B07 OPEN。真实数据/模型、付费、重大架构、敏感权限须按规则确认。每批 5–8 个小任务或 1–3 个大任务，实际修改和测试后集中提交一次；当前为纯本地环境，默认不推送（推送仅在用户明确要求时进行，见 `AGENTS.md` 本地开发与提交节奏）；文档-only 路径忽略。不得 force push、重置用户修改或伪造证据。未验证不勾选，记录命令/退出码/证据，更新 OpenSpec 与进度；不重复历史无变化测试。优先原始需求逐项完成而非提交次数。会话结束前留真实检查点。


## 仓库整理接管增量（2026-12-13；基于 develop 实测）

### 基线与边界
- 从远端重新核对 `develop`：`3f44d3328900d55f4eeadc063192fa4e087b8e82`；远端回读仍为同一 SHA。使用独立干净 worktree `C:\Users\hbq\.codex\worktrees\repo-cleanup\aqs-poc`。原工作区位于 `master` 且有未提交改动，未触碰、清理、复制或提交；本轮不合并分支。
- 远端 `develop/main/source-import` 树及本地可见 Git 历史均没有 `docs/modules/`；已从同一工作区原始资料目录恢复11份副本并逐文件SHA-256核对（见 `docs/modules/README.md`）。研发工作台V1.0原文、完整目录版本历史及未知附件仍未恢复；不能从PRD/SAD摘要反推缺失内容。
- 本地 OpenSpec 锁定包实际版本 2.4.0；CLI `list --all --json` 在本分支解析到 **25 个开放变更和1个归档变更**（不是此前文档记载的2个归档）。归档目录中的唯一变更任务全完成；其余不因结构整理而归档。

### 本轮整理与验证证据
- `conda run --no-capture-output -n p311 python -m pytest tests/unit -q --tb=short --basetemp .pytest_cache/isolated-run`：Python 3.11.17，**525 passed，exit 0**。系统 Python 3.12 下 pytest 临时目录异常的尝试为无效环境结果，不列为项目失败或通过；不以此覆盖 p311 结果。
- `frontend`: Node v22.23.1、npm 10.9.8；`npm ci` exit 0，`npm run build`（含 `tsc --noEmit`）exit 0，Vite production build 成功。`npm audit`：0 vulnerabilities。
- `python scripts/validate_skills.py` exit 0：12/12 项目技能有效。
- 固定 OpenSpec 2.4.0：`openspec validate --all --strict --no-interactive --report findings` 初次发现 M07/M10 tasks 分组编号警告及 M11 重复任务编号；只做编号/标题结构修整，没有勾选任何验收。修整后同命令 **26/26 passed、0 findings**。验证只代表 OpenSpec 结构/元数据，不代表任务或模块验收。
- 全仓 Markdown 本地链接扫描覆盖 223 个 Markdown 文件：除 `S1-01-MYSQL-REPORT.md` 中15条证据相对链接外，其他本地目标通过。被引用证据文件在原 `master` 工作树存在，但不在本次远端 `develop` 快照；不把报告中的历史测试声明当成当前 develop 可复核证据，也未从含本地改动的 master 复制文件。详见 B10。纯扫描器没有解析 Markdown 引用语法的全部扩展（如引用式链接），结果是静态检查而非渲染验收。
- OpenSpec 本地工具目录 `npm audit` 报告 **3 high / 0 critical**（`@fission-ai/openspec` 依赖树含 `skills`、`tar`）。建议修复为降级 2.0.0，与锁定的2.4.0冲突；本轮未盲目降级/升级工具。前端生产依赖审计为零。详见 B09。
- Gitleaks/Detect-Secrets 扫描：**NOT_RUN**（工具不可用；`detect_secrets` Python 模块未安装）。没有读取 `.secrets` 内容；未得出“全历史无秘密”结论。全 Git 历史扫描亦未执行。正式集成/系统验收、安全发布审核及 M17-V 仍为 NOT_RUN/未通过。

### 改动范围与当前结论
- 本轮仅调整三个开放 OpenSpec tasks 文件的分组/重复编号，使固定 CLI 严格结构验证通过；未更改需求、实现、任务完成勾选或归档状态。
- 先前 p311 单元测试与前端构建通过只是各自范围的工程证据。M00/M01仍仅为限定 PoC；M02–M16验收未闭合；M17-V **未通过**。不宣布仓库全面清理或 V1.0 交付完成。
- 整理记录提交 `8f8b1275b2340e98191d1ecb4e9c5e3811a09002` 已推送；`git fetch` 后本地 HEAD、`origin/develop` 与 `git ls-remote` SHA 一致，工作区干净。该提交仅更改 Markdown 与 OpenSpec 文件，CI workflow 的 `paths-ignore` 明确跳过 Markdown、`docs/**`、`openspec/**`，故本次 **未触发 CI（NOT_RUN）**。GitHub API 查询返回404且 gh CLI 未认证，无法独立读取 Actions 页面；不宣称CI通过。禁止强推、历史重写或合并 main。

### 下一步
1. 逐项审查 MASTER_TODO 与 25 个 OpenSpec 开放变更的需求编号、代码、真实测试/证据和状态，不把 `tasks.md` 勾选等同验收；先处理引用证据缺失和规划器状态对账。
2. 对恢复的11份模块规格逐项核版本适用性并映射；向原始资料保管方确认研发工作台 V1.0 全文、完整目录清单/版本历史及未知附件。
3. 复核 `.tools/openspec` 的 `tar@8.1.8` override 随上游版本更新的兼容性；完成全仓/历史凭证扫描及配置安全检查。
4. 继续 M02/M03 中 READY 的独立任务，按原编号写实现、回归、报告；受保护身份、真实数据/模型授权、发布供应链及其他外部阻塞单独保留。
5. 只有完成全面内容对账、链接/安全扫描、正式集成和 M17-V 验收后，才可签发最终交接。


## 本地整理续跑检查点（2026-12-13；尚未提交/推送）

- 当前整理工作树：`C:\Users\hbq\.codex\worktrees\repo-cleanup\aqs-poc`，`develop` HEAD `5e4bf13e20f1198114c703e28157f6a46a784500`。本轮初次 `git fetch` 遇 TLS EOF；使用 HTTP/1.1 重试成功，实时刷新后的 `origin/develop` 与 HEAD 同为该 SHA。随后 `git ls-remote` 再遇 TLS EOF。
- 已在此 worktree 恢复 `S1-01-MYSQL-REPORT.md` 的15个历史证据目标及本地校验 README；逐项 SHA-256 对源文件一致，链接检查 228个 Markdown/HTML 文件、0缺失相对目标。来源 master 的未提交工作区未更动。B10 仅本地待提交，不关闭远端阻塞。
- 本轮验证：p311 Python 3.11.17 `pytest tests/unit -q --basetemp artifacts/pytest-tmp`：525 passed / exit 0；前端 Node 22.23.1 `npm ci` 和 `npm run build`：exit 0；技能验证 12/12；OpenSpec CLI 2.4.0 全量严格验证 26/26、0 findings；`git diff --check` exit 0。完整限定、失败尝试及命令见 `DEVELOPMENT_PROGRESS.md` 最新段。
- 当前状态不是 V1.0 完成：M02–M16未全部验收，M17-V未通过；模块规格副本已在本地恢复但未提交；研发工作台 V1.0 全文仍缺失（B04），B09本地依赖树风险已缓解（升级复核待做），B10远端缺失仍开放。此次本地未提交，无 CI；没有任何远端推送。
- 后续：完成本地差异/来源复核与独立快照链接回归；按需继续 OpenSpec—代码—证据状态对账。继续更新本 handoff、进度和阻塞台账。绝不触碰原 `master` 工作区的未提交/未跟踪内容。

## 本地仓库整理续跑（2026-12-13；按用户要求暂不提交）
- 用户明确要求：仓库整理完成前在本地准备；完成后不要立即提交，等待用户清空 GitHub 仓库后再另行确认提交。不得推送、不得自行清空远端。
- 整理 worktree `C:\Users\hbq\.codex\worktrees\repo-cleanup\aqs-poc`，分支 `develop`，HEAD/已刷新 `origin/develop` 均为 `5e4bf13e20f1198114c703e28157f6a46a784500`。此前继续核查时仍只有预期本地整理改动，无其他会话冲突；原 `master` 工作区不触碰。
- 新验证：临时目录隔离安装 `@fission-ai/openspec@2.4.1`，版本查询成功；在项目目录运行 `validate --all --strict --no-interactive --report findings`，26 items passed、0 failed。临时依赖 `npm audit` 仍报3 high / 0 critical，故不升级、不覆盖、不降级固定CLI；B09保持OPEN。
- 整理根 `.gitignore` 中重复的导入目录规则，保留原忽略语义和本地工具/工件忽略边界；无文件删除。
- 证据关键词扫描只发现 `20261212-runtime-blocker.md` 文字说明曾本地读取 secrets、未输出；未发现匹配的凭证格式。该启发式结果不能替代全面秘密扫描。Gitleaks/Detect-Secrets、全Git历史秘密扫描仍 NOT_RUN。
- 尚未达到“仓库全面整理完成”：模块规格副本已恢复且有哈希清单（见 `docs/modules/README.md`）；研发工作台 V1.0 原文仍缺失（B04）；B09依赖安全告警和 B10证据远端缺失仍开放；全面配置/安全审计、集成测试、M17-V均未完成。当前变更仅在本地，未提交、未推送。
- 下一步：复查 `.gitignore` 语义、所有差异与新增证据；重新运行 Markdown/HTML 内链扫描、OpenSpec严格校验、技能检查及 `git diff --check`；按实际结果更新检查点。整理完成后停在未提交状态，等待用户通知远端已清空并明确后续提交/同步方式。

### 本地整理验证补记
- 最近静态校验：228份 Markdown/HTML，58条本地相对链接，缺失0；9 JSON、31 YAML（含 Docker Compose `!reset` tag）、1 TOML语法解析通过；`.gitignore` 关键秘密/工件忽略规则逐项检查通过；项目技能12/12，OpenSpec严格验证26/26，`git diff --check`通过。
- 未重跑此前已通过的525 Python单测与前端构建，因为新增改动限于 `.gitignore` 与文档；CI无触发。全历史秘密扫描、安全工具扫描仍 NOT_RUN。
- 现在仍只是本地预备整理，未提交/推送；等待用户清空GitHub仓库后再按用户指示处理提交。不可将“整理文档/静态检查通过”描述为M17-V或仓库全部业务验收完成。
- OpenSpec初步状态盘点（官方 CLI 2.4.0）：25个 active changes、1个 archived；active tasks共161项，其中110已勾选、51未勾选，4项变更全勾选。此为checkbox元数据，不是需求/代码/测试验收；MASTER_TODO按里程碑聚合也不能直接视为逐任务等价。完整逐项追踪仍是整理未完成事项，保持所有现状，不据此关闭验收或归档。
- 文档/入口复核：文件哈希未发现完全重复 Markdown；root README 为正式入口、PROJECT_README 为迁移指引，B2.1/B2.2 INSTALL 是安装包历史说明。scripts 内工具至少有测试/报告/脚本引用或为规划器/验证器；未发现可安全删除的废弃脚本，因此均保留。


## 对账续跑检查点（2026-12-13；未提交/未推送）
- 本轮核对 OpenSpec M02 recovery 变更的 scope/tasks 与应用层、证据验证器、控制事务及对应测试。确认当前实现会在证据/权限通过后由 STOPPED 直接转 RUNNING；没有持久化 RECOVERING 和逐服务分阶段释放。
- 该缺口已由现有 OpenSpec 3.2 明确保留为 PARTIAL/BLOCKED，并列出 B07身份/证据/受保护部署及 M04/M06/M09出口联动补验条件。它不是隐藏的代码/任务状态冲突；不得勾选3.2或据此关闭变更。此轮未改业务代码、未重跑测试。
- 全部25个开放变更的逐项需求—代码—测试—证据对账仍未完成。下一步从 M02 其余开放变更及其外部阻塞映射继续，并在每个切片仅依据可核实证据修正状态；保持本地未提交，远端仓库由用户处理。


## 最新续跑检查点（2026-12-13；本地未提交）
- 已重新确认整理 worktree 位于 `develop`，HEAD `5e4bf13e20f1198114c703e28157f6a46a784500`，与当前 `origin/develop` 跟踪状态一致；本轮所有修改仍仅在本地，未提交、未推送。
- B09 本地缓解已固化：`.tools/openspec/package.json` 增加 `overrides.tar=8.1.8` 并重建锁文件。Node v22.23.1 / npm 10.9.8；`npm ls @fission-ai/openspec skills tar` 确认 OpenSpec 2.4.0 → skills 1.9.0 → tar 8.1.8；`npm audit --json` 0 漏洞；CLI 版本仍2.4.0；在仓库根以严格模式验证 OpenSpec 26/26通过。该缓解不等于完整供应链审计，也需在上游版本更新时复核。
- 修正文档中 B09 状态与工具链事实不一致的旧表述；B04规格原文完整性与B10远端证据可移植性仍开放。
- 缺失历史证据引用的逐项清单见 [`OPENSPEC-EVIDENCE-PORTABILITY.md`](OPENSPEC-EVIDENCE-PORTABILITY.md)：25个开放变更中，78条已勾选路径引用有21条指向不可达的忽略工件。未逐份通过敏感信息/授权审查前不恢复、不跟踪。下一步完成OpenSpec需求—实现—测试/报告对账及全仓路径、配置、差异复核。Gitleaks/全Git历史扫描、正式系统验收和 M17-V 未执行/未通过，不可宣称最终交付。

### 本轮续跑验证结果
- 最新 fetch 后 `develop` 与 `origin/develop` 同为 `5e4bf13e20f1198114c703e28157f6a46a784500`；所有整理成果保持本地未提交/未推送。
- OpenSpec 安全工具复现：在 `.tools/openspec` 执行 `npm ci --ignore-scripts --no-audit --no-fund` exit 0（61 packages）；`npm audit --json` 0 vulnerabilities；`openspec --version` 2.4.0；根目录严格验证26/26通过。依赖树经 tar 8.1.8 override 缓解，非完整供应链审核。
- `p311` `pytest tests/unit -q --tb=short --basetemp artifacts/pytest-tmp`：525 passed（30.80s）；前端 `npm ci`、`npm run build`（tsc+Vite）及 npm audit：exit 0、构建成功、0 vulnerabilities。
- 链接与配置：241 Markdown/HTML、62相对链接、0缺失；8 JSON、30 YAML、1 TOML语法通过。主 Compose 和候选 Compose overlay 与基础文件合并后的 `docker compose config --quiet` 均通过。技能验证12/12；`git diff --check`通过。
- 全历史秘密扫描、gitleaks/detect-secrets（本机未安装）、M02–M16正式集成与 M17-V 仍NOT_RUN/未通过。发现的21条 OpenSpec 忽略工件引用已单独列在 [`OPENSPEC-EVIDENCE-PORTABILITY.md`](OPENSPEC-EVIDENCE-PORTABILITY.md)，未盲目复制。
- 根目录有一个遗留未跟踪、空 `package-lock.json`，根目录无 `package.json`；未删除或把它当依赖锁。整理范围与未提交清单见当前 `git status`。

## 本地数据

`D:\操盘\_bt\data` 有用户提供的 A 股日线（5,928 只 pkl + 37 个 CSV 元数据），位置/格式/读取限制/使用边界见
[DATA-SOURCES.md](DATA-SOURCES.md)。默认仍用合成夹具；需要真实行情切片时直接读该目录，不复制进仓库。

## 已完成批次（2026-12-14）：本地日线全链路
- `tests/unit/test_local_data_research_loop.py` 串起 CSV→M05→M06→M07→M09→M08→M10→M15；回放完成摘要作为 G7-A，登记实验证据可复现。
- 边界：合成夹具与本地导出数据，不构成资格或真实成交。

## 已完成批次（2026-12-14）：A股日线交易约束切片
- `poc/backtest/local_daily_constraints.py` 提供涨跌停价（按板块/ST 与分币四舍五入）、交易日分类（停牌/涨停/跌停/正常，含买卖可行性）、真实 CSV 逐日分类与 T+1 库存（FIFO）；测试 `tests/unit/test_m07_local_daily_constraints.py` 6 项，全量 `pytest tests/unit` 624 passed。
- 边界：尚未接入撮合/回测循环；历史制度、ST 标记、新股无涨跌幅期与期货规则仍属 M07-02 正式验收。

## 已完成批次（2026-12-14）：本地回放接入 A 股买入约束
- `poc/replay/local_daily_replay.py` 的 `run_local_replay` 默认在涨停/停牌日跳过买入（`enforce_constraints=True`），正常日与既有行为不变；测试 9 项，全量 `pytest tests/unit` 626 passed。M07 固定收盘夹具尚未接入。

## 已完成批次（2026-12-14）：固定收盘夹具接入 A 股交易约束
- `accounts_at_next_close` 支持每步可买/可卖，`run_local_close_backtest` 传入真实分类：涨停/停牌不买、跌停/停牌不卖，待成交目标顺延；测试新增 2 项，全量 `pytest tests/unit` 628 passed。T+1 尚未接入夹具（夹具当前不产生同日双向成交）。

## 已完成批次（2026-12-14）：档案按持久记录重放校验
- `SyntheticDossierExporter.verify_replay` 在常规校验后按导出时间从资产/评审账本重新导出并逐字节比对，识别重算摘要的伪造与被失效事件改变的陈旧档案；`SyntheticResearchDelivery.deliver` 改用重放校验；测试新增 2 项，全量 `pytest tests/unit` 630 passed。

## 已完成批次（2026-12-14）：本地日线 walk-forward 样本外评估
- `poc/backtest/local_daily_walk_forward.py`：训练窗口选阈值、测试窗口独立评分、未来 bar 不改早折、确定性证据摘要；测试 3 项，全量 `pytest tests/unit` 633 passed。下一批候选：把 walk-forward 证据作为 G4 工件接入准入/档案链路，或在本地回放增加双向成交（卖出 + T+1/跌停约束）。

## 已完成批次（2026-12-14）：本地回放双向成交与 T+1/卖出约束
- `poc/replay/local_daily_replay.py` 增加卖出：收盘低于阈值且持有多头时卖出并实现盈亏，卖出经 T+1 库存检查；跌停/停牌日不卖出并顺延；测试新增 2 项，全量 `pytest tests/unit` 635 passed。下一批候选：把 walk-forward 证据作为 G4 工件接入准入/档案链路，或把 T+1 库存接入 M07 固定收盘夹具。

## 已完成批次（2026-12-14）：walk-forward 证据接入本地闭环 G4
- `tests/unit/test_local_data_research_loop.py` 增加两折 walk-forward，G4 工件使用 `walk_forward_digest`，全链路评审 PASS；测试 3 passed。

## 已完成批次（2026-12-14）：讨论结论登记任务日志（M04 本地切片）
- `SyntheticDiscussion` 接受 `journal=`；结论含任务类别时登记带七级优先级与幂等键的就绪任务；测试 10 项，全量 `pytest tests/unit` 636 passed。8.1 正式接线仍开放。

## 已完成批次（2026-12-14）：固定收盘夹具接入 T+1 库存（M07 本地切片）
- `accounts_at_next_close` 在启用约束时用 `TPlusOneInventory` 阻止当日卖出，未卖出单位保留至后续交易日；无约束路径不变。测试 1 项，全量 `pytest tests/unit` 637 passed。

## 已完成批次（2026-12-14）：合成订单意图审批模式门禁（M02/M04 本地切片）
- `poc/replay/simulated_order_gate.py`：`ApprovalGatedSimulatedOrderJournal` 在审批模式下校验绑定批准（目标/内容匹配订单意图、已批准未执行未过期），全自主/人工指导直接记录；紧急停止立即生效；测试 `tests/unit/test_m02_order_mode_gate.py` 5 项；全量 `pytest tests/unit` 642 passed / 94.57s；OpenSpec `m02-global-operation-mode` 2.1 本地切片、`m04-task-state-machine` 9.2 仍开放。

## 已完成批次（2026-12-14）：MASTER_TODO V2 基线、M02-A 写入口封闭与 M05 合成质量评价（本地切片）
- 管理基线：MASTER_TODO_V2.md（57 条 M-task 与旧 TODO 一致）成为当前开发管理基线；AGENTS.md、.github/aqs-queue.json 同步 V2 规则与历史队列标注。
- M02-A：poc/security/control.py 默认封闭低层写入口，仅 SafetyControlApplication 或显式 local_fixture=True 可写；	ests/unit/test_m02_control_write_closure.py 3 项；m02-recovery-evidence 3.6，正式身份仍受 B07 阻塞。
- M05：poc/data/synthetic_quality.py 实现合成批次八维质量评价（95/85 两档）、重大缺陷独立否决、隔离与版本化重评，	ests/unit/test_m05_synthetic_quality.py 7 项；m05-synthetic-pit-snapshots 任务 1.3，2.1 正式授权与准入仍受 B05 阻塞。
- 验证：全量 pytest tests/unit 664 passed / 86.78s（p311）；ruff 变更文件通过；OpenSpec alidate --all --strict 27 passed；本批未 commit/push。

## 已完成批次（2026-12-14）：本地腾讯日线质量适配（M05 任务 1.4）
- 用户确认 D:\操盘\_bt\data 来自腾讯证券日线，本地开发先用该数据、整系统完成后再按需补充数据源；DATA-SOURCES.md、BLOCKERS.md B05 已更新（本地开发不再因数据源缺失阻塞，正式授权/再分发与多源补充留待后续）。
- poc/data/local_daily.py 新增 valuate_local_daily，将本地腾讯日线 CSV 冻结为 PIT 快照并生成八维质量报告（来源 TENCENT_DAILY_CSV、血缘为文件 sha256、正式使用恒为否）；	ests/unit/test_m05_local_daily_ingestion.py 共 8 项通过；全量 pytest tests/unit 667 passed / 80.87s；ruff、OpenSpec 27 passed；未 commit/push。

## 一期范围决定（2026-12-14）：受保护身份降为 DEFERRED
- 用户决定一期不做实盘自动化交易、不开放真实订单/资金/对外生产 API，不考虑受保护身份、凭证生命周期、MFA/强认证及受保护部署身份问题；`BLOCKERS.md` B07 已改为 DEFERRED（一期范围外，用户 2026-12-14 决定）。
- 一期不实现真实身份源；依赖真实身份源的正式验收（M02-A 3.2、2.2c、AT11/12 相关正式项等）保持 NOT_RUN/PARTIAL 不冒充通过。本地合成/模拟链路、安全状态机与业务开发不再因身份阻塞。若后续进入实盘自动化、真实订单/资金、生产部署或对外 API，须重新激活 B07。

## 已完成批次（2026-12-14）：独立 R 准入本地切片（M10 局部 G-A）
- 新增 `poc/research/synthetic_r_admission.py` 的 `SyntheticRAdmissionAuthority`：从 `SyntheticReviewLedger` 读取独立复核记录，仅当 PASS 复核精确绑定当前 G1–G6/G7-A 前置摘要、晚于最新前置证据且在有效期内时生成 R 证据并写入追加式哈希链准入记录；否则追加 FAIL 零合格拒绝及原因码；测试 `tests/unit/test_m10_independent_r_admission.py` 16 项通过；全量 pytest tests/unit 683 passed / 87.58s；ruff 通过；OpenSpec m10 spec/tasks 8.1 更新；未 commit/push。
- 正式独立审计部署、可信证据来源与正式研究级资格仍未落实（m10 任务 2.1/2.2 保持 OPEN）；B07 一期 DEFERRED 不阻塞本地合成机制开发。

## 已完成批次（2026-12-14）：独立 R 证据接入研究交付与档案（M10/M15 局部切片）
- `poc/research/synthetic_r_admission.py` 增加 `pass_for_review`（链校验后按复核查 PASS 准入）；`poc/assets/synthetic_research_delivery.py` 可选注入 R 准入权威，复核 PASS 后以同一冻结证据生成 R 记录并返回 `r_evidence`；`poc/assets/synthetic_dossier.py` 要求 PASS 资产存在对应 PASS 准入记录，档案写入 `independent_r`（门 R、PASS、前置摘要与复核 `evidence_digest` 绑定），消费者校验不匹配拒绝；`tests/unit/test_m15_synthetic_research_delivery.py` 新增 2 项，全量 `pytest tests/unit` 685 passed / 90.53s（p311）；OpenSpec `m10-synthetic-research-evidence` 任务 8.2。
- 下一批候选：本地全链路测试 `tests/unit/test_local_data_research_loop.py` 接入 R 准入与档案导出断言；或继续按 V2 关键路径选择 READY 任务。

## 已完成批次（2026-12-15）：M14 执行回执、异常通知与定期研发报告（V2 优先第 1 项）
- 按用户要求改回 `MASTER_TODO_V2.md` 调度：先补齐 M14-01 稳定子任务编号 M14-01.a–k，再实施 V2 一期第 1 优先级（多 Agent 协作）的 3 个本地切片。
- `poc/chat/task_receipts.py` 执行回执同步（仅终态 succeeded/failed，关联来源命令消息/负责 Agent，`POST /api/chat/tasks/sync`），`poc/chat/task_notifications.py` 异常通知（failed / dependency_blocked），`poc/chat/periodic_report.py` 定期报告 + 聊天指令 `生成定期报告`/`查看报告`/`定期报告`；测试 `tests/unit/test_m14_task_receipts.py` 6 项、`test_m14_task_notifications.py` 5 项、`test_m14_periodic_report.py` 5 项；全量 876 passed；OpenSpec `m14-public-chat-core` 任务 1.10–1.12，严格校验通过；PRD CHAT-010 改部分（本地合成），统计 35/103/40/2/16；未 commit/push。
- 下一批仍按 V2 一期第 1 优先级：M14 聊天内本地审批入口闭环，或 M04 异常任务隔离与重新分配（M04-01.k）。随后再评估一期剩余工期。

## 已完成批次（2026-12-15）：M14 聊天内本地审批入口闭环
- 按 V2 一期第 1 优先级完成 M14-01.k：新增 `poc/chat/approval_inbox.py`（`chat_approval_requests` 台账、`approval_card` 发布、原子批准/拒绝/过期/重复拒绝、执行结果记录、详情查询），`poc/chat/command_gateway.py` 支持 `提交审批`/`批准审批`/`拒绝审批`/`查看审批` 并仅允许可直接执行的受支持管理指令作为审批对象，批准后执行绑定指令并写回控制卡片与任务来源链接；测试 `tests/unit/test_m14_approval_inbox.py` 18 项；OpenSpec `m14-public-chat-core` 任务 1.13、spec 新增 Requirement，严格校验通过；PRD CHAT-009 补本地审批入口证据（状态保持部分（本地合成），统计不变）；未 commit/push。
- 下一批仍按 V2 一期第 1 优先级：M04 异常任务隔离与自动重新分配（M04-01.k），或本地后台 Worker 执行器与回执触发；剩余工期按每天 2–3 批口径约 4–6 个工作日。

## 已完成批次（2026-12-15）：M04 异常任务隔离与自动重新分配
- 按 V2 一期第 1 优先级完成 M04-01.i：新增 `poc/scheduler/task_recovery.py`（租约过期扫描与重试、累计过期/分配失效隔离、人工释放恢复、按持久分配自动重新分配、恢复事件台账），`poc/scheduler/task_journal.py` 暴露只读 `engine`；`tests/unit/test_m04_task_recovery.py` 11 项通过；OpenSpec `m04-task-state-machine` 任务 12.1 与 spec 新增 Requirement，严格校验通过；MASTER_TODO_V2 M04-01 补齐稳定子编号 a–j；PRD AGT-009 改已验证（本地合成），统计 36/102/40/2/16；未 commit/push。
- 下一批仍按 V2 一期第 1 优先级：本地后台 Worker 执行器与执行回执触发（把任务日志/回执/异常通知串成真实本地执行循环），或 M13 控制台剩余动态数据收口。

## 已完成批次（2026-12-15）：本地后台 Worker 执行器与执行回执触发
- 新增 `poc/scheduler/local_worker.py`（`LocalSyntheticWorker`/`WorkerTick`/`synthetic_result_digest`，确定性合成执行、失败重试/终态、恢复扫描、运行中任务接管、隔离与篡改分配防护、优先级与预算约束），`poc/chat/task_execution.py`（`LocalTaskRunner` 串接终态回执与异常通知），`poc/chat/public_chat_service.py` 新增 `POST /api/chat/tasks/run`，`scripts/run_chat_service.py` 增加 `--worker-work-type`；测试 `tests/unit/test_m04_local_worker.py` 16 项、`tests/unit/test_m14_task_execution.py` 5 项；OpenSpec `m04-task-state-machine` 任务 13.1 与 `m14-public-chat-core` 任务 1.14/spec 新增 Requirement，严格校验通过；MASTER_TODO_V2 M04-01.j、M14-01.l 勾选；PRD CHAT-012 补证据（统计保持 36/102/40/2/16）；未 commit/push。
- 下一批仍按 V2 一期第 1 优先级：M13 控制台剩余动态数据收口（中心数据接口/前端联动），或本地后台 Worker 定时循环入口；随后按第 2 优先级进入 RES-011 研究结果自动分析。

## 已完成批次（2026-12-15）：M13 控制台中心级失效事件与前端自动刷新
- 按 V2 一期第 1 优先级完成 M13-01.b：`poc/dashboard/overview_service.py` 新增九中心快照内容摘要并在变化时推送 `center.invalidated`；前端新增通用 `useCenterSnapshot` 并将九个中心 hook 切换为自动刷新，补充断线重连、失败清旧数据与撤权停止；新增 `frontend/test/center-events.spec.ts` 3 项并把 `frontend/test/fixture-server.mjs` 中心事件命令补齐；`tests/unit/test_m12_dashboard_service.py` 15 项、全量单测 928 passed、Playwright 全量 41 passed；OpenSpec `m12-readonly-console` 任务 1.16 与 spec 新增 Requirement，严格校验通过；MASTER_TODO_V2 M13-01 增补 a–c 子项；未 commit/push。
- 下一批仍按 V2 一期第 1 优先级：本地后台 Worker 定时循环入口，随后按第 2 优先级进入 RES-011 研究结果自动分析。

## 已完成批次（2026-12-15）：M04/M14 本地后台 Worker 定时循环入口
- 按 V2 一期第 1 优先级完成 M04-01.l、M14-01.n：新增 `poc/scheduler/worker_loop.py`（有界确定性 tick 与 daemon 线程循环、错误隔离、状态聚合）、`scripts/run_task_loop.py` CLI；`poc/chat/public_chat_service.py` 经 lifespan 自动启停循环并新增 `/api/chat/tasks/loop` 状态与启停端点，`scripts/run_chat_service.py` 增加 `--worker-loop-interval`；测试 `tests/unit/test_m04_worker_loop.py` 9 项、`tests/unit/test_m14_worker_loop.py` 3 项；全量单测 940 passed；OpenSpec `m04-task-state-machine` 任务 14.1、`m14-public-chat-core` 任务 1.15 与规格 Requirement，均严格校验通过；PRD 审计 CHAT-012 补证据（统计不变）；未 commit/push。
- 下一批目标：按 V2 第 2 优先级进入 RES-011 研究结果自动分析（基于本地实验登记/runbook 结果生成确定性归因与摘要），或补充本地任务循环的多进程锁/可观测性（视优先级）。建议直接做 RES-011。

## 已完成批次（2026-12-15）：本地研究结果自动分析（RES-011，V2 第 2 优先级）
- 新增 `poc/research/local_result_analysis.py`（`analyze_local_results`/`result_analysis_digest`/`render_local_result_analysis_markdown`）：只读冻结协议与摘要校验后的结果证据，先校验权益点算术、成交合计、费用合计、总收益率与最大回撤自洽，再按生效评价配置的 TBD-006 占位门槛确定性判定 `PASS_PROVISIONAL`/`FAIL_PROVISIONAL`，并基于记录点做算术归因（总收益率、最大回撤、手续费拖累、费用前账面权益变动、期末权益、买卖/平仓事件、持仓占比）；失败/取消/未结束尝试不补写指标；`scripts/run_local_research.py` 新增 `--analysis`（主报告节）与 `--analyze`（只读独立分析，支持 `--eval-config`）；`scripts/run_local_runbook.py` 新增第 4 步 `result-analysis` 产出 `analysis.md`，`docs/LOCAL-RESEARCH-RUNBOOK.md` 同步四步编排。
- 测试 `tests/unit/test_local_result_analysis.py` 9 项、runbook 测试更新；定向 44 passed；全量 `pytest tests/unit` 949 passed（p311，193.76s）；ruff 通过；`openspec validate m15-synthetic-research-handoff --strict` valid；OpenSpec 任务 4.7；PRD RES-011 改已验证（本地合成），统计 37/102/39/2/16；未 commit/push。
- 下一批目标：继续按 V2 第 2 优先级补个人量化研究主线本地能力，建议先做 M06/M15 研究假设与人工课题/策略研究版本迭代本地切片（RES-001/RES-002/RES-014），随后补策略代码版本/可复用组件（RES-008/RES-009）与 M05 多数据源配置（DAT-001–004）。

## 已完成批次（2026-12-15）：本地研究课题与假设登记及重复性检查（RES-002/RES-003，V2 第 2 优先级）
- 新增 `poc/research/local_research_topic.py`（`LocalResearchTopicStore`、`register_human_topic`、`check_topic_duplicates`、渲染函数）：人工指定课题/假设规范化后以确定性 `HYP-` ID 幂等登记；同标的与周期内相同规范化假设拒绝重复，同课题不同假设作为相关课题允许并单列；新增 `scripts/run_local_topic.py`（登记/`--check-only`/`--list`/可选 `--plan-database` 创建或复用七步研究计划）。
- 测试 `tests/unit/test_local_research_topic.py` 23 项、定向 36 passed；全量 `pytest tests/unit` 972 passed（p311，207.81s）；ruff 通过；`openspec validate m06-synthetic-experiment-register --strict` valid；OpenSpec 任务 3.6；PRD RES-002/RES-003 改已验证（本地合成），统计 39/101/38/2/16；未 commit/push。
- 下一批目标：继续 V2 第 2 优先级，做 M11/M15 本地策略代码版本管理、可复用组件与策略研究版本迭代切片（RES-008/RES-009/RES-014）。

## 已完成批次（2026-12-15）：本地策略代码版本、可复用组件与研究迭代登记（RES-008/RES-009/RES-014，V2 第 2 优先级）
- 新增 `poc/research/local_strategy_registry.py`（`validate_strategy_code` AST 静态守卫与代码摘要、`LocalStrategyRegistry` 三表、`register_strategy_version` 线性版本链与幂等/冲突校验、`register_strategy_component` `CMP-` 组件版本、`record_strategy_iteration` `ITR-` 相邻版本迭代且可关联 `HYP-` 假设、Markdown 渲染）；新增 `scripts/run_local_strategy.py`（模板/登记版本/历史/组件/迭代，动作标志恰选其一）。
- 测试 `tests/unit/test_local_strategy_registry.py` 20 项；定向 20 passed；全量 `pytest tests/unit` 992 passed（p311，185.93s）；ruff 通过；`openspec validate m11-synthetic-evolution --strict` valid；OpenSpec 任务 3.1；PRD RES-008/RES-009 未实现→部分（本地合成）、RES-014 补证据，统计 39/103/36/2/16；未 commit/push。
- 下一批目标：继续 V2 第 2 优先级补个人量化研究主线本地能力，建议做 M05 多数据源配置 DAT-001–004（已存在本地腾讯日线导入，可补多源清单/配置校验/统一数据源注册），随后评估 M06/M15 研究假设模板与失败复盘或研究结果对比补强。

## 已完成批次（2026-12-15）：本地多数据源统一接入、主/备配置与交叉校验（DAT-001–004，V2 第 2 优先级）
- 新增 `poc/data/local_data_sources.py`（规范化 JSON 配置与校验、`tencent_zh_csv`/`standard_en_csv` 适配器注册表、主源→备用有序回退与失败记录、逐日逐字段交叉校验与差异/缺失/加载失败报告、确定性中文摘要）、`scripts/run_local_data_sources.py`（`--validate`/`--load`/`--cross-check`/`--print-template`，错误或校验不一致退出码 2）。
- 测试 `tests/unit/test_m05_local_data_sources.py` 33 项；定向 33 passed；全量 `pytest tests/unit` 1025 passed（p311，308.89s）；ruff 通过；`openspec validate m05-synthetic-pit-snapshots --strict` valid；OpenSpec 任务 2.0a；PRD DAT-001 部分（本地合成）、DAT-002–004 已验证（本地合成），统计 42/104/32/2/16；`DATA-SOURCES.md` 增补本地多数据源配置章节；未 commit/push。
- 下一批目标：继续 V2 第 2 优先级检查个人量化研究主线剩余本地切片（M05 质量/分层、M06/M10/M15 研究交付，或 M07 回测稳健性补强），优先选择无外部阻塞且能端到端本地验证的 READY 项。

## 已完成批次（2026-12-15）：本地交易成本压力测试（BT-010，V2 第 2 优先级）
- 新增 `poc/backtest/local_cost_stress.py`（手续费倍数逐点重跑含零费用反事实、成交/费用/收益/回撤与相对基准变化、盈亏临界倍数汇总、`aqs-local-cost-stress-v1` 规范化证据摘要、边界 Markdown 渲染）；`scripts/run_local_research.py` 新增 `--cost-stress`/`--cost-multipliers` 报告节与摘要输出。
- 测试 `tests/unit/test_local_cost_stress.py` 8 项；定向 8 passed（相关回归 30 passed）；全量 `pytest tests/unit` 1033 passed（p311，198.73s）；ruff 通过；`openspec validate m07-synthetic-pit-accounting --strict` valid；OpenSpec 任务 3.15；PRD BT-010 未实现→已验证（本地合成），统计 43/104/31/2/16；未 commit/push。
- 下一批目标：继续 V2 第 2 优先级从剩余个人研究主线未实现项选择 READY 本地切片（RES-001/RES-005–007、BT-006、DAT-005/006 等），优先能在本地确定性验证且不伪称 AI/真实外部能力者。

## 已完成批次（2026-12-15）：本地确定性策略逻辑设计、代码生成与自检修复（RES-005/RES-006/RES-007，V2 第 2 优先级）
- 新增 `poc/research/local_strategy_forge.py`（确定性逻辑规则设计、模板代码生成、受限 AST 解释器五类自检、仅换行与 `PARAMETERS` 机械修复、通过自检代码登记入策略注册中心、边界 Markdown 报告）、`scripts/run_local_strategy_forge.py`（模式/参数/候选修复/输出/报告/可选登记，未通过退出码 2）。
- 测试 `tests/unit/test_local_strategy_forge.py` 23 项；定向 23 passed；全量 `pytest tests/unit` 1056 passed（p311，210.51s）；ruff 通过；`openspec validate m11-synthetic-evolution --strict` valid；OpenSpec 任务 3.2；PRD RES-005–007 未实现→部分（本地合成），统计 43/107/28/2/16；未 commit/push。
- 下一批目标：继续 V2 第 2 优先级评估剩余个人研究主线本地切片（DAT-006 本地增量更新、BT-006 合成换月机制、DAT-005 代码/字段映射补强，或 RES-001 本地假设模板），并在收尾前按 V2 清单核对一期 READY 项是否已全部交付。
## 已完成批次（2026-12-15）：本地市场字段/代码映射与增量摄取（DAT-005/DAT-006，V2 第 2 优先级）
- 新增 `poc/data/local_market_mapping.py`（中英文表头别名映射、行项目化、A 股代码规范化 SH/SZ/BJ 至 `EXCHANGE.CODE` 与 `SYN_<code>`、`universe.csv` 读取）、`poc/data/local_incremental.py`（`local_ingest_days` 增量摄取、幂等跳过、修订冲突整批拒绝、按标的/数据源水位、`FrozenOHLCVStore` 冻结）、`scripts/run_local_incremental.py`（`--csv`/`--database`/`--source-id`/`--as-of`）。
- 测试 `tests/unit/test_m05_local_market_mapping.py`、`tests/unit/test_m05_local_incremental.py` 共 40 项；定向 40 passed；全量 `pytest tests/unit` 见批次汇报；ruff 通过；`openspec validate m05-synthetic-pit-snapshots --strict` valid；OpenSpec 任务 2.0b；PRD DAT-005 补证据、DAT-006 未实现→部分（本地合成）、DAT-008 补本地回退/交叉校验证据，统计 43/108/27/2/16；未 commit/push。
- 下一批目标：继续评估 V2 一期剩余 READY 本地切片（如 BT-006 合成换月机制、RES-001 本地研究假设模板等），并做一期范围收尾核对。
## 已完成批次（2026-12-15）：本地策略研究档案交付文档（DEL-001/DEL-002/DEL-003/DEL-009，V2 第 2 优先级）
- 新增 `poc/research/local_strategy_dossier.py`（注册版本校验、`PARAMETERS` 字面量安全读取、接口检查、策略说明书/参数及运行配置/原样完整源代码/风险及适用条件四节 Markdown、代码围栏按源码反引号长度加长、确定性档案摘要）、`scripts/run_local_strategy_dossier.py`（`--database`/`--strategy-id`/`--version`/可选 `--output`，错误退出码 2）。
- 测试 `tests/unit/test_local_strategy_dossier.py` 25 项；定向 25 passed；全量 `pytest tests/unit` 见批次汇报；ruff 通过；`openspec validate m15-synthetic-research-handoff --strict` valid；OpenSpec 任务 4.8；PRD DEL-002/DEL-009 未实现→部分（本地合成）、DEL-001/DEL-003 补证据，统计 43/110/25/2/16；未 commit/push。
- 下一批目标：继续评估 V2 一期剩余 READY 本地切片（如 BT-006 合成换月机制、RES-001 本地研究假设模板、DEL-010 本地复现说明），并开始一期范围收尾核对。
## 已完成批次（2026-12-15）：本地合成合约换月机制（BT-006，V2 第 2 优先级）
- 新增 `poc/backtest/local_rollover.py`（决策日收盘观察、下一共同交易日收盘平旧开新的换月机制，校验序列/共同交易日/单位/费用，未来 bar 不影响结果，价差/现金净变化/两腿费用核算，`aqs-local-rollover-v1` 证据摘要与边界 Markdown）、`scripts/run_local_rollover.py`（`--old-csv`/`--new-csv`/`--decision-day`/`--units`/`--fee-per-leg`/可选 `--output`，错误退出码 2）。
- 测试 `tests/unit/test_local_rollover.py` 13 项；定向 13 passed；全量 `pytest tests/unit` 见批次汇报；ruff 通过；`openspec validate m07-synthetic-pit-accounting --strict` valid；OpenSpec 任务 3.16；PRD BT-006 未实现→部分（本地合成），统计 43/111/24/2/16；未 commit/push。
- 下一批目标：继续检查 V2 一期剩余 READY 本地切片（如 RES-001 本地研究假设模板、DEL-010 本地复现说明），随后开始一期范围收尾核对。
## 已完成批次（2026-12-15）：本地研究假设模板候选生成（RES-001，V2 第 2 优先级）
- 新增 `poc/research/local_hypothesis_templates.py`（三种确定性模板、参数与单标的 CSV 校验、`CAND-` 候选编号、源文件摘要与区间、`aqs-local-hypothesis-candidate-v1` 规范证据与边界 Markdown）、`scripts/run_local_hypothesis.py`（`--csv`/`--template`/`--lookback-days`/`--horizon-days`/`--threshold-ticks`/可选 `--output`，错误退出码 2）。
- 测试 `tests/unit/test_local_hypothesis_templates.py` 8 项；定向 8 passed；全量 `pytest tests/unit` 见批次汇报；ruff 通过；`openspec validate m15-synthetic-research-handoff --strict` valid；OpenSpec 任务 4.9；PRD RES-001 未实现→部分（本地合成），统计 43/112/23/2/16；未 commit/push。
- 下一批目标：检查剩余本地 READY 切片（如 DEL-010 本地复现说明）并开始一期范围收尾核对（对照 V2 一期范围列明已交付本地机制与统一 `DEFERRED（二期）` 项）。
## 已完成批次（2026-12-15）：本地复现说明（DEL-010，V2 第 2 优先级）
- 新增 `poc/research/local_reproducibility_note.py`（数据/依赖文件 SHA-256 与字节数、环境字段、`aqs-local-reproducibility-note-v1` 规范证据与边界 Markdown）、`scripts/run_local_reproducibility.py`（可重复 `--data`/`--dependency`，可选 `--output`，错误退出码 2）。
- 测试 `tests/unit/test_local_reproducibility_note.py` 6 项；定向 6 passed；全量 `pytest tests/unit` 见批次汇报；ruff 通过；`openspec validate m15-synthetic-research-handoff --strict` valid；OpenSpec 任务 4.10；PRD DEL-010 补证据（保持部分（本地合成）），统计不变 43/112/23/2/16；未 commit/push。
- 下一批目标：进行一期范围收尾核对（对照 V2 一期范围核对本地机制交付、列出统一 `DEFERRED（二期）` 项与剩余缺口），不再为正式/企业级或需真实外部能力的项硬造本地切片。
## 已完成批次（2026-12-15）：按角色模型 API 配置页与本地加密密钥存储（SEC-005/AGT-003，用户新增需求）
- 新增 `poc/security/model_secret_store.py`（Windows DPAPI 加密保存 API 密钥、掩码、删除；非 Windows 0600 文件回退）、`poc/model_gateway/role_model_config.py`（A00–A09 角色模型配置、校验、SQLite 配置/审计、OpenAI 兼容连通测试，拒绝重定向/代理、错误脱敏）、`poc/dashboard/model_config_service.py`（`GET/PUT /api/v1/dashboard/model-config` 与 `POST .../{agent_id}/test`）。
- 修改 `poc/dashboard/overview_service.py`、`scripts/run_dashboard_service.py`（模型配置库/密钥目录参数）、`frontend/src/{contract.ts,main.tsx,style.css}`，新增 `frontend/src/ModelConfigPanel.tsx`。
- 测试 `tests/unit/test_role_model_config.py` 40 项通过；`frontend` 生产构建通过；本地控制台接口冒烟与页面截图核对；OpenSpec `m12-readonly-console` 任务 1.17、`m03-offline-model-gateway` 任务 2.1c；PRD SEC-005 未实现→部分（本地合成）、AGT-003/BUD-001 补证据，统计 43/113/22/2/16；未 commit/push。
- 下一批目标：把角色模型配置接入真实 LLM 调用适配器（OpenAI 兼容，mock 可测）并接到讨论/RES-001 假设生成等流程，让每个角色配置真正生效。
## 已完成批次（2026-12-16）：按角色模型调用接线（AGT-003/BUD-001/SEC-005/RES-001 模型辅助切片）
- 新增 `poc/model_gateway/role_router.py`（按角色读取模型配置与 DPAPI 密钥、OpenAI 兼容 `/chat/completions` 调用、预检与失败分类、错误脱敏、`invoked` 审计仅摘要/用量、`messages_digest`）、`poc/research/llm_hypothesis.py`（A02 模型改写假设陈述、严格 JSON schema、非法/失败确定性回退模板、生成证据与边界 Markdown）、`poc/scheduler/discussion_llm.py`（OPEN 会话参与者按自身模型生成 `{"claim":...}` 发言经既有讨论存储写入）、`scripts/run_local_discussion.py`；扩展 `scripts/run_local_hypothesis.py --engine llm`（`--model-config-database`/`--model-secrets-dir`/`--agent-id`/`--actor`）与 `RoleModelConfigService.record_audit`。
- 测试 `tests/unit/test_role_router.py` 30 项、`tests/unit/test_llm_hypothesis.py` 26 项、`tests/unit/test_discussion_llm.py` 24 项；定向 120 passed；全量 `pytest tests/unit` 见批次汇报；ruff 通过；OpenSpec `m03` 任务 2.1d、`m04` 任务 15.1、`m15` 任务 4.11；PRD AGT-003/BUD-001/SEC-005/RES-001 补证据（状态不变，统计 43/113/22/2/16）；未 commit/push。
- 下一批目标：评估模型调用的费用/Token 配额记账与降级策略、模型配置页调用记录展示，以及讨论/假设 CLI 的易用性收尾；仍不进行真实外部联网测试。
## 已完成批次（2026-12-16）：模型配置最近调用记录接口与页面（AGT-003/SEC-005）
- `RoleModelConfigService.list_audits`（只读、倒序、按角色过滤、`limit` 1..100、缺失库/表空且不建文件、损坏明细容错）与 `GET /api/v1/dashboard/model-config/audits`；前端模型配置页新增“最近调用记录”区展示配置更新/连通测试/调用结果摘要（含提供方/模型/HTTP 状态/耗时/Token/失败原因码），不含密钥、提示词与正文。
- 测试 `tests/unit/test_role_model_audits.py` 14 项；定向 84 passed；全量 `pytest tests/unit` 见批次汇报；ruff 与前端构建通过；`m12-readonly-console` 任务 1.18；PRD AGT-003/SEC-005 补证据（状态不变，统计 43/113/22/2/16）；未 commit/push。
- 下一批目标：评估模型调用 Token/费用配额与降级策略、假设/讨论 CLI 的真实模型配置示例与收尾文档，仍不做真实外部联网测试。
## 已完成批次（2026-12-16）：本机 Docker Compose 运行封装（M16-01 本地切片，基础设施）
- 新增 `infrastructure/app/Dockerfile`（摘要固定 `node` 构建前端 + `python:3.11-slim` 运行，非 root `10001:10001`，只读产物与 `/data` `0700`）、`infrastructure/app/requirements.txt`（精确版本）、`infrastructure/compose.app.yaml`（仅 `127.0.0.1:8770` 发布、命名卷 `aqs-local-console-data`、只读根文件系统、capabilities 全丢、`no-new-privileges`、资源与日志限制、健康检查）、根 `.dockerignore`；`scripts/run_dashboard_service.py` 与 `scripts/run_chat_service.py` 新增 `--host`（默认 `127.0.0.1`，仅允许 `0.0.0.0` 供容器内显式绑定）。
- 测试 `tests/unit/test_app_container_packaging.py` 7 项；定向 7 passed；全量 `pytest tests/unit` 1289 passed；ruff、Compose 配置校验、镜像构建与容器实测通过（健康、接口 200、只读根文件系统、`0600` 密钥回退、仅回环端口）；OpenSpec 全量 28/28；`git diff --check` exit 0；无 PRD 状态变化（统计 43/113/22/2/16）；未 commit/push。
- 边界：本机个人使用封装，不是正式发布物或 M16/M17 验收；无身份认证（B07 二期）故只允许回环映射；容器内无 DPAPI，密钥为 `0600` 文件回退，非正式 KMS；未做正式备份恢复演练/供应链签核/72 小时稳定性；使用与备份命令见 `docs/LOCAL-RESEARCH-RUNBOOK.md` §8.1。
- 下一批目标：优先用用户提供的真实模型端点完成假设生成/讨论联调（需要用户在模型配置页录入端点与密钥）；或按需评估 Token/费用配额与降级策略；Docker 正式发布/灾备/身份认证仍留二期。
- 模型配置调用记录分页已完成（`RoleModelConfigService.list_audits(offset=...)`/`count_audits`、`GET /api/v1/dashboard/model-config/audits?limit=&offset=` 返回 `total/limit/offset`、前端每页 10 条分页与总数并保存后回首页、`tests/unit/test_role_model_audits.py` 22 项）；下一批目标：优先用用户提供的真实模型端点完成 A02 假设生成/讨论联调，或按需评估 Token/费用配额与降级策略；Docker 正式发布/灾备/身份认证仍留二期。
- 模型配置角色卡片折叠已完成（默认收起仅显示徽标与配置摘要，点击“配置”展开占满整行、点击“收起”恢复，`aria-expanded`/`aria-controls`；`frontend/test/models.spec.ts` 2 项 e2e、`fixture-server.mjs` 新增 model-config 测试路由；`npm run build` 通过；Docker 重建可用）；下一批目标：优先真实模型端点联调 A02 假设生成/讨论，或按需评估 Token/费用配额与降级策略；Docker 正式发布/灾备/身份认证仍留二期。
- 调用记录已从模型配置页迁出为独立“调用记录”页（`frontend/src/ModelAuditPanel.tsx`、`frontend/src/main.tsx` 新增 `#model-audits` 导航、`ModelConfigPanel.tsx` 只保留角色配置）；`frontend/test/model-audits.spec.ts` 3 项与 `models.spec.ts` 2 项 e2e 通过，`npm run build` 通过，Docker 重建可用；下一批目标：优先真实模型端点联调 A02 假设生成/讨论，或按需评估 Token/费用配额与降级策略；Docker 正式发布/灾备/身份认证仍留二期。
- 公共群聊浮窗已改为默认收起（右下角“公共群聊”按钮，展开后标题栏“收起群聊”，`localStorage` 记住上次展开/收起），`frontend/test/chat.spec.ts` 6 项 e2e 通过、Playwright 全量 48 项通过、`npm run build` 通过、Docker 重建后页面可用；下一批目标不变。
## 已完成批次（2026-12-16）：公共群聊自然语言 A00 角色模型规划与本地研究执行闭环
- 新增 `poc/chat/nl_planner.py`（A00 固定提示词 + 严格 JSON 规划）、`poc/chat/instrument_resolver.py`（本地通达信期货主连/股票 CSV 只读解析与歧义候选）、`poc/research/local_futures_research.py`（复用合成 PIT 快照/实验登记的固定阈值期货研究）、`poc/chat/research_executor.py`（最近 250 根日线执行期货/股票研究并写 Markdown 报告）、`poc/scheduler/task_requests.py`（类型化请求与执行结果持久化）、`poc/chat/natural_language.py`（确定性指令未命中时后台 A00 规划、创建 M04 任务、触发执行、失败/歧义不建任务）；`poc/scheduler/local_worker.py`/`poc/chat/task_execution.py`/`poc/chat/task_receipts.py`/`poc/chat/public_chat_service.py`/`poc/dashboard/overview_service.py`/`scripts/run_dashboard_service.py`/`scripts/run_chat_service.py` 接线；`infrastructure/compose.app.yaml` 增加只读期货/股票数据 bind mount；`tests/unit/test_m14_nl_research.py` 34 项、`tests/unit/test_app_container_packaging.py` 7 项通过；全量 `pytest tests/unit` 1349 passed；`openspec validate m14-public-chat-core --strict` valid；PRD 对账 5 passed；未 commit/push。
- 边界：单次研究固定最近 250 根日线、固定阈值示例参数、不做换月复权/保证金/费用；模型输出仅用于规划（严格 JSON、受本地只读解析器与持久化类型化请求约束），调用经角色路由审计；独立真实 Worker 进程、真实审批与盲测隔离仍未实现；未 commit/push。
- 下一批目标：按需做容器内真实 DeepSeek 端点联调验证（若余额可用），或评估独立 Worker/审批与前端模型配置联动；Docker 正式发布/灾备/身份认证仍留二期。
