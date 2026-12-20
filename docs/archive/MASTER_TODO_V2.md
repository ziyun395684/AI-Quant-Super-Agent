# MASTER_TODO V2 — B2.2 V1 自主开发与交付控制总任务

> 历史计划：2026-12-17 起由 [V3.2 §4.3](MASTER_TODO_V3_2.md#43-可执行切片表唯一当前调度与状态入口) 统一调度。保留原任务、勾选和验收标准；历史优先级不再生效。

> V2 在保留 M00–M17 原任务编号、历史勾选和验收标准的基础上，增加关键路径、阶段退出、阻塞治理和反循环规则。
B2自主开发已完成M00工程接管及M01关系库/事件总线的限定本地PoC验收；当前M02部分完成，M03及独立下游子任务可并行推进，不重做已通过的PoC，必要回归除外。阶段编号 B2-Mxx 与 B1需求索引 Mxx 不同。各里程碑实际状态以本文件勾选及DEVELOPMENT_PROGRESS.md为准。依赖指必须具备对应能力，不要求整阶段全部完成才能开发独立子项；集成验收必须满足依赖。每项输出代码、测试、证据、OpenSpec变更（适用时）、ADR（重要选型）、进度。以下为里程碑与最低验收；实施前读取对应完整原文并提取逐条需求及验收场景，不把摘要当完整规格。候选阈值/金额不得默认为确认值。

## B2.2 开发依赖与验收规则（优先于旧执行顺序）
- G-A：模块自身基础能力验收；按子任务证据判定，不要求下游系统已完成。G-B：跨模块真实接线验收；在相关能力就绪后执行。G-C：M17-V 全系统最终验收。原 AT01–13、PoC 和安全标准不变。
- 开发许可与运行许可分离。未通过 G-A/G-B 不阻断独立编码、静态检查、固定授权夹具和合成测试；仅阻断实际依赖该能力的运行、集成验收及发布。不得开放未验收的不可信代码执行、真实模型调用、敏感数据、危险权限或真实订单路径。真实费用仍须批准，默认预算0。
- READY 按子任务判断，不按整阶段 V 勾选判断。每轮先选择能交付业务功能的独立任务；普通阻塞最多两轮或30分钟，记录后转向其他 READY 项。不得重复无变化的历史通过测试；受影响回归除外。
- 每项延后验收登记原需求/测试编号、状态、证据、缺失能力、责任模块、补验触发条件和最终截止 M17-V；保留在 BLOCKERS.md 或现有 OpenSpec tasks 中，进度文件引用，不重复造表。下游能力就绪立即补验；不得以延期、Mock 或局部通过替代最终通过。
- OpenSpec 仅在该变更自身承诺的全部验收完成后归档；跨模块未验收项保持开放或显式迁移至关联集成变更并保留追踪。不得通过改名、拆分或归档消除未通过的硬门槛。
- 发现验收依赖环，拆成可独立实现的接口/基础能力与后续集成任务；禁止通过降低安全标准解除循环。M17-V 是唯一 V1.0 总验收，不是每阶段的验收条件。

## 一期 / 二期范围（2026-12-14 用户决定；高于本文件以下所有历史顺序与勾选解释）
- **一期（当前，个人使用）**：交付个人可用的量化研究系统，并支持开发与多 Agent 交流协作。一期优先级：
  1. 多 Agent 交流协作：M04（任务状态机、事件唤醒、群聊/讨论/结论登记、任务分派与交接、执行回执、暂停恢复）、M14 公共群聊、M12/M13 控制台中心。
  2. 个人量化研究主线：M05 本地数据（腾讯日线等）/PIT/质量 → M06 实验登记与结果 → M07 回测与样本外评估 → M09 回放 → M11 记忆 → M15 本地研究闭环与报告导出。
  3. 本地工具链与模型接入（默认预算 0，不自动真实付费）。
- **二期（企业级治理，统一延后标记 `DEFERRED（二期）`，不阻塞一期，不在一期勾选通过）**：受保护身份/凭证生命周期/MFA（B07）、正式独立审计部署与正式研究级/正式资格（M10 任务 2.1/2.2）、正式数据授权/再分发（B05 正式部分）、正式供应链/SBOM/CVE/许可（B02/B09 正式范围）、M16 正式发布/灾备/72h 稳定性、M17-V 正式总验收、AT07/AT12/AT13 正式验收项、B10 证据工件边界审核、M02/M04/M06/M12/M16 各 OpenSpec 的“正式补验”任务。
- 一期保留安全底线：不做实盘自动化交易、不开放真实订单/真实资金/对外生产 API、不自动产生真实费用、不伪造测试/数据/结果、凭证不入库。一期只验证本地机制与合成/个人数据流程，“本地通过”不等于正式验收。
- 一期文档中的阻塞只指真正阻止个人使用与多 Agent 协作开发的技术/环境问题；企业级治理项不再作为一期选任务的阻塞理由。

## 当前调度入口（V2；每轮开始必须重新核对实际状态）
本文件中的历史勾选、进度记录和阶段依赖均须以当前 develop HEAD、实际代码、测试证据及 OpenSpec 回读核验；不得把历史记录直接当作当前状态。上传版本所列 M03-01/M03-02 G-A 已完成，不得再次作为默认优先任务。每轮从所有未完成子任务中，按本文件“关键路径与任务选择规则”计算当前工作项。

当前优先核查顺序（一期；不是无条件串行门禁）：
1. M04 / M14 / M12 / M13：多 Agent 交流协作与控制台——十身份/三模式/任务状态机/事件唤醒/讨论与结论登记/任务分派交接/执行回执/暂停恢复；公共群聊；控制台中心的可独立开发子项。
2. M05 → M06 → M07 → M09 → M11 → M15：个人量化研究主线——本地数据接入/PIT/质量、实验登记与结果、回测与样本外、回放、记忆、本地研究闭环与报告导出。
3. 本地工具链与模型接入（默认预算 0，不自动付费）。
4. 企业级治理项（M02 正式身份/正式恢复部署、M10 正式独立审计与正式资格、M16 正式发布、M17-M17-V、M08 正式独立审计、M02-A/M02-B 的正式补验等）统一标记 `DEFERRED（二期）`，不参与一期调度；需要时只在二期重新激活。
5. 已完成的本地切片不得重复建设；每轮以实际代码与测试为准选择下一个真正未完成的一期任务。

若当前代码/证据显示上述任务已完成或不再是关键路径，必须记录核验依据并选择下一个真正未完成的关键任务。不得机械照抄顺序。

## 仓库整理与工程验证（2026-12-13）
- [x] 以远端 develop `3f44d3328900d55f4eeadc063192fa4e087b8e82` 建立干净独立检查点；保护原 master 工作区及其修改。
- [x] Python 3.11 p311 单元测试 525 passed；前端类型检查/生产构建通过；12/12项目Skills验证通过。
- [x] 修正三项 OpenSpec tasks 编号结构问题；固定 2.4.0 严格全量结构校验 26/26 通过。不代表业务验收。
- [x] 恢复缺失原始模块规格；逐项核对需求—OpenSpec—代码—证据（2026-12-14：11 份模块规格已恢复并核验哈希，见 `docs/modules/README.md`；PRD 196 项逐项对账见 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`，`docs/PRD-REQUIREMENT-TRACE-INDEX.md` 状态同步，一致性测试 `tests/unit/test_prd_evidence_audit.py` 5 项通过（含统计行与明细行数一致校验）。S1-01 的15条证据已提交至本地 develop `eabd809`；B10 保持 OPEN，剩余范围为 21 条 OpenSpec 已勾选任务的忽略产物工件边界审核）。
- [x] 完成凭证/全历史、配置与供应链安全扫描；处置 OpenSpec 工具依赖审计的3项 high 告警（B09）（2026-12-14：见 `docs/SECURITY-SCAN-REPORT.md`；离线扫描 `scripts/validate_security_scan.py` 覆盖 544 个跟踪文件、234 个提交历史，当前树无凭证泄漏，唯一历史字面量在归档分支 `d775b34` 且按 B03 已轮换；`.tools/openspec` `npm audit` 0 漏洞（tar 8.1.8 override 生效），前端 `npm audit` 0 漏洞，`uv lock --check` 通过；规则测试 `tests/unit/test_security_scan_rules.py` 3 项通过。残余：GitHub Actions 仍按 tag 固定、B02 正式 SBOM/CVE/许可审查仍 OPEN）。
- [ ] 完成 M02–M17 正式集成、可靠性、安全和发布验收；M17-V 仍未通过。



## V2 交付管理与强制调度规则（保留 M00–M17 原任务编号）

### 1. 本文件的作用与权威关系
- 本文件继续保留 M00–M17 原始里程碑、任务编号、勾选记录和历史说明；V2 增加的是执行治理层，不改变 PRD、SAD、DECISIONS、AT01–AT13、G-A/G-B/G-C 或任何安全底线。
- 原始产品需求与已确认决策是范围依据；本文件是里程碑与优先级入口；OpenSpec `tasks.md` 是具体实施任务；DEVELOPMENT_PROGRESS 是实际进度索引；BLOCKERS 是外部阻塞及延后验收台账。发生冲突时按 ACCEPTANCE_CRITERIA.md 的 B2.2 规则和 DECISIONS.md 处理。
- 任何新拆分任务必须保留原任务 ID 作为父项，并使用稳定子编号（例如 `M04-01.a`、`M04-01.b`）；不得删除、改名或重编号原 M00–M17 项目以制造进度。
- 本文件中的 `[x]` 只允许在对应完成标准和证据全部满足后勾选。部分完成必须保留 `[ ]`，在 OpenSpec 中记录已完成子项和剩余子项。

### 2. 四层任务结构
每项工作按以下四层组织：
1. **L1 产品/阶段交付目标**：说明要形成的可使用业务能力及其对 V1 交付的贡献。
2. **L2 原始里程碑任务**：对应本文件 M00–M17 中已有任务，不创建脱离原始需求的新目标。
3. **L3 可执行子任务**：具体到接口、状态转换、业务规则、页面、数据对象或集成行为；每项应能在一个开发批次内实现或形成可验证的中间里程碑。
4. **L4 验收证据**：原始需求编号、代码路径、测试场景/命令、结果、证据位置、未覆盖范围及 G-A/G-B/G-C 阶段。

子任务描述必须包含：输入/前置条件、预期行为、失败/边界行为、完成定义、测试证据、依赖项、对应 PRD/AT 编号。不得把“研究一下”“完善一下”“继续优化”作为可勾选任务。

### 3. 任务状态定义
统一使用以下状态（不得混用）：
- `NOT_STARTED`：未实施。
- `IN_PROGRESS`：已有实际代码修改，尚未达到子任务完成标准。
- `PARTIAL`：只完成了部分行为或仅通过局部机制测试。
- `READY`：依赖已满足，可立即开发；READY 不代表已完成。
- `BLOCKED_EXTERNAL`：明确依赖人工授权、外部身份源、供应商、原始资料或资源；必须记录阻塞编号及解除条件。
- `BLOCKED_INTERNAL`：内部技术问题；责任开发智能体必须优先解决，不得伪装成外部阻塞。
- `VERIFICATION_PENDING`：代码已实现，必要测试/集成验收尚未完成。
- `PASS_GA` / `PASS_GB`：分别代表模块自身能力或跨模块真实接线通过限定验收。
- `DEFERRED`：经 DECISIONS 确认延期的范围，例如 G7-B/G8；仍保留最终范围说明，不得混入当前 V1 必做项。
- `PASS_GC`：仅由 M17-V 全系统最终验收确认。

历史任务可继续使用 `[ ]/[x]`，但 OpenSpec 与进度记录必须标注上述真实状态。Mock/合成数据只证明机制，不得升级为真实数据、真实模型或生产安全验收。

### 4. 关键路径任务选择规则
每轮开始先从未完成任务建立候选集，再按以下顺序排序：
1. 当前阶段退出条件所必需、且阻塞多个下游模块的内部关键任务。
2. 已经有明确实现缺口、可在本轮解除的关键阻塞。
3. 当前阶段原始业务功能中，依赖已满足且可形成可验收成果的任务。
4. 能直接解除其他核心任务依赖的接口/契约/基础能力。
5. 其他独立业务功能。
6. 非必要优化、代码美化、重复测试和候选技术探索。

排序时必须同时考虑：原始需求优先级、下游影响数量、依赖是否满足、是否属于当前阶段目标、预计可形成的验收成果。不能只按“最容易做”或“无阻塞”排序。

READY 子任务可并行推进，但并行任务必须服务于当前阶段交付目标，或明确记录其关键路径贡献。不得用大量低价值 READY 工作替代关键路径。

### 5. 阶段目标与退出条件
阶段不要求所有下游模块先完成才允许独立开发；但每个阶段必须定义：
- 阶段交付目标（用户可观察的业务能力）。
- 必须关闭的原始里程碑子任务。
- 必须通过的 G-A 项。
- 已具备条件的 G-B 集成项。
- 仍被外部阻塞的项目及其最终截止验收。
- 阶段退出条件与未完成例外清单。

阶段退出不得仅依据单元测试数量、代码量或 PoC 文件数量。必须至少有一项与阶段目标直接对应的可运行业务流程/接口/用户操作及其验证证据。安全、审计、预算及真实授权硬门槛不得作为例外放行。

阶段推进可采用依赖图并行，不要求 M02–M17 全部串行。外部阻塞只冻结直接依赖该条件的运行/验收；不得冻结不依赖该条件的安全合成实现、接口契约、固定授权夹具及独立模块开发。

### 6. 阻塞处理规则
- 内部技术阻塞：先给出根因、最小修复方案和回归范围，优先解决；不得因测试失败立即切换到无关任务。
- 外部阻塞：记录 BLOCKERS 编号、影响的原始需求/任务、责任模块、缺失条件、已尝试方案、替代的安全开发路径、解除触发条件和最终截止 M17-V。
- 普通阻塞最多连续两个开发批次或 30 分钟诊断；到限后必须做一次正式决策：继续攻克（说明新增证据）、拆分接口/基础能力、或登记外部阻塞并切换到另一个关键路径任务。禁止不留记录地绕开。
- B02/B04/B05/B07 不得被描述为整个项目总阻塞；只冻结直接依赖它们的正式验收或运行。B07 已按用户 2026-12-14 决定降级为 DEFERRED（一期不做实盘自动化交易，不考虑受保护身份/强认证/凭证生命周期），一期不实现真实身份源；依赖真实身份源的正式验收保持 NOT_RUN 不冒充通过，若进入实盘/真实订单/生产部署/对外 API 再重新激活。缺失原始规格不得自行编造，按现有 PRD/SAD/DECISIONS 推导的部分必须标注“推导”并留待用户确认。
- G7-B/G8 按 D02/D03 延期，不作为当前 V1 开发阻塞；不得实现真实订单路径。

### 7. 反原地循环与进度考核
每个开发批次开始前，记录本批计划关闭的原始需求编号、OpenSpec 子任务、阶段目标及预计验收证据。
每批结束后比较：
- 新增 `PASS_GA` / `PASS_GB` 的原始需求数量；
- 已关闭的关键路径任务数量；
- 已解除的内部阻塞数量；
- 新增可运行业务流程/接口；
- 关键路径剩余任务是否减少；
- 本批失败/未通过项目及处理决定。

若连续两个开发批次：
- 没有新增原始需求的有效验收证据；
- 没有解除任何关键路径内部阻塞；
- 也没有形成关键路径必需且可验证的中间成果；
则必须触发“方向纠偏”：暂停非关键开发，重新核对关键路径、根因和任务优先级，并在 DEVELOPMENT_PROGRESS 中解释为何前两批没有交付增量。不得通过拆出更多小任务或增加测试数量规避此规则。

大型任务允许跨批次，但每批必须交付事先定义的可验证中间成果，且不能将中间成果冒充完整需求通过。

### 8. 本地批次开发与验证（不向 GitHub 提交）
- 每批建议 5–8 个关联小任务或 1–3 个较大任务；以功能完整性为准，不为凑数量拆分任务。
- 所有开发直接在用户指定的本地工作区进行；集中修改代码、测试、OpenSpec 和进度记录。
- 当前工作方式为本地开发，不向 GitHub push，不创建 PR，不触发 GitHub Actions，也不把 GitHub 远端作为本轮交付目标。
- 每批运行受影响的本地测试、静态检查、前端构建及必要的本地集成验证。验证失败先集中修复，再按受影响范围重跑。
- 默认不自动创建本地 Git commit；先保留本地工作区修改和清晰的差异。只有用户明确要求时才创建本地 commit。
- 每批结束检查 git status、git diff、秘密扫描、格式/静态检查和文档引用；不得覆盖用户已有修改、清理未知文件或重置工作区。
- 需要跨会话交接时，将真实检查点、未完成任务和测试证据写入本地 DEVELOPMENT_PROGRESS、OpenSpec 和 BLOCKERS，不依赖远端同步。

### 9. 每轮工作指令与汇报模板
每轮开始必须给出简短的“当前交付目标 + 原始需求编号 + 本批任务 + 完成标准”，随后立即实施，不得停留在计划。
每批结束汇报：
- 本批对应的原始需求编号；
- 实际完成的代码/接口/页面/业务行为；
- 新增 `PASS_GA/PASS_GB` 证据及其范围；
- 失败、未验证、外部阻塞；
- 关键路径前后变化；
- Git 提交和 CI 实际结果；
- 下一批必须完成的交付目标。

不得把读取文档、更新计划、增加测试文件或 Git 提交本身计为产品功能进展。

### 10. 本轮起始动作
从当前 develop HEAD 重新读取 MASTER_TODO、DEVELOPMENT_PROGRESS、BLOCKERS、对应 OpenSpec 和实际代码。先核对 M03-01 已完成、M02-A 尚未完成以及 M04/M05/M12 的独立任务状态；纠正过期调度入口。随后选择一个能推进核心交付的明确任务批次，实际实施代码和测试。不得重复已通过的 M03-01 G-A，也不得把 M17-V 的外部阻塞作为停止开发理由。

## 横切工程规范
- [x] B2.1 Skills增强包整合：12个项目Skills、AGENTS规则、验证器及当前验收状态已记录；详情见`docs/B2.1-INTEGRATION-REPORT.md`。此项仅完成开发工作流整合，不代表新增业务PoC通过。

| 阶段 | 集成能力依赖（非整阶段开发门槛） | PoC映射 | 目标 |
|---|---|---|---|
| M00 | — | S0 POC01–02 | 工程接管 |
| M01 | 00 | POC03–04 | 关系库与事件总线 |
| M02 | 01 | POC20–22 | 独立控制与预算 |
| M03 | 02 | POC09 | 模型网关 |
| M04 | 01,02,03 | POC08,10 | Agent与调度 |
| M05 | 01,02 | POC15 | 数据中心 |
| M06 | 04,05 | POC11–14,16 | 研究工作台 |
| M07 | 05,06 | POC16–17 | 双回测与评价 |
| M08 | 02,07 | POC18 | 独立审计 |
| M09 | 02,05,07,08 | POC19 | 历史回放 |
| M10 | 08,09 | POC24 | 资产与准入 |
| M11 | 01,02,04 | POC05–07,23 | 记忆与进化 |
| M12 | 00 | POC24 | 前端框架 |
| M13 | 12 | POC24 | 十大中心 |
| M14 | 04,12,02 | POC10,24 | 唯一公共群聊 |
| M15 | 03,04,05,06,07,08,09,10,11,13,14 | POC24 | 端到端研发闭环 |
| M16 | 15 | POC21–22,24 | 系统可靠性与发布准备 |
| M17 | 16 | 全部 | V1验收 |

## M00 工程接管
参考：父目录 docs 中 DECISIONS, SAD；PoC S0 POC01–02。集成能力依赖（独立开发不等待整阶段）：—。
- [x] M00-01 核验本地Git、忽略规则、凭证轮换、依赖锁、项目结构（2026-12-12；依赖锁发现运行依赖尚未入pyproject/uv.lock，转M01建立）。
- [x] M00-02 初始化OpenSpec（项目本地固定版本，Codex支持）。
- [x] M00-03 记录实际状态及检查证据。
- [x] M00-V 验收：单元测试/收集/Compose配置可重复；无秘密跟踪；OpenSpec验证通过。

## M01 关系库与事件总线
参考：父目录 docs 中 S1实施文档, resources；PoC POC03–04。集成能力依赖（独立开发不等待整阶段）：00。
- [x] M01-01 复用MySQL测试（复核既有S1-01报告及证据；不重复842.66秒全套回归）。
- [x] M01-02 补DB13整库逻辑备份恢复（aqs_poc_test全部14表；独立临时schema恢复；列结构/逐表行数对账PASS；证据见M01报告及artifacts/db13元数据）。
- [x] M01-03 Redis认证/AOF/noeviction（本地合成PoC，配置和正/负认证已实测；供应链审查仍由B02跟踪）。
- [x] M01-04 Outbox relay、Inbox、版本缺口、重建（EVT01–16限定PoC验收通过；详见报告及验收矩阵）。
- [x] M01-V 验收：复用既有DB01–12/14证据，DB13当前PoC测试库14表整库隔离恢复PASS；EVT01–16限定PoC场景PASS，1000条权威事件/Stream/Inbox/副作用全量对账100%。不代表生产灾备或供应链审查通过。

## M02 独立控制与预算
参考：父目录 docs 中 safety, resources；PoC POC20–22。集成能力依赖（独立开发不等待整阶段）：01。
- [ ] M02-01 独立控制进程、权限、命令风险、审批绑定、紧停、四级预算、租约 fencing、沙箱。
- [ ] M02-V 验收：AT09/11/12；未知费用保留；停止后无新模拟订单；隔离负面测试。
- [ ] M02-A（G-A）基础能力验收：核对已有证据；补分阶段恢复、受保护身份/控制接口、底层写入口封闭、预算真实死锁及独立可测故障；未完成仍 PARTIAL，不阻断独立开发。（2026-12-14 本地切片：分阶段恢复已在 3.5 完成，底层写入口封闭已实现并由 `tests/unit/test_m02_control_write_closure.py` 3 项验证，`SafetyControlApplication` 成为默认唯一写入边界；受保护身份/证据源/正式验收仍受 B07（DEFERRED，一期不做实盘自动化交易，用户 2026-12-14 决定可不考虑身份问题）等约束，相关项保持 NOT_RUN 不冒充通过，本地合成安全状态机与模拟链路可继续开发，M02-A 保持 PARTIAL。）
- [ ] M02-B（G-B）集成验收：以下补验映射全部关闭后方可关闭 M02-V；不提前勾选。

| 原验收缺口 | 补验责任及触发 |
|---|---|
| AT09 BUD-05/06/07 真实调用、账单、取消/崩溃 | M03 网关接线及授权后；真实死锁独立在 M02 补验 |
| AT09 BUD-08 循环/资源 | M04 调度与循环控制就绪 |
| AT11 TASK-01/02/06/09 任务租约/副作用 | M04/M06 实际任务与实验接线 |
| AT11 TASK-04 回测检查点 | M07 回测恢复就绪 |
| AT11 SEC-12/13、2.2c、B07（DEFERRED，一期范围外）、分阶段恢复 | M02 受保护控制部署先验；各业务出口在 M04/M06/M09 接线后补验；真实身份源/强认证不在一期范围，后续实盘或生产部署时重新激活 |
| AT11 REP-10 全部新增模拟订单 | M09 全订单出口接线后 |
| AT12 SEC-01–11/14 正式沙箱、工具、凭证及核心修改 | M02 基础隔离先验；M03/M04/M06 实际接口就绪后，开放对应权限前补验 |
| AT05/AT12 盲测隔离、独立审计 | M08 独立存储/身份/执行器就绪后 |
| AT12 灾备、SEC-15、B02；AT13 | M16 实际发布物与完整系统就绪后；M17 前关闭 |

上述索引不替代诊断报告完整细项；Codex 将所有未关闭细项逐条映射到现有 OpenSpec/阻塞记录。B05 真实数据/模型授权仍须人工确认。

当前状态（2026-12-12）：M02-01部分交付：STOP/显式恢复/fencing及四级预算账本SQLite切片已实现；截至2026-12-12本次续跑，M02专项SQLite测试12 passed、单元/环境回归21 passed；包含UNKNOWN故障注入回滚、预算幂等及控制审计链损坏拒绝/紧停可用。四级预算账本MySQL原子性/并发/未知费用保留切片已验收；MySQL STOP/fencing对副作用事务串行化切片已验收；MySQL审计链读回/STOP-fencing及链缺失初始化拒绝限定场景均已PASS（详见任务2.3及报告；隔离schema保留）；独立控制进程、受保护真实身份源/强认证、完整审批入口与生命周期、高风险身份复核、外部费用对账、沙箱及完整系统安全验收未完成；审批绑定仅有机制切片。详见`DEVELOPMENT_PROGRESS.md`及`openspec/changes/m02-independent-control-budget/`，M02-V保持未通过。

2026-12-12 续跑：固定只读输入、隔离、限量及同容器 STOP／SQLite 写出口均实机通过；独立本地 IPC 控制失联零发布及模拟订单意图停机拒绝通过限定实测。受保护部署失联和全部订单路径未验，M02-01/M02-V 不勾选；详见验收矩阵、进度与 B07。

2026-12-12：M02-01 固定合成资源隔离的 Docker 正负对照通过（两哨兵、同一临时 Redis、Docker socket 缺失、末尾 PONG 及完整退出复核）。`m02-sandbox-canary-isolation` 仅闭合本地 1.1/1.2；受保护部署、真实盲测和凭证隔离仍未完成，M02-V 不勾选。

2026-12-12：M02-01 新增精确资源权限的本地合成读切片，17 专项/166 全单元通过；B07 与受保护业务联验仍未完成，细项见 `openspec/changes/m02-scoped-progress-access/`。

2026-12-12：M02-01 / AT09 的本地合成费用差异复核已通过，只读且不释放 UNKNOWN 预留；真实账单接线及 M02-V 仍未验收，见 `openspec/changes/m02-offline-cost-review/`。

2026-12-12 专项诊断：AT09/11/12 和 M02-V 未关闭。预算预留 MySQL 1213 有界重试已修复，5 个新增注入用例通过（真实死锁、正式账单和循环仍待验）；正式 2.2c、人工分阶段恢复、全部新增模拟订单和完整隔离仍阻断。不重跑历史已通过批次。M02-V 与 V1.0 逐项证据/缺口见 `docs/poc-reports/M02-ACCEPTANCE-DIAGNOSIS.md`。

### M02身份授权切片（2026-12-12；非M02-V）
- 新增`poc/security/authz.py`：服务端认证器注入、可信Principal、三级角色默认拒绝策略；请求方不能自报actor/role。专业Agent仅保留申请类权限，资源级任务暂停不授权。真实订单/盲测原始数据/审计证据删除/审计否决解除对所有角色拒绝。
- 专项及最终单元回归`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` → exit 0，27 passed；Ruff 0.17.7 check/format通过；OpenSpec 2.4.0严格验证通过。证据：`docs/poc-reports/M02-IDENTITY-AUTHZ-REPORT.md`。
- 新增SafetyControlApplication应用服务完成STOP/恢复身份授权接线，但尚无HTTP入口/真实受保护身份源，部署层也尚未阻断低层mutator直连，不构成生产身份安全验收；M02独立服务、MySQL审计链回归（资源门槛）、审批绑定、沙箱/盲测及AT09/11/12仍未完成，M02-V保持未通过。

### M02审批绑定与执行状态分离切片（2026-12-12；非M02-V）
- 新增poc/security/approval.py及tests/unit/test_bound_approval.py，实现内容/目标/变更版本/预算上限/UTC有效期摘要绑定、服务端审批授权、必填审批证据、过期失效、可信执行证明及审批/执行分离。仅SQLite机制测试，不接HTTP/真实身份源/真实执行器，不代表防篡改审计。
- 全单元`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` exit 0，31 passed；MySQL 8.4.13专属集成`tests/integration/test_mysql_bound_approval.py` 1 passed，同日`tests/integration/test_mysql_safety_control.py` 1 passed；Ruff 0.17.7 check/format通过；OpenSpec 2.4.0 strict validate通过；技能验证器12/12；详见`docs/poc-reports/M02-BOUND-APPROVAL-REPORT.md`。变更`openspec/changes/m02-bound-approval-execution/`未归档。
- （此为MySQL实测前的历史状态，已由后续检查点更新。）M02-V仍未通过。
### M02逐服务紧停确认切片（2026-12-12；非M02-V）
- SAFE-UI-49/50限定机制通过：STOPPING即封锁、完整当前轮次确认才STOPPED、显式旧库迁移关闭危险入口；47单元、4 MySQL 8.4.13实测（并发/旧快照/连接失效/审计链缺失）。证据见`docs/poc-reports/M02-STOP-CONFIRMATION-REPORT.md`及进行中的OpenSpec `m02-stop-confirmation`。
- M02-01仍部分完成；独立进程和集成服务的可信回执、B07、独立恢复证据、沙箱、端到端模拟订单保护未验收。M02-V不勾选，不跨过依赖做正式M03验收。

### M02独立恢复证据门禁切片（2026-12-12；非M02-V）
- SAFE-UI-52应用层限定机制PASS：独立证据缺失/超时/不完整/过期/跨围栏默认拒绝；人工确认不代替八项检查，摘要与恢复在权威事务同提交。最终65单元、5实际MySQL通过。[验收报告](docs/poc-reports/M02-RECOVERY-EVIDENCE-REPORT.md)；真实来源/独立凭证、分阶段恢复、沙箱及AT09/11/12保持待验收。

### M02 / POC-22 合成沙箱探针（2026-12-12；非M02-V）
- Docker Desktop实跑基线和配置负对照均在预期退出；网络none、非root/无cap、只读根、受限tmpfs及cgroup配置实测。见`docs/poc-reports/M02-SANDBOX-PROBE-REPORT.md`。后续 SEC-06–09 限定合成实机矩阵已通过（CPU限流、OOM、PID拒绝、宿主超时与正常对照），见`docs/poc-reports/M02-SANDBOX-RESOURCE-ENFORCEMENT-REPORT.md`。任务工件的合成字节契约已过23个专项、88个单元总回归，见`docs/poc-reports/M02-SANDBOX-ARTIFACT-BOUNDARY-REPORT.md`；下一步实测可信宿主仅授权输入可读、隔离输出及限量读，随后接独立停机与出站写封锁。完整秘密/盲测隔离及独立控制仍需验收，M02-01/AT12仍部分完成，M02-V不勾选。

- 固定夹具续跑：宿主真实目录/数量/大小/链接拒绝及独立进程停机、失联、并发发布通过合成机制验证；固定 Docker 只读输入/输出隔离已实机通过；同一 Docker 容器 STOP/发布门禁联动的后续探针两次因内存门槛未启动。证据 `docs/poc-reports/M02-FIXED-FIXTURE-CONTROL-REPORT.md`，细项由 OpenSpec 管理。保持 M02-01、M02-V 未勾选及不可信执行入口关闭。

## M03 模型网关
参考：父目录 docs 中 resources；PoC POC09。集成能力依赖（独立开发不等待整阶段）：02。
- [x] M03-01 MODEL-L0–L4、适配器、路由、成本预留/结算、超时、缓存。
- [x] M03-02 LiteLLM候选（仅受限合成对照，不代表生产采用）。
- M03-01 G-A 与 M03-02 固定候选对照已完成；范围和正式接线边界见 `openspec/changes/m03-offline-model-gateway/`。
- [ ] M03-V 验收：零预算拒绝付费；真实模型未授权则标NOT_RUN；确定性测试。

## M04 Agent与调度
参考：父目录 docs 中 PRD, SAD, research, chat；PoC POC08,10。集成能力依赖（独立开发不等待整阶段）：01,02,03。
- [ ] M04-01 十身份、三模式、任务状态机、事件唤醒、有限讨论、优先级、去重、暂停恢复。
- [x] M04-01.a 确定性任务状态机、租约/检查点、SQLite 与 MySQL 合成日志（本地切片，任务 1.1–1.3）。
- [x] M04-01.b 十身份角色路由与合成分派器（本地切片，任务 3.1/4.1/5.1）。
- [x] M04-01.c 持久任务事件唤醒与依赖门控（本地切片，任务 6.1–6.12）。
- [x] M04-01.d 有界多 Agent 讨论（本地切片，任务 7.1）。
- [x] M04-01.e 七级优先级与幂等去重（本地切片，任务 9.1）。
- [x] M04-01.f 运行中任务检查点模式迁移（本地切片，任务 9.2 本地部分）。
- [x] M04-01.g 讨论结论发布公共群聊（本地切片，任务 10.1）。
- [x] M04-01.h 研究计划自动生成与立项前历史经验检索（本地切片，任务 11.1/11.2）。
- [x] M04-01.i 异常任务隔离与自动重新分配（本地切片，任务 12.1，2026-12-15）。
- [x] M04-01.j 本地合成 Worker 执行器（本地切片，任务 13.1，2026-12-15）。
- [x] M04-01.l 本地后台 Worker 定时循环入口（本地切片，任务 14.1，2026-12-15）。
- [ ] M04-01.k 真实 Worker、MySQL/Redis、受保护身份与预算联验（G-B，任务 2.1/2.2/8.1）。
- [ ] M04-02 LangGraph候选。
- M04-01 局部 G-A：确定性状态机、租约/检查点和合成 SQLite/Outbox 原子性已测；业务执行与 MySQL/Redis 联验待接线，见 "openspec/changes/m04-task-state-machine/"。
- M04-01 局部 G-A：讨论结论登记到公共群聊已实现——闭合结论由总指挥发布 task_card（含讨论/任务引用并 @ 参与者）、按引用幂等，无任务草稿时发文本+discussion 引用；`poc/scheduler/discussion_chat.py`，`tests/unit/test_m04_discussion_chat.py` 5 项，2026-12-15 本地通过（任务 10.1）。
- M04-01 局部 G-A：自动生成研究计划与任务依赖已实现——按研究主题确定性生成七步顺序计划（数据快照→协议→回测→walk-forward→稳健性→报告→复核）并写入本地 M04 任务日志（不可变依赖边、幂等复用、可挂接既有前置任务）；`poc/research/local_research_plan.py`、`scripts/run_local_plan.py`，`tests/unit/test_local_research_plan.py` 10 项，2026-12-15 本地通过（任务 11.1）。
- M04-01 局部 G-A：立项前自动检索历史研究经验已接入本地研究计划创建前——`prior_research_memories` 按主题检索已验证实验记忆（排除未验证、非实验类型与越权可见性，记忆库不存在返回无历史且不建文件），`scripts/run_local_plan.py --memory-database` 输出相关历史研究；`tests/unit/test_local_research_plan.py` 13 项，2026-12-15 本地通过（任务 11.2，AUT-003）。
- M04-01 局部 G-A：异常任务隔离与自动重新分配已实现——`poc/scheduler/task_recovery.py` 扫描租约过期的运行任务，未达阈值经既有 `EXPIRE` 状态迁移回 `retry_wait`（尝试耗尽则 `failed`），累计租约过期达到 `max_expiries` 或持久分配与当前角色策略不符时 `PAUSED` 隔离并记录原因与恢复事件；隔离任务不可领取，需 `release` 后经 `RESUME` 恢复；恢复 tick 在重试延迟到期后按不可变持久分配自动重新认领给原策略路由 Agent，重复 tick 幂等；`poc/scheduler/task_journal.py` 暴露只读 `engine` 属性；`tests/unit/test_m04_task_recovery.py` 11 项，2026-12-15 本地通过（任务 12.1，AGT-009 已验证（本地合成））。
- M04-01 局部 G-A：本地合成 Worker 执行器已实现——`poc/scheduler/local_worker.py` 的 `LocalSyntheticWorker` 按优先级顺序认领就绪/重试任务（沿用持久分配工作类型或默认回测路由），执行确定性合成步骤并写入 SHA-256 结果摘要，或按 `simulated_failures` 注入合成失败进入重试/失败终态；tick 扫描过期租约、接管恢复模块重新分配的运行中任务、跳过隔离与未就绪依赖，受 `max_tasks` 限制且重复 tick 幂等；`tests/unit/test_m04_local_worker.py` 16 项，2026-12-15 本地通过（任务 13.1）。
- M04-01 局部 G-A：本地后台 Worker 定时循环入口已实现——`poc/scheduler/worker_loop.py` 的 `LocalTaskLoop` 按固定间隔周期调用 `LocalTaskRunner.tick`（过期扫描、合成执行、回执与异常通知），支持显式时间戳有界推进与守护线程自动运行，重复启动拒绝、停止等待退出、单次 tick 异常记录不终止循环；`scripts/run_task_loop.py` 提供 CLI，`poc/chat/public_chat_service.py` 通过 lifespan 自动启停并提供 `/api/chat/tasks/loop` 状态与启停端点；`tests/unit/test_m04_worker_loop.py` 9 项、`tests/unit/test_m14_worker_loop.py` 3 项，2026-12-15 本地通过（任务 14.1/1.15）。
- [ ] M04-V 验收：AT01；独立审计权限；重启不重复副作用。

## M05 数据中心
参考：父目录 docs 中 data；PoC POC15。集成能力依赖（独立开发不等待整阶段）：01,02。
- [ ] M05-01 授权数据源适配、Bronze/Silver/Gold、PIT、快照、质量、历史规则、期货真实合约。（2026-12-14 本地切片：`poc/data/synthetic_quality.py` 合成本地 G-A 八维质量评价、95/85 两档处置、重大缺陷独立否决、隔离与版本化重评，`tests/unit/test_m05_synthetic_quality.py` 7 项；`m05-synthetic-pit-snapshots` 任务 1.3 已勾选。用户 2026-12-14 晚确认当前使用腾讯日线数据、后续再补数据源；`poc/data/local_daily.py` 的 `evaluate_local_daily` 已接入本地腾讯日线导出生成质量报告（任务 1.4、`tests/unit/test_m05_local_daily_ingestion.py` 8 项），本地开发不再因数据源缺失阻塞；正式数据授权/再分发与 D1–D7 准入仍待后续，2.1 保持 OPEN，本行不勾选。）
- M05-01/M15 待决策参数非最终默认提案（2026-12-15，一期）：`poc/research/provisional_evaluation_defaults.py` 为 TBD-006/007/009/016 提供本地合成占位默认值（显式 `PROVISIONAL=True`/`IS_FINAL=False`、可覆盖、确定性摘要），TBD-007/009 复用数据层单一来源；`tests/unit/test_provisional_evaluation_defaults.py` 17 项、`m10-synthetic-research-evidence` 任务 9.1。正式阈值/权重/方法仍待人工决策，TBD 状态保持待决策，不构成正式评价口径或验收。
- M05-01/M15 评价配置可配置化（2026-12-15，一期）：`config/evaluation_defaults.json` 提供四项默认参数（后期改配置即可，无需改代码）；`EvaluationConfig`/`load_evaluation_config`/`config_digest` 支持 JSON 加载（缺字段回退默认、未知字段拒绝）与确定性摘要；`evaluate_quality`/`evaluate_local_daily` 支持注入权重与阈值；`scripts/run_local_research.py --eval-config`/`--quality` 端到端生效并标注来源；`tests/unit/test_evaluation_config.py` 15 项、`m10-synthetic-research-evidence` 任务 9.2。正式决策仍待人工确认，TBD 状态保持待决策。
- M05-01/DAT-001–004 本地多数据源配置切片（2026-12-15，一期）：`poc/data/local_data_sources.py` 提供 `aqs-local-data-sources-v1` 规范化 JSON 配置（主数据源必填、备用有序、交叉校验可选，拒绝未知字段/重复 `source_id`/非法路径）与 `tencent_zh_csv`/`standard_en_csv` 适配器注册表，`load_with_fallback` 主源失败按顺序回退并记录失败原因，`cross_check_sources` 逐日逐字段比对并报告差异、两侧缺失与加载失败；`scripts/run_local_data_sources.py` 提供 `--validate`/`--load`/`--cross-check`/`--print-template`；`tests/unit/test_m05_local_data_sources.py` 33 项、`m05-synthetic-pit-snapshots` 任务 2.0a；PRD DAT-001 部分（本地合成）、DAT-002–004 已验证（本地合成），统计 42/104/32/2/16。- M05-01/DAT-005/DAT-006 本地市场字段/代码映射与增量摄取切片（2026-12-15，一期）：`poc/data/local_market_mapping.py` 提供中英文表头别名映射（`map_field_names`/`project_row`，未知列忽略、歧义/缺字段拒绝）、A 股代码规范化（`normalize_symbol` 输出 `EXCHANGE.CODE`，裸 6 位按首位推断 SH/SZ/BJ，覆盖 B 股 200/900 与北交所 920）、`to_synthetic_instrument`（`SYN_<code>`）与 `load_universe`（读取 `code,name,status`）；`poc/data/local_incremental.py` 基于 `local_ingest_days` 增量摄取本地日线：未摄取日冻结 `FrozenOHLCV` 写入 `FrozenOHLCVStore`，同摘要幂等跳过（含更晚截止），异摘要按修订冲突整批拒绝且不写入，重复/截止前/偏离价位/坏 CSV 拒绝，按标的维护水位并按 `source_id` 隔离；`scripts/run_local_incremental.py` 提供 `--csv`/`--database`/`--source-id`/`--as-of`；`tests/unit/test_m05_local_market_mapping.py`、`tests/unit/test_m05_local_incremental.py` 共 40 项、`m05-synthetic-pit-snapshots` 任务 2.0b；PRD DAT-005 补证据（部分（本地合成））、DAT-006 未实现→部分（本地合成）、DAT-008 补本地回退/交叉校验证据，统计 43/108/27/2/16。未勾选 M05-01/M05-V（仍缺真实供应商自动采集调度、交易日历/退市/历史成分、期货合约映射、分层与正式验收）。
未勾选 M05-01/M05-V（仍缺真实供应商采集、分层、正式授权与 DAT-008 完整切换验收）。
- [ ] M05-V 验收：AT03；未来数据拒绝、缺失隔离、版本复现。

## M06 研究工作台
参考：父目录 docs 中 research, PRD；PoC POC11–14,16。集成能力依赖（独立开发不等待整阶段）：04,05。
- [ ] M06-01 机会扫描、预注册、策略版本、代码沙箱、实验登记、失败复盘、版本对比、证据血缘。
- [ ] M06-02 候选组件限时评估。
- M06-01 局部 G-A：M05→M06→M07 固定合成闭环已验证参数冻结、计算前登记、失败留痕及结果证据原子落库，见 `openspec/changes/m06-synthetic-experiment-register/`。
- M06-01 本地研究课题与假设登记切片（2026-12-15，一期，RES-002/RES-003）：`poc/research/local_research_topic.py` 人工指定课题/假设规范化后以确定性 `HYP-` ID 幂等写入本地 SQLite；同一标的与周期内相同规范化假设拒绝重复登记，同课题不同假设作为相关课题允许并单列；`scripts/run_local_topic.py` 提供登记/`--check-only`/`--list` 及可选 `--plan-database` 联动 `create_local_research_plan` 创建或复用七步计划；`tests/unit/test_local_research_topic.py` 23 项；PRD RES-002/RES-003 改已验证（本地合成），统计 39/101/38/2/16。未勾选 M06-V（缺真实模型/正式立项与完整研究台）。
- [ ] M06-V 验收：AT02；所有尝试登记；不可变冻结；代码执行受控。

## M07 双回测与评价
参考：父目录 docs 中 evaluation, SAD；PoC POC16–17。集成能力依赖（独立开发不等待整阶段）：05,06。
- [ ] M07-01 快速筛选与事件驱动。
- [ ] M07-02 交易成本、A股T+1/涨跌停/停牌、期货保证金/换月。
- [ ] M07-03 八维评价、OOS、稳健性、DSR/PBO适用性。
- M07-03 局部 G-A（walk-forward CLI/报告切片）：`poc/backtest/local_daily_walk_forward.py` 新增 `render_walk_forward_markdown`，`scripts/run_local_research.py --walk-forward` 追加样本外折叠表、平均测试收益、正收益折数与样本外证据摘要（`tests/unit/test_m07_local_walk_forward.py` 5 项通过，2026-12-15；`m07-synthetic-pit-accounting` 任务 3.12）。
- M07-03 局部 G-A（稳健性/压力切片）：`poc/backtest/local_daily_robustness.py` 阈值敏感性与费用压力重跑、`scripts/run_local_research.py --robustness` 报告节，见 `openspec/changes/m07-synthetic-pit-accounting/` 任务 3.11；非正式 DEL-006 验收。
- M07-03 局部 G-A（参数搜索/重采样切片，2026-12-15）：`poc/backtest/local_daily_analysis.py` 阈值网格逐点重跑机械排序（BT-009）与固定种子日收益 bootstrap 分位（BT-011），`scripts/run_local_research.py --parameter-search`/`--bootstrap` 报告节与确定性证据摘要，`tests/unit/test_local_parameter_bootstrap.py` 14 项本地通过；`openspec/changes/m07-synthetic-pit-accounting/` 任务 3.13/3.14；机械首位阈值不自动采纳、非正式 BT-009/BT-011 验收。
- M07-02/M07-03 本地交易成本压力测试切片（2026-12-15，一期，BT-010）：`poc/backtest/local_cost_stress.py` 按手续费倍数（默认 `0,1,2,3,5,10`，含零费用反事实）逐点重跑同一夹具，记录每档费用/成交节点/累计手续费/总收益率/最大回撤/相对基准变化与盈亏临界倍数，输出 `aqs-local-cost-stress-v1` 规范化证据摘要与边界 Markdown；`scripts/run_local_research.py --cost-stress`/`--cost-multipliers` 接入；`tests/unit/test_local_cost_stress.py` 8 项、`m07-synthetic-pit-accounting` 任务 3.15；PRD BT-010 改已验证（本地合成），统计 43/104/31/2/16。未勾选 M07-02/M07-V（仍缺滑点、冲击成本、期货保证金/换月等正式验收项）。
- M07-02/M07-03 本地合成合约换月机制切片（2026-12-15，一期，BT-006）：`poc/backtest/local_rollover.py` 对旧/新两个合约的本地日线序列在声明决策日收盘观察、下一共同交易日收盘平旧开新（决策日须为共同交易日，执行日严格晚于决策日，追加后续 bar 不改变结果与摘要），输出决策日/执行日双方收盘、价差、换月前现金净变化、两腿费用与扣费后净现金变化及 `aqs-local-rollover-v1` 规范化证据摘要与边界 Markdown；`scripts/run_local_rollover.py` 提供 `--old-csv`/`--new-csv`/`--decision-day`/`--units`/`--fee-per-leg`/可选 `--output`；`tests/unit/test_local_rollover.py` 13 项、`m07-synthetic-pit-accounting` 任务 3.16；PRD BT-006 未实现→部分（本地合成），统计 43/111/24/2/16。未勾选 M07-02/M07-V（仍缺真实期货合约、交易所规则/日历、保证金、合约乘数与连续合约拼接等正式验收）。
- [ ] M07-V 验收：AT04；金标准对账；G1–G5真实证据；不事后改阈值。

## M08 独立审计
参考：父目录 docs 中 audit；PoC POC18。集成能力依赖（独立开发不等待整阶段）：02,07。
- [ ] M08-01 独立存储身份执行器、盲测冻结、受控披露、暴露台账、独立复算及否决。
- M08-01 局部 G-A：同谱系、同序列的合成暴露重叠台账已测，独立部署及正式盲测见 `openspec/changes/m08-synthetic-blind-exposure/`。
- [ ] M08-V 验收：AT05；越权及泄漏测试；G6；已暴露盲集不可用于调参后复验。

## M09 历史回放
参考：父目录 docs 中 replay；PoC POC19。集成能力依赖（独立开发不等待整阶段）：02,05,07,08。
- [ ] M09-01 虚拟时钟、确定性撮合、独立模拟账户、账本、恢复、风险拦截。
- M09-01 局部 G-A：合成 M05 快照的可用时间排序、持久游标及精确重投已测，正式撮合和账户联验见 `openspec/changes/m09-synthetic-replay-clock/`。
- M09-01 本地模拟盘自动评价切片（SIM-011，2026-12-15，一期）：`poc/replay/local_replay_evaluation.py` 从回放账本自动汇总成交/费用/净值指标并复用 TBD-006 非最终门槛（未提供回撤则 UNEVALUATED）；`scripts/run_local_research.py --replay-evaluation`、`scripts/run_local_runbook.py` 同步接入；`tests/unit/test_local_replay_evaluation.py` 15 项、`m09-synthetic-replay-clock` 任务 9.1。仅本地合成账本评价，不是正式 SIM-011 验收。
- M09-01/M07-03 局部 G-A（回测与模拟盘对比切片，2026-12-15）：`poc/replay/local_backtest_replay_comparison.py` 在同一本地日线 CSV 上分别运行 M07 固定收盘夹具与 M09 回放账本，并列输出各自确定性指标与摘要，`scripts/run_local_research.py --backtest-replay` 报告节，`tests/unit/test_local_backtest_replay_comparison.py` 12 项本地通过；`openspec/changes/m09-synthetic-replay-clock/` 任务 8.1；两套会计口径不同（整数分币固定费用 vs NET_V2 十进制费率撮合），报告显式声明不构成一致性断言、不是正式 SIM-010 验收。
- [ ] M09-02 G7-A。
- [ ] M09-V 验收：AT06；PIT、事件顺序、无重复成交、无实盘路径。

## M10 资产与准入
参考：父目录 docs 中 assets；PoC POC24。集成能力依赖（独立开发不等待整阶段）：08,09。
- [ ] M10-01 候选/研究级/历史档案、正式资格禁用。
- [ ] M10-02 独立R准入、失效传播、证据包导出。
- M10 局部 G-A：合成结构预检验证同版本、否决、失效及独立 R 的证据绑定，正式资格写入和交付包待验，见 `openspec/changes/m10-synthetic-research-evidence/`。
- M10 局部 G-A（2026-12-14）：`poc/research/synthetic_r_admission.py` 实现本地独立 R 准入权威——读取独立复核记录，仅 PASS 且精确绑定当前 G1–G6/G7-A 前置摘要与时间时生成 R 证据，其余记录零合格拒绝；追加哈希链，测试 16 项（`tests/unit/test_m10_independent_r_admission.py`）。
- M10 局部 G-A（2026-12-14，交付绑定）：`poc/assets/synthetic_research_delivery.py` 可选注入 R 准入权威，复核 PASS 后以同一冻结证据生成 R 记录并返回；`poc/assets/synthetic_dossier.py` 配置 R 权威时要求存在 PASS 准入记录、写入 `independent_r` 并在消费者校验中核对 R 门、PASS 及与复核 `evidence_digest` 的前置摘要绑定；篡改或不匹配拒绝；`tests/unit/test_m15_synthetic_research_delivery.py` 新增 2 项（共 7 项，连同 R 准入 16 项定向 23 项通过）。
- [ ] M10-V 验收：AT07；G1–6+G7-A及独立R；否决不可绕过；零合格允许。

## M11 记忆与进化
参考：父目录 docs 中 memory；PoC POC05–07,23。集成能力依赖（独立开发不等待整阶段）：01,02,04。
- [ ] M11-01 六类记忆、ACL、来源时点、置信、复验、失效。
- [ ] M11-02 L1/L2/L3。
- [ ] M11-03 本地向量/关系表先行，Milvus/Neo4j可选投影。
- M11-01 局部 G-A：本地合成时点血缘与传递失效已测，正式检索授权、复验与下游联动见 `openspec/changes/m11-synthetic-knowledge-lineage/`。
- M11-01/M11-03 局部 G-A（2026-12-15）：本地实验登记成功/失败尝试幂等写入 EXPERIMENT 记忆（来源协议摘要、实验证据摘要/停止原因、完成时间），A06 本地夹具复验标 VALID；新增本地记忆关键词/类型/可见性/时点检索与 CLI（`poc/memory/local_research_memory.py`、`poc/memory/synthetic_store.py` 的 `search_visible`、`scripts/run_local_memory.py`），测试 6 项（`tests/unit/test_m11_local_research_memory.py`）。
- M11-02 局部 G-A：合成能力差异分类、阻断 L3、匹配证据的切换与回退已测，正式部署及批准见 `openspec/changes/m11-synthetic-evolution/`。
- M11-02/M06 本地策略代码版本、可复用组件与研究迭代切片（2026-12-15，一期，RES-008/RES-009/RES-014）：`poc/research/local_strategy_registry.py` 提供 AST 静态守卫（导入白名单、禁用调用、dunder、大小上限）与归一化代码摘要，SQLite 记录不可变策略版本线性链 `v1..vn`（父版本校验、同代码同备注幂等）、可复用组件 `CMP-<12位>` 按名称+摘要递增版本、研究迭代 `ITR-<12位>`（仅相邻版本且可关联 `HYP-` 假设），并提供确定性 Markdown 历史渲染；`scripts/run_local_strategy.py` 提供模板/登记版本/查看历史/登记组件/列出组件/记录迭代；`tests/unit/test_local_strategy_registry.py` 20 项；`openspec/changes/m11-synthetic-evolution` 任务 3.1。未勾选 M11-02/M11-V（仍缺策略执行沙箱、自动测试修复、自动迭代流水线与正式评审/部署门禁）。
- M11-02/M06 本地确定性策略逻辑设计、代码生成与自检修复切片（2026-12-15，一期，RES-005/RES-006/RES-007）：`poc/research/local_strategy_forge.py` 从模式（breakout/reversion）与参数确定性设计逻辑规则、模板生成接口完备代码、以受限 AST 解释器（无 exec/eval）运行静态守卫/参数/信号/持仓/风控五类自检，并仅做换行与 `PARAMETERS` 机械修复（安全/语义缺陷保持失败），自检通过代码可登记入本地策略注册中心；`scripts/run_local_strategy_forge.py` 支持生成/候选修复/输出/报告/可选登记（未通过退出码 2）；`tests/unit/test_local_strategy_forge.py` 23 项；`openspec/changes/m11-synthetic-evolution` 任务 3.2；PRD RES-005–007 未实现→部分（本地合成），统计 43/107/28/2/16。未勾选 M11-02/M11-V（纯本地模板、不调用 AI，非正式 RES-005–007 验收）。
- [ ] M11-V 验收：AT08；重建、权限、回退、禁止核心自动变更。

## M12 前端框架
参考：父目录 docs 中 UI_UX_SPEC, dashboard；PoC POC24。集成能力依赖（独立开发不等待整阶段）：00。
- [ ] M12-01 React TS Vite、路由、布局、状态、API契约、WS重连。
- [x] M12-02 原型仅视觉参考：只读控制台没有复制演示业务数据或操作（2026-12-12）。
- M12-01 局部 G-A：本地只读总览网关已实现——从本地研究 SQLite 读取冻结协议与未完成尝试计数，按仅追加计数的单调修订号通过 WS 推送 `overview.invalidated`，可同源挂载群聊 API 与构建后的前端静态文件（`poc/dashboard/overview_service.py`、`scripts/run_dashboard_service.py`、`tests/unit/test_m12_dashboard_service.py` 4 项，2026-12-15 本地通过；`openspec/changes/m12-readonly-console/` 任务 1.6）；正式授权与其余业务中心未验，2.1/M12-V 不勾选。

- M12-01/M13-01 局部 G-A：本地研究工作台中心已接入——本地网关新增只读 `/api/v1/dashboard/research`（协议/尝试/结果），前端研究工作台页展示加载/空/不可用/无权/就绪状态并能重新读取（`poc/dashboard/overview_service.py`、`frontend/src/{contract.ts,useResearch.ts,main.tsx}`、`tests/unit/test_m12_dashboard_service.py` 5 项、`frontend/test/research.spec.ts` 2 项、Playwright 22 passed，2026-12-15 本地通过）；其余中心未接入业务 API。
- M12-01/M13-01 局部 G-A：本地记忆与进化中心已接入——只读 `/api/v1/dashboard/memory` 返回本地人类可见的已验证共享记忆（按存储可见性规则过滤私有/受限/未验证），前端记忆页展示加载/空/不可用/无权/就绪状态并能重新读取（`poc/dashboard/overview_service.py`、`frontend/src/{contract.ts,useMemory.ts,main.tsx}`、`tests/unit/test_m12_dashboard_service.py` 6 项、`frontend/test/memory.spec.ts` 2 项、Playwright 24 passed，2026-12-15 本地通过）；其余中心未接入业务 API。
- M12-01/M13-01 局部 G-A：本地数据中心已接入——只读 `/api/v1/dashboard/data` 返回已持久化且内容 ID 与字节一致的冻结 PIT 快照（缺失库空且不建文件，损坏快照返回 503），前端数据页展示快照摘要/版本/截止时间/点数与加载/空/不可用/无权/就绪状态（`poc/dashboard/overview_service.py`、`frontend/src/{contract.ts,useData.ts,main.tsx}`、`tests/unit/test_m12_dashboard_service.py` 7 项、`frontend/test/data.spec.ts` 2 项、Playwright 26 passed，2026-12-15 本地通过）；其余中心未接入业务 API。
- M12-01/M13-01 局部 G-A：本地策略资产中心已接入——只读 `/api/v1/dashboard/assets` 返回合成策略资产当前生命周期状态、候选/代码摘要、复核 ID 与更新时间（缺失库空且不建文件），前端资产页展示状态中文标签与加载/空/不可用/无权/就绪状态（`poc/dashboard/overview_service.py`、`frontend/src/{contract.ts,useAssets.ts,main.tsx}`、`tests/unit/test_m12_dashboard_service.py` 8 项、`frontend/test/assets.spec.ts` 2 项、Playwright 28 passed，2026-12-15 本地通过）；其余中心未接入业务 API，不授予正式资格。
- M12-01/M13-01 局部 G-A：本地角色模型配置页已接入——网关新增 `GET/PUT /api/v1/dashboard/model-config` 与 `POST .../{agent_id}/test`，十角色独立配置提供方（OpenAI 兼容/DeepSeek/通义/本地 Ollama/自定义）、Base URL、模型、温度、最大 Token、超时、启用与密钥掩码，密钥经 Windows DPAPI 本地加密保存（非 Windows 0600 文件回退），数据库只存密钥引用与掩码，审计/日志/接口不含明文；连通测试发送最小 OpenAI 兼容请求、拒绝重定向与代理、错误消息脱敏；前端新增“模型配置”页；`tests/unit/test_role_model_config.py` 40 项、`m12-readonly-console` 任务 1.17、`m03-offline-model-gateway` 任务 2.1c；PRD SEC-005 未实现→部分（本地合成）、AGT-003/BUD-001 补证据，统计 43/113/22/2/16。未勾选 M12-01/M12-V（正式身份、真实模型调用路由与其余业务 API 仍开放）。
- M12-01/M13-01/M15-01 按角色模型调用接线（2026-12-16，一期，AGT-003/BUD-001/SEC-005/RES-001 模型辅助切片）：新增 `poc/model_gateway/role_router.py`（按角色读取配置与 DPAPI 密钥、调用 OpenAI 兼容 `/chat/completions`、拒绝/失败分类、错误脱敏、`invoked` 审计仅含摘要与用量、`record_audit` 公共写入）；新增 `poc/research/llm_hypothesis.py` 与 `scripts/run_local_hypothesis.py --engine llm`（A02 模型生成假设陈述、严格 JSON schema 校验、非法/失败确定性回退模板并记录原因、`aqs-local-hypothesis-generation-v1` 证据与边界 Markdown，未配置/停用直接拒绝）；新增 `poc/scheduler/discussion_llm.py` 与 `scripts/run_local_discussion.py`（OPEN 会话参与者各用自身模型生成 `{"claim":...}` 发言、经既有讨论存储写入、可选 `--evidence-ref`，非 OPEN/非参与者/非法输出拒绝且不写入）；测试 `tests/unit/test_role_router.py` 30 项、`tests/unit/test_llm_hypothesis.py` 26 项、`tests/unit/test_discussion_llm.py` 24 项；OpenSpec `m03` 任务 2.1d、`m04` 任务 15.1、`m15` 任务 4.11；PRD AGT-003/BUD-001/SEC-005/RES-001 补证据（状态不变），统计 43/113/22/2/16；未勾选 M03 正式验收、M12-01/M15-V（仍缺自动降级/费用预算接线、正式 KMS/身份与正式验收）。
- M12-01/M13-01 本地模型配置最近调用记录（2026-12-16，一期，AGT-003/SEC-005）：`RoleModelConfigService.list_audits` 只读查询最近配置/连通测试/调用审计（缺失库或表空且不建文件、limit 1..100、角色过滤、损坏明细容错）；本地网关新增 `GET /api/v1/dashboard/model-config/audits?agent_id=&limit=`；前端模型配置页新增“最近调用记录”区展示角色、动作、成功/失败、提供方/模型、HTTP 状态、耗时、Token 用量与失败原因码，不含密钥/提示词/模型正文；`tests/unit/test_role_model_audits.py` 14 项；`m12-readonly-console` 任务 1.18；PRD AGT-003/SEC-005 补证据（状态不变），统计 43/113/22/2/16。未勾选 M12-01/M12-V（正式身份、费用/预算与正式审计验收仍开放）。
- [ ] M12-V 验收：1920×1080及2K/4K；空/加载/错误/权限态；不伪造业务状态。

2026-12-12：M12-01 前端框架及候选 GET/WS 协议已实现，生产构建和 11 项真实浏览器/合成服务 E2E 通过（含补读未完成及中途撤权）；正式授权与业务接线未验，M12-01/M12-V 不勾选。详见 `openspec/changes/m12-readonly-console/` 及 `docs/poc-reports/M12-READONLY-CONSOLE-REPORT.md`。

2026-12-12：M12-01 的临时快照错误有限补读已通过生产构建和 14 项 Edge 合成 E2E；真实业务／授权接线依旧缺失，M12-V 不勾选。

2026-12-12：M12-01 修订通知先于快照时有界追平，生产构建与 Edge 合成 E2E 16/16 通过；实际业务 API、授权和部署尚未联验。

- M12-01/M13-01 局部 G-A：本地独立审计中心已接入——只读 `/api/v1/dashboard/audit` 读取合成复核账本并按哈希链顺序校验完整性，返回复核 ID、候选、审计角色、结论、原因码、硬失败与时间（缺失库空且不建文件，链损坏或清单无效返回 503），前端审计页展示结论中文标签与加载/空/不可用/无权/就绪状态（`m12-readonly-console` 任务 1.11；`tests/unit/test_m12_dashboard_service.py` 9 项、`frontend/test/audit.spec.ts` 2 项，2026-12-15 本地通过）。

- M12-01/M13-01 局部 G-A：本地历史回放中心已接入——只读 `/api/v1/dashboard/replay` 读取合成账户资金汇总与账本成交并按序校验金额/方向/数量格式（缺失库/表返回空且不建文件，非法行返回 503），前端历史回放页展示账户汇总与买卖成交明细及加载/空/不可用/无权/就绪状态（`m12-readonly-console` 任务 1.12；`tests/unit/test_m12_dashboard_service.py` 10 项、`frontend/test/replay.spec.ts` 2 项，2026-12-15 本地通过）。

- M12-01/M13-01 局部 G-A：本地资源与预算中心已接入——只读 `/api/v1/dashboard/resources` 读取四级预算账户与熔断记录并校验层级/范围/金额/版本（缺失库或表返回空且不建文件，非法行返回 503），前端资源与预算页以元展示账户限额/已用/预留与熔断告警（`m12-readonly-console` 任务 1.13；`tests/unit/test_m12_dashboard_service.py` 11 项、`frontend/test/resources.spec.ts` 2 项、Playwright 34 passed，2026-12-15 本地通过）。

- M12-01/M13-01 局部 G-A：本地独立安全中心已接入——只读 `/api/v1/dashboard/safety` 读取安全控制单例状态、运行模式与最近 50 条审计并校验枚举/令牌/修订/文本（缺失库或表返回空且不建文件，非法行返回 503），前端独立安全页展示中文状态、模式、审计及未初始化状态（`m12-readonly-console` 任务 1.14；`tests/unit/test_m12_dashboard_service.py` 12 项、`frontend/test/safety.spec.ts` 2 项、Playwright 36 passed，2026-12-15 本地通过）。

- M12-01/M13-01 局部 G-A：本地回测评价中心已接入——只读 `/api/v1/dashboard/evaluation` 读取本地实验登记库 `COMPLETED` 尝试，校验结果证据摘要与字节一致、解析指标并按总收益率降序排名（缺失库或表空且不建文件，非法/损坏证据 503），前端回测评价页展示名次、总收益率、最大回撤、累计手续费、数据版本、点数与期间（`m12-readonly-console` 任务 1.15；`tests/unit/test_m12_dashboard_service.py` 13 项、`frontend/test/evaluation.spec.ts` 2 项、Playwright 38 passed，2026-12-15 本地通过）。十个中心页均已有本地只读接线。

- M12-01/M13-01 局部 G-A：中心级失效事件与前端自动刷新联动已实现——本地网关事件通道在总览修订通知之外，为九个中心分别计算忽略修订号的快照内容摘要（不可用中心按错误态参与摘要），摘要变化时推送 `center.invalidated`（中心名与 64 位摘要）；前端新增通用 `useCenterSnapshot` 统一加载/无权/不可用/断线退避与自动重拉，九个中心仅在本中心摘要变化时刷新、重拉失败清除旧数据、撤权时隐藏并停止刷新；`poc/dashboard/overview_service.py`、`frontend/src/{contract.ts,useCenterSnapshot.ts,useResearch.ts,useMemory.ts,useData.ts,useAssets.ts,useAudit.ts,useReplay.ts,useResources.ts,useSafety.ts,useEvaluation.ts}`、`tests/unit/test_m12_dashboard_service.py` 15 项、`frontend/test/center-events.spec.ts` 3 项、Playwright 全量 41 passed（`m12-readonly-console` 任务 1.16，2026-12-15 本地通过）；正式授权事件服务与六类动态流未接。

## M13 十大中心
参考：父目录 docs 中 全部modules；PoC POC24。集成能力依赖（独立开发不等待整阶段）：12。
- [ ] M13-01 逐中心对接真实API。
- [x] M13-01.a 本地只读控制台九中心快照接口与加载/空/无权/不可用状态（本地切片，任务 1.7–1.15）。
- [x] M13-01.b 中心级失效事件与前端自动刷新联动（本地切片，任务 1.16，2026-12-15）。
- [ ] M13-01.c 对接真实授权快照、事件服务与业务中心实时数据（G-B / M13-V）。
- [ ] M13-02 大屏、研发、评价、审计、回放、资产、记忆、数据、资源、安全。
- [ ] M13-03 各中心依赖对应后端。
- [ ] M13-V 验收：AT10；每中心独立验收；六类动态流真实事件；无实时模拟/正式资格假象。

## M14 唯一公共群聊
参考：父目录 docs 中 chat；PoC POC10,24。集成能力依赖（独立开发不等待整阶段）：04,12,02。
- [ ] M14-01 公开议题过滤、@身份、结构化卡片、对象引用、自然语言到类型化指令、审批和执行回执。
- [x] M14-01.a 唯一公共群聊持久化核心（本地切片，OpenSpec 任务 1.1）。
- [x] M14-01.b 本地 Chat Service 与 WS 事件网关（本地切片，任务 1.4）。
- [x] M14-01.c 前端公共群聊悬浮窗口（本地切片，任务 1.5）。
- [x] M14-01.d 自然语言管理指令与系统回执（本地切片，任务 1.6）。
- [x] M14-01.e 批量管理指令人工确认/取消与逐任务回执（本地切片，任务 1.7）。
- [x] M14-01.f 聊天只读查询进度与实验（本地切片，任务 1.8）。
- [x] M14-01.g 任务恢复/取消指令（本地切片，任务 1.9）。
- [x] M14-01.h 任务终态执行回执同步（本地切片，任务 1.10，2026-12-15）。
- [x] M14-01.i 任务异常通知（本地切片，任务 1.11，2026-12-15）。
- [x] M14-01.j 定期研发报告与聊天指令（本地切片，任务 1.12，2026-12-15）。
- [x] M14-01.k 聊天内本地审批入口闭环（本地切片，任务 1.13，2026-12-15）。
- [x] M14-01.l 本地任务执行与回执触发循环（本地切片，任务 1.14，2026-12-15）。
- [x] M14-01.n 服务内定时任务循环与状态/启停端点（本地切片，任务 1.15，2026-12-15）。
- [x] M14-01.o 自然语言 A00 角色模型规划到本地研究任务执行闭环（本地切片，任务 1.16，2026-12-16）。
- [ ] M14-01.m 真实审批入口、真实后台 Worker 执行与盲测信息隔离（G-B / M14-V）。
- M14-01 局部 G-A：固定暂停请求的只读草稿已接到合成 M04 修订，审批、执行和群聊联验见 `openspec/changes/m14-synthetic-control-preview/`。
- M14-01 局部 G-A：唯一公共群聊本地核心已实现——单房间 `QUANT-PUBLIC`、宿主解析 `Sender`、持久化消息与序号、十二类结构化卡片与最小字段校验、对象引用、@指定/@所有 提及解析与定向分发、研究议题与计数、已读状态、历史检索与 `chat.message.posted` Outbox 事件（`poc/chat/public_chat.py`；`tests/unit/test_m14_public_chat.py` 8 项，2026-12-15 本地通过；`openspec/changes/m14-public-chat-core/` 任务 1.1）。
- M14-01 局部 G-A：本地 Chat Service 与 WS 事件网关已实现——FastAPI 包装 `PublicChat`（房间/成员/消息分页/发送/议题/议题详情/检索/未读/已读），发送者由服务端固定为本地人类成员并拒绝自报身份字段，`/ws/events` 从 Outbox 增量推送、重连只给当前游标（`poc/chat/public_chat_service.py`、`scripts/run_chat_service.py`；`tests/unit/test_m14_public_chat_service.py` 6 项，2026-12-15 本地通过；`openspec/changes/m14-public-chat-core/` 任务 1.4；`uvicorn` 启动脚本默认 127.0.0.1:8765）。
- M14-01 局部 G-A：前端公共群聊悬浮窗口已实现——跨中心保持的悬浮面板、最新页（`latest=true`）与更早页（`before_sequence`）分页、WS 事件按序号补拉去重、结构化卡片字段渲染、纯正文发送（服务端定身份）；`frontend/src/{chat.ts,useChat.ts,ChatPanel.tsx}`、`frontend/test/chat.spec.ts` 4 项与全量 Playwright 20 passed，`npm run build` 通过（2026-12-15；`openspec/changes/m14-public-chat-core/` 任务 1.5）。
- M14-01 局部 G-A：聊天管理指令到类型化任务操作已实现——确定性解析 `创建任务/调整任务/暂停任务/查询任务`（中文优先级、`；` 复合指令先全量解析）、逐操作宿主范围校验、写入本地 M04 任务日志、回写 `SYSTEM` 控制卡片（命令/操作/风险/任务与来源消息引用）、批量指令待人工确认不执行；`poc/chat/command_gateway.py`，`poc/chat/public_chat_service.py` 配置 `tasks_database` 时自动执行，`tests/unit/test_m14_chat_commands.py` 7 项通过（2026-12-15 本地通过；`openspec/changes/m14-public-chat-core/` 任务 1.6）。
- M14-01 局部 G-A：聊天自然语言只读查询本地切片已实现——`poc/chat/command_gateway.py` 支持 `查询进度`/`查看进度` 与 `查看实验`/`查询实验`/`查看策略及历史实验`：进度查询按宿主范围回调统计任务状态并汇总本地实验登记库协议/尝试终态，实验查询列出策略引用与尝试终态；只读不修改任务且缺失登记库不建文件，回执为 `SYSTEM` `CMD-L0` 控制卡片；`poc/chat/public_chat_service.py` 与 `scripts/run_chat_service.py` 接入 `research_database`/`--tasks-database`/`--research-database`；`tests/unit/test_m14_chat_commands.py` 13 项，2026-12-15 本地通过。
- M14-01 局部 G-A：批量聊天管理指令人工确认与执行回执已实现——`所有/全部任务` 暂停/查询/调整优先级落库待确认并回 `control_card`，`确认命令 CMD-xxx` 经范围回调过滤逐任务执行并写回执，`取消命令`/重复处理拒绝且不改任务；`poc/chat/command_gateway.py`、`poc/scheduler/task_journal.py`（`list_tasks`）、`tests/unit/test_m14_chat_commands.py` 10 项，2026-12-15 本地通过（全量 727 passed），真实审批入口与真实后台执行仍开放（任务 1.3）。
- M14-01 局部 G-A：聊天任务恢复与取消指令本地切片已实现——确定性解析 `恢复任务 <任务ID>`（`Action.RESUME`）与 `取消任务 <任务ID>`（`Action.CANCEL`），范围回调校验后写入本地 M04 任务日志并回写 `SYSTEM` 控制卡片，终态/非法状态拒绝且不修改任务；`poc/chat/command_gateway.py`、`tests/unit/test_m14_chat_commands.py` 14 项，2026-12-15 本地通过（`openspec/changes/m14-public-chat-core/` 任务 1.9）。
- M14-01 局部 G-A：任务终态执行回执同步已实现——`poc/chat/task_receipts.py` 仅对本地任务日志中真实到达 `succeeded`/`failed` 的任务幂等发布 `SYSTEM` `control_card`（任务状态/尝试次数/修订号/结果/任务引用），并依据聊天指令网关记录的 `chat_task_links` 关联来源消息与负责 Agent；`poc/chat/public_chat_service.py` 增加 `POST /api/chat/tasks/sync`；`tests/unit/test_m14_task_receipts.py` 6 项，2026-12-15 本地通过（任务 1.10）。
- M14-01 局部 G-A：任务异常通知已实现——`poc/chat/task_notifications.py` 对 `failed` 任务与依赖失败受阻的在途任务幂等发布 `SYSTEM` `incident_card`（严重级别/摘要/任务与来源消息引用），不修改任务；`tests/unit/test_m14_task_notifications.py` 5 项，2026-12-15 本地通过（任务 1.11）。
- M14-01 局部 G-A：定期研发报告已实现——`poc/chat/periodic_report.py` 按 UTC 时间窗基于本地任务日志确定性汇总并渲染中文报告，以 `A00` 文本消息按窗口幂等发帖；聊天指令 `生成定期报告`/`查看报告`/`定期报告` 返回 `CMD-L0` 控制卡片并引用报告消息；`tests/unit/test_m14_periodic_report.py` 5 项，2026-12-15 本地通过（任务 1.12）。
- M14-01 局部 G-A：聊天内本地审批入口闭环已实现——`poc/chat/approval_inbox.py` 提供本地审批台账（`chat_approval_requests`）与 `SYSTEM` `approval_card` 发布；聊天指令 `提交审批 <管理指令>`、`批准审批 APV-xxx [备注]`、`拒绝审批 APV-xxx [备注]`、`查看审批 APV-xxx` 完成申请/决定/过期/查询闭环；仅可直接执行的受支持管理指令可提交（嵌套审批、批量待确认、确认/取消命令与只读查询拒绝），批准后原子更新状态并执行绑定指令、逐操作回写控制卡片、记录执行结果与任务来源消息链接，重复/过期/篡改绑定均拒绝且不执行；`tests/unit/test_m14_approval_inbox.py` 18 项，2026-12-15 本地通过（任务 1.13）。
- M14-01 局部 G-A：本地任务执行与回执触发循环已实现——`poc/chat/task_execution.py` 的 `LocalTaskRunner` 在一次合成 Worker tick 后调用终态回执与异常通知桥接（重试中不发布，终态幂等），`poc/chat/public_chat_service.py` 新增 `POST /api/chat/tasks/run`，`scripts/run_chat_service.py` 增加 `--worker-work-type`；`tests/unit/test_m14_task_execution.py` 5 项，2026-12-15 本地通过（任务 1.14）。
- M14-01 局部 G-A：聊天服务内定时任务循环入口已实现——`poc/chat/public_chat_service.py` 配置任务库时创建 `LocalTaskLoop`，可用 `worker_loop_interval` 随 lifespan 自动启停，新增 `GET /api/chat/tasks/loop`、`POST /api/chat/tasks/loop/start`（重复启动 409）、`POST /api/chat/tasks/loop/stop`（未运行返回 stopped=false），未配置任务库 400；`scripts/run_chat_service.py` 增加 `--worker-loop-interval`；`tests/unit/test_m14_worker_loop.py` 3 项，2026-12-15 本地通过（任务 1.15）。
- [ ] M14-V 验收：AT10；权限过滤、重连去重、命令真实执行、无盲测泄漏。

## M15 端到端研发闭环
参考：父目录 docs 中 PRD,SAD,ACCEPTANCE；PoC POC24。集成能力依赖（独立开发不等待整阶段）：03,04,05,06,07,08,09,10,11,13,14。
- [ ] M15-01 从机会到R及失败归档，真实事件贯通。
- [ ] M15-02 合成闭环先行，授权历史数据及真实模型另验。
- M15-02 局部 G-A：固定任务、实验、审计冻结、回放时钟与准入预检已联测，完整业务流程见 `openspec/changes/m15-synthetic-research-handoff/`。
- M15-01 本地复盘报告切片（2026-12-15，一期）：`poc/research/local_research_report.py` 从本地实验登记库生成确定性复盘报告，`scripts/run_local_research.py` 提供本地日线 CSV → 登记实验 → 报告 CLI；`tests/unit/test_local_research_report.py` 5 项。未勾选 M15-01（缺真实事件贯通/失败归档全覆盖等）。
- M15-01 本地横向对比切片（2026-12-15，一期）：`poc/research/local_research_report.py` 新增 `render_local_research_comparison` 从本地实验登记库汇总指定冻结协议的终态尝试，完成尝试按总收益率降序输出指标与结果证据摘要，失败/取消/未结束尝试单列且不补指标；`scripts/run_local_research.py` 新增 `--compare`（可不传 `--csv`）。`tests/unit/test_local_research_comparison.py` 4 项。未勾选 M15-01（仍缺真实事件贯通/失败归档与正式验收）。
- M15-01/M06 本地失败研究归档切片（2026-12-15，一期）：`render_local_failure_archive_report` 与 `scripts/run_local_research.py --failures` 只归档失败/取消尝试及登记诊断，`tests/unit/test_local_failure_archive.py` 4 项。未勾选 M15-01（真实事件贯通/真实归档与正式验收仍缺）。
- M15-01 本地端到端 runbook 切片（2026-12-15，一期口径 A 收尾）：`scripts/run_local_runbook.py` 把主研究链（质量评价/实验登记/回测/稳健性/walk-forward/参数搜索/重采样/回测回放对比）、`--compare`、`--failures` 串成三步可复制命令并逐步核验产物，输出确定性运行清单摘要与边界声明（`--dry-run`/`--verify-only`）；`docs/LOCAL-RESEARCH-RUNBOOK.md` 给出从零跑通手册；`tests/unit/test_local_research_runbook.py` 17 项、`m10-synthetic-research-evidence` 任务 10.1。未勾选 M15-01（真实事件贯通与正式验收仍缺），PRD 无对应需求编号、状态统计不变。
- M15-01 本地研究结果自动分析切片（2026-12-15，一期，RES-011）：`poc/research/local_result_analysis.py` 只读冻结协议与摘要校验后的结果证据，先校验权益点算术/成交合计/费用合计/总收益率/最大回撤自洽，再按生效评价配置的 TBD-006 占位门槛输出 `PASS_PROVISIONAL`/`FAIL_PROVISIONAL` 判定与算术归因（收益、回撤、手续费拖累、费用前账面权益变动、交易事件、持仓占比），失败/取消/未结束尝试不补写指标；`scripts/run_local_research.py --analysis` 追加报告节、`--analyze` 独立分析；runbook 新增第 4 步 `result-analysis` 生成 `analysis.md`；`tests/unit/test_local_result_analysis.py` 9 项、runbook 测试 17 项；PRD RES-011 改已验证（本地合成），统计 37/102/39/2/16。- M15-01/本地策略研究档案交付文档切片（2026-12-15，一期，DEL-001/DEL-002/DEL-003/DEL-009）：`poc/research/local_strategy_dossier.py` 从本地策略注册中心读取指定不可变版本并校验规范代码/摘要，用 `ast.literal_eval` 读取 `PARAMETERS` 字面量参数（不执行代码），校验必需接口，输出策略说明书、参数及运行配置、原样完整源代码（自动加长代码围栏）与风险及适用条件说明书四节 Markdown，含本地合成边界声明与确定性档案摘要；`scripts/run_local_strategy_dossier.py` 提供 `--database`/`--strategy-id`/`--version`/可选 `--output`；`tests/unit/test_local_strategy_dossier.py` 25 项、`m15-synthetic-research-handoff` 任务 4.8；PRD DEL-001/DEL-003 补证据、DEL-002/DEL-009 未实现→部分（本地合成），统计 43/110/25/2/16。未勾选 M15-V/M15-01（仍缺正式交付档案审核、真实研究交付与独立审定）。
未勾选 M15-V/M15-01（缺真实模型分析、正式评价口径与真实事件贯通）。
- M15-01/M06-01 本地研究假设模板候选生成切片（2026-12-15，一期，RES-001）：`poc/research/local_hypothesis_templates.py` 从本地单标的日线 CSV 与声明参数确定性填充 `momentum`/`reversion`/`range_breakout` 三种模板，输出 `CAND-` 候选编号、中文假设陈述、参数、源文件 SHA-256、日线区间与 `aqs-local-hypothesis-candidate-v1` 规范证据摘要，Markdown 含非 AI/非预注册/非人工确认边界；`scripts/run_local_hypothesis.py` 提供 `--csv`/`--template`/`--lookback-days`/`--horizon-days`/`--threshold-ticks`/可选 `--output`；`tests/unit/test_local_hypothesis_templates.py` 8 项、`m15-synthetic-research-handoff` 任务 4.9；PRD RES-001 未实现→部分（本地合成），统计 43/112/23/2/16。未勾选 M15-V/M15-01（仍缺 AI 自主生成假设、自动验证与人工预注册流程）。
- M15-01 本地复现说明切片（2026-12-15，一期，DEL-010）：`poc/research/local_reproducibility_note.py` 对调用方提供的本地数据/依赖文件计算 SHA-256 与字节数并记录 Python/系统/架构环境（缺省取当前环境），输出 `aqs-local-reproducibility-note-v1` 规范证据摘要与含数据表、依赖表、运行环境、复现约定及本地边界声明的 Markdown；`scripts/run_local_reproducibility.py` 提供可重复 `--data`/`--dependency` 与可选 `--output`；`tests/unit/test_local_reproducibility_note.py` 6 项、`m15-synthetic-research-handoff` 任务 4.10；PRD DEL-010 补证据（保持部分（本地合成）），统计不变 43/112/23/2/16。未勾选 M15-V/M15-01（仍缺正式环境安装步骤、依赖许可核验与跨环境复现验收）。
- [ ] M15-V 验收：AT01–12；失败/否决/零资产路径；真实模型数据证据单列。

## M16 系统可靠性与发布准备
参考：父目录 docs 中 safety,resources；PoC POC21–22,24。集成能力依赖（独立开发不等待整阶段）：15。
- [ ] M16-01 恢复、备份还原、依赖许可/CVE、压力、权限、沙箱、日志、运行手册。
- M16-01 局部 G-A：锁文件与固定本地镜像的组件清单已对账，公开锁定依赖已查 OSV，许可审核及正式发布物见 `openspec/changes/m16-supply-chain-evidence/`。
- M16-01 局部 G-A：本机个人使用 Docker Compose 运行封装已建立（`infrastructure/app/Dockerfile` + `requirements.txt`、`infrastructure/compose.app.yaml`、根 `.dockerignore`、`tests/unit/test_app_container_packaging.py` 7 项）：多阶段固定摘要基础镜像、前端容器内构建、非 root 只读根文件系统、仅 `127.0.0.1` 发布、命名卷持久化、健康检查；无身份认证与 Linux 0600 密钥回退边界见 runbook，正式发布/备份恢复/供应链验收仍留二期。
- [ ] M16-02 72小时候选稳定性。
- [ ] M16-V 验收：AT12–13；未完成生产安全项阻断正式部署；性能目标待确认。

## M17 V1验收
参考：父目录 docs 中 ACCEPTANCE,REQUIREMENTS_MATRIX；PoC 全部。集成能力依赖（独立开发不等待整阶段）：16。
- [ ] M17-01 逐条需求映射、OpenSpec归档、SDD实际架构、安装/启动/恢复说明、交付证据。
- [ ] M17-V 验收：无核心FAIL/BLOCKED/NOT_RUN；真实AI及授权数据未验不得称完整V1。

## 执行细则
M13逐中心建立独立变更，后端未就绪时仅完成布局/契约，不标记功能通过。研发工作台V1.0原文缺失，以PRD/SAD及research增强规格重建缺失细节，记录推导，不擅自新增业务需求。所有模块原始摘录的实时/正式资产冲突按D02/D03处理。M07评分采用人工底线+分类+预注册；候选权重和阈值保留配置状态，未确认不授予真实研究级资格。对应M02安全能力通过且获得必要授权先于任何真实模型调用或不可信代码执行；独立开发不受此运行门槛阻断；M11轻量模式优先，不强制启动Milvus/Neo4j。M06开源候选逐个限时验证，失败采用自建最小适配，不引入未经审查的AGPL代码。

- M12-01/M03 局部 G-A：模型配置最近调用记录分页——`list_audits` 支持 `offset` 分页与 `count_audits` 总数，`GET /api/v1/dashboard/model-config/audits` 返回 `total/limit/offset`，前端“最近调用记录”每页 10 条展示页码/总页数/总条数并提供上一页/下一页（`m12-readonly-console` 任务 1.19；`tests/unit/test_role_model_audits.py` 22 项，2026-12-16 本地通过）；正式费用/账单与审计合规验收仍属二期。

- M12-01/M03 局部 G-A：模型配置角色卡片折叠——模型配置页角色卡片默认收起，仅显示状态徽标与当前配置摘要，点击“配置”展开表单/保存/测试按钮与元信息（展开占满整行），点击“收起”恢复摘要；`frontend/src/{ModelConfigPanel.tsx,style.css}`、`frontend/test/{models.spec.ts,fixture-server.mjs}` 2 项 e2e 与 `npm run build` 通过（`m12-readonly-console` 任务 1.20，2026-12-16）；不改变配置存储、校验、调用路由或审计契约。

- M12-01/M03 局部 G-A：调用记录迁出模型配置为独立“调用记录”页——`frontend/src/ModelAuditPanel.tsx` 承载只读分页审计列表，`frontend/src/main.tsx` 新增 `#model-audits` 导航，模型配置页只保留角色配置（`m12-readonly-console` 任务 1.21；`frontend/test/model-audits.spec.ts` 3 项与 `models.spec.ts` 2 项 e2e 通过，2026-12-16）；审计接口/表/分页参数不变。
