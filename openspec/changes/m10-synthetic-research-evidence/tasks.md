## 1. G-A 合成预检

- [x] 1.1 D03 / AT07：完整证据、缺少各门禁、否决、版本不符、过期、失效、R 原证据替换及时间先后，18 项专项通过。见 `artifacts/m10-synthetic-research-evidence/targeted.xml`。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 AT07 / D03/D10 / POC-24：PARTIAL。责任 M10+M08/M09；独立审计、历史回放对账、批准阈值及可信证据来源接线后，按实际冻结版本检查独立 R、否决、失效传播和候选/研究级/档案状态，允许零合格。
- [ ] 2.2 AT07 / AT12：NOT_RUN。责任 M10+M02/M08；正式授权和受控披露后验证可复现包的完整与脱敏、失效后历史档案及授权导出。正式资格保持关闭。


## 3. Synthetic strategy asset registry G-A slice (2026-12-13)

- [x] 3.1 Add immutable candidate/code digest registry and lifecycle transitions CANDIDATE → SYNTHETIC_REVIEWED / ARCHIVED / INVALIDATED. Promotion requires persisted M08 synthetic PASS and binds review digest; rejected/inconclusive review and invalidated assets cannot promote. Implementation: `poc/assets/synthetic_registry.py`; tests: `tests/unit/test_m10_synthetic_registry.py`; report: `docs/poc-reports/M10-SYNTHETIC-ASSET-REGISTRY-REPORT.md`. Mark complete only after CI success. Does not satisfy formal R or M10-V.


## 4. Synthetic research dossier export G-A slice (2026-12-13)

- [x] 4.1 Export deterministic redacted provenance dossier binding candidate/code digests, lifecycle events and exact M08 review manifest digest. Implementation: `poc/assets/synthetic_dossier.py`; tests: `tests/unit/test_m10_synthetic_dossier.py`; report: `docs/poc-reports/M10-SYNTHETIC-RESEARCH-DOSSIER-REPORT.md`. Mark complete only after CI success; export is not a signed formal qualification artifact.

## 5. M10→M11 invalidation propagation G-A slice (2026-12-13)

- [x] 5.1 Persist asset invalidation intent before state mutation and retry linked memory invalidation from an outbox. Implementation: `poc/research/synthetic_invalidation_bridge.py`; tests: `tests/unit/test_m10_m11_invalidation_bridge.py`; report: `docs/poc-reports/M10-M11-SYNTHETIC-INVALIDATION-BRIDGE-REPORT.md`. 本地验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）；这是顺序本地 outbox 处理, not distributed atomicity.


## 6. Asset lifecycle evidence verification G-A slice (2026-12-13)

- [x] 6.1 Verify stored lifecycle payload digests and reconstruct asset state from REGISTERED/REVIEWED/INVALIDATED/ARCHIVED events before dossier export; reject missing, tampered, reordered or projection-mismatched history. Implementation: `poc/assets/synthetic_registry.py`, `poc/assets/synthetic_dossier.py`; tests: `tests/unit/test_m10_synthetic_dossier.py`. CI pending. Local fixture integrity only; DB-admin tamper resistance and signed provenance remain open.

- [x] M08/M10 integration: reject mismatched frozen code before review/promotion; verify audit chain on exact retry and compare stored review hash to chain hash. 本地验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。候选身份绑定超出代码摘要 and independent deployment remain open.

## 7. Dossier consumer verification and invalidation concurrency

- [x] 7.1 Add dossier consumer-side verification: exact asset identity, canonical JSON, payload SHA-256, mandatory no-blind-data/no-live-trading limitations. Reject tampered/forged dossier before M15 delivery. Tests added; CI pending. Hash is integrity checksum, not issuer signature.

- [x] 7.2 Serialize new memory links against invalidation intent; reject competing invalidation events and count only successful DONE transitions. 资产提交后崩溃恢复回归已加并通过本地验证：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。

## 8. 独立 R 准入本地 G-A 切片（2026-12-14）

