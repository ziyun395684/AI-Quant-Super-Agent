# 归档区说明（2026-12-20 整理）

本目录保存**已被替代或仅作历史证据**的材料，按原始内容保留，不用于当前排程、验收或运行。

| 文件 | 原位置 | 说明 |
|---|---|---|
| `MASTER_TODO_V2.md` | 仓库根 | V2 开发管理基线；已被 V3.3 取代，历史证据保留 |
| `MASTER_TODO_V3.md` | 仓库根 | V3 研发计划；无引用依赖，归档 |
| `MASTER_TODO_V3_1.md` | 仓库根 | V3.1 研发计划；无引用依赖，归档 |
| `AGENTS-legacy-V2-V3_2.md` | 仓库根 `AGENTS.md` | 旧开发行为规则全文；与 V3.3 冲突的执行规则不生效 |
| `DEVELOPMENT-PLAN-B1.md` | `docs/DEVELOPMENT_PLAN.md` | B1 阶段开发计划（S0–S6）；历史 |
| `B2.1-INSTALL.md`、`B2.2-INSTALL.md` | 仓库根 | 历史发行/安装说明，非当前运行手册 |
| `SOURCE-IMPORT-REPORT.md` | 仓库根 | 历史源码导入报告 |
| `PROJECT_README.md` | 仓库根 | 迁移占位 README；正式入口为仓库根 `README.md` |
| `INITIAL-README.md`、`B2-PROJECT-README.md` | 原有 | 历史 README |

`AQS_OSS_REUSE_V3_2.zip` 仍留在仓库根：它含当前 git 历史中不存在的旧 V3.2 快照，须保留；且安全扫描按 git 索引路径读取文件，移动未提交的路径会造成 `FileNotFoundError`，因此在提交前保持原位。

归档文件内部的相对链接按**原位置**书写，未改写以保持快照原貌；这些链接可能不再可解析，不代表当前文档失效。当前权威入口见仓库根 [START_HERE.md](../../START_HERE.md)、[README.md](../../README.md) 与 [docs/README.md](../README.md)。
