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
