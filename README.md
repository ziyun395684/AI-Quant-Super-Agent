# AI Quant Super Agent

面向 A 股及国内期货的自主量化研究平台。禁止真实资金交易。

## 一期 / 二期范围（2026-12-14 用户决定）

- **一期（当前，个人使用）**：个人可用的量化研究系统，并支持开发与多 Agent 交流协作。重点：本地数据/PIT/因子策略、回测与样本外评估、实验登记与结果、研究报告/控制台；M04 任务状态机/讨论/群聊/唤醒/交接、M14 公共群聊、M12/M13 控制台；本地工具链与模型接入（默认预算 0）。
- **二期（企业级治理与正式验收）**：受保护身份/凭证生命周期/MFA、正式独立审计部署、正式研究级资格、正式供应链/许可、正式数据授权、正式发布与 M17-V 总验收等统一延后，不阻塞一期。
- 一期保留安全底线：不做实盘自动化交易、不开放真实订单/真实资金/对外生产 API、不自动产生真实费用、不伪造数据/结果。详见 `AGENTS.md`、`MASTER_TODO_V2.md`、`docs/DEVELOPER-HANDOFF.md`。

## 当前状态（2026-12-14 更新）

开发分支 **develop**。M00/M01 限定 PoC 验收通过；本地合成与个人数据研究链路已有多个切片（详见 `DEVELOPMENT_PROGRESS.md`）。本仓库当前默认纯本地开发（不自动 commit/push），正式系统验收属于二期。

## 接管入口

1. [开发交接](docs/DEVELOPER-HANDOFF.md)：当前检查点和下一批任务。
2. [开发规则](AGENTS.md)：自主开发、安全及批量提交。
3. [总任务](MASTER_TODO.md)：里程碑与依赖。
4. [文档导航](docs/README.md)：需求、架构、验收和历史证据。
5. [OpenSpec](openspec/)：具体实施与验收任务。

## 实际目录

| 路径 | 用途 |
|---|---|
| poc/ | Python 机制及业务切片 |
| frontend/ | React/TypeScript 前端 |
| tests/ | 单元及集成测试 |
| infrastructure/ | 本地基础设施 |
| adapters/、fixtures/、scripts/ | 适配器、夹具和工具 |
| docs/ | 产品、架构、报告与交接 |
| prototypes/ | 原始 HTML 视觉参考 |
| openspec/ | 规范与变更 |
| .agents/skills/ | 项目技能 |
| .github/ | CI 与辅助任务规划器 |

仓库根目录即工程根，不存在必须另建的 aqs-poc/ 子工程。历史文档中的父目录路径按当前实际结构解释。

## 开发验证

按 pyproject.toml、uv.lock 和实际环境配置安装依赖。现有 CI 使用 Python 3.11，运行 `python -m pytest tests/unit -q`；前端在 frontend/ 执行 `npm ci` 与 `npm run build`。本地 Compose 使用实际配置，先检查资源及权限。不得提交凭证、私有数据或数据库卷。

默认付费预算 0；真实模型/数据需授权；独立控制和审计不可绕过。按完整功能批次集中提交，不以 CI 通过替代正式验收。
