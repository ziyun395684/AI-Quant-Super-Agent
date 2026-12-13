# AI Quant Super Agent

面向 A 股及国内期货的自主量化研究平台。V1 聚焦授权历史数据、研究、双回测、独立审计、历史回放和研究级资产；禁止真实资金交易。

## 当前状态（2026-12-13）

开发分支 **develop**。M00/M01 限定 PoC 验收通过，M02–M16 仍有缺口，M17-V 未通过。最后业务代码 `a80fb5c` 的 [CI](https://github.com/ziyun395684/AI-Quant-Super-Agent/actions/runs/49099064585) 为 525 单元通过、前端生产构建通过；不等于正式系统验收。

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
