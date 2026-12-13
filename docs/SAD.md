# SAD 统一基线 B1（继承 V1.2）
全新工程。权威决策见 DECISIONS。以下架构摘录中的 PostgreSQL/pgvector 为历史候选，不是固定依赖；所有实时模拟、正式资产运行仅未来范围。MySQL 优先验证，Milvus/Neo4j 为可重建投影，权威状态及关系留关系库，Redis非权威。独立盲测存储及执行身份隔离。旧工程复用要求取消。
```mermaid
flowchart TD
 U[人工及十大中心] --> API[FastAPI业务核心]
 API --> C[独立控制平面]
 API --> A[十Agent及研究协调器]
 A --> Q[持久化任务与Outbox]
 C --> Q
 Q --> W[隔离研究Worker]
 Q --> B[独立盲测执行域]
 W --> R[双回测与历史回放]
 R --> E[确定性评价]
 B --> E
 E --> G[独立研究级准入]
 Q --> DB[(权威关系库)]
 DB --> V[可重建向量及图谱]
 W --> D[Parquet及DuckDB]
```
## 架构细节（原始摘录，受上述规则约束）
# **第二章：系统总体架构**

## **2.1 最重要的架构选型**

我建议采用：

**模块化单体业务核心 + 独立安全控制平面 + 多Agent运行引擎 + 隔离执行Worker + 持久化事件总线。**

不建议初期直接采用几十个微服务组成的大型分布式系统。

我们的目标是让系统能够在个人电脑上低成本长期运行，同时保留未来扩展至多台计算节点的能力。

## **ARCHITECTURE STRATEGY**

架构选型对比

传统单体架构

开发简单，但安全隔离及长期扩展能力不足。

开发便利性

低成本部署

安全隔离

扩展能力

项目适配度

全面微服务架构

扩展能力强，但初期部署及维护成本过高。

开发便利性

低成本部署

安全隔离

扩展能力

项目适配度

模块化核心 + 独立执行服务

建议采用

兼顾本地部署、业务解耦、安全隔离及后续扩展。

开发便利性

低成本部署

安全隔离

扩展能力

项目适配度

定性架构选型示意，并非实测性能评分。

## **2.2 完整系统总体架构图**

以下架构图作为整个 AI Quant Super Agent 的总体技术蓝图。

## **AI QUANT SUPER AGENT**

SYSTEM ARCHITECTURE V1.0

**人工最高管理者**

管理 · 审批 · 指导 · 接管

LAYER 01 / 用户交互层

数字指挥大屏

统一公共群聊

策略研发工作台

专业策略评价

独立策略审计

实时模拟交易

策略资产管理

长期记忆进化

独立量化数据

模型算力资源

人工审批安全

全局动态流向

React + TypeScript / REST + WebSocket

LAYER 02 / 独立控制平面

身份权限

指令网关

人工审批

安全熔断

预算控制

操作审计

独立进程 · 确定性判断 · 不依赖Agent

LAYER 03 / 多Agent智能运行层

**A00 Super Agent 总指挥**自主规划及研发协调

A01 市场侦察

A02 策略研究

A03 数据研究

A04 策略开发

A05 回测研究

A06 策略审计

A07 风险管理

A08 模拟交易

A09 策略管理

Agent Runtime / Model Gateway / Tool Gateway

LAYER 04 / 自主研发及业务引擎

机会发现引擎

研究工作流

任务调度器

策略版本管理

实验管理引擎

策略评价引擎

风险管理引擎

资产管理引擎

知识进化引擎

**持久化事件总线 + 任务队列**

Event Bus / Task Queue / Checkpoint / Outbox

LAYER 05 / 隔离确定性执行层

数据采集Worker

策略代码沙箱

回测计算Worker

参数优化Worker

独立盲测执行器

实时模拟撮合器

知识复验Worker

能力升级测试器

LAYER 06 / 数据及持久化层

PostgreSQL

pgvector

Redis

Parquet

DuckDB

Git仓库

实验档案

知识图谱

审计日志

Bronze

Silver

Gold

**独立盲测数据安全域**

LAYER 07 / 外部资源及运行基础设施

多模型API

授权行情源

本地模型

CPU / GPU

WSL2 / Linux

Docker / 沙箱

本地SSD

备份介质

可选云资源

NO LIVE TRADING

整个架构不包含真实订单执行通路

逻辑分层总览。独立控制平面横向约束所有业务及执行层，并非仅通过图中上下层顺序进行控制。

## **2.3 系统四大核心平面**

从运行机制来看，整个系统可以进一步划分为四个平面。

| 平面         | 核心职责                     | 是否依赖LLM    |
| ------------ | ---------------------------- | -------------- |
| 智能决策平面 | 研究、规划、创新、协作       | 是             |
| 业务执行平面 | 任务、实验、回测、模拟交易   | 核心执行不依赖 |
| 数据知识平面 | 行情、实验、记忆、知识及证据 | 核心存储不依赖 |
| 独立控制平面 | 权限、预算、审计、熔断及审批 | 否             |

最重要的设计是：智能决策平面不能直接控制底层操作系统、数据库、密钥及真实外部资源。

# **第三章：多Agent运行架构**

## **3.1 十个Agent的运行组织**

十个Agent不等于十个需要持续运行的大模型进程。

每个Agent是一个拥有独立身份、职责、能力配置、工具权限、记忆空间和任务上下文的逻辑智能体。

系统通过任务事件按需唤醒对应Agent。

## **AGENT ORGANIZATION**

审计连接代表业务协作关系，不代表总指挥拥有修改审计结论的权限。

## **3.2 Agent内部标准架构**

所有Agent共享同一套运行框架，但拥有不同的能力配置。

## **STANDARD AGENT RUNTIME**

**任务输入 / 事件触发**

Agent运行实例

身份及角色配置

专业能力包

系统提示词

任务上下文

专属长期记忆

授权共享知识

模型路由策略

工具权限清单

**推理及专业决策模块**

**结构化输出及工具调用申请**

**权限、预算及安全检查**

**确定性执行服务**

**结果验证、状态保存及公共消息**

## **3.3 十个Agent职责与执行权限**

| Agent        | 核心职责                 | 主要授权工具           |
| ------------ | ------------------------ | ---------------------- |
| A00 总指挥   | 研究规划、协调及资源分配 | 项目、任务、资源申请   |
| A01 市场侦察 | 市场状态及机会发现       | 行情查询、市场扫描     |
| A02 策略研究 | 研究假设及实验设计       | 知识检索、研究协议     |
| A03 数据研究 | 数据准备及质量分析       | 数据查询、快照申请     |
| A04 策略开发 | 策略代码及工程测试       | 项目文件、隔离沙箱     |
| A05 回测研究 | 回测、优化及结果解释     | 回测、参数实验         |
| A06 策略审计 | 独立反证及研究诚信       | 独立审计申请、受控证据 |
| A07 风险管理 | 风险分析及保护建议       | 风险指标、压力测试     |
| A08 模拟交易 | 模拟验证及运行监控       | 模拟账户、模拟执行     |
| A09 策略管理 | 资产管理及知识沉淀       | 策略档案、知识申请     |

## **3.4 Agent运行状态**

每个Agent拥有独立运行状态。

| 状态             | 含义                 |
| ---------------- | -------------------- |
| IDLE             | 待命，无需调用模型   |
| QUEUED           | 等待任务资源         |
| PLANNING         | 进行任务规划         |
| REASONING        | 模型推理中           |
| WAITING_TOOL     | 等待工具执行结果     |
| WAITING_AGENT    | 等待其他Agent协作    |
| WAITING_APPROVAL | 等待人工审批         |
| CHECKPOINTING    | 保存执行状态         |
| PAUSED           | 已暂停               |
| BLOCKED          | 权限、预算或依赖受阻 |
| FAILED           | 本次执行失败         |
| RECOVERING       | 正在恢复             |

Agent不需要为了维持在线状态而持续调用大模型。

## **3.5 Agent运行框架选型**

