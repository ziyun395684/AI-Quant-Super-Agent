## 1. G-A 合成闭环切片

- [x] 1.1 M15-02 / POC-24 / AT02/04/05/06/07：M04→M06/M07→M08/M09→M10 固定合成接线。实测写回前重开、陈旧重投、失败归档、结果损坏、回放顺序与完整性、否决和缺 R。8 项含 M09 受影响回归通过，见 `artifacts/m15-synthetic-research-handoff/final.xml`。
- [x] 1.2 M16-01 / AT12 局部恢复：实验终态提交、任务尚未交接时在线备份。恢复到独立 SQLite 文件后验证完整性和外键、读回实验结果及已有 Outbox、重放任务交接并阻断陈旧重投。1 项通过，见 `artifacts/m16-synthetic-restore/targeted.xml`。正式灾备继续由 M16-V 跟踪。

## 2. 正式补验（截止 M17-V）

- [ ] 2.1 POC-24 / AT01–08：PARTIAL。责任 M15+M03/M04/M05/M06/M07/M08/M09/M10/M11；实际机会、受控角色执行、真实 AI/授权数据、真正独立审计和模拟账户就绪后联验全流程及有效零资产。合成预检不写资格。
- [ ] 2.2 POC-24 / AT09–12：NOT_RUN。责任 M15+M02/M12/M13/M14；独立预算、停止与权限权威及实际服务/UI 就绪后，验证实际任务/账本、失败恢复、指令回执和不泄漏。


## 3. M15 review-to-delivery orchestration G-A slice (2026-12-13)

- [x] 3.1 Connect frozen M08 review → M10 asset admission → integrity-verified redacted dossier export. PASS alone may promote/export; REJECT and INCONCLUSIVE remain candidate-only and produce no dossier. Implementation: `poc/assets/synthetic_research_delivery.py`; tests: `tests/unit/test_m15_synthetic_research_delivery.py`; CI run 49087997855 PASS. Synthetic G-A only; no formal qualification, independent reviewer identity, real opportunity scanning or M15-V.


- [x] 3.2 Extend M15 delivery through M10→M11 invalidation: asset-memory links require explicit point-in-time authorization; invalidation after dossier delivery propagates through durable outbox and asset lifecycle reflects INVALIDATED. Implementation: `poc/assets/synthetic_research_delivery.py`, `poc/research/synthetic_invalidation_bridge.py`; tests: `tests/unit/test_m15_synthetic_research_delivery.py`. CI run pending. Synthetic local G-A only; production event bus and transitive lineage remain open.

- [x] 3.3 Reconcile committed experiment outcomes after lost completion response, without rerunning experiments or duplicating task events; reject conflicting terminal results. 本地验证通过：本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。仅 M06/M15/M16 本地合成切片。

- [x] 3.4 Verify dossier at delivery boundary, not merely trust exporter return fields; tamper and safety-limitation regressions added. CI pending. No signed qualification or production delivery.

- [x] 3.5 M10→M11 recovery after partial invalidation and pending-intent link gate. 本地验证 2026-12-14（pytest tests/unit，525 passed，p311）。

- [x] 3.6 G7-A 回放工件可绑定 M09 运行时完成摘要：`SyntheticResearchHandoff` 新增可选 `runtime`/`replay_account`（须成对提供）；配置后 G7-A 工件必须等于运行时 `completion_digest`（绑定冻结计划、回执与账户账本），仅回放时钟完成不足以通过；未配置时保持既有计划摘要契约。本地验证 2026-12-14（`pytest tests/unit`，p311，551 passed；`tests/unit/test_m15_synthetic_research_handoff.py` 8 项）。仍为合成证据绑定，正式 G7-A 未变。

## 4. Cross-module synthetic loop slice (2026-12-14)

- [x] 4.1 M05→M09→M08→M10→M15 合成贯通：同一 SQLite 内用 M05 冻结快照驱动 M09 回放运行时（含一笔成交），其完成摘要经 M08 协调器派生 G7-A，M10 晋升候选并导出可校验档案。反例：回放未完成或调用方自带摘要均无法晋升。测试 `tests/unit/test_synthetic_research_loop.py` 3 项；本地全量 `pytest tests/unit`（p311）563 passed。合成接线证据，不构成资格、真实数据或 M15-V。
- [x] 4.2 本地日线全链路贯通：同一 SQLite 内从用户导出的日线 CSV 冻结 M05 PIT 快照、经 M06 登记实验写入固定收盘夹具结果、M07 直连回测复现同一证据摘要、M09 回放产出绑定账本的完成摘要作为 G7-A，再由 M08→M10→M15 晋升并导出档案；单日窗口在任何证据产生前被拒。测试 `tests/unit/test_local_data_research_loop.py` 3 项；本地全量 `pytest tests/unit`（p311）618 passed。边界：仍是合成夹具与本地 CSV，不构成资格、真实成交或 M15-V。

- [x] 4.3 档案按持久记录重放校验：`SyntheticDossierExporter.verify_replay` 先做身份/摘要/安全限制/规范编码校验，再从资产与评审账本按导出时间重新导出并逐字节比对；重算摘要的伪造内容或被失效事件改变的陈旧档案均被拒绝。`SyntheticResearchDelivery.deliver` 改用重放校验。测试 `tests/unit/test_m10_synthetic_dossier.py` 新增 2 项；本地全量 `pytest tests/unit`（p311）630 passed。边界：仍为合成 archive 校验，正式授权披露与资格保持关闭。

