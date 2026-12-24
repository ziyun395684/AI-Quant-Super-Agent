# AI Quant Super Agent

面向 A 股及国内期货的自主量化研究平台。禁止真实资金交易。

本机离线试用请查看[多用户量化研究工作台](docs/T34-ACCOUNT-WORKSPACES.md)，包含首次创建超级管理员、独立账号、策略版本、模型配置与隔离验收说明。该入口不读取旧控制台数据。

## 当前排程：V3.3

唯一研发排程与任务状态入口：[MASTER_TODO_V3_3.md](MASTER_TODO_V3_3.md)。2026-12-20 采用；任务表 43 项初始 PENDING，下一项 **T01**（统一失败语义，恢复第二轮选题），尚未开始开发。一次只做一项，完成并留证据后停止等待指令。

`MASTER_TODO_V3_2.md` 仅保留历史状态、验收证据与追踪关系，不再排程；V2/V3/V3.1 及旧安装/导入文档在 `docs/archive/`。开源复用调研、方案与版本锁定保留在根目录与 `third_party/`。

## 新 AI 开发智能体从这里开始

1. [START_HERE.md](START_HERE.md) — 首次接管入口（无需历史聊天记录）。
2. [AGENTS.md](AGENTS.md) — 所有 AI 通用的开发行为与安全边界。
3. [MASTER_TODO_V3_3.md](MASTER_TODO_V3_3.md) — 唯一排程；读 §1–3、当前任务卡、相关契约与 §8。
4. [交接检查点](docs/DEVELOPER-HANDOFF.md) / [开发进度](DEVELOPMENT_PROGRESS.md) / [阻塞台账](BLOCKERS.md) / [验收标准](ACCEPTANCE_CRITERIA.md)。
5. [文档导航](docs/README.md) / [OpenSpec](openspec/) / [项目技能](.agents/skills/)。

## 项目边界

- **一期（个人使用）**：本地数据/PIT/因子策略、回测与样本外评估、实验登记与结果、研究报告/控制台；M04 任务状态机/讨论/群聊/唤醒/交接、M14 公共群聊、M12/M13 控制台；本地工具链与模型接入（默认预算 0）。
- **二期（企业级治理与正式验收，延后）**：受保护身份/凭证生命周期/MFA、正式独立审计部署、正式研究级资格、正式供应链/许可、正式数据授权、正式发布与 M17-V 总验收。
- 安全底线：不做实盘自动化交易、不开放真实订单/真实资金/对外生产 API、不自动产生真实费用、不伪造数据/结果、不提交凭证。详见 [AGENTS.md](AGENTS.md)。

## 当前状态

开发分支 `develop`，HEAD `c6e6142`（与远端同步）。V3.2 的 R1-00～09、R2-02～09 等 LAB 切片已有 PASS 证据；R2-09 完成固定合成 worker 容器实机隔离，正式盲测/G6 仍 `NOT_RUN`。V3.3 增量尚未核验，不改写历史通过记录。CI 当前非绿，见 [BLOCKERS.md](BLOCKERS.md) B14。

## 目录

| 路径 | 用途 |
|---|---|
| poc/ | Python 机制及业务切片 |
| frontend/ | React/TypeScript 前端 |
| tests/ | 单元及集成测试 |
| infrastructure/ | 本地基础设施 |
| adapters/、fixtures/、scripts/ | 适配器、夹具和工具 |
| tools/aqs_v33/ | V3.3 只读计划检查器与合成样例 |
| docs/ | PRD、SAD、决策、模块设计、PoC 报告与交接 |
| docs/archive/ | 已替代计划与历史安装/导入材料（保留证据，不用于排程） |
| openspec/ | 当前规范与变更 |
| openspec-bootstrap/ | 历史引导队列 |
| third_party/ | 开源复用锁定副本 |
| .agents/skills/ | 项目技能 |
| .github/ | CI 与历史辅助任务规划器 |

仓库根目录即工程根，不存在必须另建的 aqs-poc/ 子工程。

## 验证

按 `pyproject.toml`、`uv.lock` 与实际环境配置依赖。计划结构检查：`python tools/aqs_v33/check_plan.py`（只读，退出码 0 仅表示结构通过）。单元测试：`python -m pytest tests/unit -q`；前端在 `frontend/` 执行 `npm ci` 与 `npm run build`。CI 当前有已知失败，修复前不作为验收信号。默认付费预算 0；真实模型/数据需授权；独立控制和审计不可绕过。