建议采用 LangGraph 作为候选Agent工作流运行框架，配合自建业务状态机。

LangGraph 的持久化机制支持工作流检查点及中断恢复，适合作为Agent内部任务运行的基础能力。

Docs by LangChain+1



但是，正式策略准入、预算控制、审批、审计及紧急停止不能完全交给Agent框架管理。

| 管理对象            | 建议实现           |
| ------------------- | ------------------ |
| Agent内部推理工作流 | LangGraph候选      |
| 多Agent任务协调     | 自建协调器         |
| 全局项目生命周期    | 自建确定性状态机   |
| 任务队列及执行      | 独立任务调度器     |
| G1～G8验证          | 独立验证状态机     |
| 权限及审批          | 独立安全服务       |
| 长期知识            | 自建记忆及知识服务 |

即使未来更换Agent运行框架，整个系统的研究资产、任务状态及安全规则也不应该受到破坏。

# **第四章：自主研发引擎架构**

自主研发引擎是整个项目最重要的业务核心。

它决定系统能否在没有人工持续输入研究指令的情况下，主动开展有价值的量化研究。

## **4.1 自主研发闭环**

## **AUTONOMOUS RESEARCH ENGINE**

01

**市场扫描**识别市场状态及候选研究机会

A01

02

**机会评价及去重**检查研究价值、数据可行性及历史失败经验

A00 / A01

03

**自主立项**建立项目、预算、研究目标及任务计划

A00

04

**研究假设及预注册**确定证伪条件、实验范围及评价协议

A02

05

**数据准备**生成符合时点及质量要求的冻结快照

A03

06

**策略工程实现**生成策略代码、参数及自动化测试

A04

07

**实验及迭代**回测、参数研究、样本外及稳健性验证

A05

08

**独立审计**独立反证、研究诚信及盲测

A06

09

**实时模拟验证**前瞻性模拟成交及风险验证

A07 / A08

10

**正式策略准入**独立验证通过后登记正式资产

A06 / A09

11

**研究复盘**成功失败经验审核及知识沉淀

A09

审核后的知识反馈至下一轮自主研发

任意阶段失败 → 保存证据 → 复盘 → 归档或创建新版本

## **4.2 自主研发引擎内部模块**

| 模块                     | 职责                       |
| ------------------------ | -------------------------- |
| Opportunity Engine       | 市场机会发现及价值评估     |
| Research Planner         | 研究规划及任务分解         |
| Project Controller       | 项目生命周期               |
| Hypothesis Registry      | 研究假设及预注册           |
| Experiment Designer      | 实验设计及搜索范围         |
| Experiment Manager       | 实验执行及结果管理         |
| Research Decision Engine | 继续、暂停、调整或终止研究 |
| Gate Controller          | G1～G8验证状态             |
| Duplicate Detector       | 重复策略及重复实验检测     |
| Failure Analyzer         | 失败原因分析               |
| Knowledge Feedback       | 研究知识反馈               |
| Portfolio Research       | 多策略组合研究             |

## **4.3 总指挥自主决策循环**

总指挥不是简单按照固定策略模板不断回测，而是根据当前市场、研究进展及可用资源动态调整研究计划。

每次决策循环需要读取：

- 当前市场状态及候选机会。
- 正在运行的项目和任务。
- 已验证及失败的研究知识。
- 数据覆盖、质量及可用性。
- 剩余预算和硬件资源。
- 当前人工指令及安全状态。

随后输出结构化决策，例如创建项目、分配任务、调整优先级、暂停研究、申请资源或者结束研究。

决策必须经过独立规则检查后才能执行。

## **4.4 研究决策结构**

```
{
  "decision_type": "create_research_project",
  "decision_id": "DEC-000128",
  "actor_id": "A00",
  "opportunity_id": "OPP-001",
  "market": "financial_futures",
  "research_objective": "验证日内动量效应",
  "evidence_refs": ["KN-012", "DATA-003"],
  "estimated_cost_cny": 20,
  "max_experiments": 50,
  "stop_conditions": [
    "research_budget_exhausted",
    "hypothesis_falsified",
    "data_quality_failed"
  ],
  "requires_policy_validation": true
}
```

以上为接口结构示例，不代表实际研究项目或已经批准的预算。

## **4.5 防止AI无效研发**

自主研发引擎必须同时具备研究价值控制与资源控制。

| 机制         | 作用                         |
| ------------ | ---------------------------- |
| 机会去重     | 避免重复研究相同市场现象     |
| 策略家族识别 | 避免将轻微参数变化视为新策略 |
| 实验指纹     | 阻止无意义的重复回测         |
| 假设证伪     | 及时结束缺乏证据的研究       |
| 预注册协议   | 防止事后调整评价标准         |
| 研究轮次限制 | 防止Agent无限讨论            |
| 参数搜索上限 | 限制无效优化及过拟合         |
| 边际研究价值 | 判断继续投入是否值得         |
| 失败知识复用 | 避免重复已知错误             |
| 四级预算     | 防止资源无限消耗             |

研究结果为负，并不一定代表研究无效。成功证伪一个假设也可以形成有价值的知识。

# **第五章：任务调度及状态机架构**

## **5.1 四类核心状态机**

系统不能只使用一个简单的“运行中、已完成”字段描述全部研发活动。

需要分别管理：

| 状态机                   | 管理对象           |
| ------------------------ | ------------------ |
| Project State Machine    | 研究项目           |
| Task State Machine       | 单个研发任务       |
| Experiment State Machine | 实验执行及评价     |
| Strategy State Machine   | 策略验证及正式资格 |

任务执行完成不代表实验评价通过，实验评价通过也不代表策略正式准入。

## **5.2 任务状态机**

## **TASK STATE MACHINE**

简化主流程图。恢复成功后重新进入调度或执行阶段，不直接标记任务完成。

## **5.3 任务调度器**

任务调度器采用七级优先级体系。

| 优先级  | 任务类型               |
| ------- | ---------------------- |
| TASK-P0 | 独立安全及风险保护     |
| TASK-P1 | 实时模拟及资产监控     |
| TASK-P2 | 人工指定任务           |
| TASK-P3 | 独立审计及复审         |
| TASK-P4 | 正在进行的研究项目     |
| TASK-P5 | 新市场机会研究         |
| TASK-P6 | 后台知识整理及能力进化 |

调度器需要联合检查依赖关系、资源预留、并发限制、任务时效、预算和安全状态。

## **5.4 调度交互模拟**

## **RESOURCE SCHEDULER LAB**

简化确定性调度演示

可用CPU逻辑核心

8

可用内存

16 GB

可用研发预算

¥15

模拟触发全局紧急停止

P0

独立安全监控

已分配

1 CPU · 1 GB RAM · ¥0

P1

模拟账户监控

已分配

1 CPU · 1 GB RAM · ¥0

P2

人工指定策略研究

已分配

2 CPU · 3 GB RAM · ¥5

P3

独立策略审计

已分配

2 CPU · 4 GB RAM · ¥8

P4

参数稳健性回测

预算不足

4 CPU · 8 GB RAM · ¥3

P5

新市场机会研究

已分配

2 CPU · 2 GB RAM · ¥2

P6

后台知识整理

预算不足

1 CPU · 2 GB RAM · ¥1

已分配CPU

# **8****/****8**

已分配内存

# **11****GB**

费用预留

# **¥****15**

紧急停止时保留安全及模拟账户监控，不代表允许新增模拟订单。正式调度还需检查四级预算、依赖及服务身份。

## **5.5 任务可靠执行机制**

正式任务执行采用以下机制：

| 机制                 | 实现目的                   |
| -------------------- | -------------------------- |
| Task Lease           | 任务执行租约               |
| Worker Heartbeat     | 检测Worker是否存活         |
| Fencing Token        | 防止失效Worker继续提交结果 |
| Idempotency Key      | 防止重复产生副作用         |
| Checkpoint           | 保存可恢复执行状态         |
| Retry Policy         | 有限次数及退避重试         |
| Dead Letter Queue    | 无法自动处理的失败任务     |
| Transactional Outbox | 业务状态与事件一致性       |

