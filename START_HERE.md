# START HERE — AI Quant Super Agent 首次接管入口

适用于**任何 AI 开发智能体**，与具体模型、厂商或历史聊天记录无关。本文件只讲如何接管；任务优先级以 [MASTER_TODO_V3_3.md](MASTER_TODO_V3_3.md) 为唯一来源。

## 1　项目目标（不可自行改写）

用户定义研究范围、资源和风险边界后，系统自行发现值得研究的问题、提出可推翻的解释、构造并执行策略、检验并反驳、解释失败、迁移经验证的经验，再选下一题。允许一周没有合格资产。要能回答“尝试过什么、排除了什么、下一轮为什么值得花资源、相比固定规则或随机搜索多获得了什么”。V1 只涉及历史研究与回放，**禁止真实资金交易**。

## 2　确认工程位置（只读）

Git 根与代码根以实际为准；不要新建第二个工程。常见路径 `D:\quantity\ownerquanty\AI-Quant-Super-Agent\aqs-poc`。

```powershell
git status --short --branch
git rev-parse HEAD
git rev-parse --show-toplevel
Get-ChildItem -Name AGENTS.md, START_HERE.md, MASTER_TODO_V3_3.md, poc, scripts, tests\unit
```

保护未提交改动：禁止 `git reset`、`git clean`、强制覆盖、自动提交/推送。

## 3　按顺序读取

1. [AGENTS.md](AGENTS.md) — 行为与安全边界。
2. [MASTER_TODO_V3_3.md](MASTER_TODO_V3_3.md) §1–3、当前任务卡、卡片引用契约、§8。历史追踪查 §9。
3. [docs/DEVELOPER-HANDOFF.md](docs/DEVELOPER-HANDOFF.md) 顶部检查点 → [DEVELOPMENT_PROGRESS.md](DEVELOPMENT_PROGRESS.md) 顶部 → [BLOCKERS.md](BLOCKERS.md) → [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md)。
4. 项目技能 `.agents/skills/`（按任务加载）与相关 `openspec/changes/`。

历史材料：`MASTER_TODO_V3_2.md` 原位保留但**不再排程**；V2/V3/V3.1、旧安装/导入文档在 `docs/archive/`，只作历史证据，不能用来切换任务或宣告验收。`.github/aqs-queue.json` 是非权威历史 fixture。

## 4　当前进度与下一项（以实际核实为准）

