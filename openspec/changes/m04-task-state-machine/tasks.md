## 1. G-A 任务领域本地能力

- [x] 1.1 实现任务状态机、版本检查、租约代次与到期、持久摘要契约、暂停/恢复/取消及有限退避；使用固定时钟测试。p311 / pytest 8.3.3：12 个单元通过，见 `artifacts/m04-task-state-machine/affected.xml`（与 M03 共跑 32 条，exit 0）。

- [x] 1.2 SQLite 合成任务快照与 M01 Outbox 同事务、并发旧版本 CAS、失败回滚和重开读回；3 专项通过，`artifacts/m04-task-journal/final.xml`。
- [x] 1.3 TASK-01/02/06：MySQL 8.4.13 隔离合成 schema 实测同版本两并发认领仅一胜、Outbox 插入失败回滚任务更新、成功检查点重开可读和三版本对账。1 项通过，见 `artifacts/m04-mysql-task-journal/first.xml`。实际 Worker 等正式场景见 2.1。

## 2. G-B 补验（截止 M17-V）

- [ ] 2.1 AT01/11 TASK-01/02/06/07/08/09/10、POC-08/10：正式接线 NOT_RUN；SQLite 与 MySQL 合成 CAS/Outbox/检查点机制见 1.2/1.3，本地异常任务隔离与自动重新分配见 12.1，本地合成 Worker 执行器见 13.1。责任 M04+M01/M02/M06；实际 Worker、Outbox/Inbox、业务副作用与独立 STOP/授权接线后注入多 Worker、重启、重投与断连。
- [ ] 2.2 AT09 BUD-08/AT01、POC-08/10：NOT_RUN；责任 M04+M02/M03/M14；事件唤醒、十身份及授权、循环检查点、讨论和预算边界就绪后联验；模式切换与 LangGraph 候选单独核验，不受此状态机局部测试替代。讨论边界机制已在 7.1 本地实现，真实接线见 8.1。


## 3. Ten-agent role roster G-A slice (2026-12-13)

- [x] 3.1 Declare A00–A09 roles, typed task categories, unique default routing, tool allowlists, A06-only blind-data/research approval and immutable permission policy. Implementation: `poc/scheduler/agent_roster.py`; tests: `tests/unit/test_m04_agent_roster.py`; report: `docs/poc-reports/M04-TEN-AGENT-ROUTER-REPORT.md`. Mark complete only after CI success. Model invocation and worker execution remain separate tasks.


## 4. Synthetic agent dispatcher G-A slice (2026-12-13)

- [x] 4.1 Connect role router to durable task journal claim, lease heartbeat, checkpoint, success/failure; reject tool allowlist violations before claim and reject stale/wrong-task dispatch receipts. Implementation: `poc/scheduler/agent_dispatcher.py`; tests: `tests/unit/test_m04_agent_dispatcher.py`; report: `docs/poc-reports/M04-SYNTHETIC-AGENT-DISPATCHER-REPORT.md`. Mark complete after local verification. 本地验证 2026-12-14（pytest tests/unit，525 passed，p311）. Model invocation and persistent work-type recovery remain open.


## 5. Synthetic agent dispatcher G-A slice (2026-12-13)

- [x] 5.1 Connect A00–A09 role routing to durable task journal claim/lease, heartbeat, checkpoint, success/failure. Implementation: `poc/scheduler/agent_dispatcher.py`; tests: `tests/unit/test_m04_agent_dispatcher.py`; report: `docs/poc-reports/M04-SYNTHETIC-AGENT-DISPATCHER-REPORT.md`. Mark complete only after CI success. Model invocation and persistent work-type recovery remain open.


## 6. Durable task event wake-up G-A slice (2026-12-13)

- [x] 6.1 Consume M01 task Outbox events through idempotent Inbox and persist READY/RETRY_WAIT wake-up records with lease expiry/reclaim and owner-fenced acknowledgement. Implementation: `poc/scheduler/task_wakeup.py`; tests: `tests/unit/test_m04_task_wakeup.py`. CI pending. Local SQLite consumer only; Redis relay, actual worker invocation, authorization and M04-V remain open.