必须明确：分布式任务队列可能重复投递消息，因此不能简单承诺所有任务只会执行一次。

系统应通过幂等处理和结果提交校验，确保重复投递不会重复登记实验、扣减预算或生成模拟成交。

# **第六章：策略工程及回测执行架构**

## **6.1 统一策略开发协议**

所有策略必须实现统一的策略接口，而不是由AI随意生成互不兼容的Python脚本。

建议策略工程结构如下：

```
strategy/
├── manifest.json
├── strategy.py
├── signals.py
├── features.py
├── position.py
├── risk.py
├── execution.py
├── config.yaml
├── requirements.lock
├── README.md
└── tests/
    ├── test_signals.py
    ├── test_position.py
    ├── test_risk.py
    └── test_market_rules.py
```

策略只负责在授权环境中读取研究数据、生成信号和目标仓位，不直接调用交易接口。

## **6.2 统一策略运行接口**

```
from typing import Protocol


class StrategyProtocol(Protocol):

    def initialize(self, context) -> None:
        ...

    def on_market_event(self, event, context) -> None:
        ...

    def on_simulated_fill(self, fill, context) -> None:
        ...

    def on_session_end(self, context) -> None:
        ...

    def save_state(self) -> dict:
        ...

    def restore_state(self, state: dict) -> None:
        ...
```

以上属于候选接口草案，正式类型定义将在 SDD 阶段完成。

## **6.3 双回测引擎架构**

建议同时保留向量化快速研究引擎及事件驱动精细验证引擎。

## **DUAL BACKTEST ARCHITECTURE**

**统一策略及实验协议**代码 · 参数 · 数据快照 · 成交模型

**向量化回测**

快速研究引擎

因子研究、参数初筛、大批量实验。

**事件驱动回测**

精细验证引擎

订单、成交、费用、保证金及交易制度。

**统一成交及账户台账**

**确定性策略评价引擎**收益、风险、统计可信度及可复现证据

| 引擎       | 候选技术                    | 主要用途          |
| ---------- | --------------------------- | ----------------- |
| 向量化研究 | NumPy、Polars、VectorBT候选 | 快速筛选          |
| 因子研究   | Qlib候选                    | A股因子及模型研究 |
| 事件驱动   | 自建核心、vn.py组件候选     | 精细成交验证      |
| 参数优化   | Optuna或自建搜索            | 受控参数实验      |
| 账户及费用 | 自建确定性台账              | 统一计算口径      |
| 绩效计算   | NumPy、SciPy及自建指标库    | 独立评价          |

快速回测结果不能直接代替正式事件驱动验证。

## **6.4 国内市场规则引擎**

交易制度需要独立版本化管理。

| A股规则      | 国内期货规则     |
| ------------ | ---------------- |
| T+1卖出限制  | 实际合约及换月   |
| 涨跌停限制   | 合约乘数         |
| 停牌及退市   | 最小变动价位     |
| 最小交易单位 | 保证金           |
| 分红及复权   | 开平仓及平今费用 |
| 历史股票池   | 夜盘及交易日归属 |

期货连续合约只能作为研究分析数据，不能直接作为实际成交、盈亏及保证金计算对象。

# **第七章：专业策略评价架构**

## **7.1 八维评价引擎**

## **STRATEGY EVALUATION ENGINE**

收益能力

10%

风险调整收益

20%

风险控制

15%

交易质量

5%

稳健性

15%

样本外表现

15%

实际可行性

10%

统计可信度

10%

沿用此前候选评价权重，最终数值仍需专项确认。

评价引擎内部划分为绩效计算、风险计算、样本外分析、稳健性分析、统计检验、成交可行性、容量评价及组合风险评价。

## **7.2 三级评价协议**

| 层级         | 制定者             | 作用                   |
| ------------ | ------------------ | ---------------------- |
| 全局硬性标准 | 人工管理者         | 所有正式策略最低要求   |
| 策略分类标准 | AI提出、授权后登记 | 不同策略类型的专项要求 |
| 项目研究协议 | 研究Agent          | 具体项目预注册要求     |

所有评价协议在实验前锁定。

修改评价标准必须创建新协议版本，不得覆盖原始协议或通过事后修改标准使失败策略获得通过。

## **7.3 统一绩效计算口径**

Sharpe、Calmar、Sortino、Omega、最大回撤、Profit Factor、CVaR等指标均由确定性程序计算。

例如年化Sharpe使用统一频率的净收益序列：

\[ SR=\sqrt{N}\frac{\overline{r-r_f}}{\sigma(r-r_f)} \]

其中年化因子、无风险收益率、交易日口径、资金及杠杆处理方式必须记录在评价协议中。

对于分钟级策略，也不能直接将高度相关的分钟收益视为独立样本进行不合理年化。

## **7.4 统计可信度**

正式评价体系必须包含适用的 DSR、PBO、多重检验修正及有效样本量分析。

全部参数尝试、策略版本、品种筛选及研究失败记录必须登记。

不能只保留最终表现最好的实验，再将其当作未经筛选的独立研究成果。

# **第八章：独立策略审计架构**

## **8.1 独立审计安全域**

这是整个系统区别于普通AI量化研发工具的关键设计之一。

## **INDEPENDENT AUDIT ARCHITECTURE**

普通研发安全域

总指挥

策略研究Agent

策略开发Agent

回测研究Agent

普通研究数据

独立审计安全域

独立审计Agent

审计规则引擎

研究诚信检查

独立盲测执行器

受保护审计证据

**冻结策略提交网关**代码哈希 · 参数 · 协议 · 依赖版本

**独立确定性盲测执行服务**

限定任务凭证 · 无普通研发网络通路

**BLIND DATA VAULT**独立盲测数据存储及暴露台账

**受控审计结论及签名证据**只披露授权结论及必要失败类别

## **8.2 G1～G8独立验证关卡**

## **ADMISSION GATE CONTROLLER**

模拟已通过关卡数量

3/8

G1 研究假设

研究逻辑、证伪条件及预注册协议

G2 数据及代码

数据质量、时点、代码安全及市场规则

G3 历史回测

完整回测及基础绩效要求

G4 样本外验证

Walk-forward及受控样本外评价

G5 稳健性验证

成本压力、参数稳定性及统计可信度

G6 独立盲测

独立执行及受控结果披露

G7 实时模拟

冻结策略前瞻性运行验证

G8 正式准入

全部证据、签名及资格联合检查

存在有效独立审计否决

全部必要证据及签名有效

禁止正式策略准入

逻辑演示。真实关卡结果只能由授权验证服务产生，不能通过界面滑块修改。

## **8.3 盲测独立性保证**

正式盲测必须同时满足组织独立、执行独立、数据隔离及结论独立。

普通Agent和总指挥不能读取原始盲测数据，审计Agent本身也不直接读取原始盲测数据。

只有独立盲测执行服务能够获得限定任务、数据范围及有效期的访问凭证。

已暴露的盲测样本不得用于调整后的同一策略家族再次声称独立盲测通过。

## **8.4 研究诚信检查**

独立审计引擎必须检查：

| 检查项目       | 验证内容                 |
| -------------- | ------------------------ |
| 数据泄漏       | 是否使用未来可用信息     |
| 生存者偏差     | 是否遗漏历史退市标的     |
| 样本污染       | 是否反复使用验证样本调参 |
| 参数过拟合     | 搜索范围及全部尝试记录   |
| 成交真实性     | 成交时点及市场规则       |
| 成本真实性     | 手续费、滑点及保证金     |
| 证据完整性     | 代码、数据及实验哈希     |
| 研究记录完整性 | 是否隐瞒失败实验         |
| 盲测独立性     | 数据暴露及重复使用       |
| 审计可复现性   | 独立重新计算结果         |

独立审计否决不能由总指挥或人工直接解除，只能通过独立复核形成新的有效结论。

