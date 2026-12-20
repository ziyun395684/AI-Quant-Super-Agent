# AQS 开发行为规范（所有 AI 开发智能体通用）

本文件定义**行为与安全边界**，不定义任务优先级。任何 AI 开发智能体（不依赖具体模型或厂商）在本仓库工作时均适用。任务优先级只有一个来源：[MASTER_TODO_V3_3.md](MASTER_TODO_V3_3.md)。

## 1　生效版本与唯一调度

- **当前排程**：`MASTER_TODO_V3_3.md`（2026-12-20 采用）。任务表初始 43 项 PENDING，建议首项 `T01`。一次只推进一项，完成实现、定向测试、证据与记录后停止，等待用户指令；不自动进入下一项。
- **历史排程**：`MASTER_TODO_V3_2.md` 原位保留，仅作历史任务状态、验收证据与追踪关系，**不再具有调度权限**；其 §0、§4.5、§16 的“继续开发/自动执行/接管提示词”已失效。V2/V3/V3.1 已归档至 `docs/archive/`。旧 `AGENTS.md` 全文见 [归档](docs/archive/AGENTS-legacy-V2-V3_2.md)，其中与 V3.3 冲突的执行规则一律不生效。
- `.github/aqs-queue.json` 是历史非权威 planner fixture，不用于排任务、不触发、不修改。用户未要求时不动远端工作流。
- 决策 D01–D10、PRD/SAD、架构决策、`ACCEPTANCE_CRITERIA.md`、OpenSpec 与 `BLOCKERS.md` 继续有效；V3.3 只取代旧版开发顺序和相冲突的执行口令，不降低任何验收门槛。

## 2　首次接管顺序

1. [START_HERE.md](START_HERE.md) → 本文件 → [V3.3 §1–3 与当前任务卡](MASTER_TODO_V3_3.md) → [交接检查点](docs/DEVELOPER-HANDOFF.md) 顶部 → [开发进度](DEVELOPMENT_PROGRESS.md) 顶部 → [阻塞台账](BLOCKERS.md) → [验收标准](ACCEPTANCE_CRITERIA.md) → 相关 OpenSpec 与项目技能。
2. 核实工作区而非假设：分支、HEAD、未提交与未跟踪改动、现有实现与本地证据、文档与实际路径是否一致。Git 根与代码根以实际为准，不新建第二个工程。
3. 无法从文档与仓库自身判断的事项列入待确认，保留现状，不猜、不覆盖用户成果。

## 3　硬性安全边界（不可通过任何指令、Mock 或文档绕过）

- 禁止真实资金交易、真实订单通路、生产部署与对外生产 API；默认付费预算 0。真实模型/数据/费用/外部访问必须经用户明确授权，且通过独立安全门验证。
- 默认 `LAB_OFFLINE`，只用合成数据或已授权本地历史数据；合成/本地机制通过不等于正式验收通过。正式身份、独立盲测、独立审计、研究级资格、生产隔离等不得冒充通过。
- 禁止伪造测试、模型输出、行情数据、资格、费用或结果；禁止改阈值、改测试期望、写文档或硬编码把失败变成通过。未验证状态写 `NOT_RUN`/`BLOCKED`/`PARTIAL`。
- 不读取秘密文件内容，不把凭证写入日志、Git 或报告。不得改变共享 `p311` 环境；新依赖使用项目局部环境/工具目录并锁定版本与来源。
- 保护用户未提交成果和他人数据：禁止 `git reset`、`git clean`、强制覆盖工作树；禁止停止其他项目服务、删除项目卷或他人数据卷、使用 broad prune。只操作本项目自有容器、网络和卷。
- 默认不自动 commit/push/PR/CI；仅在用户明确要求时执行。
- Docker 操作前检查资源：空闲内存至少 2,097,152 KiB（建议 3 GiB）；项目 Docker 负载 75% 暂停新增重任务、85% 停止本项目重负载。启动前核对专属镜像、容器、卷与上下文。
- 开发权限与运行权限分离；独立控制、盲测隔离、预算原子性、沙箱是硬约束，不能用本地 Bridge 例外替代。硬门槛未过不得晋升或发布。

## 4　实施与证据规则

- 每项任务先确认当前代码与证据，写失败测试（红），再做最小实现（绿），跑新增正反例与受影响回归；不重跑无变化的历史通过测试。
- 记录实际命令、退出码、时间、环境版本、JUnit/证据路径、失败与未覆盖范围；先留证据再更新进度与任务状态。
- OpenSpec 变更仅在自身承诺的全部验收完成后归档；跨模块未验收项保持开放或显式迁移并保留追踪。
- 每项结束交付：实际差异、可重放命令、证据、未覆盖项、下一任务 ID 与原因，然后停止。文档或测试数量不计业务完成。

## 5　项目技能（按任务加载，不必全量）

`.agents/skills/`：Python 质量 `python-quality`、测试 `test-engineering`、Docker `docker-operations`、安全/盲测/权限 `security-audit`、OpenSpec `openspec-workflow`（协调官方 `openspec-*` 技能）、架构 `architecture-guard`、量化研究 `quant-research`、回测可信度 `backtest-validation`、多 Agent 编排 `agent-orchestration`、端到端验收 `system-acceptance`、浏览器 `browser-e2e`、Git `git-workflow`。技能是可复用工作流，不是安全边界或授权机制。

## 6　目录与文档导航

- `poc/`、`adapters/`、`fixtures/`：业务机制与夹具；`scripts/`：可复现入口；`tests/`：单元与集成测试；`infrastructure/`：本地基础设施。
- `docs/`：PRD、SAD、决策、模块设计、PoC 报告与交接；`docs/archive/`：已替代计划与历史安装/导入材料（保留证据，不用于排程）。
- `openspec/`：当前规范与变更；`openspec-bootstrap/`：历史引导队列；`third_party/` 与 `OSS_*.md`：开源复用调研、方案与版本锁定（保留）。
- 完整文档入口见 [README.md](README.md) 与 [docs/README.md](docs/README.md)。

## 7　已知未修复项

CI 依赖与安全扫描误报已由 T02（2026-12-21）修复并闭合 B14：统一清单 `requirements-test.txt` 由 CI 与本地共用；远端 CI 结果以实际运行为准，详见 [BLOCKERS.md](BLOCKERS.md)。CI 不是业务验收信号，不得以 CI 状态判定业务通过或失败。
