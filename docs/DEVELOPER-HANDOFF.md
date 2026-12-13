# AI Quant Super Agent — 开发接管检查点

日期：2026-12-13。开发分支 develop；整理前审核基准 HEAD 94801d825dfd70d3fd6a672c42409b034ba73521；最后业务代码 a80fb5c328c749451c8f3acf4ce6f71b26788f91，CI [49099064585](https://github.com/ziyun395684/AI-Quant-Super-Agent/actions/runs/49099064585) 成功。后续仅文档修改。原会话最后数轮未产生代码修改，无待上传的会话代码补丁；不代表用户本地工作树已检查。

## 接管顺序
- clone/checkout develop（不要从 main 初始化重做），检查 git status、实际目录和 HEAD。保留历史及用户本地修改。
- 读取 AGENTS.md、MASTER_TODO.md、DEVELOPMENT_PROGRESS.md、BLOCKERS.md、ACCEPTANCE_CRITERIA.md、docs/DECISIONS.md、docs/PRD.md、docs/SAD.md、docs/DEVELOPMENT_PLAN.md、docs/ACCEPTANCE.md、docs/POC_PLAN.md、docs/DEVELOPMENT_POLICY.md、docs/PRD-REQUIREMENT-TRACE-INDEX.md、对应 OpenSpec 与项目 Skills。
- 原始编号索引与 PRD 中 196 个唯一编号一致（含16项TBD），但仅为初步映射，非验收清单完成证明。docs/modules/ 缺失，原始详细规格及未编号条款待补；不凭空补造。原型 prototypes/aqs-high-fidelity-v2.0.html 已归档，视觉参考，不是真实业务数据。

## 实际状态
M00/M01 限定 PoC 验收通过；M02–M16 仍有未完成项；M17-V 未通过。最近 M04 迁移修复、M09 回执覆盖、M08/M10 代码摘要绑定与审计链、M10/M15 证据包校验、M10/M11 失效恢复均已有 CI 通过的合成切片。完整候选身份绑定、独立审计部署、正式业务接线仍未验。旧进度中的 CI pending 以实际运行结果为准。队列 .github/aqs-queue.json 已确认包含与较新合成代码切片重叠的旧排队任务，仅为非权威规划器，不作为验收依据。

## 本次仓库核查与恢复边界
- 2026-12-13 GitHub 读取：develop 整理前 HEAD 94801d825dfd70d3fd6a672c42409b034ba73521；默认 main，另有 source-import；main/develop 已分叉，禁止自动合并。递归树共469个被跟踪文件，OpenSpec 25个开放变更、2个已归档；开放变更具有 proposal/design/tasks/specs 基本文件，但未逐个执行CLI验收。
- 原始 `docs/modules/` 在 develop、main 和 source-import 分支树中均未找到；此前引用的 `resources.md`、`safety.md`、研发工作台 V1.0 原文至少应列入原始来源恢复清单。不能编造正式规格。
- 唯一 PRD 编号静态对账：`docs/PRD.md` 196个，索引196个，集合完全一致，包含16项TBD；并不证明未编号条款、SAD、缺失模块全文及原始验收均已映射。
- 本次工具限制：GitHub connector 可读写私有仓库，但独立终端 `git ls-remote https://github.com/...` 失败（`Could not resolve host: github.com`），故未建立可运行的完整工作树；Python/Node/CLI/OpenSpec严格校验、全量链接与凭证扫描、`git status` 均 NOT_RUN。最后业务 CI 49099064585 只针对 a80fb5c。
- 目录与命令：当前仓库根目录即工程根；Python 3.11，`python -m pytest tests/unit -q`；`cd frontend && npm ci && npm run build`（TypeScript检查+Vite构建）；`python scripts/validate_skills.py`；OpenSpec通过 `.tools/openspec` 的固定2.4.0 CLI按 change 严格校验；Docker前仅在审查服务/数据隔离后执行 `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet`。真实MySQL集成测试需先检查隔离夹具，不触碰生产或现有重要数据。
- 安全：文件名层面未发现直接命名为凭证/备份的跟踪文件；**内容和全Git历史秘密扫描尚未完成**，不得描述为无风险。

## 下一批（未实施）
M02-01/M02-A，PRD SEC-010/011/012、现行 AT11/12、SAFE-UI-49/50/52：分阶段安全恢复。阅读 poc/security/control.py、application.py、recovery.py，相关 OpenSpec m02-recovery-evidence、m02-independent-control-budget、m02-stop-confirmation、m02-control-plane-identity 及 docs/poc-reports/M02-ACCEPTANCE-DIAGNOSIS.md。现状：_recover 在同事务验证证据并记录 RECOVERY_CHECK 后直接 RUNNING，没有持久化中间阶段。设计并实现恢复检查/恢复中阶段、危险操作默认拒绝、失败/再次 STOP、围栏与证据绑定、重启处理、授权重检、SQLite/MySQL 受影响回归；不破坏已有 STOP、审计链或可信本地夹具。B07 阻断正式身份部署，不阻断独立合成开发。按 B2.2 独立 READY 规则处理其他可执行需求，不在一个 PoC 无限优化。

## 硬约束与工作方式
D01–D10 优先：十 Agent、十大中心、唯一公共群聊、六类动态流；V1 授权历史数据与历史回放、G1–G6+G7-A+R，G7-B/G8 延期；禁止真实交易，默认付费预算 0，独立安全/审计不可绕过。B02/B04/B05/B07 OPEN。真实数据/模型、付费、重大架构、敏感权限须按规则确认。每批 5–8 个小任务或 1–3 个大任务，实际修改和测试后集中提交一次，CI push develop 仍启用；文档-only 路径忽略。不得 force push、重置用户修改或伪造证据。未验证不勾选，记录命令/退出码/证据，更新 OpenSpec 与进度；不重复历史无变化测试。优先原始需求逐项完成而非提交次数。会话结束前留真实检查点。
