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

- [x] 4.4 本地研究复盘报告与命令行入口（2026-12-15，一期）：`poc/research/synthetic_experiment_register.py` 增加只读 `protocol()` 查询；新增 `poc/research/local_research_report.py`（`render_local_research_report`）只读取冻结协议、尝试终态与摘要校验后的结果证据，输出确定性 Markdown 复盘报告（冻结引用、尝试列表、完成尝试的配置/节点数/期间/手续费/总收益率/最大回撤/期末现金持仓权益与交易事件；失败尝试记录原因与诊断摘要，未结束尝试不补指标，不支持或损坏的证据拒绝生成）。新增 `scripts/run_local_research.py` 从本地腾讯日线 CSV 运行登记实验并写出报告（默认 `artifacts/reports/<protocol_id>.md`）。测试 `tests/unit/test_local_research_report.py` 5 项；本地全量 `pytest tests/unit`（p311）719 passed。边界：本地个人使用复盘报告，合成夹具/本地 CSV，不构成真实资格、完整稳健性/压力测试或 M15-V。

- [x] 4.5 本地多协议实验横向对比（2026-12-15，一期）：`poc/research/local_research_report.py` 新增 `render_local_research_comparison` 只汇总实验登记库中指定冻结协议的终态尝试，完成尝试按总收益率降序输出指标与证据摘要，失败/取消/未结束尝试单独列出且不补指标，非法协议列表或未知协议拒绝；`scripts/run_local_research.py` 新增 `--compare`（可不传 `--csv`，错误退出码 2）。测试 `tests/unit/test_local_research_comparison.py` 4 项；本地全量 `pytest tests/unit`（p311）748 passed。边界：本地个人使用横向对比，合成夹具/本地 CSV，不构成真实多项目对比、正式资格或 M15-V。

- [x] 4.6 本地失败研究归档报告（2026-12-15，一期）：`poc/research/synthetic_experiment_register.py` 增加只读 `protocol_ids()`；`poc/research/local_research_report.py` 新增 `render_local_failure_archive_report` 只归档失败/取消尝试及其登记诊断（诊断摘要、UTF-8 文本或二进制标注），完成/未结束不进入归档，非法协议列表/未知协议拒绝；`scripts/run_local_research.py --failures` 支持全部协议或指定协议。测试 `tests/unit/test_local_failure_archive.py` 4 项；本地全量 `pytest tests/unit`（p311）752 passed。边界：本地合成夹具/本地登记库，不构成真实研究归档或 M15-V。

- [x] 4.7 本地研究结果自动分析（2026-12-15，一期，RES-011）：新增 `poc/research/local_result_analysis.py`（`analyze_local_results`/`result_analysis_digest`/`render_local_result_analysis_markdown`）——只读取冻结协议与摘要校验后的结果证据，先校验权益点算术、成交合计、费用合计、总收益率与最大回撤自洽，再按生效评价配置的 TBD-006 占位门槛确定性判定 `PASS_PROVISIONAL`/`FAIL_PROVISIONAL`，并基于已记录点做算术归因（总收益率、最大回撤、手续费拖累、费用前账面权益变动、期末权益、买卖事件/平仓笔数、持仓节点占比），失败/取消/未结束尝试不补写指标；`scripts/run_local_research.py --analysis` 追加报告节、`--analyze` 只读生成独立分析报告；`scripts/run_local_runbook.py` 主链接入 `--analysis` 并新增第 4 步 `result-analysis` 生成 `analysis.md`，`docs/LOCAL-RESEARCH-RUNBOOK.md` 同步。测试 `tests/unit/test_local_result_analysis.py` 9 项、runbook 测试更新；边界：本地合成夹具/本地登记库 + 占位门槛，不调用模型，不构成正式评价、研究级资格或 M15-V。

- [x] 4.8 本地策略研究档案交付文档切片（2026-12-15，一期，DEL-001/DEL-002/DEL-003/DEL-009）：新增 `poc/research/local_strategy_dossier.py`——从本地策略注册中心读取一个不可变版本并校验规范代码与摘要一致，`extract_strategy_parameters` 只用 `ast.literal_eval` 读取 `PARAMETERS` 字面映射（不执行代码，缺省/重复/非字面量/空/非字符串键/非 JSON 兼容值拒绝），`detect_strategy_interfaces` 检查 `generate_signal`/`manage_position`/`check_risk` 顶层函数定义，`build_local_strategy_dossier` 汇总代码摘要、父版本、备注、参数、精确源代码、前序版本数与研究迭代数，`strategy_dossier_digest` 输出确定性摘要，`render_local_strategy_dossier_markdown` 生成含边界声明与四节的 Markdown：策略说明书（由参数确定性重述逻辑概要）、参数及运行配置（参数表与固定收盘夹具运行口径）、完整策略源代码（原样代码块，按源码反引号长度自动加长代码围栏）、风险及适用条件说明书（费用敏感性、回撤约束、参数变更、适用与停用条件，随已声明参数确定性变化）；新增 `scripts/run_local_strategy_dossier.py`（`--database`/`--strategy-id`/`--version`/可选 `--output`，错误退出码 2）。测试 `tests/unit/test_local_strategy_dossier.py` 25 项。边界：本地档案只重述已登记版本与静态参数，不运行策略、不补充回测结果，不构成正式交付档案，DEL-001/002/003/009 正式验收与独立审核留二期。