- [x] 6.2 Persist ACKED wake-up records; exact same-owner acknowledgement retry is idempotent, acknowledged rows are not reclaimed, and pre-existing local wake-up tables receive additive acknowledgement columns. Tests: `tests/unit/test_m04_task_wakeup.py`; CI run 49089573274 PASS. Local SQLite fixture only.

- [x] 6.3 Consume all task lifecycle versions and fence acknowledgements by lease generation; test retry event sequence and same-owner stale receipt. CI 49091611385 PASS.

- [x] 6.4 Version task event delay contract, defer retry notifications, supersede stale notifications on newer lifecycle events, reject legacy retry without migration; 本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。依赖唤醒与遗留事件迁移由 6.6–6.11 闭合；实际 Worker 授权仍在 2.1。

- [x] 6.5 Correct V2 journal contract regression, enforce positive retry delay, claim CAS generation and durable supersession after reopen. 本地验证 2026-12-14（pytest tests/unit，525 passed，p311）；旧断言失败已修复，遗留重试迁移与依赖唤醒由 6.6–6.11 闭合。

- [x] 6.6 Gate durable wake-up claims on immutable task prerequisites reaching SUCCEEDED; child notification remains durable while blocked and becomes claimable after parent success. Journal 查询与集成回归已加并通过本地验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。仍为本地 SQLite G-A。

- [x] 6.7 Fix import syntax regression introduced by dependency-aware wakeup and verify dependency gating; CI 49093889381 failed during collection due to literal newline escape in import. 已在本地修正并验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。

- [x] 6.8 Classify dependency graph readiness as WAITING/READY/BLOCKED; failed/cancelled prerequisite must not leave child appearing as ordinary pending work. 确定性状态与拒绝认领测试已加并通过本地验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。

- [x] 6.9 Propagate dependency BLOCKED state transitively across multi-level DAGs; nested failure must block leaf claim. 递归只读分类与确定性回归已加并通过本地验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。

- [x] 6.10 Repair remaining escaped initialization newline, traverse unfinished ancestors for BLOCKED propagation, bind journal-origin notifications to dependency eligibility, apply claim limit after eligibility, and consume parent events in sequence in regression. 本地验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）；遗留/未绑定夹具通知不属于授权执行。 Existing queue migration and bounded scan remain open.

- [x] 6.11 Backfill journal-bound legacy notification rows from retained authoritative outbox, index ready scan, stream candidates instead of materializing all, and persist terminal dependency BLOCKED notifications. 遗留迁移回归已加并通过本地验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）；历史重试延迟重建与有界扫描公平性仍开放。

- [x] 6.12 Fix migration order: create scan index only after additive status column migration. 迁移顺序已修，合并回归通过本地验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。

## 7. Bounded multi-agent discussion G-A slice (2026-12-14)

- [x] 7.1 CHAT-UI-11/26、AGT-008、M04-01 有限讨论：实现声明议题/目标/结束条件的讨论会话，参与身份限定于 A00–A09，单次不超过五轮；每轮无新增证据或重复既有结论时阻断并交回总指挥，阻断后继续发言被拒绝；结论由总指挥闭合并按十身份路由生成结构化任务草稿，审计方发言保留为分歧；全过程 SQLite 持久化并在同一事务追加 `synthetic.discussion.*` 有序事件。实现 `poc/scheduler/discussion.py`，测试 `tests/unit/test_m04_task_discussion.py`（9 项通过，p311，2026-12-14）。上下文定向分发、Token/费用归属、真实模型调用、与 `SyntheticTaskJournal` 的实际任务创建接线仍开放（见 2.2）。

## 8. G-B 补验（截止 M17-V）

- [ ] 8.1 有界讨论的真实接线：按议题/权限/上下文预算定向分发、每轮模型调用与 Token 费用记账、讨论结论与任务日志实际建任务、人工干预与循环检测联验。责任 M04+M02/M03/M14；受保护身份与预算权威就绪后补验。本地切片已实现：配置合成任务日志时，结论按任务类别映射七级优先级并携带幂等键登记为就绪任务（`tests/unit/test_m04_task_discussion.py` 10 项，2026-12-14）；定向分发、模型调用与费用记账、人工干预与循环检测联验仍开放。

