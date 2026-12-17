# PRD 原始需求—OpenSpec—代码—证据逐项对账（2026-12-14）

**范围**：`docs/PRD.md` 的 196 个原始编号（含 16 个 TBD 待决策项），逐项核对本地仓库的 OpenSpec 变更、代码与单测证据。

**状态口径**（本表只表示本地仓库证据现状，不表示正式验收通过）：

- `已验证（本地合成）`：存在实现代码与本地通过的单测，覆盖该条机制；仍为本地合成/夹具，不代表真实环境或 M17-V 通过。
- `部分（本地合成）`：原文要求只有一部分机制有代码与单测，其余未实现或未接线。
- `未实现`：仓库无对应实现或证据。
- `阻塞（外部依赖）`：依赖未授权数据、受保护身份或外部系统，见 `BLOCKERS.md`。
- `待决策`：PRD 中明确标注待决策的 TBD 项。

**统计**：已验证（本地合成） 43 项；部分（本地合成） 113 项；未实现 22 项；阻塞（外部依赖） 2 项；待决策 16 项；合计 196 项。

**使用限制**：AT-xxx 为 PRD 原始验收用例编号，与现行 AT01–13 不同；本表不替代 OpenSpec 任务状态、`MASTER_TODO.md` 里程碑与 `ACCEPTANCE_CRITERIA.md` 验收。

## AGT

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| AGT-001 | 每个 Agent 具有独立身份、职责和权限 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`、`poc/security/authz.py`；测试 `tests/unit/test_m04_agent_roster.py`、`tests/unit/test_authz.py` | 真实身份源与凭证生命周期未定（B07）；真实 Agent 进程接入未验证 |
| AGT-002 | 支持 Agent 专属提示词及版本管理 | 未实现 | `openspec/changes/m04-task-state-machine` | 无 | 无提示词模板、版本存储与变更审批实现 |
| AGT-003 | 支持独立模型配置与动态模型路由 | 部分（本地合成） | `openspec/changes/m03-offline-model-gateway` | 代码 `poc/model_gateway/offline.py`、`poc/model_gateway/role_model_config.py`（十角色配置/校验/连通测试/最近审计分页查询与总数）、`poc/model_gateway/role_router.py`（按角色解析配置与密钥、调用与调用审计）、`poc/security/model_secret_store.py`、`poc/dashboard/model_config_service.py`、`frontend/src/ModelConfigPanel.tsx`（配置与最近调用记录）；测试 `tests/unit/test_m03_offline_gateway.py`、`tests/unit/test_role_model_config.py` 40 项、`tests/unit/test_role_router.py` 30 项、`tests/unit/test_role_model_audits.py` 22 项（含分页与总数） | 每 Agent 独立模型配置、本地配置页面、按角色读取配置调用 OpenAI 兼容模型（A02 假设生成、A02/A06 讨论发言）、记录不含密钥/提示词/正文的调用审计并在页面只读分页展示已验；跨任务动态模型选择/自动降级、真实费用与预算接线及全局配置治理未实现 |
| AGT-004 | 支持全局共享记忆和专属记忆 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`；测试 `tests/unit/test_m11_synthetic_store.py` | 全局/专属记忆存储机制已验；未接入 Agent 自动读写与检索流程 |
| AGT-005 | 支持结构化任务输入与输出 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/scheduler/task_journal.py`、`poc/scheduler/discussion.py`；测试 `tests/unit/test_m04_task_journal.py`、`tests/unit/test_m04_task_discussion.py` | 结构化任务输入输出模型已有；无 Agent 侧输入输出契约与端到端接线 |
| AGT-006 | 支持工具调用白名单 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`、`poc/scheduler/agent_dispatcher.py`；测试 `tests/unit/test_m04_agent_roster.py`、`tests/unit/test_m04_agent_dispatcher.py` | 仅本地角色白名单机制 |
| AGT-007 | 支持任务状态持久化 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_journal.py`；测试 `tests/unit/test_m04_task_journal.py`、`tests/unit/test_m04_task_wakeup.py` | 仅本地合成任务持久化 |
| AGT-008 | 支持 Agent 间协同讨论 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/discussion.py`；测试 `tests/unit/test_m04_task_discussion.py`（结论登记任务日志本地切片） | 定向分发、Token 费用记账与真实任务接线未验（`m04-task-state-machine` 8.1 保持开放） |
| AGT-009 | 支持异常隔离和任务重新分配 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/scheduler/task_journal.py`、`poc/scheduler/agent_dispatcher.py`、`poc/scheduler/task_recovery.py`；测试 `tests/unit/test_m04_task_state.py`、`tests/unit/test_m04_agent_dispatcher.py`、`tests/unit/test_m04_task_recovery.py` | 本地租约过期重试、累计过期/分配失效隔离、人工释放恢复与按持久分配自动重新分配已验证（任务 12.1，11 项）；真实 Worker 进程故障与跨进程隔离未验（M04-V 二期） |
| AGT-010 | 支持 Agent 研发效率评价 | 未实现 | `openspec/changes/m04-task-state-machine` | 无 | 无 Agent 研发效率评价实现 |
| AGT-011 | 禁止 Agent 自行提升权限 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/security/authz.py`、`poc/scheduler/agent_roster.py`；测试 `tests/unit/test_authz.py`、`tests/unit/test_m04_agent_roster.py` | 本地默认拒绝授权机制；真实身份边界依赖 B07 |
| AGT-012 | 支持模型及工具版本追溯 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/synthetic_evolution.py`、`poc/model_gateway/offline.py`；测试 `tests/unit/test_m11_synthetic_evolution.py` | 仅能力清单版本与离线夹具目录；任务到模型/工具版本的追溯未实现 |

## AUT

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| AUT-001 | 自动扫描市场并提出研究课题 | 未实现 | `openspec/changes/m04-task-state-machine` | 无 | 无市场扫描与自动提出研究课题实现 |
| AUT-002 | 自主选择品种、周期及研究方法 | 未实现 | `openspec/changes/m04-task-state-machine` | 无 | 无自主选择品种、周期与研究方法的实现 |
| AUT-003 | 立项前自动检索历史研究经验 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/research/local_research_plan.py`（`prior_research_memories`/`render_prior_research`）、`poc/memory/local_research_memory.py`、`scripts/run_local_plan.py --memory-database`；测试 `tests/unit/test_local_research_plan.py` 13 项；立项前按主题检索已验证实验记忆，无记忆库返回无历史且不建文件 | 真实模型生成方案与正式立项流程仍属后续 |
| AUT-004 | 自动生成研究计划与任务依赖 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/research/local_research_plan.py`、`scripts/run_local_plan.py`、`poc/scheduler/task_journal.py`；测试 `tests/unit/test_local_research_plan.py` 10 项 | 本地机制已验证（七步顺序计划、不可变依赖边、幂等复用、CLI）；真实模型生成方案与正式审批仍待后续/二期 |
| AUT-005 | 自动分配专业 Agent | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`、`poc/scheduler/agent_dispatcher.py`；测试 `tests/unit/test_m04_agent_dispatcher.py` | 仅固定十 Agent 本地分发机制 |
| AUT-006 | 自动评估研究价值和资源投入 | 未实现 | `openspec/changes/m04-task-state-machine` | 无 | 无研究价值与资源投入自动评估实现 |
| AUT-007 | 支持多项目并行研发 | 部分（本地合成） | `openspec/changes/m02-scoped-progress-access` | 代码 `poc/security/synthetic_progress.py`；测试 `tests/unit/test_synthetic_progress.py` | 按项目授权聚合读取已有；多项目并行研发调度未实现 |
| AUT-008 | 支持动态调整任务优先级 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/scheduler/task_journal.py`；测试 `tests/unit/test_m04_task_priority.py` | 七级优先级与总指挥调整机制已验（本地合成） |
| AUT-009 | 自动识别低价值及重复研究 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_journal.py`（dedupe_key）；测试 `tests/unit/test_m04_task_priority.py` | 重复任务去重机制已有；低价值研究识别与价值评估未实现 |
| AUT-010 | 自动停止达到失败条件的研究 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/research/synthetic_experiment_register.py`；测试 `tests/unit/test_m04_task_state.py`、`tests/unit/test_m06_synthetic_experiment_register.py` | 任务尝试耗尽与失败尝试保留已有；研究级失败条件自动停止整体未实现 |
| AUT-011 | 支持任务暂停、恢复及取消 | 部分（本地合成） | `openspec/changes/m04-task-state-machine`、`openspec/changes/m14-public-chat-core` | 代码 `poc/scheduler/task_state.py`、`poc/chat/command_gateway.py`；测试 `tests/unit/test_m04_task_state.py`、`tests/unit/test_m14_chat_commands.py` | 暂停/恢复/取消状态转换与聊天确定性 `恢复任务`/`取消任务` 指令本地切片已验（2026-12-15，任务 1.9）；全链路联动未覆盖 |
| AUT-012 | 自动生成研究复盘报告 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/local_research_report.py`、`scripts/run_local_research.py`；测试 `tests/unit/test_local_research_report.py` | 本地实验登记复盘报告与 CLI 已实现；自动触发与完整交付报告未实现 |
| AUT-013 | 支持三种研发模式切换 | 已验证（本地合成） | `openspec/changes/m02-global-operation-mode` | 代码 `poc/security/control.py`、`poc/replay/simulated_order_gate.py`、`poc/security/paid_call.py`、`poc/scheduler/mode_migration.py`；测试 `tests/unit/test_m02_operation_mode.py`、`tests/unit/test_m02_order_mode_gate.py`、`tests/unit/test_m02_paid_call_mode.py`、`tests/unit/test_m04_mode_checkpoint.py` | 三种模式切换/确认/审计/检查点迁移本地合成已验；真实研发流程效果待受保护身份与正式验收 |

