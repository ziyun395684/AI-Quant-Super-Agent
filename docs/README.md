# 文档导航

## 当前权威入口

- [首次接管](../START_HERE.md)：任何 AI 开发智能体的统一入口（仓库根）。
- [开发行为规范](../AGENTS.md)、[项目介绍](../README.md)、[交接检查点](DEVELOPER-HANDOFF.md)。
- [MASTER_TODO_V3_3.md](../MASTER_TODO_V3_3.md)：**唯一研发排程与任务状态入口**；V3.2 及更早版本不排程。
- [决策 D01–D10](DECISIONS.md)：产品与安全决策；与 V3.3 冲突的执行口令以 V3.3 为准。
- [PRD](PRD.md)、[SAD](SAD.md)、[开发政策](DEVELOPMENT_POLICY.md)、[原始编号索引](PRD-REQUIREMENT-TRACE-INDEX.md)（196 个唯一原始编号，含 16 项 TBD，仅为初步映射）。
- [原始规格缺失与恢复清单](SPECIFICATION-GAPS.md)、[模块详细规格](modules/README.md)（本地来源副本清单及 SHA-256；不等于验收通过）。
- [验收基线](../ACCEPTANCE_CRITERIA.md)、[原始验收](ACCEPTANCE.md)、[PoC 计划](POC_PLAN.md)、[OpenSpec](../openspec/)。
- [实际进度](../DEVELOPMENT_PROGRESS.md)、[阻塞台账](../BLOCKERS.md)、[技术决策](../TECHNICAL_DECISIONS.md)。
- [本地仓库整合与分支布局](REPOSITORY-LAYOUT.md)：`develop` 为唯一开发线。
- [原型](../prototypes/README.md)、[DATA-SOURCES.md](DATA-SOURCES.md)（本地可用日线数据位置、格式与边界）。

## 历史证据与辅助资料

- [V3.2 历史状态](../MASTER_TODO_V3_2.md)：保留任务状态、验收证据和追踪关系，不用于排程。
- [PoC 报告](poc-reports/)、[ADR](adr/)、[基线快照](BASELINE_SNAPSHOT.md)、[仓库初始化](REPOSITORY_BOOTSTRAP.md)。
- [B2.1 集成](B2.1-INTEGRATION-REPORT.md)、[技能目录](B2.1-SKILLS-CATALOG.md)、[技能评估](B2.1-SKILLS-EVAL.md)、[自主开发控制器说明](AUTONOMOUS-DEVELOPMENT-CONTROLLER.md)（历史辅助队列，非权威验收记录）。
- [OpenSpec 历史工件可移植性核查](OPENSPEC-EVIDENCE-PORTABILITY.md)：只读路径盘点；不将缺失工件等同任务失败或通过。
- 归档区 [docs/archive/](archive/)：V2/V3/V3.1 历史计划、B1 开发计划、B2.1/B2.2 安装说明、[导入报告](archive/SOURCE-IMPORT-REPORT.md)、[迁移占位 README](archive/PROJECT_README.md)、旧 [AGENTS 全文](archive/AGENTS-legacy-V2-V3_2.md)、历史 README 与 OSS 复用压缩包。保留原始证据与时间，不将旧状态当作当前状态。

历史报告保留原始证据和时间；模块规格仍需逐项核验适用版本和实现状态。当前任务由 V3.3、DECISIONS、PRD、对应 OpenSpec、实际代码及验证结果共同确定。