## 9. Seven-level priority and idempotent creation G-A slice (2026-12-14)

- [x] 9.1 AUT-008、M04-01 优先级与去重：任务携带七级调度优先级（TASK-P0 安全 → P6 后台优化），claim_next 按优先级再就绪时间领取，优先级不突破依赖、尝试额度、安全权限与硬预算；未完成任务仅总指挥可调整优先级（专业 Agent 只能申请），调整以 CAS 追加 synthetic.task.priority_changed 有序事件；dedupe_key 使同一未完成工作的重复创建复用既有任务（不新增行或事件），前一任务进入终态后才允许新尝试；旧快照缺省优先级按“进行中研发”读取。实现 poc/scheduler/task_state.py（Priority、Task.reprioritize）与 poc/scheduler/task_journal.py（qs_synthetic_task_dedupe、create(priority, dedupe_key)、claim_next、set_priority），测试 	ests/unit/test_m04_task_priority.py（6 项通过，全量 546 passed，p311，2026-12-14）。真实 Worker、跨模块调度公平性与预算联动仍开放（见 2.1/2.2）。

- [ ] 9.2 三种自主运行模式（全自主研发/人工指导/人工审批，AUT-013）的生效范围、运行中任务在安全检查点迁移及紧急停止立即生效：需要 M02 全局模式权威与受保护身份就绪后接线，本地暂不实现。合成订单意图的审批模式效果级门禁本地切片见 `m02-global-operation-mode` 任务 2.1（`tests/unit/test_m02_order_mode_gate.py` 5 项，2026-12-14）；运行中任务检查点迁移本地切片已实现（`poc/scheduler/mode_migration.py`，`tests/unit/test_m04_mode_checkpoint.py` 3 项，2026-12-15），受保护身份接线仍开放。

## 10. Discussion conclusion to public chat slice (2026-12-15)

- [x] 10.4 V3.2 R2-01 / P2-03.2（AUT-004/005/008、AGT-005/008）：LAB 传递 A01/A00 调用引用，冻结、策略、回测核验对应上游任务、角色与产物摘要；拒绝等摘要替代任务及错误角色。证据见 [研发检查点](../../../DEVELOPMENT_PROGRESS.md)。
- [ ] 10.5 P2-03.2 研究级 DAG 联验（NOT_RUN）：A07 风险复核、A06 独立证据/盲测、A08 同策略回放在 M07/M08/M09/M10 对应 R2-05、R2-07～10 能力就绪后接线补验；最终截止 M17-V。LAB 不创建假成功关卡。
- [x] 10.3 V3.2 R2-01 / P2-02.3：宿主暂定价值权重接通 LAB 候选派发，验证改变权重产生不同任务、历史时点过滤及恢复配置冻结；证据见 [研发检查点](../../../DEVELOPMENT_PROGRESS.md)。
- [x] 10.2 V3.2 R2-01 / P2-03.2（AUT-004/005、AGT-005）：LAB 确定性数据复核结论影响真实任务发布；回读单轮讨论、拒绝平坦序列并验证任务写入失败同事务回滚。证据见 [研发检查点](../../../DEVELOPMENT_PROGRESS.md)；不替代其余角色与正式联验。
- [x] 10.1 讨论结论登记到公共群聊：闭合讨论的结论由总指挥以结构化任务卡片（task_card：task_id/owner/status）发布到唯一公共群聊，携带 discussion/task 对象引用并 @ 参与者；重复发布按引用幂等；无任务草稿时以文本+discussion 引用发布；未闭合或不存在会话拒绝。实现 `poc/scheduler/discussion_chat.py`（`publish_conclusion`）与 `tests/unit/test_m04_discussion_chat.py` 5 项，2026-12-15 本地通过；真实权限过滤、分发执行与审批回执联验仍属 1.2/1.3 与 8.1。

## 11. Local research plan generation G-A slice (2026-12-15)

