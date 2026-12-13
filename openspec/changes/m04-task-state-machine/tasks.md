## 1. G-A 任务领域本地能力

- [x] 1.1 实现任务状态机、版本检查、租约代次与到期、持久摘要契约、暂停/恢复/取消及有限退避；使用固定时钟测试。p311 / pytest 8.3.3：12 个单元通过，见 `artifacts/m04-task-state-machine/affected.xml`（与 M03 共跑 32 条，exit 0）。

- [x] 1.2 SQLite 合成任务快照与 M01 Outbox 同事务、并发旧版本 CAS、失败回滚和重开读回；3 专项通过，`artifacts/m04-task-journal/final.xml`。
- [x] 1.3 TASK-01/02/06：MySQL 8.4.13 隔离合成 schema 实测同版本两并发认领仅一胜、Outbox 插入失败回滚任务更新、成功检查点重开可读和三版本对账。1 项通过，见 `artifacts/m04-mysql-task-journal/first.xml`。实际 Worker 等正式场景见 2.1。

## 2. G-B 补验（截止 M17-V）

- [ ] 2.1 AT01/11 TASK-01/02/06/07/08/09/10、POC-08/10：正式接线 NOT_RUN；SQLite 与 MySQL 合成 CAS/Outbox/检查点机制见 1.2/1.3。责任 M04+M01/M02/M06；实际 Worker、Outbox/Inbox、业务副作用与独立 STOP/授权接线后注入多 Worker、重启、重投与断连。
- [ ] 2.2 AT09 BUD-08/AT01、POC-08/10：NOT_RUN；责任 M04+M02/M03/M14；事件唤醒、十身份及授权、循环检查点、讨论和预算边界就绪后联验；模式切换与 LangGraph 候选单独核验，不受此状态机局部测试替代。


## 3. Ten-agent role roster G-A slice (2026-12-13)

- [x] 3.1 Declare A00–A09 roles, typed task categories, unique default routing, tool allowlists, A06-only blind-data/research approval and immutable permission policy. Implementation: `poc/scheduler/agent_roster.py`; tests: `tests/unit/test_m04_agent_roster.py`; report: `docs/poc-reports/M04-TEN-AGENT-ROUTER-REPORT.md`. Mark complete only after CI success. Model invocation and worker execution remain separate tasks.


## 4. Synthetic agent dispatcher G-A slice (2026-12-13)

- [ ] 4.1 Connect role router to durable task journal claim, lease heartbeat, checkpoint, success/failure; reject tool allowlist violations before claim and reject stale/wrong-task dispatch receipts. Implementation: `poc/scheduler/agent_dispatcher.py`; tests: `tests/unit/test_m04_agent_dispatcher.py`; report: `docs/poc-reports/M04-SYNTHETIC-AGENT-DISPATCHER-REPORT.md`. Mark complete only after CI success. Model invocation and persistent work-type recovery remain open.


## 5. Synthetic agent dispatcher G-A slice (2026-12-13)

- [x] 5.1 Connect A00–A09 role routing to durable task journal claim/lease, heartbeat, checkpoint, success/failure. Implementation: `poc/scheduler/agent_dispatcher.py`; tests: `tests/unit/test_m04_agent_dispatcher.py`; report: `docs/poc-reports/M04-SYNTHETIC-AGENT-DISPATCHER-REPORT.md`. Mark complete only after CI success. Model invocation and persistent work-type recovery remain open.


## 6. Durable task event wake-up G-A slice (2026-12-13)

- [x] 6.1 Consume M01 task Outbox events through idempotent Inbox and persist READY/RETRY_WAIT wake-up records with lease expiry/reclaim and owner-fenced acknowledgement. Implementation: `poc/scheduler/task_wakeup.py`; tests: `tests/unit/test_m04_task_wakeup.py`. CI pending. Local SQLite consumer only; Redis relay, actual worker invocation, authorization and M04-V remain open.

- [x] 6.2 Persist ACKED wake-up records; exact same-owner acknowledgement retry is idempotent, acknowledged rows are not reclaimed, and pre-existing local wake-up tables receive additive acknowledgement columns. Tests: `tests/unit/test_m04_task_wakeup.py`; CI run 49089573274 PASS. Local SQLite fixture only.

- [x] 6.3 Consume all task lifecycle versions and fence acknowledgements by lease generation; test retry event sequence and same-owner stale receipt. CI 49091611385 PASS.

- [ ] 6.4 Version task event delay contract, defer retry notifications, supersede stale notifications on newer lifecycle events, reject legacy retry without migration; CI pending. Next: dependency-triggered wake-up, legacy event migration and actual worker authorization.

- [ ] 6.5 Correct V2 journal contract regression, enforce positive retry delay, claim CAS generation and durable supersession after reopen. Prior CI 49093545291: 509 passed / 1 failed (old payload assertion), frontend PASS. Batch rerun pending. Legacy retry migration and dependency wake-up remain open.

- [ ] 6.6 Gate durable wake-up claims on immutable task prerequisites reaching SUCCEEDED; child notification remains durable while blocked and becomes claimable after parent success. Added journal query and integration regression; batch CI pending. Still local SQLite G-A only.

- [ ] 6.7 Fix import syntax regression introduced by dependency-aware wakeup and verify dependency gating; CI 49093889381 failed during collection due to literal newline escape in import. Corrected in batch commit, manual CI pending.

- [ ] 6.8 Classify dependency graph readiness as WAITING/READY/BLOCKED; failed/cancelled prerequisite must not leave child appearing as ordinary pending work. Added deterministic status and claim-rejection tests. CI pending; no automatic CI on direct push under new batch policy.

- [ ] 6.9 Propagate dependency BLOCKED state transitively across multi-level DAGs; nested failure must block leaf claim. Added recursive read-only classification and deterministic regression. CI pending.

- [ ] 6.10 Repair remaining escaped initialization newline, traverse unfinished ancestors for BLOCKED propagation, bind journal-origin notifications to dependency eligibility, apply claim limit after eligibility, and consume parent events in sequence in regression. CI pending; legacy/unbound fixture notifications are not authorized execution. Existing queue migration and bounded scan remain open.

- [ ] 6.11 Backfill journal-bound legacy notification rows from retained authoritative outbox, index ready scan, stream candidates instead of materializing all, and persist terminal dependency BLOCKED notifications. Added legacy migration regression. CI pending; historical retry delay reconstruction and bounded scan fairness remain open.

- [ ] 6.12 Fix migration order: create scan index only after additive status column migration. CI 49098314422: 517 passed, 2 failed (same missing status column), frontend PASS. Consolidated regression pending.