- [x] 8.1 AT07 / D03/D10（本地切片）：`poc/research/synthetic_r_admission.py` 的 `SyntheticRAdmissionAuthority` 读取 `SyntheticReviewLedger` 的复核记录，仅当复核为 PASS、绑定精确 G1–G6/G7-A 前置摘要且晚于最新前置证据、处于有效期时生成 R 证据并追加哈希链准入记录；否决、缺证、过期、版本不符、非 PASS/缺失/错绑复核及篡改均记录零合格拒绝或抛出完整性错误；测试 `tests/unit/test_m10_independent_r_admission.py` 16 项通过。正式独立身份、可信证据来源与正式资格仍开放（任务 2.1）。
- [x] 8.2 M15 交付与档案绑定独立 R 证据（本地切片）：`SyntheticResearchDelivery`（可选注入 `SyntheticRAdmissionAuthority`）在复核 PASS 后使用同一冻结证据生成 R 准入记录，R 证据绑定复核清单摘要与前置摘要；档案导出要求该复核存在 PASS 准入记录并写入 `independent_r`，消费者校验其 `prerequisite_digest` 与 `asset.review.evidence_digest` 一致、门为 R 且结论 PASS，篡改或不匹配拒绝；`tests/unit/test_m15_synthetic_research_delivery.py` 新增 2 项（共 23 项含 R 准入测试通过）。正式独立审计部署与正式资格仍开放。

## 9. 待决策评价参数的非最终默认值提案（2026-12-15，一期）

- [x] 9.1 为 TBD-006/007/009/016 提供本地合成研究用的非最终默认参数集：新增 `poc/research/provisional_evaluation_defaults.py`，以 `PROVISIONAL=True` / `IS_FINAL=False` 显式标注；TBD-007 八维权重与 TBD-009 准入/探索阈值复用 `poc/data/synthetic_quality.py` 作为单一事实来源，TBD-006 策略评价门槛（总收益≥0/回撤≤20/交易≥1，可覆盖）与 TBD-016 归一化方法（线性 min-max 截断至 0–100 + 八维加权）为独立可测实现；提供确定性摘要与提案报告节。测试 `tests/unit/test_provisional_evaluation_defaults.py` 17 项通过，PRD 对账 4 项通过；本地全量单测见 DEVELOPMENT_PROGRESS。正式阈值/权重/方法仍待人工决策，状态保持待决策，不构成正式评价口径、资格或验收结论。
- [x] 9.2 评价配置可配置化（2026-12-15，一期）：`config/evaluation_defaults.json` 提供四项默认参数（后期改配置即可覆盖，缺字段用内建默认、未知字段拒绝）；`EvaluationConfig`/ `load_evaluation_config`/`config_digest` 支持 JSON 加载与确定性摘要；`evaluate_quality`/`evaluate_local_daily` 支持注入权重与阈值；`scripts/run_local_research.py --eval-config`/`--quality` 端到端生效并在报告标注来源与摘要；`tests/unit/test_evaluation_config.py` 15 项、`tests/unit/test_provisional_evaluation_defaults.py` 17 项通过。正式决策仍待人工确认，状态保持待决策。

## 10. 本地研究端到端 runbook（2026-12-15，一期）

- [x] 10.1 本地研究端到端 runbook（2026-12-15，一期口径 A 收尾）：新增 `scripts/run_local_runbook.py` 编排器（预检 → 主研究链全开关 → 协议横向对比 → 失败归档 → 逐步产物核验 → 运行清单报告），支持 `--dry-run`/`--verify-only`/`--out-dir`/`--eval-config`，输出确定性运行清单摘要与边界声明；新增 `docs/LOCAL-RESEARCH-RUNBOOK.md` 从零跑通手册（分步可复制命令、产物清单、故障排查、多 Agent 协作/控制台手工章节）；`tests/unit/test_local_research_runbook.py` 17 项通过，含从空目录端到端跑通与文档/命令对账。PRD 无对应需求编号，trace/audit 状态与统计不变；不构成正式验收或实盘能力。

## 11. 合成股票证据与失效

- [x] V3.3 T30 按 §7.3 核验股票协议分区、G1–G6、G7-A 与独立 R，原子发布到隔离测试库，保留失效历史与三类示例，不授予正式资格。合成股票 DEV，待主审。[本地收据](../../../artifacts/v33/T30/dev-261223-1611/result.json)

- [x] V3.3 T30 FIX1 F01 关联记忆及事件整批核验，故障回滚、重投、历史读取和分库恢复。合成股票 DEV，待主审。[本地收据](../../../artifacts/v33/T30/fix1-261223-1657/result.json)

## 12. V3.3 期货测试库

- [x] T38 按候选版本、分区和时效逐关复核，缺件、过期、重复曝光、审计否决和跨市场代用均被拒绝。仅测试结构，未授予正式 R。合成期货 DEV 范围，待主审。[本地验证](../../../artifacts/v33/T38/dev-261223-2344/result.json)

- [x] T38-FIX1 F02、F03 按冻结范围和固定结果格式核实 G6，发布及重开使用权威重建的同一时刻表示。合成 DEV，待主审。[本地收据](../../../artifacts/v33/T38/fix1-261224-0015/result.json)