## **六、统一历史回放及未来实时模拟架构**

为了避免未来建设实时模拟时重新开发一套引擎，V1采用统一市场事件接口。

## **UNIFIED MARKET EVENT ENGINE**

**历史行情源**

V1正式建设

**实时行情源**

未来预留

虚拟市场时钟

真实市场时钟

**统一 MarketEvent 接口**

时点及行情质量检查

冻结策略运行环境

独立风险规则引擎

确定性模拟撮合引擎

订单、成交及账户台账

专业评价及审计证据

历史回放与未来实时模拟共享策略协议、市场规则、撮合、风险及账户核心，但必须分别记录验证类型。

### **6.1 核心接口草案**

```
from typing import Protocol, Iterator


class MarketDataSource(Protocol):

    def events(self) -> Iterator["MarketEvent"]:
        ...


class MarketClock(Protocol):

    def now(self):
        ...


class MatchingEngine(Protocol):

    def process_order(self, order):
        ...

    def on_market_event(self, event):
        ...


class AccountLedger(Protocol):

    def apply_fill(self, fill):
        ...

    def reconcile(self):
        ...
```

正式实现时，通过不同的数据源适配器及时钟实现历史回放与实时模拟切换。

V1只实现历史行情数据源和虚拟市场时钟，不安装真实交易网关，不引入券商订单权限。

### **6.2 历史回放引擎组成**

| 模块                 | 职责                     |
| -------------------- | ------------------------ |
| HistoricalDataSource | 读取冻结历史行情         |
| VirtualClock         | 控制虚拟市场时间         |
| EventDispatcher      | 按时间顺序分发行情       |
| PointInTimeGuard     | 防止未来数据访问         |
| StrategyRuntime      | 运行冻结策略             |
| OrderManager         | 模拟订单状态管理         |
| RiskEngine           | 独立风险检查             |
| MatchingEngine       | 确定性模拟成交           |
| CostEngine           | 手续费、滑点及其他成本   |
| PositionManager      | 模拟持仓管理             |
| AccountLedger        | 模拟资金及盈亏台账       |
| CheckpointManager    | 暂停、恢复及状态保存     |
| FaultInjector        | 行情缺失、延迟及故障测试 |
| EvidenceRecorder     | 完整验证证据记录         |

## **七、适配当前电脑的部署架构**

结合此前提供的实际硬件配置：

CPU

# **6核12线程**

Ryzen 5 4600U

物理内存

# **16 GB**

Docker内存上限

# **7.44 GiB**

D盘剩余空间

# **65.5 GiB**

建议默认采用轻量开发模式。

| 服务             | 当前建设建议         |
| ---------------- | -------------------- |
| MySQL 8.4        | 主业务数据库优先验证 |
| Redis            | 按需启动             |
| Milvus           | 独立测试后决定启用   |
| Neo4j            | 独立测试后决定启用   |
| 本地向量索引     | 轻量运行备选         |
| Parquet + DuckDB | 历史数据及研究计算   |
| MinIO            | 延期或按需启用       |
| 模型运行         | 云端API              |
| 并行研究项目     | 初始2个              |
| 并行回测任务     | 初始1个              |
| 并行历史回放     | 初始1个              |
| 实时行情服务     | 不启动               |
| 实时模拟服务     | 不部署               |

MySQL、Milvus、Neo4j继续作为优先验证的存储方案，但暂不进行正式数据库迁移。

现有 SQLite、JSON、JSONL及实验档案全部保留，待完成基线保护和迁移验证后再切换。

# **第十章：独立量化数据架构**

## **10.1 数据中心总体架构**

## **QUANT DATA ARCHITECTURE**

A股数据源

期货数据源

实时行情源

**Source Adapter + License Controller**数据源适配及授权检查

## **BRONZE**

原始批次及不可变记录

## **SILVER**

统一字段、清洗及标准化

## **GOLD**

研究特征、因子及冻结快照

**质量评价 + 时点检查 + 数据血缘**

**统一数据查询网关**

策略研究

回测评价

实时模拟

**独立盲测存储及访问服务**不通过普通研究数据查询网关开放

## **10.2 数据存储技术**

| 数据类别           | 候选存储           |
| ------------------ | ------------------ |
| 大规模历史行情     | Parquet            |
| 研究特征           | Parquet            |
| 本地分析查询       | DuckDB             |
| 数据目录及版本     | PostgreSQL         |
| 交易日历及市场规则 | PostgreSQL         |
| 实时行情事件       | 持久事件日志       |
| 临时行情缓存       | Redis              |
| 数据血缘           | PostgreSQL关系表   |
| 独立盲测数据       | 独立存储及访问身份 |

初期不引入大型分布式数据仓库，优先通过列式存储、分区及本地分析计算满足研究需求。

## **10.3 时点数据约束**

所有研究数据至少需要记录：

```
event_time       事件实际发生时间
available_at     信息真实可获得时间
ingested_at      系统实际接收时间
revision_id      数据修订版本
snapshot_id      研究数据快照
```

历史研究必须按照每个策略决策时点进行时点查询，而不是只在整个回测开始时过滤一次数据。

实时模拟还需要验证信息在实际决策时已经到达系统。

## **10.4 数据版本及快照**

正式研究快照必须绑定数据文件清单、哈希、转换代码版本、质量报告及授权策略。

数据发生修订时，旧快照保持不可变。系统根据数据血缘识别受影响实验及策略，必要时触发证据失效及独立复审。

## **10.5 数据质量及容灾**

八维数据质量评价、重大缺陷硬性否决、异常隔离、主备切换及自动增量更新均作为独立数据服务能力。

备用数据源只有在授权、时间、精度、单位、交易规则及一致性检查通过后才能启用。

没有合格数据时，相关研究应当受阻，而不是降低数据标准。

# **第十一章：长期记忆及知识图谱架构**

## **11.1 六大记忆体系**

## **LONG-TERM MEMORY ARCHITECTURE**

**工作记忆**任务、计划及协作上下文

**实验记忆**成功及失败实验经验

**市场记忆**市场状态及历史现象

**策略记忆**策略逻辑及适用条件

**工程记忆**代码、工具及技术经验

**人工决策记忆**人工规则、偏好及审批

**独立知识审核及可信度管理**

**全局共享知识**经过授权及审核

**Agent专属记忆**资源级权限隔离

关键词检索

向量检索

知识图谱

**权限过滤、重排及上下文压缩**

## **11.2 长期记忆存储方案**

初期建议采用 PostgreSQL + pgvector + 关系型知识图谱。

不必同时部署多个向量数据库及大型图数据库。

| 存储模块     | 内容                       |
| ------------ | -------------------------- |
| PostgreSQL   | 知识正文、状态、来源及版本 |
| pgvector     | 知识语义向量               |
| 全文检索索引 | 关键词及对象编号           |
| 图关系表     | 知识、策略、实验及证据关系 |
| 文件档案     | 原始研究证据及完整报告     |

中文关键词检索需要专项测试分词、召回率及检索性能，不能假设默认全文检索配置已经满足中文研究场景。

## **11.3 知识对象状态**

知识从候选经验开始，经过独立审核后才能成为正式可复用知识。

```
CANDIDATE
    ↓
UNDER_REVIEW
    ↓
VALIDATED
    ↓
ACTIVE
    ↓
REVALIDATION_REQUIRED
    ↓
ACTIVE / INVALID / ARCHIVED
```

知识必须包含来源、适用市场、时间范围、可信度、验证次数、有效期及证据引用。

未经验证的研究推测不得被标记为确定事实。

## **11.4 知识失效传播**

知识被发现错误或过期后，系统应定位所有依赖该知识的研究项目、策略版本、实验及能力包。

受影响对象进入重新验证或受阻状态，原始知识及历史研究记录继续保留。

# **第十二章：自主进化引擎架构**

自主进化不是让AI无限制修改自身代码，也不是直接训练或修改底层大模型权重。

它主要通过知识积累、研究方法改进、工具升级、提示词优化及受控系统变更实现能力提升。

