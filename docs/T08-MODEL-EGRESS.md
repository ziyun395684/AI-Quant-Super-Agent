# T08 模型出口与恢复边界（DEV）

## 真实发送点清单

| 入口 | 实际链路 | 当前运行域 |
|---|---|---|
| 配置页测试 | dashboard/model_config_service.py → connection_check.check_offline | 只检查已保存版本。A02 另跑合成回环。旧无正文请求拒发 |
| T12 单次探测 | scripts/t12_host.py → x02_station → ConfiguredProbe → CallGate → x02_channel / x02_provider / x02_meter | 独立宿主按签名审批运行，默认不发送。控制台无执行入口 |
| 按角色调用 | RoleModelRouter.invoke | 默认拒发 |
| 公共群聊规划 | dashboard/overview_service.py / scripts/run_chat_service.py → chat/nl_planner.py → RoleModelRouter | 默认拒发 |
| Agent 讨论 | scripts/run_local_discussion.py → scheduler/discussion_llm.py → RoleModelRouter | 默认拒发 |
| 假设生成 | scripts/run_local_hypothesis.py → research/llm_hypothesis.py → RoleModelRouter | 默认拒发 |
| 后台任务 | scheduler/local_worker.py → chat/research_executor.py，本地确定性执行；模型规划在前置群聊入口 | 无独立真实出口 |
| 离线 LAB | lab_roles.py / run_autonomous_research.py | MOCK，无真实出口 |

旧共享发送函数 `_http_post_json` 继续拒绝真实调用。配置、密钥存储及测试通过均不授予运行权限。

## T12 DeepSeek Flash 只读预检与计费

使用 `python -B scripts/t12_flash_preflight.py --database <已有控制台数据库路径>` 在配置库所在的隔离环境执行。Docker 部署须先检查可用内存、项目归属和本机上下文。对停止的控制台，可用原镜像、无网络的临时进程和只读卷执行同一份 `poc/model_gateway/flash_preflight.py`。无需启动页面或导出数据库。不要传入 API Key。

只检查已启用的 A02、服务商、路径、限制、修订和密钥引用的文件元数据。退出码 0 表示配置匹配，2 表示未匹配或无法确认。旧配置的 `version_record=false` 表示缺少密钥代次记录。预检不迁移旧库，不读取密钥内容。任何结果都不证明密钥有效、服务端识别该模型或允许计费。

独立宿主通过 `ProbeTarget.register_flash` 生成待审快照。候选 `deepseek-flash` 与 `deepseek-v4-flash` 分别按原值处理，不自动替换。真实登记限 `https://api.deepseek.com` 或其 `/v1` 路径，追加 `/chat/completions`。只允许固定 A02 合成消息、JSON、非流式、关闭思考，输出上限取已保存限制和 256 的较小值。服务端能否接受这些参数仍待授权验证。

独立核定的 `FlashRates` 按每百万 token 的人民币分计，三档正整数分别对应缓存命中、未命中和输出。未内置商用价格。命中价不得高于未命中价。按全未命中预留，合计三项后向上取整到分。回执的模型、用量拆分和独立计量必须吻合，价格版本和费用必须可复算。发送后证据缺失或冲突转入 `UNKNOWN`，保留预留并停止。已确认费用的无效角色输出仍结算，不重发。

## T12 X-02 的两个入口

独立命令宿主现已实现，详见 [T12 部署、审批和核账](T12-CONTROLLED-HOST.md)。本机合成验收只验证代码和命令边界。四个身份的签发权限、独立计量数据源和外部受限网络均须由现场另行提供。普通控制台不能确认服务已停，宿主仅能在持有独占锁且空闲时确认本服务。

控制台仅提交 `OFFLINE` 和配置修订号。角色必须已启用。密钥检查只取存在状态和文件元数据。A02 要求 `AQS_PROFILE=LAB_OFFLINE`、`LAB_OFFLINE=1` 且未设置宿主路径，在独立临时目录运行固定的 `OfflineA02`。它不访问所填地址，不判断密钥有效性。其他角色仅核配置。检查记录中的 `NONE` 和 `TEST_TRANSPORT` 分别表示没有模型传输和合成传输。

独立宿主使用 `ProbeTarget.freeze` 绑定已保存的 A02 配置和独立登记的目标。由 `prepare` 生成待批准请求，外部审批权威确认后附加批准 ID。宿主预先核定身份、用途、资源上界、价格、受控路由及留存许可，并提供事务内策略、受限独占连接、独立计量和紧停接口。这些能力默认未启用，页面不能指定它们或授予运行许可。宿主承诺在剩余时间内建连并提供有界的本地计量读取，发送器对写入和响应实施总时限。测试域只允许本机回环与隔离控制库。独立宿主域需明确区分环境、非夹具控制库及有效授权。带密钥的真实通道要求验证证书与主机名的 HTTPS，零报价只允许核实的本地服务。启用标志本身不能放行。

`ConfiguredProbe.run` 只接受该次 A02 合成请求。普通重复查询不能补发。宿主确认旧进程终止后才可显式恢复。已预留但未派发则取消并净释放。已消费许可却无收据则保留未知费用并紧停。已收妥只结算一次。已结算重放须同时核对审批绑定、事件顺序、独立回执、预算预留和四层明细。角色结构无效时仍保留已核实的费用。仅保存受限事实、合成决定和摘要，不保存会话密钥、原始请求或响应正文。真实账单来源、原始数据的受保护留存及独立授权待实机验证。

升级前暂停本项目写入，分别备份角色配置库、对应的受保护密钥存储和权威账本。角色库增量创建 `role_model_key_versions`，旧配置可继续读取，首次更新前先登记原密钥代次。文件替换与 SQLite 不是同一事务，交叉版本拒绝使用。若中断、迁移或恢复后代次不符，核清正确目标并重新保存密钥后再审批。账本增量创建 `x02_provider_receipts`，与 ACK 同事务写入。回滚仅禁用新入口，保留新表、已消费意图和旧账，不能用旧备份抹除待核费用。合成验证及重放见 [T12 记录](../artifacts/v33/T12/config-261224-1520/result.json)。

## 持久化与恢复边界

同一文件 SQLite 权威库，`BEGIN IMMEDIATE` 序列化权威写事务；不跨网络持锁，不假定跨库原子性。新增意图与事件表为向前增量建表，既有预算与审批记录保留。MySQL 等非当前验证的方言拒绝 gate 启动，不声明其原子性。UTC 月/日范围对应四级预算；价格 CNY 最小单位向上取整，免费事实独立于正数预留。

`NEW → RESERVED → DISPATCH_INTENT → ACKNOWLEDGED → SETTLED`，预留及意图事务同库；已提交的单次发送许可是与 STOP 的先后边界，之后不能声称撤回。预留后、许可提交前的拒绝属于确定未发送，零结算；许可提交后失联或崩溃属于 UNKNOWN，保留预留并禁止自动重发。收据先入 inbox，之后结算；重复请求只读取原状态或完成已有收据结算。独立可信对账需要 attestation，不能以自报费用清除风险。

升级：停止本项目派发，备份同一 SQLite 权威库（使用 SQLite backup API，包含已提交 WAL 数据），核对原预算/审批行数及四级金额后初始化新增表。恢复时禁用新出口，从最新一致备份核对意图/收据与账本及外部发送记录；不能通过旧快照回滚抹除已消费次数或费用，任何无法确认的已发送事实保持待对账。回滚仅关闭入口，保留新表与预算记录，不删除数据库、不自动重放。真实受保护身份、可信价格/账单、宿主授权实现与部署隔离仍待后续验收。
