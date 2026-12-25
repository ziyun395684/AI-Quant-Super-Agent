## 1. G-A 离线模块

- [x] 1.1 实现固定适配器、授权策略、等级路由、超时分类、结构化合成结果和有界缓存；专项覆盖边界与回退。
- [x] 1.2 实现默认零预算、合成预留端口、费用未知保留与已知结算；验证调用顺序、重复认领及失败关闭。p311 / pytest 8.3.3：20 个单元通过，见 `artifacts/m03-offline-model-gateway/targeted.xml` 及与 M04 共跑的 `artifacts/m04-task-state-machine/affected.xml`。

## 2. 未完成验收（截止 M17-V）

- [x] 2.6z T12 功能验证，核对独立计划、预算与历史预留，复用本人 Key。见[离线联验](../../../artifacts/v33/T12/function-261225-2030/FINAL.md)，保留真实 2.7。

- [x] 2.6e T12 本机 Docker 只读部署与隔离合成验收。核实复启、空登记、无外联、错签拒绝、未知费用保留和恢复不重发。[主审](../../../artifacts/v33/T12/deploy-261224-1931/FINAL.md) · [独审](../../../artifacts/v33/T12/deploy-261224-1931/independent/REVIEW.md)。正式签发和独立账单未配置，保留 2.7。

- [x] 2.6d T12 独立宿主 DEV。实现外部签署件、独立控制与核账、单次连接及跨进程恢复。合成环境验证通过。[主审](../../../artifacts/v33/T12/host-261224-1901/FINAL.md) · [独审](../../../artifacts/v33/T12/host-261224-1901/independent/REVIEW.md)。保留真实 2.7。

- [x] 2.6c T12 X-02 Flash 离线适配。只读预检 A02，保持原模型标识。合成回环核验单次授权、三档缓存计价、未知保留、停机与恢复。真实型号、凭据、价格及通路未验证，保留 2.7。[主审](../../../artifacts/v33/T12/flash-261224-1600/FINAL.md) · [收据](../../../artifacts/v33/T12/flash-261224-1600/result.json) · [独审](../../../artifacts/v33/T12/flash-261224-1600/independent/REVIEW.md)

- [x] 2.6b T12 配置衔接 DEV。已保存角色配置、密钥版本、单次授权和预连接传输、独立用量核对、事件及四级账目恢复。仅合成环境通过。[证据](../../../artifacts/v33/T12/config-261224-1520/result.json) · [独审](../../../artifacts/v33/T12/config-261224-1520/independent/REVIEW.md)。保留 2.7。

- [x] 2.6 V3.3 T12 X-01 实机切片。独立回环进程实收合成请求，核实审批、标记隔离、重定向拒绝、并发与 STOP。四级预留及实扣均为零。[现场](../../../artifacts/v33/T12/x01-261224-0856/host/report.json) · [独审](../../../artifacts/v33/T12/x01-261224-0856/independent/REVIEW.md)
- [x] 2.6a T12 X-02 离线工程（2026-12-24）。固定合成 A02 请求、单次授权、可信测试计量与字节边界分离、真实回环假服务、同库收据与重启恢复。274 个不同 pytest 用例、20 组回环现场及独审 29 组通过。仅 TEST_TRANSPORT / SYNTHETIC，整卡 WAIT_EXT，真实 X-02 NOT_RUN。[收据](../../../artifacts/v33/T12/x02-dev-261224-1432/result.json) · [独审](../../../artifacts/v33/T12/x02-dev-261224-1432/independent/REVIEW.md)
- [ ] 2.7 T12 X-02 真实验收 BLOCKED。[发送前检查](../../../artifacts/v33/T12/flash-real-261224-1854/FINAL.md)之后已完成正式准备并消费单次许可。[原宿主](../../../artifacts/v33/T12/real-261225-1247/FINAL.md)已停机，仅有一次发送标记，未获得可核验的有效 A02 回复及对应服务商用量。保留 UNKNOWN，不重发，不放行 T18。

- [x] 2.5 V3.3 T09 DEV：五角色 `ResearchRole.v1`，显式 MOCK / 受控 TEST_TRANSPORT，授权摘要、严格结构、单次独立计量修复、工件校验及零外发。39 定向、71 路由回归、188 其它受影响回归通过；[证据](../../../artifacts/v33/T09/T09-20261221/result.json)。T12 真实传输/持久保护工件仍 NOT_RUN。