## **12.1 三级自主进化**

## **SELF-EVOLUTION ENGINE**

## **EVO-L1 知识进化**

研究知识、成功失败经验、专业规则。

独立知识审核后自动登记

## **EVO-L2 能力进化**

提示词、技能、研究方法及授权工具组合。

独立测试、审计及受控发布

## **EVO-L3 系统进化**

核心代码、权限、系统架构及工作流。

必须人工审批及独立验证

## **12.2 能力包结构**

```
capabilities/
└── strategy-research/
    ├── manifest.yaml
    ├── prompts/
    ├── skills/
    ├── tool-policy.yaml
    ├── retrieval-policy.yaml
    ├── research-methods/
    ├── benchmarks/
    ├── tests/
    └── release-notes.md
```

每个Agent能力包拥有独立版本。

正在运行的任务必须绑定其启动时使用的能力版本，不能在研究过程中无记录地切换研究方法。

## **12.3 能力升级发布流水线**

提出升级 → 创建候选版本 → 独立测试 → 权限审计 → 必要人工审批 → 影子运行 → 小范围试运行 → 正式激活 → 持续监控。

升级失败时恢复经过验证的兼容稳定版本。

涉及权限扩张或核心工作流修改的升级，不能通过将其包装成提示词修改而绕过L3审批。

## **12.4 自主进化效果评价**

通过统一能力基准、对照实验、回归测试及成本效率评价，判断能力是否真正提升。

分别比较基础模型、增加长期记忆、增加能力升级以及完整系统四组结果。

不允许仅根据模型自己声称“能力已经提升”就正式发布新版本。

# **第十三章：统一模型网关架构**

## **13.1 多供应商模型接入**

## **UNIFIED MODEL GATEWAY**

**十个Agent模型调用申请**

**任务能力、权限及预算检查**

**智能模型路由引擎**能力 · 成本 · 延迟 · 可用性

OpenAI API

DeepSeek API

Qwen API

Anthropic API

Gemini API

本地模型

**结果校验、Token计量及费用结算**

供应商为候选接入范围，实际模型及可用性待PoC确认。

## **13.2 模型能力分级**

| 等级     | 任务定位                   |
| -------- | -------------------------- |
| MODEL-L0 | 确定性程序，无需LLM        |
| MODEL-L1 | 分类、摘要及轻量任务       |
| MODEL-L2 | 代码及专业分析             |
| MODEL-L3 | 深度研究及复杂推理         |
| MODEL-L4 | 满足独立审计要求的模型能力 |

采用 LiteLLM 或自建统一适配器作为候选网关技术。

无论使用哪个开源网关，项目自己的预算控制、权限检查、数据外发限制及审计记录都不能被绕过。

## **13.3 模型路由原则**

在满足任务最低能力要求的模型中，根据完成合格任务的预期总成本、延迟及成功率进行选择。

模型失败时允许有限重试及经过验证的备用模型切换，但不能为了节约成本降低独立审计能力要求。

## **13.4 模型调用成本控制**

每次调用必须记录输入、输出、缓存及其他实际计费项目，并绑定项目、任务、Agent、模型及价格版本。

API调用超时不代表供应商没有计费。对于结果不确定的请求，必须保留相应预算预留，直至对账确认。

# **第十四章：资源及预算管理架构**

## **14.1 四级预算控制**

## **HARD BUDGET CONTROLLER**

**全局月度预算**系统长期投入上限

**全局日度预算**每日费用控制

**项目预算**单个研究项目投入

**任务预算**单次研究或执行任务

**原子化联合检查及预留**任意一级不足均拒绝新增付费任务

## **14.2 预算原子化预留**

预算控制服务采用数据库事务进行联合检查。

预留时按固定顺序锁定相关预算账户，检查所有余额后统一写入预留记录。

任意一级检查失败，整个预留事务回滚。

预算金额使用定点小数或整数最小货币单位存储，避免浮点数误差。

## **14.3 并发及费用保护**

| 控制项             | 候选初始配置 |
| ------------------ | ------------ |
| 并行研究项目       | 3个          |
| 并行回测任务       | 2个          |
| 模型并发           | 2～4个       |
| CPU调度目标        | 80%以内      |
| 内存调度目标       | 80%以内      |
| 普通讨论上限       | 5轮          |
| 连续失败重新评估   | 3次          |
| 初始参数实验上限   | 100次        |
| 预算预警           | 75%          |
| 限制低优先级任务   | 90%          |
| 禁止新增超预算调用 | 100%         |

上述数值属于此前提出的候选配置，不代表已经批准的实际运行参数。

外部供应商的额外费用、账单延迟或计费误差仍可能造成实际账单偏差，因此还应设置供应商侧额度限制和费用安全余量。

# **第十五章：独立安全控制架构**

## **15.1 安全信任边界**

## **SECURITY TRUST BOUNDARIES**

**人工管理安全域**身份验证、人工审批、最高管理控制

**独立控制安全域**权限、预算、熔断、密钥及审计

**普通Agent安全域**模型推理、研究规划及授权工具申请

**不可信代码执行域**AI生成代码、第三方代码及研究沙箱

**独立盲测安全域**受保护数据及独立执行凭证

**外部资源安全域**模型API、数据供应商及授权网络

安全域之间默认拒绝访问，仅通过明确授权的接口及任务凭证通信。

## **15.2 独立安全控制服务**

| 服务                 | 主要职责       |
| -------------------- | -------------- |
| Identity Service     | 人工及服务身份 |
| Policy Engine        | 确定性权限判断 |
| Approval Controller  | 人工审批       |
| Command Gateway      | 管理指令       |
| Emergency Controller | 全局紧急停止   |
| Recovery Controller  | 安全恢复       |
| Secret Manager       | 密钥及凭证     |
| Sandbox Controller   | 代码执行隔离   |
| Audit Ledger         | 操作审计       |
| Incident Manager     | 异常检测及处理 |

安全控制服务必须独立于普通Agent执行进程。

## **15.3 沙箱架构**

建议采用非特权容器、Linux资源限制、只读基础镜像、独立工作目录、受限系统调用及默认拒绝网络访问。

对于高风险不可信代码，PoC阶段应评估更强的隔离运行环境。

Docker本身不能被视为完整的安全沙箱。

禁止普通Agent访问Docker管理套接字、宿主机敏感目录、系统密钥及核心安全代码。

## **15.4 全局紧急停止**

紧急停止由独立安全服务直接执行，不经过总指挥。

正式实现建议使用持久化停止状态及安全控制版本号，使所有执行服务在启动任务和提交有副作用操作之前检查最新控制状态。

停止后：

| 阻断操作         | 保留能力         |
| ---------------- | ---------------- |
| 新增研发任务     | 独立安全监控     |
| 新增付费模型调用 | 风险状态监控     |
| 普通代码执行     | 审计日志         |
| 所有新增模拟订单 | 已有模拟持仓记录 |
| 自主升级发布     | 必要检查点       |
| 数据采购执行     | 人工恢复入口     |

已发出的外部API请求可能无法撤回，必须继续完成状态确认及费用对账。

安全服务失联时，相关危险操作默认拒绝。

## **15.5 安全恢复**

安全恢复必须经过独立服务检查异常根因、权限、资源、数据、任务检查点及模拟账户状态。

全部必要检查通过且人工确认后，才允许分阶段恢复运行。

不能因为网络或模型连接恢复，就自动解除全局紧急停止。

# **第十六章：事件总线及全局动态数据流向**

这是此前 V2.0 HTML 原型中全局动态流向监控功能的真正后台技术基础。

正式系统中的动态连线不能只是随机动画，而应由真实任务、消息及数据传输事件驱动。

## **16.1 六大业务流**

## **GLOBAL BUSINESS FLOW ARCHITECTURE**

数据流

任务流

消息流

策略验证流

预算流

知识流

授权数据源

行情批次

数据采集

原始记录

Bronze

清洗转换

Silver

研究特征

Gold