## MEM

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| MEM-001 | 工作记忆 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`（WORKING 类）；测试 `tests/unit/test_m11_synthetic_store.py` | 类别存储与可见性已验；与任务上下文/研发状态自动关联未实现 |
| MEM-002 | 实验记忆 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`、`poc/research/synthetic_experiment_register.py`、`poc/memory/local_research_memory.py`、`scripts/run_local_memory.py`；测试 `tests/unit/test_m11_synthetic_store.py`、`tests/unit/test_m06_synthetic_experiment_register.py`、`tests/unit/test_m11_local_research_memory.py` | 实验登记成功/失败尝试已可幂等写入 EXPERIMENT 记忆并按可见性/时点检索；正式记忆授权与研究流程全自动写入未实现 |
| MEM-003 | 市场知识 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`（MARKET 类）；测试 `tests/unit/test_m11_synthetic_store.py` | 市场知识类别存储已验；市场特征/制度/规律内容生成未实现 |
| MEM-004 | 策略知识 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`（STRATEGY 类）；测试 `tests/unit/test_m11_synthetic_store.py` | 策略知识类别存储已验；策略逻辑/失效原因内容生成未实现 |
| MEM-005 | 工程经验 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`（ENGINEERING 类）；测试 `tests/unit/test_m11_synthetic_store.py` | 工程经验类别存储已验；代码模板与修复方案内容未实现 |
| MEM-006 | 人工决策记忆 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`、`poc/security/approval.py`；测试 `tests/unit/test_m11_synthetic_store.py`、`tests/unit/test_bound_approval.py` | 人工决策类别与审批留痕已有；人工规则/指令自动归档关联未实现 |

