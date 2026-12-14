## 1. G-A 合成台账机制

- [x] 1.1 AUD-06 / AUD-UI-029：SQLite 合成暴露正负重叠、邻接、重开、精确重投及并发冲突 4 项实测通过。证据 `artifacts/m08-synthetic-blind-exposure/targeted.xml`。
- [x] 1.2 AUD-04：SQLite 冻结合成提交后，逐项改写代码、参数、依赖及协议均被拒绝，覆盖重开、版本更换和竞争写入。7 项通过，证据 `artifacts/m08-synthetic-audit-submission/targeted.xml`。受保护执行入口补验见 2.2。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 AUD-06 / AUD-UI-029 / AT05：PARTIAL。责任 M08+M02/M05/M06；独立身份和存储、权威样本覆盖、可信谱系、反馈披露及真实重用拒绝接线后，复验修订及跨来源重叠。台账没有真实数据和 G6 资格接口。
- [ ] 2.2 POC-18 AUD-01–05、07–12 / AT05/12：NOT_RUN。责任 M08+M02/M06/M07；受保护盲测存储、隔离执行及批准接口、独立复算和完整实验/结果证据接线后，按编号验证访问、篡改、披露、出站、完整性、否决与失效。


## 3. Synthetic review ledger G-A slice (2026-12-13)

- [x] 3.1 Add append-only synthetic audit decision records with PASS/REJECT/INCONCLUSIVE constraints, candidate/submission/evidence binding, idempotency and SHA-256 chain verification. Implementation: `poc/audit/synthetic_review.py`; tests: `tests/unit/test_m08_synthetic_review_ledger.py`; report: `docs/poc-reports/M08-SYNTHETIC-REVIEW-LEDGER-REPORT.md`. Mark complete only after CI success. Does not satisfy independent deployment, blind isolation or M08-V.


## 4. Synthetic audit coordinator G-A slice (2026-12-13)

- [x] 4.1 Bind frozen candidate submission, G1–G6/G7-A evidence, replay digest and blind-exposure ledger into a deterministic review decision. Implementation: `poc/audit/synthetic_review_service.py`; tests: `tests/unit/test_m08_synthetic_audit_service.py`; report: `docs/poc-reports/M08-SYNTHETIC-AUDIT-COORDINATOR-REPORT.md`. Mark complete only after CI success. No real reviewer identity or formal qualification is provided.


## 5. M08→M10 synthetic review-to-admission integration (2026-12-13)

- [x] 5.1 Only a PASS decision from the frozen synthetic review coordinator may attach the exact review manifest digest and promote the asset; REJECT/INCONCLUSIVE leave candidate state unchanged. Implementation: `poc/assets/synthetic_admission_pipeline.py`; tests: `tests/unit/test_m08_m10_admission_pipeline.py`; CI run 49087186624 PASS. Synthetic G-A only; no independent reviewer identity or formal qualification.

## 6. Runtime-bound replay evidence slice (2026-12-14)

- [x] 6.1 审计协调器可在构造时绑定 M09 回放运行时与账户（须成对）；绑定后 G7-A 必须由运行时完成摘要派生，调用方自带的计划摘要与运行时不一致时拒绝，回放未完成或未登记时拒绝协调。测试 `tests/unit/test_m08_audit_runtime_g7a.py` 7 项；本地全量 `pytest tests/unit`（p311）560 passed。仍为合成证据，不含独立审计身份、盲测隔离或正式资格。

