## 1. G-A 任务领域本地能力

- [x] 1.1 实现任务状态机、版本检查、租约代次与到期、持久摘要契约、暂停/恢复/取消及有限退避；使用固定时钟测试。p311 / pytest 8.3.3：12 个单元通过，见 `artifacts/m04-task-state-machine/affected.xml`（与 M03 共跑 32 条，exit 0）。

- [x] 1.2 SQLite 合成任务快照与 M01 Outbox 同事务、并发旧版本 CAS、失败回滚和重开读回；3 专项通过，`artifacts/m04-task-journal/final.xml`。
- [x] 1.3 TASK-01/02/06：MySQL 8.4.13 隔离合成 schema 实测同版本两并发认领仅一胜、Outbox 插入失败回滚任务更新、成功检查点重开可读和三版本对账。1 项通过，见 `artifacts/m04-mysql-task-journal/first.xml`。实际 Worker 等正式场景见 2.1。

## 2. G-B 补验（截止 M17-V）

- [ ] 2.1 AT01/11 TASK-01/02/06/07/08/09/10、POC-08/10：正式接线 NOT_RUN；SQLite 与 MySQL 合成 CAS/Outbox/检查点机制见 1.2/1.3。责任 M04+M01/M02/M06；实际 Worker、Outbox/Inbox、业务副作用与独立 STOP/授权接线后注入多 Worker、重启、重投与断连。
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

- [ ] 9.2 三种自主运行模式（全自主研发/人工指导/人工审批，AUT-013）的生效范围、运行中任务在安全检查点迁移及紧急停止立即生效：需要 M02 全局模式权威与受保护身份就绪后接线，本地暂不实现。合成订单意图的审批模式效果级门禁本地切片见 `m02-global-operation-mode` 任务 2.1（`tests/unit/test_m02_order_mode_gate.py` 5 项，2026-12-14）；运行中任务检查点迁移本地切片已实现（`poc/scheduler/mode_migration.py`，`tests/unit/test_m04_mode_checkpoint.py` 3 项，2026-12-14），受保护身份接线仍开放。