- [x] 4.9 本地研究假设模板候选生成切片（2026-12-15，一期，RES-001 本地合成替代切片）：新增 `poc/research/local_hypothesis_templates.py`——`generate_hypothesis_candidate` 从本地单标的日线 CSV 与声明参数确定性填充三种模板（`momentum` 动量延续、`reversion` 回撤反弹、`range_breakout` 区间突破），校验路径/模板/回看 1..250 日/预测 1..250 日/阈值 1..100000 tick、CSV 单标的且至少满足回看所需日线数，输出 `CAND-<12位>` 候选编号（区别于人工登记的 `HYP-`）、中文假设陈述、参数、源文件 SHA-256、日线数及起止交易日；`candidate_evidence`/`candidate_digest` 输出 `aqs-local-hypothesis-candidate-v1` 规范 JSON 与摘要；`render_hypothesis_markdown` 输出含非 AI、非预注册、非人工确认边界声明的 Markdown；新增 `scripts/run_local_hypothesis.py`（`--csv`/`--template`/`--lookback-days`/`--horizon-days`/`--threshold-ticks`/可选 `--output`，错误退出码 2）。测试 `tests/unit/test_local_hypothesis_templates.py` 8 项。边界：纯本地模板填充，不调用 AI/模型、不根据收益验证假设，不构成 RES-001 正式 AI 自主生成验收，候选须人工确认后另行登记。

- [x] 4.10 本地复现说明切片（2026-12-15，一期，DEL-010）：新增 `poc/research/local_reproducibility_note.py`——`build_reproducibility_note` 对调用方提供的本地数据文件与依赖文件计算 SHA-256 与字节数（要求至少一个数据文件、项为 `Path`、可读、同类及跨类文件名不重复），并记录 Python 版本/操作系统/架构（缺省取当前运行环境，可显式覆盖，拒绝非字符串/空/控制字符/超长）；`note_evidence`/`note_digest` 输出 `aqs-local-reproducibility-note-v1` 规范 JSON 与摘要；`render_reproducibility_markdown` 输出含数据表、依赖表、运行环境、复现约定与本地边界声明的 Markdown；新增 `scripts/run_local_reproducibility.py`（可重复 `--data`/`--dependency`，可选 `--output`，错误退出码 2）。测试 `tests/unit/test_local_reproducibility_note.py` 6 项。边界：仅本地文件指纹与环境记录，不安装依赖、不核验授权/许可，不构成正式交付档案或 DEL-010 正式验收。
- [x] 4.11 本地研究假设的角色模型辅助生成与确定性回退（2026-12-16，一期，RES-001 模型辅助切片）：新增 `poc/research/llm_hypothesis.py`——`build_hypothesis_messages` 以 A02 Research Agent 角色提示词与模板元数据要求模型仅输出 `{"statement": "..."}`；`parse_llm_statement` 严格校验仅含 `statement` 键的 JSON（允许单个 ```json 代码块，长度 10–600，单行，禁止控制字符）；`generate_hypothesis_with_model` 在模板候选基础上调用角色模型，成功时生成含角色/提供方/模型/提示词摘要/响应摘要/延迟的 `HypothesisGeneration` 与新的 `CAND-` 候选编号，模型输出非法或调用失败时确定性回退到原模板候选并记录 `invalid_output:`/`call_failed:` 原因（`fallback=False` 时改为拒绝），角色未配置、停用或输入非法直接拒绝而不回退；`generation_evidence`/`generation_digest` 输出 `aqs-local-hypothesis-generation-v1` 规范证据；`render_generation_markdown` 输出含来源、回退原因与“模型输出不构成验证/预注册/人工确认”边界声明的 Markdown；`scripts/run_local_hypothesis.py` 新增 `--engine template|llm`、`--model-config-database`、`--model-secrets-dir`、`--agent-id`、`--actor`（默认仍为模板）。测试 `tests/unit/test_llm_hypothesis.py` 26 项。边界：本地配置模型只改写模板元数据陈述且强制 JSON schema 校验与确定性回退，不构成 AI 自主提出假设/自动验证或 RES-001 正式验收，候选仍须人工确认并登记 `HYP-`。
