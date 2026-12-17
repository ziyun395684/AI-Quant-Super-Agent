## 1. G-A 本地合成台账

- [x] 1.1 冻结合成预注册和实际 M05 快照引用；验证不存在、损坏、未来、时间倒置以及改写拒绝。
- [x] 1.2 追加式尝试/终态、同 ID 精确重投、并发异载荷及重开保留失败。6 项专项通过，证据见 `docs/poc-reports/M06-SYNTHETIC-REGISTER-REPORT.md`。
- [x] 1.3 合成接线 M05→M06→M07：固定逐时点参数与快照预登记，唯一尝试认领，完成时原子写结果及终态，PIT 失败和中断留痕。四项新增实测及关联回归共 17 项通过，见 `artifacts/m06-m07-close-experiment/final.xml` 和 `DEVELOPMENT_PROGRESS.md`。正式接线见 2.1/2.2。

## 2. 未完成验收（截止 M17-V）

- [ ] 2.1 AT02、PRD RES-004/009/010/012、BT-013、LAB-034/035：NOT_RUN 正式预注册和实验。责任 M06+M04/M05/M07：在受保护身份、策略/参数/协议工件、数据授权、业务调度及双回测落库接线后，验证所有实际试验在执行前登记、实际终态及失败归档、冻结工件复现和逐步 PIT；本合成台账不替代真实覆盖。
- [ ] 2.2 AT12 / POC-11～14/16：NOT_RUN；责任 M06+M02/M07。仅在固定工作位、隔离与独立控制授权通过后，补验实际受控执行、泄漏/紧停/外发和完整结果；候选组件另行核验。

## 3. 跨会话检查点（2026-12-13）
- [x] 3.1 M07 对账失败字段诊断与失败终态同事务持久化，独立于成功结果；重开读取校验摘要，成功无诊断，注入写失败回滚。代码及测试提交 `c9274a8`，CI 49093228493 PASS。下一步核验 CI、诊断不可变性与旧库兼容；正式 AT02/AT12 仍开放。

- [x] 3.2 失败诊断精确重投、冲突拒绝、旧库迁移不补写历史诊断、摘要篡改拒绝；CI 49093409597 PASS。

- [x] 3.3 本地日线登记实验：`poc/research/local_daily_experiment.py` 的 `run_registered_local_experiment` 冻结区间快照、登记协议、运行固定收盘夹具并把结果摘要写回登记库；重复请求幂等、参数冲突拒绝。测试 `tests/unit/test_m06_local_daily_experiment.py` 4 项（含 `D:\操盘\_bt\data\600000.csv` 2025 年一季度区间冒烟）。边界：合成夹具实验，不构成真实研究资格判定。

- [x] 3.4 登记证据接入 M10 准入：`poc/research/registered_experiment_evidence.py` 的 `experiment_artifact`/`gate_evidence_from_attempt` 只接受已完成且有证据摘要的尝试，并校验观察时点不早于完成时点；测试 `tests/unit/test_m06_m10_registered_evidence.py` 5 项（含本地日线登记实验证据参与独立 R 前置摘要绑定）。

- [x] 3.5 本地失败研究归档报告（2026-12-15，一期，RES-012 本地切片）：复用 `poc/research/local_research_report.py` 的 `render_local_failure_archive_report` 与 `scripts/run_local_research.py --failures`，测试 `tests/unit/test_local_failure_archive.py` 4 项；真实研究归档与正式验收保持开放。

- [x] 3.6 本地研究课题与假设登记及重复性检查（2026-12-15，一期，RES-002/RES-003 本地切片）：新增 `poc/research/local_research_topic.py`（`LocalResearchTopicStore`、`register_human_topic`、`check_topic_duplicates`、`render_research_topics_markdown`/`render_duplicate_check`）——人工指定课题/假设经空白折叠、大小写/全半角/标点规范化后以确定性 `HYP-` ID 幂等写入本地 SQLite 登记库；同一标的与周期内相同规范化假设判定重复并拒绝重复登记（`DuplicateResearchHypothesis`），同课题不同假设作为相关课题允许并单列；非法字段、无时区时间与同 ID 内容冲突拒绝；`scripts/run_local_topic.py` 提供登记/`--check-only`/`--list` 及可选 `--plan-database` 联用 `create_local_research_plan` 创建或复用该课题七步计划（AT-002 本地链路）。测试 `tests/unit/test_local_research_topic.py` 23 项；边界：本地人工课题登记与规则化重复检查，不调用模型，不代表正式立项或研究级资格。