冻结快照

研究实验

当前架构节点

## **授权数据源**

输入对象

外部事件或业务申请

输出对象

行情批次

事件分类

数据流

可切换六类业务流并查看节点输入输出。本图为架构交互示意，未连接真实运行事件。

## **16.2 事件系统技术方案**

建议初期采用 PostgreSQL 持久化事件台账及 Transactional Outbox，配合 Redis Streams 或其他经过验证的消息分发机制。

不建议V1初期直接引入Kafka集群。

PostgreSQL负责权威业务状态及持久事件，Redis负责加速消息分发和任务调度，不作为唯一业务事实来源。

## **16.3 统一事件结构**

```
{
  "event_id": "EVT-000128",
  "event_type": "experiment.completed",
  "schema_version": 1,
  "source_service": "experiment_service",
  "actor_id": "A05",
  "aggregate_type": "experiment",
  "aggregate_id": "EXP-085",
  "aggregate_version": 7,
  "project_id": "R-001",
  "trace_id": "TRACE-086",
  "correlation_id": "TASK-086",
  "causation_id": "EVT-000127",
  "occurred_at": "2026-12-12T10:30:00+08:00",
  "payload": {
    "execution_status": "completed",
    "evaluation_status": "pending",
    "artifact_ref": "ART-085"
  }
}
```

## **16.4 核心事件分类**

| 事件命名空间   | 业务范围      |
| -------------- | ------------- |
| `agent.*`      | Agent运行状态 |
| `chat.*`       | 公共群聊      |
| `project.*`    | 研究项目      |
| `task.*`       | 任务生命周期  |
| `experiment.*` | 实验执行      |
| `evaluation.*` | 策略评价      |
| `audit.*`      | 独立审计      |
| `paper.*`      | 模拟交易      |
| `asset.*`      | 策略资产      |
| `knowledge.*`  | 长期知识      |
| `evolution.*`  | 自主进化      |
| `data.*`       | 数据中心      |
| `resource.*`   | 模型及资源    |
| `approval.*`   | 人工审批      |
| `safety.*`     | 安全控制      |

## **16.5 全局动态拓扑实现机制**

每一条动态连线都应该对应一个真实事件关系。

例如：

```
A03 数据研究Agent
        │
        │ data.snapshot.created
        │ SNAP-032
        ▼
A05 回测研究Agent
        │
        │ experiment.completed
        │ EXP-085
        ▼
独立评价引擎
```

前端根据事件源、目标、关联对象、状态及时间生成动态拓扑。

点击连线可以查看传输对象、任务编号、策略版本、时间、费用及执行结果。

空闲连接显示为静态线条，只有真实传输或执行事件才显示动态流动效果。

# **第十七章：数据库及数据持久化架构**

## **17.1 数据存储总体分工**

## **PERSISTENCE ARCHITECTURE**

**PostgreSQL**权威业务状态、项目、任务、预算、审批及事件

**pgvector**知识语义向量及相似性检索

**Redis**临时缓存、任务分发及实时信号

**Parquet + DuckDB**大规模历史行情及研究分析

**Git**策略代码、能力包及核心代码版本

**Artifact Store**实验结果、报告、快照及交付包

**Blind Data Vault**独立盲测数据及受保护证据

**Backup Store**加密备份及灾难恢复

## **17.2 核心数据库领域划分**

| 数据库领域    | 核心对象                   |
| ------------- | -------------------------- |
| identity      | 用户、Agent身份、权限      |
| orchestration | 项目、任务、工作流、检查点 |
| research      | 假设、协议、策略版本       |
| experiment    | 实验、参数、运行记录       |
| evaluation    | 指标、评分、评价报告       |
| audit         | 审计、关卡、否决、准入     |
| paper         | 模拟账户、订单、成交、持仓 |
| asset         | 正式策略资产及生命周期     |
| memory        | 六类记忆及知识             |
| evolution     | 能力版本、测试及发布       |
| data_catalog  | 数据源、快照、质量及血缘   |
| resource      | 模型、预算、费用及资源预留 |
| governance    | 审批、指令及异常           |
| chat          | 公共消息、议题及引用       |
| events        | 持久化事件及Outbox         |

初期普通业务领域可以使用同一PostgreSQL实例的独立Schema，但必须通过独立数据库角色限制访问。

独立盲测及受保护审计证据应具有更强的存储和凭证隔离，不能仅依靠表名前缀区分权限。

## **17.3 核心业务实体关系图**

\#chatgpt-mermaid-_r_fn4_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_fn4_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_fn4_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_fn4_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_fn4_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_fn4_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_fn4_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_fn4_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_fn4_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_fn4_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_fn4_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_fn4_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_fn4_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_fn4_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_fn4_ p{margin:0;}#chatgpt-mermaid-_r_fn4_ .entityBox{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_fn4_ .relationshipLabelBox{fill:rgb(243, 243, 243);opacity:0.7;background-color:rgb(243, 243, 243);}#chatgpt-mermaid-_r_fn4_ .relationshipLabelBox rect{opacity:0.5;}#chatgpt-mermaid-_r_fn4_ .labelBkg{background-color:rgba(243, 243, 243, 0.5);}#chatgpt-mermaid-_r_fn4_ .edgeLabel{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_fn4_ .edgeLabel .label rect{fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_fn4_ .edgeLabel .label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_fn4_ .edgeLabel .label{fill:rgb(83, 154, 248);font-size:14px;}#chatgpt-mermaid-_r_fn4_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_fn4_ .edge-pattern-dashed{stroke-dasharray:8,8;}#chatgpt-mermaid-_r_fn4_ .node rect,#chatgpt-mermaid-_r_fn4_ .node circle,#chatgpt-mermaid-_r_fn4_ .node ellipse,#chatgpt-mermaid-_r_fn4_ .node polygon{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_fn4_ .relationshipLine{stroke:rgb(143, 143, 143);stroke-width:1px;fill:none;}#chatgpt-mermaid-_r_fn4_ .marker{fill:none!important;stroke:rgb(143, 143, 143)!important;stroke-width:1;}#chatgpt-mermaid-_r_fn4_ [data-look=neo].labelBkg{background-color:rgba(243, 243, 243, 0.5);}#chatgpt-mermaid-_r_fn4_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_fn4_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_fn4_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_fn4_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_fn4_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_fn4_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_fn4_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_fn4_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_fn4_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}OPPORTUNITYPROJECTHYPOTHESISTASKSTRATEGY_VERSIONPROTOCOLEXPERIMENTDATA_SNAPSHOTEVALUATIONAUDITPAPER_ACCOUNTADMISSIONSTRATEGY_ASSETKNOWLEDGE_EVIDENCEKNOWLEDGERESOURCE_RESERVATIONMODEL_CALLinitiatescontainsschedulesdevelopsdefinestested_bysuppliesgovernsproducesreviewed_byvalidatesqualifiesregisterssupportsreferencesreservesconsumes

以上为核心逻辑关系图。正式数据库还需增加版本、约束、索引、审计及多对多关联表。

# **第十八章：前后端技术架构**

## **18.1 前端架构**

继续沿用此前已经确认的 V2.0 HTML 界面风格及十大功能中心。

建议正式前端采用：

| 技术                   | 用途                 |
| ---------------------- | -------------------- |
| React                  | 前端组件框架         |
| TypeScript             | 类型安全             |
| Vite                   | 构建及开发环境       |
| Ant Design候选         | 基础管理组件         |
| ECharts                | 专业量化图表         |
| Lightweight Charts候选 | 行情及金融图表       |
| React Flow             | 数据血缘及动态拓扑   |
| Monaco Editor          | 策略代码查看及编辑   |
| Zustand                | 全局界面状态         |
| TanStack Query         | 服务端数据管理       |
| TanStack Table         | 大规模实验及数据表格 |
| WebSocket              | 实时事件同步         |
| Playwright             | 浏览器自动化测试     |

正式前端不应直接将此前HTML原型的模拟业务逻辑搬入生产代码。