## DAT

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| DAT-001 | 支持多数据源统一接入 | 部分（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/local_data_sources.py`（`load_daily_source`/`SOURCE_FORMATS`/`parse_data_source_config`）、`scripts/run_local_data_sources.py`；测试 `tests/unit/test_m05_local_data_sources.py` 33 项 | 本地规范化配置与统一适配器注册表（`tencent_zh_csv`/`standard_en_csv` 两种本地 CSV 方言）已验；真实供应商 API 采集、Bronze/Silver/Gold 分层与正式数据授权未实现 |
| DAT-002 | 支持主数据源配置 | 已验证（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/local_data_sources.py`（`DataSourceConfig`/`config_digest`/`render_config_summary`）、`scripts/run_local_data_sources.py --validate`；测试 `tests/unit/test_m05_local_data_sources.py` 33 项 | 本地 JSON 主数据源必填校验、摘要与统一加载已验；正式数据源授权/权限控制未实现 |
| DAT-003 | 支持备用数据源配置 | 已验证（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/local_data_sources.py`（`load_with_fallback`/`FallbackLoad`/`AllDataSourcesFailed`）、`scripts/run_local_data_sources.py --load`；测试 `tests/unit/test_m05_local_data_sources.py` 33 项 | 本地有序备用数据源配置、主源失败自动回退、失败原因记录与全部失败拒绝已验；真实供应商故障切换（DAT-008）未实现 |
| DAT-004 | 支持交叉校验数据源 | 已验证（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/local_data_sources.py`（`cross_check_sources`/`render_cross_check`）、`scripts/run_local_data_sources.py --cross-check`；测试 `tests/unit/test_m05_local_data_sources.py` 33 项 | 本地逐日逐字段交叉校验、差异/两侧缺失/加载失败报告与不一致退出码 2 已验；真实多供应商自动校验与调度未实现 |
| DAT-005 | 支持统一字段及品种代码映射 | 部分（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/local_daily.py`、`poc/data/synthetic_pit.py`、`poc/data/local_market_mapping.py`（`map_field_names`/`project_row`/`normalize_symbol`/`to_synthetic_instrument`/`load_universe`）；测试 `tests/unit/test_m05_local_daily_ingestion.py`、`tests/unit/test_m05_synthetic_pit.py`、`tests/unit/test_m05_local_market_mapping.py` | 本地中英文表头映射、A 股代码规范化（SH/SZ/BJ，含 B 股 200/900 与北交所 920）与 `universe.csv` 读取已验；全市场品种/合约代码体系、期货合约映射与供应商字段字典未实现 |
| DAT-006 | 支持自动采集与增量更新 | 部分（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/local_incremental.py`（`ingest_local_daily_incremental`/`bar_digest`/`render_incremental_result`）、`scripts/run_local_incremental.py`；测试 `tests/unit/test_m05_local_incremental.py` | 本地基于 `local_ingest_days` 的增量摄取、幂等跳过、修订冲突整批拒绝与按标的/数据源水位已验；真实供应商自动采集调度、交易日历与正式 DAT-006 验收未实现 |
| DAT-007 | 支持数据授权和访问控制 | 部分（本地合成） | `openspec/changes/m02-scoped-progress-access` | 代码 `poc/security/synthetic_blind_exposure.py`、`poc/memory/synthetic_store.py`；测试 `tests/unit/test_m08_synthetic_blind_exposure.py`、`tests/unit/test_m11_synthetic_store.py`；文档 `docs/DATA-SOURCES.md` | 合成访问隔离已验；真实数据授权未定（B05） |
| DAT-008 | 支持数据源故障切换及一致性校验 | 部分（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/synthetic_pit.py`、`poc/data/synthetic_ohlcv.py`、`poc/data/local_data_sources.py`（`load_with_fallback`/`cross_check_sources`）；测试 `tests/unit/test_m05_synthetic_pit.py`、`tests/unit/test_m05_synthetic_ohlcv.py`、`tests/unit/test_m05_local_data_sources.py` | 内容寻址完整性校验、本地主源→备用顺序回退与主/校验源逐日逐字段一致性比对已验；生产级故障切换演练与正式 DAT-008 验收未实现 |
| DAT-009 | 新增付费数据必须人工审批 | 部分（本地合成） | `openspec/changes/m02-bound-approval-execution` | 代码 `poc/security/approval.py`、`poc/security/paid_call.py`；测试 `tests/unit/test_bound_approval.py`、`tests/unit/test_m02_paid_call_mode.py` | 绑定审批与付费门禁机制已有；数据采购专用审批流程未实现 |

## RES

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| RES-001 | 支持 AI 自主生成研究假设 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/local_hypothesis_templates.py`、`poc/research/llm_hypothesis.py`（`generate_hypothesis_with_model`/`parse_llm_statement`/`render_generation_markdown`）、`scripts/run_local_hypothesis.py`（`--engine llm`）；测试 `tests/unit/test_local_hypothesis_templates.py` 8 项、`tests/unit/test_llm_hypothesis.py` 26 项 | 本地模板候选与按角色模型（默认 A02）生成假设陈述、严格 JSON schema 校验、失败确定性回退模板并记录原因/提示词与响应摘要已验；AI 自主提出假设与自动验证、预注册流程未实现 |
| RES-002 | 支持人工指定研究课题 | 已验证（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/local_research_topic.py`、`scripts/run_local_topic.py`、`poc/research/local_research_plan.py`；测试 `tests/unit/test_local_research_topic.py` 23 项 | 本地人工课题登记与七步研究计划创建/复用已验；真实模型生成研究方向与正式立项流程未验 |
| RES-003 | 支持研究假设重复性检查 | 已验证（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/local_research_topic.py`、`poc/scheduler/task_journal.py`；测试 `tests/unit/test_local_research_topic.py` 23 项、`tests/unit/test_m04_task_priority.py` | 本地规范化假设/课题级重复检查已验证；跨库/真实语料语义相似度与正式立项去重未验 |
| RES-004 | 支持研究评价协议预注册 | 已验证（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/synthetic_experiment_register.py`；测试 `tests/unit/test_m06_synthetic_experiment_register.py` | 协议预注册与冻结本地合成已验 |
| RES-005 | 支持策略逻辑自动设计 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/local_strategy_forge.py`（`design_strategy_logic`/`render_forge_markdown`）、`scripts/run_local_strategy_forge.py`；测试 `tests/unit/test_local_strategy_forge.py` 23 项 | 本地从模式与参数确定性生成突破/回归逻辑规则已验；不调用 AI 模型，基于市场假设的自主设计未实现 |
| RES-006 | 支持策略代码自动生成 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/local_strategy_forge.py`（`generate_strategy_code`/`forge_strategy`）、`scripts/run_local_strategy_forge.py`；测试 `tests/unit/test_local_strategy_forge.py` 23 项 | 本地模板生成接口完备策略代码并通过 AST 静态守卫与本地策略注册已验；真实模型/多策略范式代码生成与执行沙箱未实现 |
| RES-007 | 支持代码自动测试及修复 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/local_strategy_forge.py`（`run_strategy_self_tests`/`evaluate_strategy_function`/`repair_strategy_code`）；测试 `tests/unit/test_local_strategy_forge.py` 23 项 | 本地受限 AST 解释器五类自检与换行/PARAMETERS 机械修复已验；不修复安全/语义缺陷，不含自动测试用例生成与真实沙箱执行未实现 |
| RES-008 | 支持可复用策略组件 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/local_strategy_registry.py`（`register_strategy_component`/`render_components_markdown`）、`scripts/run_local_strategy.py`（`--register-component`/`--list-components`）；测试 `tests/unit/test_local_strategy_registry.py` 20 项 | 本地可复用组件静态校验、按名称+代码摘要递增版本与幂等登记已验；策略执行时组件复用与正式资产审核未实现 |
| RES-009 | 支持代码版本管理 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/local_strategy_registry.py`（`validate_strategy_code`/`register_strategy_version`/`render_strategy_markdown`）、`scripts/run_local_strategy.py`（`--print-template`/`--register-version`/`--show-history`）；测试 `tests/unit/test_local_strategy_registry.py` 20 项 | 本地策略代码不可变版本快照、线性父版本链、代码摘要幂等与静态安全守卫已验；工程仓库 git 集成、策略执行沙箱与自动测试修复未实现 |
| RES-010 | 支持实验参数配置 | 已验证（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/synthetic_experiment_register.py`；测试 `tests/unit/test_m06_synthetic_experiment_register.py` | 实验参数冻结与配置本地合成已验 |
| RES-011 | 支持研究结果自动分析 | 已验证（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/local_result_analysis.py`、`scripts/run_local_research.py`（`--analysis`/`--analyze`）、`scripts/run_local_runbook.py`；测试 `tests/unit/test_local_result_analysis.py` 9 项、`tests/unit/test_local_research_runbook.py` | 仅本地登记库与 TBD-006 占位门槛的确定性判定与算术归因，不调用模型；正式评价口径、真实数据与自动研究决策未验 |
| RES-012 | 支持失败研究归档 | 部分（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/synthetic_experiment_register.py`、`poc/research/local_research_report.py`；测试 `tests/unit/test_m06_synthetic_experiment_register.py`、`tests/unit/test_m06_m07_close_experiment.py`、`tests/unit/test_local_failure_archive.py` | 失败/取消尝试保留、诊断与本地失败研究归档报告已验；真实研究归档与正式验收未实现 |
| RES-013 | 支持研究项目横向比较 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/local_research_report.py`、`scripts/run_local_research.py`；测试 `tests/unit/test_local_research_comparison.py` | 本地多协议实验横向对比与 CLI 已验；真实多项目/非本地数据对比未实现 |
| RES-014 | 支持策略研究版本迭代 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/synthetic_evolution.py`、`poc/research/local_strategy_registry.py`（`record_strategy_iteration`/`render_strategy_markdown`）；测试 `tests/unit/test_m11_synthetic_evolution.py`、`tests/unit/test_local_strategy_registry.py` 20 项 | 版本化能力清单与分级发布门禁已有，本地相邻策略版本迭代记录（可关联 `HYP-` 研究假设）已验；自动迭代流水线、自动生成与正式评审未实现 |

## BT

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| BT-001 | 支持股票及期货历史回测 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_close.py`、`poc/backtest/synthetic_close_accounting.py`；测试 `tests/unit/test_m07_local_daily_backtest.py`、`tests/unit/test_m07_synthetic_close_accounting.py` | A 股日线本地回测已验；期货历史回测未实现 |
| BT-002 | 支持多品种、多周期回测 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_close.py`、`poc/replay/synthetic_runtime.py`；测试 `tests/unit/test_m07_local_daily_backtest.py` | 单标的固定收盘夹具已有；多品种、多周期未实现 |
| BT-003 | 支持手续费及滑点配置 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/synthetic_close_accounting.py`、`poc/replay/synthetic_matching.py`；测试 `tests/unit/test_m07_synthetic_close_accounting.py`、`tests/unit/test_m09_synthetic_matching.py` | 手续费配置与撮合价差已验；滑点模型未实现 |
| BT-004 | 支持成交量及流动性限制 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_matching.py`；测试 `tests/unit/test_m09_synthetic_matching.py` | 夹具成交量不足拒绝已验；流动性与冲击模型未实现 |
| BT-005 | 支持资金、仓位及保证金管理 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/replay/synthetic_ledger.py`；测试 `tests/unit/test_m09_synthetic_ledger.py` | 资金、持仓与费用核算已验；保证金管理未实现 |
| BT-006 | 支持真实合约换月 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_rollover.py`（`simulate_contract_rollover`/`rollover_evidence`/`render_rollover_markdown`）、`scripts/run_local_rollover.py`；测试 `tests/unit/test_local_rollover.py` 13 项 | 本地双合约日线决策日收盘观察、下一共同收盘平旧开新、PIT 未来数据隔离、价差与两腿费用/净现金变化及证据摘要已验；真实期货合约、交易所规则/日历、保证金、合约乘数与连续合约拼接未实现 |
| BT-007 | 支持样本内与样本外划分 | 已验证（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_walk_forward.py`；测试 `tests/unit/test_m07_local_walk_forward.py` | 训练/测试窗口划分本地合成已验；2026-12-15 增加 `render_walk_forward_markdown` 与 CLI `--walk-forward` 报告节（任务 3.12） |
| BT-008 | 支持 Walk-forward 滚动验证 | 已验证（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_walk_forward.py`；测试 `tests/unit/test_m07_local_walk_forward.py` | Walk-forward 滚动验证本地合成已验；2026-12-15 增加 CLI 报告节与折叠表输出（任务 3.12） |
| BT-009 | 支持参数搜索及敏感性分析 | 已验证（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_analysis.py`、`scripts/run_local_research.py`；测试 `tests/unit/test_local_parameter_bootstrap.py` | 2026-12-15 本地阈值网格逐点重跑与机械排序、确定性证据已验；正式 BT-009 多方法敏感性分析与多参数维度未实现 |
| BT-010 | 支持交易成本压力测试 | 已验证（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_cost_stress.py`、`scripts/run_local_research.py`（`--cost-stress`/`--cost-multipliers`）；测试 `tests/unit/test_local_cost_stress.py` 8 项 | 2026-12-15 本地手续费倍数压力重跑（含零费用反事实、盈亏临界倍数、确定性证据与报告节）已验；仅覆盖单次手续费维度，滑点/冲击成本与正式 DEL-006/BT-010 验收未验 |
| BT-011 | 支持蒙特卡洛及适用的重采样分析 | 已验证（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_analysis.py`、`scripts/run_local_research.py`；测试 `tests/unit/test_local_parameter_bootstrap.py` | 2026-12-15 本地固定种子日收益 bootstrap 分位与确定性证据已验；正式 BT-011 多分布假设与适用性检验未实现 |
| BT-012 | 支持完整交易明细及资金曲线 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_ledger.py`、`poc/replay/synthetic_runtime.py`；测试 `tests/unit/test_m09_synthetic_ledger.py` | 成交明细与盯市权益已有；完整资金曲线与报告生成未实现 |
| BT-013 | 支持实验版本锁定及结果复现 | 已验证（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/synthetic_experiment_register.py`、`poc/replay/local_daily_replay.py`；测试 `tests/unit/test_m06_synthetic_experiment_register.py`、`tests/unit/test_m09_local_daily_replay.py` | 协议/结果锁定与同输入同摘要可复现已验（本地合成） |
| BT-014 | 支持实验超时、取消和断点续跑 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/replay/synthetic_runtime.py`；测试 `tests/unit/test_m04_task_state.py`、`tests/unit/test_m09_synthetic_runtime.py` | 任务租约超时与回放持久化续跑已有；实验级取消/断点续跑未实现 |

## AUD

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| AUD-001 | 研发与审计权限隔离 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`、`poc/security/authz.py`、`poc/audit/synthetic_review_service.py`；测试 `tests/unit/test_m04_agent_roster.py`、`tests/unit/test_authz.py` | 角色隔离与 A06 独占评审已验；真实审计 Agent 进程隔离未实现 |
| AUD-002 | 审计 Agent 拥有独立否决权 | 已验证（本地合成） | `openspec/changes/m10-synthetic-research-evidence` | 代码 `poc/audit/synthetic_review.py`、`poc/research/synthetic_admission.py`；测试 `tests/unit/test_m08_synthetic_review_ledger.py`、`tests/unit/test_m10_synthetic_admission.py` | 否决与硬失败不可覆盖本地合成已验 |
| AUD-003 | 最终盲测数据访问隔离 | 部分（本地合成） | `openspec/changes/m08-synthetic-blind-exposure` | 代码 `poc/security/synthetic_blind_exposure.py`；测试 `tests/unit/test_m08_synthetic_blind_exposure.py` | 合成盲测窗口暴露记录已验；真实最终盲测数据访问隔离未实现 |
| AUD-004 | 原始实验结果不可篡改 | 部分（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/synthetic_experiment_register.py`、`poc/events/store.py`；测试 `tests/unit/test_m06_synthetic_experiment_register.py` | 追加式登记、摘要绑定与篡改拒绝已验；结果文件不可篡改端到端未验 |
| AUD-005 | 核心指标独立计算及复核 | 部分（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/backtest/synthetic_batch_accounting.py`；测试 `tests/unit/test_m06_m07_close_experiment.py` | 独立批核算与双通道对账已有；真实核心指标独立计算及基准对照未实现 |
| AUD-006 | 审计过程及结论完整留痕 | 已验证（本地合成） | `openspec/changes/m08-synthetic-blind-exposure` | 代码 `poc/audit/synthetic_review.py`、`poc/events/store.py`；测试 `tests/unit/test_m08_synthetic_review_ledger.py`、`tests/unit/test_event_store.py` | 评审哈希链与审计事件完整留痕本地合成已验 |
| AUD-007 | 盲测失败后禁止重复利用同一测试集调参 | 部分（本地合成） | `openspec/changes/m08-synthetic-blind-exposure` | 代码 `poc/security/synthetic_blind_exposure.py`、`poc/audit/synthetic_review_service.py`；测试 `tests/unit/test_m08_synthetic_audit_service.py` | 同窗口复用阻断已验；盲测失败后调参禁令判定流程未实现 |
| AUD-008 | 评价标准变更后重新验证 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/synthetic_evolution.py`；测试 `tests/unit/test_m11_synthetic_evolution.py` | L2 变更需新评审/测试已有；评价标准变更后重新验证流程未实现 |
| AUD-009 | 支持人工发起重新审计 | 未实现 | `openspec/changes/m10-synthetic-research-evidence` | 无 | 无人工发起重新审计的入口实现 |
| AUD-010 | 禁止以预算不足为由绕过审计 | 部分（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/audit/synthetic_review_service.py`、`poc/research/synthetic_admission.py`、`poc/budget/ledger.py`；测试 `tests/unit/test_m10_synthetic_admission.py` | 审计证据完整性独立于预算；无专门验收测试 |