- [x] 11.1 AUT-004、M04-01 自动生成研究计划与任务依赖：`poc/research/local_research_plan.py` 由研究主题确定性生成七步顺序研究计划（数据快照→协议冻结→本地回测→walk-forward→稳健性→报告→独立复核），每步声明 `WorkType` 且仅依赖前一步；`create_local_research_plan` 通过 `SyntheticTaskJournal.create(depends_on=...)` 建立不可变依赖边并幂等复用既有任务，支持把首步挂到既有任务依赖上；`scripts/run_local_plan.py` 提供 CLI；`tests/unit/test_local_research_plan.py` 10 项通过（2026-12-15 本地）。真实模型生成研究方案、实验登记自动对接与正式审批仍属二期/后续接线。

- [x] 11.2 AUT-003 立项前自动检索历史研究经验：`poc/research/local_research_plan.py` 新增 `prior_research_memories`/`render_prior_research`，按主题检索已验证本地实验记忆（排除未验证、非实验类型与越权可见性；记忆库不存在返回无历史且不建文件），`scripts/run_local_plan.py --memory-database` 在创建计划前输出相关历史研究；`tests/unit/test_local_research_plan.py` 13 项通过（2026-12-15 本地）。真实模型研究方案生成与正式立项流程接线仍属后续。

## 12. Local abnormal-task quarantine and automatic re-assignment slice (2026-12-15)

- [x] 12.1 AGT-009、NFR-010、M04-01 本地异常隔离与任务重新分配：`poc/scheduler/task_recovery.py` 新增 `SyntheticTaskRecovery`，在本地任务日志上扫描租约已过期的 RUNNING 任务，未达阈值时通过既有 `EXPIRE` 状态迁移回到 `retry_wait`（尝试耗尽则 `failed`），累计租约过期次数达到 `max_expiries` 或持久分配与当前角色策略不符时把任务 `PAUSED` 隔离并写入 `aqs_synthetic_task_quarantine` 原因与 `aqs_synthetic_task_recovery_events` 事件；隔离任务不可被领取，需 `release` 后经 `RESUME` 恢复；`recover` 在 retry 延迟到期后按不可变持久分配调用 `recover_claim` 自动重新分配给原策略路由 Agent，重复 tick 幂等、无分配任务不强行重分配；`tests/unit/test_m04_task_recovery.py` 11 项本地通过（2026-12-15 本地）。真实 Worker 进程故障、跨进程互斥与正式授权接线仍属 2.1 与二期。

## 13. Local synthetic worker executor slice (2026-12-15)

- [x] 13.1 AGT-007、CHAT-012、M04-01 本地合成任务执行器：`poc/scheduler/local_worker.py` 新增 `LocalSyntheticWorker`/`WorkerTick`/`synthetic_result_digest`，在本地任务日志上按 `(priority, ready_at, task_id)` 顺序认领就绪/重试任务（未绑定任务按默认 `WorkType` 路由，已有持久分配任务沿用原绑定工作类型），经既有状态机执行一个确定性合成步骤并记录成功（结果摘要为任务 ID 与尝试次数的 SHA-256 证据）或合成失败（可配置 `simulated_failures` 注入，按尝试额度进入 `retry_wait` 或 `failed`）；tick 先调用恢复扫描处理过期租约，接管恢复模块已重新分配给运行中的未过期任务，跳过隔离、暂停及依赖未满足任务，单 tick 受 `max_tasks` 限制且重复 tick 幂等；`poc/chat/task_execution.py` 的 `LocalTaskRunner` 在同一次 tick 后调用终态回执与异常通知桥接；`poc/chat/public_chat_service.py` 新增 `POST /api/chat/tasks/run`；`tests/unit/test_m04_local_worker.py` 16 项、`tests/unit/test_m14_task_execution.py` 5 项本地通过（2026-12-15）。不调用模型、不执行工具或真实业务副作用；真实 Worker 进程、MySQL/Redis 与正式授权仍属 2.1 与二期。

## 14. Local periodic worker loop slice (2026-12-15)