HTML原型主要用于界面及交互参考。

## **18.2 后端架构**

后端采用 FastAPI + Python 领域模块化架构。

每个业务模块内部建议采用四层结构。

```
domain/
    业务实体、状态机、业务规则

application/
    用例、业务服务、事务控制

infrastructure/
    数据库、外部API及开源组件适配

interfaces/
    REST API、事件处理及内部服务接口
```

领域层不得直接依赖React、模型供应商SDK、数据库连接对象或第三方回测框架。

## **18.3 前后端通信**

| 通信类型       | 方式                 |
| -------------- | -------------------- |
| 普通数据查询   | REST API             |
| 管理操作       | REST Command API     |
| 长时间运行任务 | 异步任务及状态查询   |
| 实时状态       | WebSocket            |
| 大规模研究数据 | 分页、批量或文件引用 |
| 实验交付包     | 授权文件下载         |
| Agent内部工具  | 受控结构化工具接口   |

## **18.4 统一API规范**

正式接口建议统一使用 `/api/v1/` 前缀。

```
/api/v1/projects
/api/v1/tasks
/api/v1/strategies
/api/v1/experiments
/api/v1/evaluations
/api/v1/audits
/api/v1/paper/accounts
/api/v1/assets
/api/v1/knowledge
/api/v1/evolution
/api/v1/data
/api/v1/models
/api/v1/resources
/api/v1/approvals
/api/v1/control/commands
/api/v1/safety/emergency-stop
/api/v1/chat/messages
/ws/v1/events
```

此前各功能中心中出现的不同API路径属于独立设计草案，正式开发前将在SDD中统一为上述接口体系。

# **第十九章：统一公共群聊技术架构**

## **19.1 群聊运行链路**

## **PUBLIC COLLABORATION ENGINE**

**唯一公共群聊**人工 + 十个Agent + 系统事件

**普通研发讨论**消息路由及专业协作

**人工管理指令**独立控制及审批

**Agent Runtime**

**Command Gateway**

**真实任务、业务状态及执行结果**

**事件总线及结构化消息卡片**

公共群聊负责沟通及协作，但任务、审批和安全状态分别由对应业务服务管理。

例如人工通过群聊要求暂停某个回测任务，模型只能生成结构化管理指令，实际暂停必须由任务控制服务执行并返回真实状态。

## **19.2 群聊成本优化**

采用定向@、公共研究议题、有限讨论轮次、上下文检索、知识复用及结构化消息。

十个Agent可以看到授权范围内的公共讨论，但不需要每条消息都触发十次模型调用。

# **第二十章：本地部署架构**

结合此前确定的本地优先建设方向，V1建议部署在 Windows + WSL2 Linux 环境中。

## **20.1 完整本地部署图**

## **LOCAL DEPLOYMENT ARCHITECTURE**

**Windows 宿主机**

Chrome / Edge

Codex开发环境

### **WSL2 Linux**

Docker Compose / 受控本地服务

Frontend

React界面

Core API

FastAPI业务核心

Agent Runtime

多Agent工作流

Scheduler

任务调度

Model Gateway

模型调用

Safety Controller

独立安全控制

隔离执行Worker

数据采集

策略沙箱

回测计算

模拟撮合

独立审计

能力测试

数据基础设施

PostgreSQL

Redis

Parquet

DuckDB

Git

Artifacts

独立盲测安全域

模型API

授权数据源

独立备份

候选部署拓扑。独立盲测与普通代码沙箱需要进一步验证隔离强度，不能仅依靠Compose网络实现全部安全边界。

## **20.2 候选部署服务**

| 服务名称          | 运行方式       |
| ----------------- | -------------- |
| frontend          | 前端静态服务   |
| core-api          | 业务核心服务   |
| agent-runtime     | Agent运行进程  |
| scheduler         | 独立调度进程   |
| model-gateway     | 模型统一网关   |
| safety-controller | 独立安全进程   |
| data-worker       | 数据采集及清洗 |
| backtest-worker   | 回测及优化     |
| sandbox-runner    | 隔离代码执行   |
| audit-worker      | 独立审计执行   |
| paper-engine      | 实时模拟引擎   |
| evolution-worker  | 能力测试       |
| postgres          | 权威数据库     |
| redis             | 缓存及任务分发 |

这是逻辑部署单元规划，不要求V1初期所有服务均拆分为独立容器。

## **20.3 本地硬件配置建议**

| 硬件        | 最低起步建议 | 推荐配置           |
| ----------- | ------------ | ------------------ |
| CPU         | 4核8线程     | 8核16线程以上      |
| 内存        | 16GB         | 32GB或以上         |
| SSD可用空间 | 100GB        | 500GB或以上        |
| GPU         | 非必需       | 按本地模型需求     |
| 网络        | 稳定连接     | 稳定模型及行情访问 |
| 备份        | 独立存储空间 | 独立物理介质       |

这些是工程规划估算，不是实测最低运行要求。Tick数据、大规模参数实验及本地大模型可能需要显著更多资源。

# **第二十一章：开源组件集成方案**

此前已经对 RD-Agent、AgentQuant、QuantMind、Qlib、vn.py 等开源项目进行过初步研究。

本次架构设计继续采用**自主核心架构 + 选择性开源组件复用**的方向。

## **21.1 开源项目集成定位**

| 项目       | 建议定位               | 集成方式              |
| ---------- | ---------------------- | --------------------- |
| RD-Agent   | AI自动研究及实验迭代   | 研究引擎Adapter       |
| AgentQuant | 研究记忆及实验机制参考 | 选择性复用            |
| QuantMind  | 量化平台功能及工程参考 | 设计参考为主          |
| Qlib       | A股因子及量化研究      | 研究引擎Adapter       |
| vn.py      | 事件驱动及国内市场组件 | 非真实交易组件复用    |
| LangGraph  | Agent内部工作流        | Agent Runtime Adapter |
| LiteLLM    | 多模型统一接入         | Model Gateway Adapter |
| VectorBT   | 向量化回测候选         | Backtest Adapter      |
| Optuna     | 参数搜索候选           | Optimization Adapter  |
| AKShare    | 数据接入候选           | Data Source Adapter   |
| TqSdk      | 期货行情接入候选       | 只读行情Adapter       |

## **21.2 开源组件集成架构**

## **OPEN SOURCE INTEGRATION**

## **AQS 自主核心**

任务、预算、权限、审计、数据及研究协议

**统一适配器及隔离执行层**

Research Adapter

RD-Agent / Qlib

Agent Adapter

LangGraph

Backtest Adapter

VectorBT / vn.py组件

Model Adapter

LiteLLM

Data Adapter

AKShare / TqSdk

Optimization Adapter

Optuna

第三方框架不拥有系统核心状态及最终控制权。

## **21.3 必须自主开发的核心模块**

| 模块             | 原因                         |
| ---------------- | ---------------------------- |
| 自主研发协调器   | 符合本项目研究组织及任务规则 |
| G1～G8验证状态机 | 保障独立验证及正式准入       |
| 独立安全控制     | 不允许第三方框架绕过         |
| 四级预算控制     | 统一全部研发资源             |
| 数据时点控制     | 防止未来数据泄漏             |
| 统一模拟账户台账 | 保证成交及绩效一致性         |
| 研究证据血缘     | 实现全生命周期追溯           |
| 长期知识审核     | 防止错误知识持续传播         |
| 三级自主进化     | 保障系统可控升级             |
| 统一公共群聊     | 符合已确认交互架构           |

开源项目的具体版本、许可证、依赖冲突、安全性及实际适用范围仍需要在PoC阶段核验，不能直接将候选项目视为已确定的生产依赖。

# **第二十二章：正式工程目录架构**

建议未来交给 Codex 开发的项目采用统一代码仓库。