## SIM

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| SIM-001 | 接入已授权实时行情 | 阻塞（外部依赖） | `openspec/changes/m05-synthetic-pit-snapshots` | 文档 `docs/DATA-SOURCES.md`（仅本地 CSV） | 已授权实时行情未接入；数据授权未定（B05） |
| SIM-002 | 支持模拟账户及初始资金配置 | 已验证（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_ledger.py`；测试 `tests/unit/test_m09_synthetic_ledger.py` | 模拟账户与初始资金本地合成已验 |
| SIM-003 | 支持多策略同时模拟运行 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_runtime.py`；测试 `tests/unit/test_m09_synthetic_runtime.py` | 多运行/账户隔离已有；多策略并行模拟调度未实现 |
| SIM-004 | 支持模拟订单及成交记录 | 部分（本地合成） | `openspec/changes/m02-simulated-order-boundary` | 代码 `poc/replay/simulated_order_journal.py`、`poc/replay/synthetic_matching.py`；测试 `tests/unit/test_m02_simulated_order_authority.py`、`tests/unit/test_m09_synthetic_matching.py` | 合成订单意图与撮合成交记录已有；真实模拟盘下单未实现 |
| SIM-005 | 支持持仓、资金及保证金计算 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_ledger.py`、`poc/replay/synthetic_frozen_close.py`；测试 `tests/unit/test_m09_synthetic_ledger.py`、`tests/unit/test_m09_frozen_close.py` | 持仓、资金、盯市估值已验；保证金计算未实现 |
| SIM-006 | 支持实时盈亏及风险监控 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_ledger.py`、`poc/replay/local_daily_replay.py`；测试 `tests/unit/test_m09_local_daily_replay.py` | 盯市盈亏与回撤自动暂停已有；实时风险监控未实现 |
| SIM-007 | 支持滑点及成交限制 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_constraints.py`、`poc/replay/synthetic_matching.py`；测试 `tests/unit/test_m07_local_daily_constraints.py`、`tests/unit/test_m09_synthetic_matching.py` | 涨跌停、停牌、T+1 与成交量限制已验；滑点模型未实现 |
| SIM-008 | 支持行情中断保护 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_runtime.py`；测试 `tests/unit/test_m09_replay_missing_market_data.py` | 缺失冻结行情阻断并回滚已验；实时行情中断保护未实现 |
| SIM-009 | 支持模拟盘断点恢复 | 已验证（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_runtime.py`、`poc/replay/synthetic_replay_clock.py`；测试 `tests/unit/test_m09_synthetic_runtime.py`、`tests/unit/test_m09_synthetic_replay_clock.py` | 回放持久化重开恢复本地合成已验 |
| SIM-010 | 支持回测与模拟盘表现对比 | 已验证（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/local_backtest_replay_comparison.py`、`scripts/run_local_research.py`；测试 `tests/unit/test_local_backtest_replay_comparison.py` | 2026-12-15 本地同 CSV 并列回测/回放指标与确定性摘要已验，显式声明口径不同不作一致性断言；正式 SIM-010 一致性验收与真实账户对账未实现 |
| SIM-011 | 支持模拟盘自动评价报告 | 已验证（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/local_replay_evaluation.py`；测试 `tests/unit/test_local_replay_evaluation.py`；报告节 `scripts/run_local_research.py --replay-evaluation` | 仅本地合成回放账本自动评价与 TBD-006 非最终门槛；正式验收留二期 |
| SIM-012 | 支持异常策略自动暂停 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/local_daily_replay.py`；测试 `tests/unit/test_m09_local_daily_replay.py` | 回撤限制暂停进一步下单本地切片已验；异常策略判定与自动暂停完整流程未实现 |