- V3.3 于 2026-12-20 采用；W01 I 候选 T01–T11 已局部 DEV PASS，B11 已 RESOLVED；等待 C 对精确候选 SHA 独立复核，原 develop 不提前快进。下一 DEV 项 T13 待用户指令；T12 REAL 未授权。
- T09（A 线）：五角色版本化契约，显式 MOCK / CallGate TEST_TRANSPORT，授权引用、一次修复计量及工件摘要；39 定向、71 路由、188 其它相关回归通过。证据 `artifacts/v33/T09/T09-20261221/result.json`；真实模型、硬超时、持久保护工件留 T12。
- T11（2026-12-21，B 线）：新增受限策略执行与版本化 `NEXT_CLOSE_V1` 股票日线撮合——策略只读特征价/可见时点，原始价在严格晚于可见时点的下一收盘成交；三基线同口径，事件/批量逐日核对。F3 金标准 10026/9966/10000/9993 分，次开/次收反例、成本参数与制度依据缺失拒绝/降级验证；12 定向、116 受影响回归、Ruff 与 OpenSpec strict 通过。证据 `artifacts/v33/T11/T11-20261221/result.json`。仅本地合成机制，真实制度/成本依据/盲测/OOS 与正式 AT04 未验。
- T10（2026-12-21，B 线）：从授权本地 CSV 与冻结日历构建可追溯研究池快照——保留市场前缀/原始代码/时区/成分资格/来源/修订与三层引用，按日与标的流式分片、稳定归并去重，坏源与冲突进入显式分母。33 标的、305 个合成交易日、同日修订/重复/停牌/退市/未来加入/坏源/对照冲突验证；2 定向、148 受影响回归、Ruff 与 OpenSpec strict 通过。峰值内存、分片摘要与排除清单见 `artifacts/v33/T10/T10-20261221/result.json`。真实数据/正式授权、盲测与 OOS 隔离未扩大，T11 为本地合成机制后续。
- T08：同库原子预算、一次发送许可、UNKNOWN 保留与重启不重发、旧真实出口关闭。15 定向、87 预算/控制（含定向）、182 出口回归通过；真实模型、MySQL 及实机故障验收仍未开展。证据 `artifacts/v33/T08/T08-20261221/result.json`。
- T07：版本化 MissionSpec 与兼容 CLI、只读计划、实际预置 LAB V2 运行及控制，132 定向 / 19 旧 CLI 回归通过；未接线模式和真实路径关闭，T17 一键运行待后续。证据 `artifacts/v33/T07/T07-20261221/result.json`。
- T06（2026-12-21）：严格历史许可及全部匹配、浅历史拒绝、运行时合成夹具，完整可达历史扫描 exit 0，48 项扫描/配置回归和 136 项夹具回归通过。证据 `artifacts/v33/T06/T06-20261221/result.json`。
- 2026-12-21 基线 535e8c1 的 T01–T05 专项复核已完成：T01/T03/T04/T05 重新 PASS，228 项受影响回归、另16项会计通过，T02 未受影响；原验收证据保留，最新证据见 V3.3 表与交接顶部。
- T05（2026-12-21）已 PASS：增强双轮实际交易与评价、首轮反馈反事实、证据索引、跨轮隔离与停止护栏；7 项定向、91 项受影响回归。证据 `artifacts/v33/T05/T05-20261221-1447/result.json`。
- T04（2026-12-21）已 PASS：分离机会占用、实际假设、策略与实验身份；真实双进程竞争、跨 Mission 去重、独立方法及旧档只读映射通过。证据 `artifacts/v33/T04/T04-20261221-1428/result.json`。
- T03（2026-12-21）已 PASS：统一滚动的不可变 `FoldPlan`（V2 6 日拟合、1 日隔离、5 日独立验证、步长 5、2 日信号、次收盘成交），回测/评价/归档/审计同版重算；F2/F3 样例、交易受阻/未平仓、追加未来行情不回写历史信号、V1 旧版复现均验证。证据 `artifacts/v33/T03/T03-20261221-1220/result.json`。
- T01（2026-12-21）已 PASS：统一失败语义（`FeedbackV2`）、恢复增强评价的第二轮选题；旧三日夹具标记 `LEGACY_FIXTURE` 仅作历史对照。证据 `artifacts/v33/T01/T01-20261221-1035/result.json`。
- T02（2026-12-21）已 PASS（CI 复核确认）：统一清单 `requirements-test.txt` 由 CI 与本地共用，独立干净 Python 3.11 环境全套 1520 passed；B14 已 RESOLVED。CI 通过与否不是业务验收信号。
- V3.2 已有 LAB 通过证据（R1-00～09、R2-02～09 等），R2-09 完成固定合成 worker 容器实机隔离；正式盲测、G6/AT05 仍 `NOT_RUN`。V3.3 增量尚未核验，不改写历史通过记录。

## 5　计划检查器（只读，不产生授权）

```powershell
$env:PYTHONUTF8 = "1"
python .\tools\aqs_v33\check_plan.py
python .\tools\aqs_v33\check_plan.py --task T01
```

退出码 0 仅表示所选检查通过，2 表示校验失败或参数错误。`--include HOST REAL`、`--receipts`、`QUAL` 仅预览/检查，不构成外部调用、盲测、付费或准入授权。`tools/aqs_v33/reference_cases.json` 是 §5 F1–F3 的人工可核示例，严禁把期望值当运行结果、授权或可部署配置。

## 6　执行与交接约束

- 一次只推进一项；先写失败测试（红），再做最小实现（绿），跑新增正反例与受影响回归，不重跑无变化的历史通过测试。
- 默认 LAB_OFFLINE、合成夹具、零费用；不调用真实付费模型、不上传数据、不开实盘、不碰正式盲窗、不自动提交推送。
- 先留证据（命令、退出码、JUnit/证据路径、未覆盖范围），再更新进度与任务状态；交付实际差异、可重放命令、下一任务 ID 后停止。
- 不能靠改阈值、改测试期望、写文档或硬编码把失败变成通过。文档或测试数量不计业务完成。
- 后续“继续开发”取任务表中下一条就绪任务；单次开发一项约束的是 AI 开发节奏，用户启用后的研究系统可在授权范围内连续运行。

## 7　业务模型名称说明

代码中真实存在的模型供应商配置、模型路由、角色模型审计与技术调研（如 `deepseek` provider 预设）属于业务内容，保持原样；本文件与 `AGENTS.md` 中的“AI 开发智能体”仅指开发者角色，不指系统中被研究的模型。