- [x] 2.4 V3.3 T08 DEV：同库原子价格/授权/预留/单次发送许可/收据结算；UNKNOWN 保留及重启不重发，默认旧角色/连接/群聊真实出口关闭。15 定向、87 预算相关、182 旧出口回归通过；[证据](../../../artifacts/v33/T08/T08-20261221/result.json)，[出口与恢复](../../../docs/T08-MODEL-EGRESS.md)。仅可信计数传输；真实适配器 T09、真实授权及 MySQL/实机验收保持未完成。

- [x] 2.1a POC-09 阶段一：无网络固定子进程 Mock 的成功计量、发出前取消、超时和发出后取消通过。见 `artifacts/m03-process-fixture/affected.xml` 及 `docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md`。
- [x] 2.1b POC-09 阶段一、M03-02：固定 LiteLLM 1.113.3 候选及 61 项 SHA-256 锁；OSV 查询 0 匹配；核查无 `.pth` 启动钩子并以 PRODUCTION 模式规避 DEV dotenv 加载；隔离本地 Mock 同用例对照成功，HTTP 500 单请求且零重试。未选为生产依赖；进程级 loopback guard 不是安全沙箱，真实授权/预算/审计接线仍未验。报告：`docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md`；锁：`poc/model_gateway/candidate/litellm-requirements.lock`；原型：`scripts/m03_litellm_candidate_probe.py`；日志：`artifacts/m03-litellm-candidate/`。
- [x] 2.1c 本地角色模型配置、加密密钥存储与连通测试（2026-12-15，一期）：`poc/model_gateway/role_model_config.py` 为 A00–A09 十角色提供独立模型配置（提供方预设 openai_compatible/deepseek/dashscope/ollama/custom，Base URL 仅 HTTPS 或回环 HTTP 且禁止内嵌凭证/查询/片段，温度 0–2、最大 Token、超时、启用校验，启用需密钥提供方前必须有密钥），`poc/security/model_secret_store.py` 以 Windows DPAPI（非 Windows 0600 文件回退）本地加密保存密钥，数据库仅存 `api_key_ref` 与掩码提示，审计只记录配置摘要不含密钥，`test_connection` 发送最小 OpenAI 兼容 `/chat/completions` 请求并拒绝重定向、绕过环境代理、对错误消息脱敏；`poc/dashboard/model_config_service.py` 注册本地网关配置 API（见 `m12-readonly-console` 任务 1.17）；测试 `tests/unit/test_role_model_config.py` 40 项。边界：仅角色配置存储与连通测试，不构成动态模型路由、真实调用接线或正式凭证管理（B07）验收。
- [ ] 2.2 AT09 BUD-05/06/07、POC-20、POC-09 阶段二：BLOCKED/NOT_RUN；证据 `docs/poc-reports/M02-ACCEPTANCE-DIAGNOSIS.md`。责任 M02+M03：持久的独占调用认领、四级预算/熔断、撤销/支付授权及秘密控制就绪（B05/B07），经批准后补真实调用、明确未发送取消、崩溃保留、Token/真实账单对账和成本归因；当前真实预算为零。
- [ ] 2.3 AT01/09/12，POC-09 数据外发与凭证保护：NOT_RUN；责任 M03/M04/M06，服务端身份、数据级别、出站授权、审计和真实任务接线就绪后联验。固定用例禁止外发不替代部署隔离与真实授权验收。
- [x] 2.1d 按角色路由的模型调用、调用审计与假设/讨论接线（2026-12-16，一期，AGT-003/BUD-001/SEC-005）：新增 `poc/model_gateway/role_router.py`——`RoleModelRouter` 按 Agent 角色读取已保存配置（`RoleModelConfigService`）并在调用时从本地加密存储解析密钥，以该角色配置的端点/模型/温度/最大 Token/超时发送 OpenAI 兼容 `/chat/completions` 请求；未配置、停用、缺密钥或密钥不可读、非法消息（角色/空内容/控制字符/长度/条数）与非法操作人在发出请求前以 `RoleCallRejected` 拒绝；HTTP 非 2xx、3xx 重定向、超时、网络错误与非法响应以 `RoleCallFailed` 失败且错误消息脱敏、不含密钥；每次调用经 `RoleModelConfigService.record_audit` 追加 `invoked` 审计（角色、操作人、提供方、模型、状态码、耗时、提示词摘要、响应摘要、可选 Token 用量、失败原因码），审计与数据库不含密钥、提示词或模型正文；`RoleModelConfigService` 新增公共 `record_audit`。新增 `poc/research/llm_hypothesis.py`（见 `m15-synthetic-research-handoff` 任务 4.11）与 `poc/scheduler/discussion_llm.py`（见 `m04-task-state-machine` 任务 15.1）把角色配置接到假设生成与讨论发言；测试 `tests/unit/test_role_router.py` 30 项、`tests/unit/test_llm_hypothesis.py` 26 项、`tests/unit/test_discussion_llm.py` 24 项。边界：仅本地按角色配置调用 OpenAI 兼容端点与调用审计，不含自动降级/模型回退策略、真实费用/预算端口接线、正式 KMS 与全局配置治理（B07/二期）。