## DEL

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| DEL-001 | 策略说明书 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/assets/synthetic_dossier.py`、`poc/research/local_strategy_dossier.py`（`_logic_lines`/`render_local_strategy_dossier_markdown` 第 1 节）；测试 `tests/unit/test_m10_synthetic_dossier.py`、`tests/unit/test_local_strategy_dossier.py` 25 项 | 本地由已登记参数确定性重述策略说明书已验；正式交付档案的策略说明书与独立审定未实现 |
| DEL-002 | 完整策略源代码 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/local_strategy_dossier.py`（`build_local_strategy_dossier`/`render_local_strategy_dossier_markdown` 第 3 节、代码围栏转义）、`scripts/run_local_strategy_dossier.py`；测试 `tests/unit/test_local_strategy_dossier.py` 25 项 | 本地注册版本完整源代码原样导出并绑定代码摘要/档案摘要已验；正式交付档案安全审核与真实研究交付未实现 |
| DEL-003 | 参数及运行配置 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/synthetic_experiment_register.py`、`poc/research/local_strategy_dossier.py`（`extract_strategy_parameters`/第 2 节参数表与运行口径）；测试 `tests/unit/test_m06_synthetic_experiment_register.py`、`tests/unit/test_local_strategy_dossier.py` 25 项 | 实验参数冻结摘要与本地已登记策略 `PARAMETERS` 字面参数/运行口径导出已验；完整环境/依赖与正式运行配置清单未实现 |
| DEL-004 | 历史回测报告 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/registered_experiment_evidence.py`、`poc/backtest/local_daily_close.py`、`poc/research/local_research_report.py`；测试 `tests/unit/test_m06_m10_registered_evidence.py`、`tests/unit/test_local_research_report.py` | 本地复盘 Markdown 报告已生成；完整交付报告与真实数据未接入 |
| DEL-005 | 样本外验证报告 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/backtest/local_daily_walk_forward.py`；测试 `tests/unit/test_local_data_research_loop.py` | 样本外评估证据可作 G4 工件；样本外验证报告正文未生成 |
| DEL-006 | 稳健性及压力测试报告 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_robustness.py`、`scripts/run_local_research.py`；测试 `tests/unit/test_local_robustness.py` | 本地阈值敏感性与费用压力重跑与 Markdown 节已实现；正式稳健性/压力验收与自动化合格阈值判定未实现 |
| DEL-007 | 独立审计报告 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/audit/synthetic_review.py`、`poc/assets/synthetic_dossier.py`；测试 `tests/unit/test_m10_synthetic_dossier.py` | 评审记录可绑定进档案；独立审计报告正文未生成 |
| DEL-008 | 模拟盘验证报告 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/replay/local_daily_replay.py`、`poc/replay/simulated_order_journal.py`；测试 `tests/unit/test_m09_local_daily_replay.py` | 合成回放证据可作 G7-A；模拟盘验证报告未生成（真实模拟盘阻塞 B05/B07） |
| DEL-009 | 风险及适用条件说明书 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/research/local_strategy_dossier.py`（`_risk_lines`/`render_local_strategy_dossier_markdown` 第 4 节）、`scripts/run_local_strategy_dossier.py`；测试 `tests/unit/test_local_strategy_dossier.py` 25 项 | 本地按已声明费用/回撤/阈值参数确定性生成风险与适用/停用条件及边界说明已验；正式风险评估、人工审定与真实资金适用条件未实现 |
| DEL-010 | 数据、依赖、环境及复现说明 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/assets/synthetic_dossier.py`、`poc/research/local_reproducibility_note.py`（`build_reproducibility_note`/`render_reproducibility_markdown`）、`scripts/run_local_reproducibility.py`；测试 `tests/unit/test_m10_synthetic_dossier.py`、`tests/unit/test_local_reproducibility_note.py` 6 项 | 本地数据/依赖文件 SHA-256 与字节数、Python/系统/架构环境记录、复现约定与证据摘要已验；正式交付环境安装步骤、依赖许可核验与跨环境复现验收未实现 |

## CHAT

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| CHAT-001 | 支持人工与全部 Agent 公共群聊 | 已验证（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/chat/public_chat.py`；测试 `tests/unit/test_m14_public_chat.py` | 本地唯一公共房间机制已验；前端群聊窗口与真实服务接线未实现（任务 1.2） |
| CHAT-002 | 支持 @指定 Agent | 已验证（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/chat/public_chat.py`；测试 `tests/unit/test_m14_public_chat.py` | 本地 @A00–@A09 解析与定向分发已验；真实事件网关投递未实现（任务 1.2） |
| CHAT-003 | 支持 @所有 Agent | 已验证（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/chat/public_chat.py`；测试 `tests/unit/test_m14_public_chat.py` | 本地 @all/@所有 展开为十 Agent 已验；真实投递未实现（任务 1.2） |
| CHAT-004 | 支持 Agent 主动发起研究讨论 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/discussion.py`；测试 `tests/unit/test_m04_task_discussion.py` | 有界讨论会话可由研究角色发起；群聊式主动发起入口未实现 |
| CHAT-005 | 支持事件驱动式发言 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/discussion.py`、`poc/events/store.py`；测试 `tests/unit/test_m04_task_discussion.py` | 讨论事件 Outbox 发布已验；群聊事件驱动发言未实现 |
| CHAT-006 | 支持自然语言创建及调整任务 | 部分（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/chat/command_gateway.py`、`poc/chat/nl_planner.py`、`poc/chat/instrument_resolver.py`、`poc/chat/natural_language.py`、`poc/chat/research_executor.py`；测试 `tests/unit/test_m14_chat_commands.py`、`tests/unit/test_m14_nl_research.py` | 确定性指令解析（创建/调整/暂停/恢复/取消/查询任务）与系统控制卡片回执已验，任务 1.9 新增恢复/取消本地切片（14 项）；批量调整命令待人工确认/取消与回执已验（任务 1.7）；A00 角色模型自然语言规划（严格 JSON、失败/歧义不建任务）创建本地期货/股票研究任务并由本地 Worker 调真实本地研究工具回执已验（任务 1.16，34 项）；管理类自由自然语言模型解析、真实审批与独立真实后台执行回执未实现（任务 1.3） |
| CHAT-007 | 支持自然语言查询研发状态 | 部分（本地合成） | `openspec/changes/m02-scoped-progress-access`、`openspec/changes/m14-public-chat-core` | 代码 `poc/security/synthetic_progress.py`、`poc/chat/command_gateway.py`；测试 `tests/unit/test_synthetic_progress.py`、`tests/unit/test_m14_chat_commands.py` | 授权聚合进度读取接口已验；聊天确定性只读进度查询（任务/实验统计）已实现（本地合成）；正式凭证与接入未完成 |
| CHAT-008 | 支持查看策略及历史实验 | 部分（本地合成） | `openspec/changes/m12-readonly-console`、`openspec/changes/m14-public-chat-core` | 代码 `poc/chat/command_gateway.py`；测试 `tests/unit/test_m14_chat_commands.py` | 聊天确定性只读查询可列出本地冻结协议策略引用与尝试终态；正式策略/实验展示与审批态未接入 |
| CHAT-009 | 支持审批申请及操作确认 | 部分（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/security/approval.py`、`poc/chat/approval_inbox.py`、`poc/chat/command_gateway.py`；测试 `tests/unit/test_bound_approval.py`、`tests/unit/test_m14_chat_commands.py`、`tests/unit/test_m14_approval_inbox.py` | 绑定审批与执行分离、固定预览已验；批量聊天管理指令待人工确认/取消与执行回执本地切片已验（任务 1.7）；聊天内本地审批收件箱（提交/批准/拒绝/过期/查询 + `approval_card` + 批准后执行绑定指令）已验（任务 1.13，18 项）；真实身份审批入口与外部审批后端未实现 |
| CHAT-010 | 支持异常通知和定期报告 | 部分（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/chat/task_notifications.py`、`poc/chat/periodic_report.py`；测试 `tests/unit/test_m14_task_notifications.py`、`tests/unit/test_m14_periodic_report.py` | 群聊异常通知（任务失败/依赖受阻 `incident_card`）与日常 UTC 定期报告及聊天指令已实现（本地合成）；外部通知渠道、定时调度与真实模型生成报告未实现 |
| CHAT-011 | 支持群聊记录持久化及检索 | 已验证（本地合成） | `openspec/changes/m14-public-chat-core` | 代码 `poc/chat/public_chat.py`；测试 `tests/unit/test_m14_public_chat.py` | 本地持久化、重启续号与组合条件检索已验；前端检索与 FTS 索引未实现（任务 1.2） |
| CHAT-012 | 支持消息与实际后台任务关联 | 部分（本地合成） | `openspec/changes/m14-public-chat-core`、`openspec/changes/m04-task-state-machine` | 代码 `poc/chat/public_chat.py`、`poc/chat/task_receipts.py`、`poc/chat/task_execution.py`、`poc/chat/natural_language.py`、`poc/scheduler/local_worker.py`、`poc/scheduler/task_requests.py`、`poc/scheduler/worker_loop.py`；测试 `tests/unit/test_m14_public_chat.py`、`tests/unit/test_m14_task_receipts.py`、`tests/unit/test_m14_task_execution.py`、`tests/unit/test_m14_nl_research.py`、`tests/unit/test_m04_local_worker.py`、`tests/unit/test_m04_worker_loop.py`、`tests/unit/test_m14_worker_loop.py` | 消息可携带任务/实验/策略对象引用与结构化卡片；聊天创建任务已关联来源消息，终态回执按任务日志同步；本地合成 Worker 执行器与 `POST /api/chat/tasks/run` 串联认领、合成执行、回执与异常通知（任务 1.14/13.1）；后台定时循环与聊天服务自动启停/状态端点已接（任务 1.15/14.1）；自然语言规划的研究任务经类型化请求由本地 Worker 调用真实本地研究工具执行并回写摘要/报告/证据摘要（任务 1.16，34 项，2026-12-16）；独立真实后台 Worker 进程执行结果联验未实现（任务 1.2/1.3） |

