# 文档导航

## 当前权威入口
- [交接](DEVELOPER-HANDOFF.md)、[AGENTS](../AGENTS.md)、[V3.2 调度表](../MASTER_TODO_V3_2.md#43-可执行切片表唯一当前调度与状态入口)
- [决策 D01–D10](DECISIONS.md)：覆盖旧版本冲突。
- [PRD](PRD.md)、[SAD](SAD.md)、[开发计划](DEVELOPMENT_PLAN.md)、[开发政策](DEVELOPMENT_POLICY.md)
- [原始编号索引](PRD-REQUIREMENT-TRACE-INDEX.md)：196 个唯一原始编号（含16项TBD）的初步映射，不是完整验收。
- [原始规格缺失与恢复清单](SPECIFICATION-GAPS.md)：区分已从本地来源恢复的模块文件和仍缺失的材料，不补造规格。
- [模块详细规格](modules/README.md)：本地来源副本清单及 SHA-256；DECISIONS、PRD 优先，文件不等于验收通过。
- [验收基线](../ACCEPTANCE_CRITERIA.md)、[原始验收](ACCEPTANCE.md)、[PoC 计划](POC_PLAN.md)、[OpenSpec](../openspec/)
- [实际进度](../DEVELOPMENT_PROGRESS.md)、[阻塞](../BLOCKERS.md)、[技术决策](../TECHNICAL_DECISIONS.md)
- [本地仓库整合与分支布局](REPOSITORY-LAYOUT.md)：`develop` 为唯一开发线，历史线保留在 `archive/*` 与 bundle 备份。
- [原型](../prototypes/README.md)

## 历史证据与辅助资料
- [PoC 报告](poc-reports/)、[ADR](adr/)、[导入报告](../SOURCE-IMPORT-REPORT.md)、[基线快照](BASELINE_SNAPSHOT.md)
- [仓库初始化](REPOSITORY_BOOTSTRAP.md)、[B2.1 集成](B2.1-INTEGRATION-REPORT.md)、[技能目录](B2.1-SKILLS-CATALOG.md)、[技能评估](B2.1-SKILLS-EVAL.md)
- [自动规划器说明](AUTONOMOUS-DEVELOPMENT-CONTROLLER.md)：辅助队列不是权威验收记录。
- [历史 README](archive/INITIAL-README.md)、[历史 B2 README](archive/B2-PROJECT-README.md)

历史报告保留原始证据和时间，不将旧状态当作当前状态。模块规格已从本地来源恢复并记录哈希；仍需逐项核验适用版本和实现状态。当前任务以 DECISIONS、PRD、MASTER_TODO、对应 OpenSpec、实际代码及验证结果共同确定。

- [OpenSpec 历史工件可移植性核查](OPENSPEC-EVIDENCE-PORTABILITY.md)：只读路径盘点；不将缺失工件等同任务失败或通过。
- [DATA-SOURCES.md](DATA-SOURCES.md)：本地可用日线数据的位置、格式、读取限制与使用边界（2026-12-14 用户告知）。

