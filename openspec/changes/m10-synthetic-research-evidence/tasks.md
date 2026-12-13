## 1. G-A 合成预检

- [x] 1.1 D03 / AT07：完整证据、缺少各门禁、否决、版本不符、过期、失效、R 原证据替换及时间先后，18 项专项通过。见 `artifacts/m10-synthetic-research-evidence/targeted.xml`。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 AT07 / D03/D10 / POC-24：PARTIAL。责任 M10+M08/M09；独立审计、历史回放对账、批准阈值及可信证据来源接线后，按实际冻结版本检查独立 R、否决、失效传播和候选/研究级/档案状态，允许零合格。
- [ ] 2.2 AT07 / AT12：NOT_RUN。责任 M10+M02/M08；正式授权和受控披露后验证可复现包的完整与脱敏、失效后历史档案及授权导出。正式资格保持关闭。


## 3. Synthetic strategy asset registry G-A slice (2026-12-13)

- [ ] 3.1 Add immutable candidate/code digest registry and lifecycle transitions CANDIDATE → SYNTHETIC_REVIEWED / ARCHIVED / INVALIDATED. Promotion requires persisted M08 synthetic PASS and binds review digest; rejected/inconclusive review and invalidated assets cannot promote. Implementation: `poc/assets/synthetic_registry.py`; tests: `tests/unit/test_m10_synthetic_registry.py`; report: `docs/poc-reports/M10-SYNTHETIC-ASSET-REGISTRY-REPORT.md`. Mark complete only after CI success. Does not satisfy formal R or M10-V.