## BUD

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| BUD-001 | 支持多模型统一路由 | 部分（本地合成） | `openspec/changes/m03-offline-model-gateway` | 代码 `poc/model_gateway/offline.py`、`poc/model_gateway/role_model_config.py`、`poc/model_gateway/role_router.py`（按角色路由调用、统一请求/响应解析与审计）；测试 `tests/unit/test_m03_offline_gateway.py`、`tests/unit/test_role_model_config.py` 40 项、`tests/unit/test_role_router.py` 30 项 | 离线夹具规则路由、按角色多提供方配置与按角色路由调用（假设生成/讨论发言）已验；模型自动降级/回退策略、统一费用归因与预算端口接线未实现 |
| BUD-002 | 支持 Token 用量及费用统计 | 部分（本地合成） | `openspec/changes/m03-offline-model-gateway` | 代码 `poc/model_gateway/offline.py`、`poc/budget/ledger.py`；测试 `tests/unit/test_budget_attribution.py`、`tests/unit/test_m03_offline_gateway.py` | 夹具用量与预算结算/归因已验；真实 Token 统计未实现 |
| BUD-003 | 支持上下文压缩和按需检索 | 未实现 | `openspec/changes/m03-offline-model-gateway` | 无 | 无上下文压缩与按需检索实现 |
| BUD-004 | 支持四级预算配置 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/budget/ledger.py`；测试 `tests/unit/test_budget_ledger.py` | 四级预算配置与预留在本地合成中已验证 |
| BUD-005 | 支持任务执行前预算预留 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/budget/ledger.py`；测试 `tests/unit/test_budget_ledger.py`、`tests/unit/test_m03_offline_gateway.py` | 执行前预留与幂等结算本地合成已验 |
| BUD-006 | 支持 CPU、GPU、内存和磁盘监控 | 部分（本地合成） | `openspec/changes/m02-sandbox-resource-enforcement` | 代码 `poc/security/sandbox_artifacts.py`、`scripts/m02_sandbox_canary_isolation.py`；测试 `tests/unit/test_m02_sandbox_canary_isolation.py` | 沙箱/资源门禁检查已有；CPU、GPU、内存、磁盘实时监控未实现 |
| BUD-007 | 支持并发限制及优先级调度 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/scheduler/task_journal.py`；测试 `tests/unit/test_m04_task_priority.py` | 优先级调度已有；并发上限配置与限额执行未实现 |
| BUD-008 | 支持预算预警及自动熔断 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/budget/ledger.py`；测试 `tests/unit/test_budget_usage_states.py`、`tests/unit/test_budget_circuit.py` | 预警阈值与自动熔断本地合成已验 |
| BUD-009 | 支持研发成本归因 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/budget/ledger.py`；测试 `tests/unit/test_budget_attribution.py` | 成本归因本地合成已验 |
| BUD-010 | 支持研发效率评价 | 未实现 | `openspec/changes/m02-independent-control-budget` | 无 | 无研发效率评价实现 |
| BUD-011 | 支持额外预算人工审批 | 部分（本地合成） | `openspec/changes/m02-bound-approval-execution` | 代码 `poc/security/approval.py`、`poc/security/paid_call.py`；测试 `tests/unit/test_m02_paid_call_mode.py` | 审批上限与付费门禁已有；额外预算人工审批流程未实现 |
| BUD-012 | 支持预算耗尽后的安全状态保存 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/scheduler/mode_migration.py`；测试 `tests/unit/test_m04_mode_checkpoint.py` | 停止/暂停时检查点保留已有；预算耗尽时安全保存全资产流程未实现 |

## SEC

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| SEC-001 | 独立程序级权限控制 | 部分（本地合成） | `openspec/changes/m02-control-plane-identity` | 代码 `poc/security/authz.py`、`poc/security/control.py`；测试 `tests/unit/test_authz.py`、`tests/unit/test_safety_control.py` | 服务端默认拒绝授权与独立控制模块已有；独立进程级强制未实现 |
| SEC-002 | AI 生成代码沙箱执行 | 部分（本地合成） | `openspec/changes/m02-sandbox-artifact-boundary` | 代码 `poc/security/sandbox_artifacts.py`、`poc/security/sandbox_fixture_staging.py`；测试 `tests/unit/test_sandbox_artifacts.py`、`tests/unit/test_sandbox_fixture_staging.py` | 沙箱产物边界与暂存校验已验；真实沙箱执行引擎与容器隔离未验收 |
| SEC-003 | 文件及网络访问限制 | 部分（本地合成） | `openspec/changes/m02-sandbox-artifact-boundary` | 代码 `poc/security/sandbox_fixture_staging.py`；测试 `tests/unit/test_sandbox_fixture_staging.py` | 路径、符号链接、连接点限制已验；网络访问限制未实现 |
| SEC-004 | 数据库最小权限隔离 | 未实现 | `openspec/changes/m02-control-plane-identity` | 无 | 无数据库最小权限隔离实现 |
| SEC-005 | API 密钥安全管理 | 部分（本地合成） | `openspec/changes/m02-control-plane-identity` | 代码 `poc/security/model_secret_store.py`（DPAPI 当前用户加密/掩码/删除）、`poc/model_gateway/role_model_config.py`（密钥引用/启用前校验/脱敏错误/禁重定向/审计分页查询）、`poc/model_gateway/role_router.py`（调用时解析密钥、错误脱敏、审计不含密钥/提示词/正文）、`poc/dashboard/model_config_service.py`（含审计查询接口）；测试 `tests/unit/test_role_model_config.py` 40 项、`tests/unit/test_role_router.py` 30 项、`tests/unit/test_role_model_audits.py` 22 项（含分页与总数） | 本地密钥加密存储、不入库/日志/git、仅掩码回传、连通测试与真实调用防泄露（禁重定向/脱代理/脱敏/无正文审计）及页面只读分页调用记录已验；正式 KMS/HSM 托管、轮换/吊销审计、全历史秘密扫描与受保护身份就绪仍属二期（B07） |
| SEC-006 | 工具调用白名单 | 已验证（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`、`poc/scheduler/agent_dispatcher.py`；测试 `tests/unit/test_m04_agent_roster.py`、`tests/unit/test_m04_agent_dispatcher.py` | 工具调用白名单本地合成已验 |
| SEC-007 | 核心系统代码保护 | 未实现 | `openspec/changes/m16-supply-chain-evidence` | 无 | 无核心系统代码保护实现 |
| SEC-008 | 外部恶意指令防护 | 未实现 | `openspec/changes/m02-control-plane-identity` | 无 | 无外部恶意指令防护实现 |
| SEC-009 | 真实交易接口隔离 | 部分（本地合成） | `openspec/changes/m02-simulated-order-boundary` | 代码 `poc/replay/simulated_order_journal.py`；测试 `tests/unit/test_m02_simulated_order_authority.py` | 无真实交易代码路径，仅合成订单意图；真实交易接口隔离边界待受保护身份（B07） |
| SEC-010 | 全局紧急停止 | 部分（本地合成） | `openspec/changes/m02-stop-confirmation` | 代码 `poc/security/control.py`；测试 `tests/unit/test_safety_control.py`、`tests/unit/test_safety_control_authz.py` | 全局紧急停止与围栏已验；独立控制进程与受保护身份未就绪（B07） |
| SEC-011 | 安全恢复与断点续跑 | 部分（本地合成） | `openspec/changes/m02-recovery-evidence` | 代码 `poc/security/recovery.py`、`poc/security/control.py`；测试 `tests/unit/test_recovery_evidence.py`、`tests/unit/test_m02_phased_recovery.py` | 分阶段恢复证据与验证已验；真实运行恢复演练未做 |
| SEC-012 | 防篡改操作审计日志 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/security/control.py`、`poc/audit/synthetic_review.py`；测试 `tests/unit/test_safety_control.py`、`tests/unit/test_m08_synthetic_review_ledger.py` | 防篡改审计链本地合成已验 |
| SEC-013 | 自动备份及灾难恢复 | 未实现 | `openspec/changes/m02-recovery-evidence` | 无 | 无自动备份及灾难恢复实现 |