```
AI-Quant-Super-Agent/
│
├── AGENTS.md
├── README.md
├── pyproject.toml
├── compose.yaml
├── .env.example
│
├── docs/
│   ├── PRD.md
│   ├── SAD.md
│   ├── SDD.md
│   ├── API_SPEC.md
│   ├── DATABASE.md
│   ├── SECURITY.md
│   ├── AGENT_SPEC.md
│   ├── WORKFLOW.md
│   ├── EVALUATION.md
│   ├── UI_UX_SPEC.md
│   ├── DEVELOPMENT_PLAN.md
│   ├── ACCEPTANCE.md
│   └── adr/
│
├── apps/
│   ├── frontend/
│   ├── core-api/
│   ├── agent-runtime/
│   ├── scheduler/
│   ├── model-gateway/
│   └── safety-controller/
│
├── packages/
│   ├── contracts/
│   ├── common/
│   ├── orchestration/
│   ├── research/
│   ├── strategy/
│   ├── experiment/
│   ├── evaluation/
│   ├── audit/
│   ├── paper/
│   ├── assets/
│   ├── memory/
│   ├── evolution/
│   ├── data-center/
│   ├── resources/
│   ├── governance/
│   ├── chat/
│   └── events/
│
├── agents/
│   ├── A00-orchestrator/
│   ├── A01-market-scout/
│   ├── A02-researcher/
│   ├── A03-data-researcher/
│   ├── A04-developer/
│   ├── A05-backtester/
│   ├── A06-auditor/
│   ├── A07-risk-manager/
│   ├── A08-paper-trader/
│   └── A09-asset-manager/
│
├── adapters/
│   ├── models/
│   ├── data-sources/
│   ├── research-engines/
│   ├── backtest-engines/
│   └── optimization/
│
├── workers/
│   ├── data/
│   ├── sandbox/
│   ├── backtest/
│   ├── audit/
│   ├── paper/
│   └── evolution/
│
├── capabilities/
├── configs/
├── migrations/
├── scripts/
├── infrastructure/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── security/
│   ├── quantitative/
│   ├── recovery/
│   └── e2e/
│
└── prototypes/
    └── AI-Quant-Super-Agent-V2.html
```

实际运行数据、API密钥、数据库文件、受保护盲测数据及大型实验档案应放在独立受控存储目录，不提交至普通代码仓库。

# **第二十三章：非功能性架构设计**

## **23.1 性能及可靠性目标**

| 指标             | 候选验收目标           |
| ---------------- | ---------------------- |
| 前端首屏加载     | ≤3秒                   |
| 缓存页面切换     | ≤300ms                 |
| 普通元数据查询   | P95 ≤2秒               |
| 本地预算预留     | P95 ≤100ms             |
| 普通状态事件展示 | ≤3秒                   |
| 紧急控制指令确认 | ≤1秒                   |
| 重大告警展示     | ≤1秒                   |
| 重复事件处理     | 不重复产生业务副作用   |
| 未授权操作       | 全部拒绝               |
| 正式实验         | 在规定误差范围内可复现 |
| 长期运行测试     | 连续72小时             |
| 真实资金交易     | 不存在执行通路         |

## **23.2 系统可观测性**

系统需要同时具备四类运行观测能力。

**Metrics 指标**Token、费用、CPU、内存、延迟及成功率。

**Logs 日志**结构化运行记录、异常及操作审计。

**Traces 链路**从研究项目追踪至具体模型调用和实验。

**Events 事件**任务状态、数据流向及业务对象变化。

候选实现采用 OpenTelemetry、结构化日志及轻量监控服务。Prometheus和Grafana可以在需要时引入，不作为V1启动的强制依赖。

## **23.3 自动备份及灾难恢复**

任务状态、实验档案、代码版本、知识、审批及安全日志必须持久化并进行受保护备份。

建议以3-2-1备份原则作为长期建设目标，并通过独立恢复演练验证备份是否真正可用。

# **第二十四章：架构决策记录 ADR**

以下为本次SAD提出的主要架构决策。

| 编号    | 架构决策                   | 主要原因           |
| ------- | -------------------------- | ------------------ |
| ADR-001 | 模块化单体业务核心         | 降低初期复杂度     |
| ADR-002 | 独立安全控制平面           | 防止Agent越权      |
| ADR-003 | 事件驱动Agent运行          | 降低模型成本       |
| ADR-004 | LangGraph候选 + 自建状态机 | 保留核心控制权     |
| ADR-005 | PostgreSQL权威业务状态     | 事务及一致性       |
| ADR-006 | Redis非权威缓存及分发      | 支持异步运行       |
| ADR-007 | Parquet + DuckDB           | 本地大规模数据分析 |
| ADR-008 | pgvector统一知识存储       | 降低基础设施成本   |
| ADR-009 | 双回测引擎                 | 兼顾速度及真实性   |
| ADR-010 | 独立确定性评价             | 保证计算可信       |
| ADR-011 | 独立盲测执行安全域         | 防止验证污染       |
| ADR-012 | 自建模拟账户台账           | 统一成交及风险     |
| ADR-013 | 统一模型网关               | 多供应商及费用控制 |
| ADR-014 | 四级原子化预算预留         | 防止并发超预算     |
| ADR-015 | 持久化事件及Outbox         | 状态可靠同步       |
| ADR-016 | React统一前端              | 延续高保真原型     |
| ADR-017 | Windows + WSL2本地优先     | 控制初期建设成本   |
| ADR-018 | 开源组件Adapter化          | 避免核心架构被绑定 |
| ADR-019 | 三级自主进化               | 保证升级可控       |
| ADR-020 | 不部署真实订单通路         | 满足V1产品边界     |

这些决策在本次SAD中作为建议基线提出，待人工确认及PoC验证。

# **第二十五章：技术选型总表**

## **TECHNOLOGY STACK V1.0**

前端技术栈

React

TypeScript

Vite

ECharts

React Flow

Monaco

后端技术栈

Python

FastAPI

Pydantic

SQLAlchemy

Alembic

Agent运行

LangGraph候选

自建Orchestrator

LiteLLM候选

任务及事件

PostgreSQL Outbox

Redis Streams

独立Scheduler

数据及知识

PostgreSQL

pgvector

Parquet

DuckDB

Polars

量化研究

RD-Agent候选

Qlib

NumPy

SciPy

VectorBT候选

Optuna

模拟及回测

自主确定性引擎

vn.py组件候选

安全及部署

WSL2

Docker

Linux隔离

Git

Secret Service

测试及观测

Pytest

Playwright

OpenTelemetry

故障注入测试

建议技术栈。依赖版本、许可证及兼容性尚未锁定。

# **第二十六章：架构风险分析**

| 风险               | 影响               | 处理方案               |
| ------------------ | ------------------ | ---------------------- |
| Agent研究质量不足  | 无有效策略产出     | 独立能力基准及研究协议 |
| 模型费用失控       | 长期运行成本过高   | 四级预算及调用预留     |
| 重复研发循环       | 浪费Token及算力    | 实验去重及循环检测     |
| 数据质量不足       | 回测结果失真       | 统一质量准入及隔离     |
| 未来数据泄漏       | 产生虚假收益       | 精确时点控制           |
| 策略过拟合         | 样本外表现恶化     | 多重检验及独立盲测     |
| 开源框架不兼容     | 开发延期           | Adapter及PoC验证       |
| 沙箱隔离不足       | 宿主机安全风险     | 独立权限及安全测试     |
| 模型供应商不可用   | 研究任务受阻       | 合格备用模型及断点     |
| 任务状态不一致     | 重复执行及证据错误 | 事务、幂等及事件对账   |
| 本地硬件不足       | 计算效率低         | 资源调度及规模控制     |
| 知识持续污染       | 重复错误研究       | 知识审核及自动复验     |
| 自主升级退化       | 系统能力下降       | 独立测试及安全回退     |
| 盲测数据间接暴露   | 独立性失效         | 暴露台账及受控披露     |
| 真实交易组件误接入 | 违反产品边界       | 架构级移除执行通路     |

其中，独立审计、数据时点控制、预算原子化、沙箱隔离及任务可靠恢复属于必须优先验证的高风险架构能力。

