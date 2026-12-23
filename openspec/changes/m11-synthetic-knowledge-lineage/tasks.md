## 1. G-A 合成时点血缘

- [x] 1.1 MEM-UI-26/27、AT08：传递失效、历史回读、未来/未知依赖拒绝、精确重投和并发重绑共 4 项专项通过，见 `artifacts/m11-synthetic-knowledge-lineage/targeted.xml`。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 MEM-UI-21/23/25–27、POC-05–07/23、AT08：PARTIAL。本地仅合成血缘。责任 M11+M02/M04/M06/M10；受保护记忆授权、可信复验和实际研究/资产依赖接线后，验证六类记忆与分层权限、时点、审核、失效传播及重建。
- [ ] 2.2 EVO-L1/L2/L3、AT08：NOT_RUN。责任 M11+M02/M04，正式独立基准、变更归类、批准与版本切换就绪后验收回退及核心变更阻断。


## 3. Synthetic six-class memory store G-A slice (2026-12-13)

- [x] 3.1 Implement PRD MEM-001–006 memory classes with source/experiment lineage, timestamps, confidence, review state, shared/private/restricted visibility and point-in-time retrieval. Implementation: `poc/memory/synthetic_store.py`; tests: `tests/unit/test_m11_synthetic_store.py`; report: `docs/poc-reports/M11-SYNTHETIC-MEMORY-STORE-REPORT.md`. 本地验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。本地 SQLite 夹具; formal ACL, independent review and M11-V remain open.


## 3. Synthetic six-class memory store G-A follow-up slice (2026-12-13)

- [x] 3.2 Implement six memory classes, source/experiment lineage, shared/private/restricted visibility, verification state and point-in-time reads. CI run `49078852558` passed on the corrected implementation before the final follow-up migration test additions; subsequent current branch CI is tracked separately. Formal ACL identity, independent review and M11-V remain open.


## 4. M10→M11 invalidation integration G-A slice (2026-12-13)

- [x] 4.1 Consume durable M10 asset invalidation outbox and invalidate linked M11 memories idempotently. 本地验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。仅共享测试夹具；生产事件总线 and full transitive knowledge invalidation remain open.


## 5. M10→M11 outbox recovery and scope G-A slice (2026-12-13)

- [x] 5.1 Verify partial propagation recovery when a linked memory has already been invalidated, and reject links to another agent's private memory. Implementation: `poc/research/synthetic_invalidation_bridge.py`; tests: `tests/unit/test_m10_m11_invalidation_bridge.py`. CI pending. Sequential SQLite outbox only; production event bus, concurrency and transitive lineage remain open.

## 6. Local experiment memory write and search G-A slice (2026-12-15)

- [x] 6.1 Record finished local experiment attempts (completed and failed) idempotently as EXPERIMENT memories with protocol and evidence lineage, fixture A06 verification and skipped unfinished attempts. 本地验证：`tests/unit/test_m11_local_research_memory.py`。
- [x] 6.2 Add local keyword/type search that honors point-in-time, visibility, verification and invalidation rules plus a remember/search CLI. 本地验证：`tests/unit/test_m11_local_research_memory.py`、`scripts/run_local_memory.py`。

## 7. V3.2 R2-06 L1 feedback (LAB_OFFLINE)

- [x] 7.1 P2-07.1/07.2 / MEM-001–006 / AT08: private pending archive handoff requires exact source/content digest, owner, status and seven-day execution-clock expiry; recheck shared refs before hypothesis dispatch; cancellation is archived without scheduling another round; rejected review cannot become valid via invalidation. Completed rounds reread their archive without replay. Existing dual-round counterfactual, authorized new windows, evolution gates and negative tests: [117 passed](../../../artifacts/phase2-r206-final.xml).
- [ ] 7.2 PARTIAL (M11/M04/M15, M17-V deadline): protected independent review and L2/L3 activation, transitive live asset lineage, full cross-market structured experience/DTO and feedback actions including resource exhaustion and fee/data/overfit-specific decisions remain unverified. Revalidate with protected review, expanded market-specific mission and budget authorities; no automatic activation or vendor import. O-04 native selected; complete FMM-01–06 and optional FM-06 not claimed.

- [x] V3.3 T33 合成股票 DEV。A06 审核、双时钟及有效血缘限制能力包。撤销、过期和反例传播到待复查与已发布版本，失败记录不充当成功知识。待主审。[本地收据](../../../artifacts/v33/T33/dev-261223-1932/result.json)

- [x] V3.3 T33-FIX1 合成股票 DEV。首次冻结发现直接或上游过期，拒绝后保留失效、队列与执行时钟。传播或时钟漏写时整体回滚。待主审。[本地收据](../../../artifacts/v33/T33/fix1-261223-2010/result.json)