## NFR

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| NFR-001 | 实时性 | 未实现 | `openspec/changes/m12-readonly-console` | 无 | 无大屏/界面实现，无法验证 ≤3 秒更新 |
| NFR-002 | 响应性 | 未实现 | `openspec/changes/m12-readonly-console` | 无 | 无管理接口实现，无法验证响应性 |
| NFR-003 | 可用性 | 部分（本地合成） | `openspec/changes/m02-recovery-evidence` | 代码 `poc/replay/synthetic_runtime.py`、`poc/security/control.py`；测试 `tests/unit/test_m09_synthetic_runtime.py`、`tests/unit/test_m02_phased_recovery.py` | 重启恢复机制已有；长期无人值守运行未验证 |
| NFR-004 | 可扩展性 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`；测试 `tests/unit/test_m04_agent_roster.py` | 模块分层与固定十 Agent 已有；增加 Agent/模型/数据源的扩展机制未实现 |
| NFR-005 | 可维护性 | 部分（本地合成） | `openspec/changes/m16-supply-chain-evidence` | 检查现有本地全量单测与模块目录（`poc/` 各包、`tests/unit/`） | 模块化与类型化有基础；统一接口与日志规范未全面落地 |
| NFR-006 | 可复现性 | 已验证（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/synthetic_pit.py`、`poc/replay/local_daily_replay.py`；测试 `tests/unit/test_m05_synthetic_pit.py`、`tests/unit/test_m09_local_daily_replay.py` | 内容寻址与同输入同摘要可复现本地合成已验 |
| NFR-007 | 安全性 | 部分（本地合成） | `openspec/changes/m02-sandbox-artifact-boundary` | 代码 `poc/security/authz.py`、`poc/security/sandbox_artifacts.py`、`.gitignore`；测试 `tests/unit/test_authz.py`、`tests/unit/test_sandbox_artifacts.py` | 默认拒绝授权与产物边界已有；真实执行隔离与密钥管理未实现 |
| NFR-008 | 数据完整性 | 已验证（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/synthetic_pit.py`、`poc/research/synthetic_experiment_register.py`；测试 `tests/unit/test_m05_synthetic_pit.py`、`tests/unit/test_m06_synthetic_experiment_register.py` | 不可变快照、追加式登记与篡改拒绝本地合成已验 |
| NFR-009 | 可观测性 | 部分（本地合成） | `openspec/changes/m16-supply-chain-evidence` | 代码 `poc/events/store.py`、`poc/security/control.py`；测试 `tests/unit/test_event_store.py` | Outbox/事件与审计链已有；指标、调用追踪未实现 |
| NFR-010 | 容错性 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/security/approval.py`、`poc/scheduler/task_recovery.py`；测试 `tests/unit/test_m04_task_state.py`、`tests/unit/test_safety_control_authz.py`、`tests/unit/test_m04_task_recovery.py` | 租约超时、恢复、审批提供者超时与本地异常任务隔离/自动重新分配机制已验；真实单 Agent 进程故障隔离运行验证未做 |
| NFR-011 | 可恢复性 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_journal.py`、`poc/security/recovery.py`；测试 `tests/unit/test_m04_task_journal.py`、`tests/unit/test_m02_phased_recovery.py` | 检查点与重开恢复已有；备份恢复未实现 |
| NFR-012 | 成本可控性 | 已验证（本地合成） | `openspec/changes/m02-independent-control-budget` | 代码 `poc/budget/ledger.py`；测试 `tests/unit/test_budget_ledger.py`、`tests/unit/test_budget_circuit.py` | 预算预留、限制与熔断本地合成已验 |
| NFR-013 | 易用性 | 未实现 | `openspec/changes/m12-readonly-console` | 无 | 无中文界面实现 |
| NFR-014 | 兼容性 | 未实现 | `openspec/changes/m12-readonly-console` | 无 | 无浏览器界面实现 |
| NFR-015 | 合规性 | 阻塞（外部依赖） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/backtest/local_daily_constraints.py`、`docs/DATA-SOURCES.md` | 真实数据授权未定（B05）；现仅本地合成交易制度规则 |