- [x] 14.1 AGT-007、CHAT-012、M04-01 本地后台 Worker 定时循环入口：`poc/scheduler/worker_loop.py` 新增 `LocalTaskLoop`/`LoopStatus`/`LocalTaskLoopRejected`，按固定间隔周期调用现有 `LocalTaskRunner.tick`（过期租约扫描、按优先级合成执行、终态回执与异常通知）；支持显式时间戳有界运行（时钟按间隔推进、可被停止事件中断）与守护线程后台运行（拒绝重复启动、停止等待线程退出、单次 tick 异常记录错误计数与最后错误且不终止后续 tick）；`scripts/run_task_loop.py` 提供 CLI（`--chat-database`/`--tasks-database`/`--interval-seconds`/`--max-tasks`/`--max-expiries`/`--ticks`，`--ticks 0` 持续运行至中断，可注入 `--simulate-failure`）；`poc/chat/public_chat_service.py` 在配置任务库时创建循环并可通过 `worker_loop_interval` 随 lifespan 自动启停，新增 `GET /api/chat/tasks/loop`、`POST /api/chat/tasks/loop/start`、`POST /api/chat/tasks/loop/stop`（重复启动 409，未配置任务库 400）；`scripts/run_chat_service.py` 增加 `--worker-loop-interval`；`tests/unit/test_m04_worker_loop.py` 9 项、`tests/unit/test_m14_worker_loop.py` 3 项本地通过（2026-12-15）。不启动真实 Worker 进程、不调用模型或工具、不产生真实业务副作用；真实 Worker/MySQL/Redis 与正式授权仍属 2.1 与二期。

## 15. Local discussion statements generated by role models (2026-12-16)

- [x] 15.1 AGT-003、M04-01 本地讨论角色模型发言（2026-12-16，一期）：新增 `poc/scheduler/discussion_llm.py`——`build_discussion_messages` 为声明参与角色构造含角色职责、主题、目标、结束条件、当前轮次与最近 20 条已有发言（单条截断 300 字）的提示词；`parse_llm_claim` 严格解析仅含 `claim` 键的 JSON（允许单个 ```json 代码块，长度 3–2000、单行、禁止控制字符）；`generate_statement_with_role_model` 校验会话为 OPEN 且角色为声明参与者后调用 `RoleModelRouter` 使用该角色模型生成发言，仅把校验通过的 claim 与可选 `evidence_refs` 写入既有 `SyntheticDiscussion.statement`，不改变轮次/阻塞/结论规则；模型输出非法、调用失败、角色未配置/停用、会话非 OPEN、非参与者、非法参数均拒绝且不写入发言；新增 `scripts/run_local_discussion.py`（`--database`/`--topic`/`--goal`/`--end-condition`/`--participants`/`--max-rounds`/`--model-config-database`/`--model-secrets-dir`/可重复 `--evidence-ref`/`--actor`；开场前预检全部参与角色，错误退出码 2）。测试 `tests/unit/test_discussion_llm.py` 24 项。边界：仅本地模型按角色生成讨论发言，不构成多 Agent 自主决策或正式讨论验收；模型不执行回测、不产生投资建议。

- [x] V3.3 T31 仅合成股票受控宿主可在同一 Mission 超过两轮，核对唤醒顺序、租约、审批、额度、人工恢复和停机，旧 LAB 双轮接口保持原限额。合成股票 DEV，待主审。[本地收据](../../../artifacts/v33/T31/dev-261223-1715/result.json)

- [x] V3.3 T31-FIX1 共享持有者核对完整清单，已落档事件经核验后单次确认，保持实际执行上限。合成股票 DEV，待主审。[本地收据](../../../artifacts/v33/T31/fix1-261223-1811/result.json)

- [x] V3.3 T31-FIX2 显式恢复后反复中断时保留未派发阶段，重新核对原任务和事件，拒绝关联缺损与旧尝试复用。合成股票 DEV，待主审。[本地收据](../../../artifacts/v33/T31/fix2-261223-1906/result.json)

- [x] V3.3 T32 本机合成 HOST。实际 MissionWorker 的异常退出、接管暂停、归档后确认、旧租约、重复投递、数据库不可用与 STOP 已在隔离实例核对。空闲连续 1,804.266 秒，任务、调用和档案数无增长。[收据](../../../artifacts/v33/T32/host-261224-1035/result.json) · [曲线](../../../artifacts/v33/T32/host-261224-1035/watch.svg)
- [ ] 正式持续运行、72 小时、跨主机恢复及 M17-V 仍未验。
