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

## 7. V3.2 R2-07S 股票本地复算

- [x] 7.1 P2-06.1 / AUD-001/002/004/005/006/008/010：受信宿主独立读任务、冻结版本和非盲快照，重跑原确定性引擎并核查会计、逐子试验和全部相关登记，漏报拒绝；原审计台账拒绝 LAB PASS 及同提交新 PASS 覆盖 veto，M10 新准入及资产挂接拒绝选用旧 PASS。正确复算仍 INCONCLUSIVE，无 G6/R。证据 `artifacts/phase2-r207s-final.xml`（86 passed）、`artifacts/phase2-r207s-asset.xml`（21 passed，含部分重复回归）。
- [ ] 7.2 PARTIAL：M08/M10/M02/M07，受保护独立审计身份/执行、完整第二引擎复算、已发布资产及下游凭证的失效传播、并发原子审计/晋级、盲测和跨域实机仍未验；独立运行时、R2-09 与真实数据/统计证据就绪后补验，最迟 M17-V。宿主函数不开放给普通 Agent，不以本地复算授予资格。

## 8. V3.2 R2-07F 期货本地复算

- [x] 8.1 P2-06.1 / AUD-001/002/004/005/006/008/010：独立宿主使用冻结期货合约、行情、配置与策略，临时审计库重跑期货双会计及完整试验族，核对原 M06 全部尝试、实际账本、快照及报告；不创建原研究库新尝试。拒绝缺/多试验、费用/保证金、证据字节篡改与配置缺失；期货 LAB 命名空间禁止 PASS。正确复算仍 INCONCLUSIVE，无 G6/R；`artifacts/phase2-r207f-final.xml` 71 passed，`artifacts/phase2-r207f-corrupt.xml` 2 passed。
- [ ] 8.2 PARTIAL：M08/M07/M02/M10，B12 真实历史合约与制度、保护域身份和隔离、真实期货多合约策略/统计、原子跨域发布及失效传播仍未验证；相关能力与 R2-09 就绪后补验，最迟 M17-V。当前重用冻结研究编排和双会计，不是受保护独立审计服务。

## 9. V3.2 R2-09 独立盲测安全域

- [x] 9.1 PASS_SLICE（LAB_OFFLINE 固定合成 worker 容器；2026-12-20，B13 解除）：P2-06.2 / G6。机制 `poc/security/blind_execution.py`（一次性盲台账/原子预留/受控结果解析）、`poc/security/blind_worker.py`（固定只读 worker 与研究探针）、`infrastructure/blind-worker/Dockerfile`、`scripts/r209_blind_domain_probe.py`、`tests/unit/test_r209_blind_domain.py`。实机 `python scripts/r209_blind_domain_probe.py` exit 0 / PASS（镜像 `aqs-poc-blind-worker:r209` = sha256:a43152ed362ebab06cd57c8baf665b11c430a28b9b22b53c6ba78ebf9d8ad3e1），证据 [evidence.json](../../../artifacts/r209-blind-domain/run-93d4gti7/evidence.json)：worker 只读盲库/受限挂载/资源与网络限制/受控输出 + 同镜像 research 六项隔离全真 + **容器内失败仅类别**（篡改输入→NOT_EVALUATED/DATA_REJECTED、无原始数据泄漏）+ 原子拒重复（换标签二次预留被拒、台账一条尝试）；无容器泄漏。8 项单测 1.90s exit 0（[JUnit](../../../artifacts/phase2-r209-unit.xml)），Ruff check 通过，OpenSpec 2.4.0 strict valid。修复 Docker 29.6.2 省略可写挂载 `ReadOnly=false` 的校验误报及失败前容器泄漏（均在探针脚本，不改生产 worker 语义）。**边界**：固定合成 worker 的 LAB 实机隔离，不是正式盲测/受保护部署，不等于 G6/AT05 通过；正式身份/谱系/审计否决不可绕过与生产隔离仍 NOT_RUN，由任务 2.1/2.2 在 M17-V 补验。

## 10. V3.3 独立复核

- [x] T24 共同错误与否决穿透 独立复算冻结股票试验并传播审计否决。仅 DEV 待主审。[复验收据](../../../artifacts/v33/T24/dev-261223-1020/result.json)

- [x] T24 F01–F04 专项复核通过（2026-12-23）。[首次返修阻塞](../../../artifacts/v33/W03/T24-T25-FIX1/BATCH.md)后获授权续修。队列重绑前后均不会执行已撤销任务，核对别名、关联库和逐事件证据。[专项收据](../../../artifacts/v33/T24/special-261223-1227/result.json)。

- [x] V3.3 T24 F01 保留共有审计否决与非盲限制两项拒绝原因。合成股票 DEV，待主审。[本地收据](../../../artifacts/v33/T24/fix1-261223-1454/result.json)

## 11. V3.3 期货合成复核与受控曝光

- [x] T38 逐笔复算候选与折次，核对多空、结算、保证金、费用和移仓。复用独立审计否决与单次曝光，受控 worker 只处理独立合成夹具。合成期货 DEV 范围，待主审。[本地验证](../../../artifacts/v33/T38/dev-261223-2344/result.json)

- [x] T38-FIX1 F01 计算前在同一事务中核实尝试与曝光的唯一完整写入。拒绝时整笔回滚，预留成功后故障仍占用窗口。合成 DEV，待主审。[本地收据](../../../artifacts/v33/T38/fix1-261224-0015/result.json)


## 12. V3.3 T29 本机隔离验证

- [x] T29 HOST 合成切片。核验实际研究进程、受限 V2 解释、独立挂载与回传、一次曝光、并发和计算后写回前中断。独审通过，待主审。[收据](../../../artifacts/v33/T29/host-261224-0923/result.json) · [复核](../../../artifacts/v33/T29/host-261224-0923/independent3/REVIEW.md)
- [x] T29-FIX1 F01。预留前核对 UTC 日期与申报半开区间。旧单列曝光继续阻断，合法相邻、重开、拒绝零写入及并发通过本机合成验证。[收据](../../../artifacts/v33/T29/fix1-261224-1004/result.json) · [独审](../../../artifacts/v33/T29/fix1-261224-1004/independent-host/REVIEW.md)
- [ ] 正式盲测、独立部署、保护身份及 G6 仍未验。历史曝光不重置。T29 无真实数据或资格授权。