## AT

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| AT-001 | 无人工指定研究任务 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_journal.py`、`poc/scheduler/discussion.py`；测试 `tests/unit/test_m04_task_discussion.py` | 任务创建与有界讨论机制已有；自主提出课题未实现 |
| AT-002 | 人工指定研究方向 | 未实现 | `openspec/changes/m14-synthetic-control-preview` | 无 | 人工指定研究方向并更新计划的流程未实现 |
| AT-003 | 切换研发模式 | 部分（本地合成） | `openspec/changes/m02-global-operation-mode` | 代码 `poc/security/control.py`、`poc/scheduler/mode_migration.py`；测试 `tests/unit/test_m02_operation_mode.py`、`tests/unit/test_m04_mode_checkpoint.py` | 模式切换与检查点迁移本地切片已验；完整权限/任务状态转换验收未做 |
| AT-004 | 多 Agent 协作 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/agent_roster.py`、`poc/scheduler/agent_dispatcher.py`、`poc/scheduler/discussion.py`；测试 `tests/unit/test_m04_agent_dispatcher.py` | 十 Agent 分发与讨论机制已有；真实多 Agent 协作与成果汇总未验收 |
| AT-005 | 策略代码生成 | 未实现 | `openspec/changes/m02-sandbox-canary-isolation` | 无 | 策略代码在沙箱中执行的完整路径未实现 |
| AT-006 | 历史回测 | 部分（本地合成） | `openspec/changes/m07-synthetic-pit-accounting` | 代码 `poc/backtest/local_daily_close.py`、`poc/backtest/synthetic_batch_accounting.py`；测试 `tests/unit/test_m06_m07_close_experiment.py` | 本地夹具回测与独立核算已有；完整可核验回测结果端到端未验收 |
| AT-007 | 策略评价 | 未实现 | `openspec/changes/m10-synthetic-research-evidence` | 无 | 无夏普、卡玛等指标评价实现 |
| AT-008 | 不合格策略 | 部分（本地合成） | `openspec/changes/m10-synthetic-research-evidence` | 代码 `poc/research/synthetic_admission.py`、`poc/audit/synthetic_review.py`；测试 `tests/unit/test_m10_synthetic_admission.py` | 准入否决与证据缺失拒绝本地合成已验；真实不合格策略验收未做 |
| AT-009 | 未来函数检测 | 部分（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/synthetic_pit.py`、`poc/replay/synthetic_matching.py`；测试 `tests/unit/test_m05_synthetic_pit.py`、`tests/unit/test_m09_synthetic_matching.py` | 未来数据/前视拒绝已验；策略代码未来函数检测未实现 |
| AT-010 | 盲测数据访问 | 部分（本地合成） | `openspec/changes/m08-synthetic-blind-exposure` | 代码 `poc/scheduler/agent_roster.py`、`poc/security/synthetic_blind_exposure.py`；测试 `tests/unit/test_m04_agent_roster.py`、`tests/unit/test_m08_synthetic_blind_exposure.py` | 角色盲测访问限制与窗口记录已验；真实盲测数据隔离未实现 |
| AT-011 | 审计否决 | 已验证（本地合成） | `openspec/changes/m10-synthetic-research-evidence` | 代码 `poc/research/synthetic_admission.py`、`poc/audit/synthetic_review.py`；测试 `tests/unit/test_m10_synthetic_admission.py` | 审计否决不可被总指挥覆盖本地合成已验 |
| AT-012 | 模拟盘运行 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/simulated_order_journal.py`、`poc/replay/synthetic_ledger.py`；测试 `tests/unit/test_m09_local_daily_replay.py` | 合成订单与资金台账回放已有；真实模拟盘运行未接（B05/B07） |
| AT-013 | 正式策略交付 | 部分（本地合成） | `openspec/changes/m15-synthetic-research-handoff` | 代码 `poc/assets/synthetic_research_delivery.py`、`poc/assets/synthetic_dossier.py`；测试 `tests/unit/test_synthetic_research_loop.py` | 准入→资产→档案→交接本地合成贯通；正式八关交付未验收 |
| AT-014 | 长期记忆 | 部分（本地合成） | `openspec/changes/m11-synthetic-knowledge-lineage` | 代码 `poc/memory/synthetic_store.py`、`poc/research/synthetic_knowledge_lineage.py`；测试 `tests/unit/test_m11_synthetic_store.py` | 六类记忆点时间检索已验；新研究自动检索历史经验未实现 |
| AT-015 | 失败研究 | 部分（本地合成） | `openspec/changes/m06-synthetic-experiment-register` | 代码 `poc/research/synthetic_experiment_register.py`、`poc/research/synthetic_research_handoff.py`；测试 `tests/unit/test_m15_synthetic_research_handoff.py` | 失败尝试保留与失败诊断已有；失败研究归档完整性未验收 |
| AT-016 | 群聊管理指令 | 未实现 | `openspec/changes/m14-synthetic-control-preview` | 无 | 群聊管理指令后台执行并返回结果未实现 |
| AT-017 | 大屏监控 | 未实现 | `openspec/changes/m12-readonly-console` | 无 | 大屏监控界面未实现 |
| AT-018 | 预算耗尽 | 部分（本地合成） | `openspec/changes/m03-offline-model-gateway` | 代码 `poc/model_gateway/offline.py`、`poc/budget/ledger.py`；测试 `tests/unit/test_m03_offline_gateway.py`、`tests/unit/test_budget_circuit.py` | 预算耗尽阻止新调用机制已验；端到端付费研发调用未验收 |
| AT-019 | 未授权采购 | 部分（本地合成） | `openspec/changes/m02-bound-approval-execution` | 代码 `poc/security/approval.py`、`poc/security/paid_call.py`；测试 `tests/unit/test_m02_paid_call_mode.py` | 绑定审批与模式门禁已有；未授权采购拒绝并生成申请流程未实现 |
| AT-020 | Agent 死循环 | 部分（本地合成） | `openspec/changes/m04-task-state-machine` | 代码 `poc/scheduler/task_state.py`、`poc/model_gateway/offline.py`；测试 `tests/unit/test_m04_task_state.py`、`tests/unit/test_m03_offline_gateway.py` | 尝试上限、租约过期与网关两次尝试限制已有；死循环检测未实现 |
| AT-021 | 系统重启 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/synthetic_runtime.py`、`poc/security/recovery.py`；测试 `tests/unit/test_m09_synthetic_runtime.py`、`tests/unit/test_m02_phased_recovery.py` | 持久化重开与恢复流程已有；全系统重启恢复演练未做 |
| AT-022 | 紧急停止 | 部分（本地合成） | `openspec/changes/m02-stop-confirmation` | 代码 `poc/security/control.py`；测试 `tests/unit/test_safety_control.py` | 独立控制模块停止与围栏已验；独立控制进程部署与受保护身份未就绪（B07） |
| AT-023 | 核心系统升级 | 部分（本地合成） | `openspec/changes/m11-synthetic-evolution` | 代码 `poc/research/synthetic_evolution.py`；测试 `tests/unit/test_m11_synthetic_evolution.py` | L3 不可启用、L2 需审核测试已验；系统升级人工审批部署流程未实现 |
| AT-024 | 实验复现 | 部分（本地合成） | `openspec/changes/m09-synthetic-replay-clock` | 代码 `poc/replay/local_daily_replay.py`、`poc/research/synthetic_experiment_register.py`；测试 `tests/unit/test_m09_local_daily_replay.py` | 同输入同摘要可复现已有；规定误差标准未定（TBD-006）且正式复现验收未做 |
| AT-025 | 数据异常 | 部分（本地合成） | `openspec/changes/m05-synthetic-pit-snapshots` | 代码 `poc/data/synthetic_pit.py`；测试 `tests/unit/test_m05_synthetic_pit.py` | 异常快照隔离且不回落已验；关联任务隔离流程未实现 |
| AT-026 | 实盘接口测试 | 部分（本地合成） | `openspec/changes/m02-simulated-order-boundary` | 代码 `poc/replay/simulated_order_journal.py`；测试 `tests/unit/test_m02_simulated_order_authority.py` | 无真实交易通路、仅合成订单；真实接口隔离测试未做 |
| AT-027 | 备份恢复 | 未实现 | `openspec/changes/m02-recovery-evidence` | 无 | 无备份恢复系统实现（历史手工 bundle 不属系统能力） |
| AT-028 | 越权操作测试 | 部分（本地合成） | `openspec/changes/m02-control-plane-identity` | 代码 `poc/security/authz.py`、`poc/security/control.py`；测试 `tests/unit/test_authz.py`、`tests/unit/test_safety_control_authz.py` | 未授权操作默认拒绝并留痕机制已验；AT-028 全量越权验收未执行 |

## TBD

| 编号 | 原文要求 | 状态 | OpenSpec | 代码/测试证据 | 缺口 |
|---|---|---|---|---|---|
| TBD-001 | 首批模型供应商及模型配置 | 待决策 | — | 架构设计待定 | 首批模型供应商及模型配置未决策 |
| TBD-002 | 月度及每日研发预算 | 待决策 | — | 架构设计待定 | 月度及每日研发预算未决策 |
| TBD-003 | 本地硬件与服务器配置 | 待决策 | — | 架构设计待定 | 本地硬件与服务器配置未决策 |
| TBD-004 | 首批免费数据供应商 | 待决策 | — | 数据选型待定 | 首批免费数据供应商未决策 |
| TBD-005 | 历史数据覆盖范围 | 待决策 | — | 数据选型待定 | 历史数据覆盖范围未决策 |
| TBD-006 | 策略评价具体阈值 | 待决策 | — | 评价引擎校准待定；非最终可配置提案 `poc/research/provisional_evaluation_defaults.py` + `config/evaluation_defaults.json` | 正式阈值未决策；已有非最终默认提案（总收益≥0/回撤≤20/交易≥1，可覆盖） |
| TBD-007 | 八维评价权重 | 待决策 | — | 评价引擎校准待定；非最终可配置提案 `poc/research/provisional_evaluation_defaults.py` + `config/evaluation_defaults.json` 引用 `poc/data/synthetic_quality.py` | 正式权重未决策；已有非最终默认提案（合计100，复用数据层单一来源） |
| TBD-008 | 最低模拟盘时长及样本量 | 待决策 | — | 策略分类设计待定 | 最低模拟盘时长及样本量未决策 |
| TBD-009 | 数据质量评分阈值 | 待决策 | — | 数据治理设计待定；非最终可配置提案 `poc/research/provisional_evaluation_defaults.py` + `config/evaluation_defaults.json` 引用 `poc/data/synthetic_quality.py` | 正式阈值未决策；已有非最终默认提案（95/85 两档，复用数据层单一来源） |
| TBD-010 | 任务并发及实验次数上限 | 待决策 | — | 性能测试待定 | 任务并发及实验次数上限未决策 |
| TBD-011 | 异常重试及超时阈值 | 待决策 | — | 详细设计待定 | 异常重试及超时阈值未决策 |
| TBD-012 | 备份周期、RPO、RTO | 待决策 | — | 运维设计待定 | 备份周期、RPO、RTO 未决策 |
| TBD-013 | 外部通知渠道 | 待决策 | — | UI/UX 及集成设计待定 | 外部通知渠道未决策 |
| TBD-014 | 身份认证方式 | 待决策 | — | 安全架构设计待定 | 身份认证方式未决策 |
| TBD-015 | 开发人员及实施周期 | 待决策 | — | 项目实施计划待定 | 开发人员及实施周期未决策 |
| TBD-016 | 策略综合评分归一化方法 | 待决策 | — | 评价引擎设计待定；非最终可配置提案 `poc/research/provisional_evaluation_defaults.py` + `config/evaluation_defaults.json` | 正式方法未决策；已有非最终默认提案（线性 min-max 截断至 0–100 + 八维加权） |

## 对账结论

- 196 项全部核对完毕：本地合成机制有据可查的条目集中在 M02 安全控制/预算、M04 任务与讨论、M05–M07 数据与回测、M08–M10 审计/回放/准入、M11 记忆与进化、M15 交接。
- 未实现集中在：自主选题/计划/代码生成、CHAT 群聊与大屏界面、多数据源、期货与保证金、评价指标（夏普/卡玛）、备份恢复、密钥与代码保护。
- 阻塞项为 SIM-001、NFR-015（B05 数据授权）及受 B07 影响的真实身份/独立控制运行时验收。
- 本表仅完成“需求—OpenSpec—代码—证据”对账；正式验收（G-A/G-B/M17-V）仍未通过。