- [x] V3.3 T32 本机合成 HOST。通过现有 CallGate 和独立回环假端点实测 6 个中断点并单独核对响应持久化前后的差异。已发但无持久回执转 UNKNOWN 并停止，已收妥仅结算一次。保留 2.7 等真实验证范围。[矩阵](../../../artifacts/v33/T32/host-261224-1035/matrix-summary.json) · [收据](../../../artifacts/v33/T32/host-261224-1035/result.json)

## T12 账号授权方案

- [x] T12 从既有安装核对同一账号和两层代次，准备独立核验材料。
- [x] T12 单次计划登记、费用及执行条件只读联验，拒绝缺项和过期。
- [x] T12 临时身份联验本人确认与独立就绪、窗口限额、重复请求拒绝和回执入账。[本机工程记录](../../../artifacts/v33/T12/plan-261225-0054/FINAL.md)
- [x] T12 本机登记独立执行身份，核对原安装与预算，实测指定镜像受限 TLS 及无网合成签署、紧停和并发拒绝。[本机记录](../../../artifacts/v33/T12/exec-261225-0840/FINAL.md)
- [ ] T12 从本人已登录的工作台发起一次合成验证，后台准备并签署冻结计划，取得有效 A02 回复、用量及费用估算。

- [x] T12 登录会话委托的本机安装、账号级月度上限及失败关闭。见[本机联验](../../../artifacts/v33/T12/onboard-261224-2315/FINAL.md)。

- [x] T12 用户亲自签署、独立服务核对、仅安装交接及持久签收，合成正反例。见[合成交接](../../../artifacts/v33/T12/enroll-261224-2248/main/lab.log)。
- [x] T12 专用无凭据出口仅验证固定官方 TLS，核对关闭和拒绝条件。见[握手记录](../../../artifacts/v33/T12/enroll-261224-2248/main/tls-probe.log)。
- [x] T12 实际账号登记与受控安装签收，禁止代签和生成执行许可。见[本人确认后的独立核验](../../../artifacts/v33/T12/enroll-261224-2248/main/verify.log)。

- [x] 用户单次授权和系统就绪校验、可选计量、精确计价和脱敏回执联验。见 [T12 主审](../../../artifacts/v33/T12/byok-261224-2047/FINAL.md)。
- [x] T12 核验受控终端账号绑定、本人签署与同一执行编号的预留和回执。[启动专项记录](../../../artifacts/v33/T12/attended-261225-1206/FINAL.md)
- [x] 核验本人单次确认、宿主停机、未知用量签署与原账号预留保留，见[现场核查](../../../artifacts/v33/T12/real-261225-1247/FINAL.md)。
- [x] T12 离线验证固定诊断阶段、只读结果、有效及无效回复、跨账号隔离、已结算中断后原回执核对及幂等补录。见[离线联验](../../../artifacts/v33/T12/flow-261225-1324/FINAL.md)。未替换原登记宿主。
- [x] T12 断线时保留可核验的宿主未知终态，禁止后续网络读写和重连。见[候选镜像实测与转发回归](../../../artifacts/v33/T12/review-261225-2009/FINAL.md)。无正式调用或新版本签收。
- [x] T12 核对历史只读账号挂载、独立签收新版宿主和签发服务、完成本机 Docker 登记及新计划预检。见[部署验收](../../../artifacts/v33/T12/release-261225-2056/FINAL.md)。
- [x] 接入账号工作台的一次验证操作，去掉终端密码和 YES，校验独立授权、归属、防重复及用量可选明细。见[本机验收](../../../artifacts/v33/T12/workspace-261225-2120/FINAL.md)。
- [ ] 取得新计划可核验的有效角色及费用证据。此前两笔均已停止，最近一次为 USAGE，禁止重发。
- [x] T12 本机容器部署、预检、受信任账号用量交接和合成拒绝复验。见[离线准备主审](../../../artifacts/v33/T12/ready-261224-2123/FINAL.md)。
- [x] T12 按账号验证受限加密交接、安装回执与正式构建前材料，合成联验。见[主审收据](../../../artifacts/v33/T12/precall-261224-2158/FINAL.md)。
- [x] T12 正式依赖核对、本机镜像构建与断网待命部署，验证无授权拒绝和临时凭据联验。见[部署与主审](../../../artifacts/v33/T12/host-261224-2224/FINAL.md)。
