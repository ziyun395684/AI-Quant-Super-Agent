# 策略资产管理中心 详细规格来源摘录
适用规则：DECISIONS、PRD 优先。以下 V1.1 增强覆盖 V1.0 基础；示例、候选参数和旧 API 非最终契约。实时行情、G7-B/G8 延期；旧 G7/G8 当前要求不得执行。
# **第五部分：策略资产管理中心 V1.2**

## **十四、四级策略资产体系**

**候选策略资产库**研发中、待验证、待审计的策略V1建设

**研究级策略资产库**通过G1～G6、G7-A及独立研究级准入V1核心交付

**正式策略资产库**通过实时前瞻性验证及G8未来启用

**历史策略档案库**失败、淘汰、撤销、失效及历史版本V1建设

V1数字大屏的核心交付指标由“新增正式策略数量”调整为“新增研究级策略数量”。

正式策略数量仍保留，但标记为功能未启用，而不是用零值误导用户认为已经开展正式验证。

## **十五、研究级策略交付标准**

每个研究级策略资产必须包含完整的可复现工程包。

```
Research-Strategy-Package/
├── README.md
├── manifest.json
├── strategy/
│   ├── strategy.py
│   ├── signals.py
│   ├── position.py
│   └── risk.py
├── config/
│   └── parameters.yaml
├── environment/
│   └── requirements.lock
├── research/
│   ├── hypothesis.md
│   └── protocol.json
├── data/
│   └── snapshot_manifest.json
├── experiments/
│   └── experiment_registry.json
├── evaluation/
│   ├── performance.json
│   ├── robustness.json
│   └── statistics.json
├── audit/
│   └── controlled_audit_report.json
├── replay/
│   ├── replay_report.json
│   └── reconciliation.json
├── risk/
│   └── risk_report.json
├── tests/
└── reproduction/
    └── reproduce.md
```

交付包必须明确标记：

```
{
  "qualification": "research_grade",
  "historical_validation": "passed",
  "historical_replay": "passed",
  "forward_paper_validation": "not_performed",
  "formal_admission": "not_granted",
  "live_trading_enabled": false
}
```

以上为假设通过后的交付结构示例，不代表当前已经拥有合格策略。

受保护的盲测原始数据、密钥及未经授权的数据文件不得进入交付包。


## 增强规格
# **第一部分：策略资产管理中心 V1.1**

## **一、三大策略资产库**

正式确定三类逻辑资产库，底层共享统一的策略身份及版本体系，避免同一策略被重复登记。

**正式资产库**

# **03**

已通过八关验证的策略档案

有效 · 观察 · 暂停复审

**候选档案库**

# **08**

尚未完成正式准入的策略

研发 · 回测 · 审计 · 模拟

**历史档案库**

# **26**

历史失败及退出运行的策略

淘汰 · 撤销 · 替代 · 退役

虚构资产数量，仅用于设计演示。

资产库之间的转换由生命周期状态机控制。正式策略资格被撤销后，保留历史准入记录，但不再计入当前有效策略数量。

## **二、可比组排行榜**

正式排行榜必须先确定比较口径，再进行排序。

| 比较条件       | 要求                       |
| -------------- | -------------------------- |
| 市场及策略分类 | 相同或具备明确可比性       |
| 评价时间区间   | 一致                       |
| 初始资金及杠杆 | 统一或经过合理标准化       |
| 手续费及滑点   | 相同适用口径               |
| 数据质量       | 满足正式研究要求           |
| 评价协议       | 版本一致或经过兼容性验证   |
| 策略资格       | 默认仅当前有效资产         |
| 绩效来源       | 历史回测与实时模拟分别排名 |

跨市场策略仍然可以进行研究对比，但不得在缺乏可比性依据时生成正式优劣排名。

## **三、四维重复策略识别**

## **STRATEGY SIMILARITY**

四维相似性实验室

商品趋势 vs A股多因子

代码结构相似性

12%

策略逻辑相似性

18%

交易行为相似性

24%

净收益相似性

28%

示例平均相似度

# **20.5****%**

示例相似性较低，仍需验证共同风险暴露。

合成数据。实际重复策略判定不能仅依据四项分数的简单平均值。

系统可以自动发现疑似重复策略、建议归入同一策略家族、推荐复用已有研究成果，但不能仅凭相似度自动删除或合并策略。

## **四、完整策略交付机制**

V1.1 正式将交付划分为三个层次。

| 层次       | 交付内容                             |
| ---------- | ------------------------------------ |
| 快速导出   | Python代码、YAML及JSON参数           |
| 专业报告   | 策略说明、评价、审计、模拟盘报告     |
| 完整工程包 | 冻结工程、依赖、测试、实验及复现证据 |

每个交付包必须绑定具体策略版本，生成文件哈希清单，执行权限检查及完整性验证，并记录导出操作。

禁止将密钥、受保护盲测数据及真实交易凭据打包导出。

## **五、独立资产运行健康度**

正式增加第四种评分，避免不同评分体系之间相互混淆。

市场机会评分

# **91****/100**

是否值得研究

研发健康度

# **92****/100**

研发过程是否正常

策略质量评分

# **88****/100**

策略是否具有研究质量

资产运行健康度

# **96****/100**

正式策略是否持续有效

四种评分相互独立。任何一种评分都不能覆盖硬性风险条件及独立审计否决。

资产运行健康度的具体权重继续作为候选参数，待 PoC 校准。

## **六、策略失效管理与研发价值分析**

正式确定资产失效处理流程：

持续监控 → 衰减预警 → 保护性暂停 → 独立复审 → 恢复资格或撤销资格 → 历史归档 → 知识沉淀。

研发价值分析则需要同时统计成功和失败研究的投入。

| 研发价值指标       | 计算要求                 |
| ------------------ | ------------------------ |
| 正式策略交付数量   | 仅统计有效准入记录       |
| 单策略平均研发成本 | 包含相关失败研究投入     |
| 有效研究假设比例   | 按完整研究批次统计       |
| 重复实验减少率     | 与可比基线比较           |
| 已审核知识数量     | 不含未经验证的候选经验   |
| 知识复用效果       | 检查实际节省成本及时间   |
| 策略持续有效率     | 按准入批次及观察周期统计 |

没有合格策略时，单交付平均成本应显示不可计算，而不是显示零成本。

## **七、策略资产管理中心 V1.1 新增需求**

| 编号         | 功能                   | 优先级 |
| ------------ | ---------------------- | ------ |
| ASSET-UI-033 | 三类资产库及状态隔离   | P0     |
| ASSET-UI-034 | 可比组排行榜           | P0     |
| ASSET-UI-035 | 排名口径一致性检查     | P0     |
| ASSET-UI-036 | 四维策略相似性检测     | P0     |
| ASSET-UI-037 | 策略家族聚类           | P0     |
| ASSET-UI-038 | 完整工程及证据包导出   | P0     |
| ASSET-UI-039 | 交付包权限及完整性校验 | P0     |
| ASSET-UI-040 | 独立资产运行健康度     | P0     |
| ASSET-UI-041 | 自动失效预警及保护     | P0     |
| ASSET-UI-042 | 资格撤销及历史归档     | P0     |
| ASSET-UI-043 | 研发价值分析           | P0     |
| ASSET-UI-044 | 研发成果漏斗及成本归因 | P0     |

至此，策略资产管理中心 V1.1 的七项增强功能全部纳入设计。


## 基础规格
# **第二部分：策略资产管理中心 V1.0**

| 文档属性 | 内容                                 |
| -------- | ------------------------------------ |
| 文档名称 | 策略资产管理中心设计规格书           |
| 文档编号 | AQS-UI-ASSET-001                     |
| 文档版本 | V1.0                                 |
| 编制日期 | 2026年12月11日                       |
| 上游需求 | PRD V1.0                             |
| 产品定位 | 高质量量化策略成果管理与交付平台     |
| 准入要求 | G1～G8全部通过                       |
| 管理范围 | 策略资产、版本、交付、持续监控及淘汰 |
| 真实交易 | 严格禁止                             |

# **九、策略资产管理中心核心设计思想**

我建议将策略资产管理中心设计成一个专业的**量化策略博物馆与资产仓库**，而不是简单的策略文件列表。

每套正式策略都应拥有自己的身份证明、研究档案、完整代码、评价证据、适用范围和生命周期记录。

同时必须区分三类资产。

**正式策略资产**

通过全部八道验证关卡，具备完整交付资格。

**候选策略档案**

正在研究、评价、审计或模拟验证。

**历史策略档案**

失败、失效、退役及被替代的策略。

正式策略资产库可以为空。系统不能为了增加交付数量而降低准入标准。

# **十、策略资产管理中心高保真交互原型**

下面是本次设计的主要原型。

支持策略分类检索、绩效排序、策略详情、多策略对比、相关性分析、生命周期查看、交付包检查、失效监控、复审申请及公共群聊。

# **AI QUANT** **STRATEGY VAULT**

策略资产管理中心 / V1.0

正式资产档案

# **03**

当前有效

# **02**

暂停复审

# **01**

研发候选

# **02**

历史淘汰

# **01**

累计策略档案

# **06**

STRATEGY REGISTRY

3条记录

正式资产研发候选历史淘汰全部档案

全部市场

全部类型

按Calmar排序

商品期货中期趋势STR-001 · v1.0.0 · 60分钟正式有效年化24.8%Sharpe1.92Calmar2.95回撤8.4%A股多因子组合STR-002 · v1.0.0 · 日线正式观察年化17.3%Sharpe1.76Calmar1.88回撤9.2%商品期货价差回归STR-006 · v1.1.0 · 15分钟暂停复审年化19.2%Sharpe1.68Calmar1.60回撤12%此处仅演示筛选及排序。正式跨策略排名须先验证评价口径一致性。

SELECTED STRATEGY ASSET

## **商品期货中期趋势**

STR-001 · v1.0.0 · 商品期货

质量评分

# **88.4**

资产档案

绩效分析

多策略对比

相关性

交付证据包

生命周期

持续监控

复审管理

知识沉淀

资产状态

正式有效

策略逻辑摘要

跨商品品种趋势信号与波动率风险管理。

主要风险及限制

趋势反转及震荡行情中的连续亏损风险。

策略分类

趋势跟踪

交易周期

60分钟

验证关卡

8/8

模拟交易日

92

研发投入

¥48.6

运行健康度

96/100

 AI 研发群聊 · 10 Agent

STRATEGY VAULT V1.0 · 虚构策略资产及绩效 · 未连接真实后端

建议你重点体验正式资产与候选档案的筛选、多策略对比，以及暂停复审策略的持续监控和复审管理。

# **十一、正式桌面布局**

策略资产管理中心应采用专业资产管理平台的布局，兼顾大量策略检索和单策略深入分析。

1920×1080 正式桌面布局线框图

| 区域   | 布局  | 主要功能                       |
| ------ | ----- | ------------------------------ |
| 顶部   | 固定  | 资产数量、有效数量、淘汰及复审 |
| 左侧   | 约23% | 策略分类、搜索及排行榜         |
| 中央   | 约52% | 单策略详情、绩效及交付         |
| 右侧   | 约25% | 生命周期、监控、复审           |
| 底部   | 固定  | 数据状态及资产事件             |
| 右下角 | 悬浮  | 全局公共群聊                   |

正式系统还应支持列表视图、资产卡片视图和专业对比视图。

# **十二、正式策略资产库**

## **12.1 策略身份证明**

每套正式策略都应该拥有一张完整的数字资产身份证。

STRATEGY IDENTITY CARD

## **商品期货中期趋势**

STR-001 / v1.0.0

资产状态

正式有效

策略类别

趋势跟踪

研究市场

国内商品期货

研究周期

60分钟

策略质量评分

88.4 / 100

独立审计

示例已通过

模拟验证

92个交易日

正式准入

G8 示例通过

代码版本

v1.0.0

风险等级

按专项协议评价

适用范围

符合预注册流动性、风险、成本及市场制度要求的指定商品期货研究范围。

已知局限

震荡行情、趋势快速反转及交易成本上升可能导致表现恶化。

虚构策略身份证明，不代表真实合格策略。

## **12.2 资产核心字段**

| 字段                  | 说明                 |
| --------------------- | -------------------- |
| asset_id              | 正式策略资产唯一编号 |
| strategy_family_id    | 策略研究谱系         |
| strategy_version_id   | 当前登记版本         |
| strategy_name         | 策略名称             |
| strategy_category     | 策略分类             |
| market                | 适用市场             |
| instruments           | 适用标的             |
| timeframe             | 交易周期             |
| strategy_summary      | 策略逻辑摘要         |
| applicable_conditions | 适用条件             |
| limitations           | 已知局限             |
| quality_score         | 正式策略质量评分     |
| evaluation_report_id  | 评价报告             |
| audit_report_id       | 独立审计报告         |
| paper_report_id       | 模拟盘报告           |
| admission_id          | G8准入记录           |
| code_hash             | 冻结代码哈希         |
| package_id            | 完整交付包           |
| asset_status          | 当前资产状态         |
| monitoring_status     | 持续监控状态         |
| admitted_at           | 正式准入时间         |
| next_review_at        | 下次复审时间         |
| knowledge_refs        | 关联研究知识         |

资产编号与策略版本编号必须分离。同一个策略谱系可以拥有多个历史正式版本，但每个版本都需要自己的准入证据。

# **十三、策略分类及智能检索**

策略分类不应该仅依靠 AI 生成的策略名称。

建议采用多维标签体系。

| 分类维度 | 分类示例                                 |
| -------- | ---------------------------------------- |
| 市场     | A股、商品期货、金融期货                  |
| 研究周期 | Tick、秒级、分钟、小时、日线             |
| 策略逻辑 | 趋势、动量、反转、突破、统计套利、多因子 |
| 交易方向 | 多头、空头、多空                         |
| 持仓周期 | 日内、隔夜、短周期、中周期               |
| 市场状态 | 趋势、震荡、高波动、低波动               |
| 数据需求 | OHLCV、Tick、Level 2、基本面             |
| 风险特征 | 波动风险、尾部风险、流动性风险           |
| 资金容量 | 经验证的容量区间                         |
| 生命周期 | 候选、有效、观察、暂停、淘汰             |
| 研发来源 | AI自主、人工指导、人机协作               |
| 审计状态 | 待审计、通过、否决、复审                 |

## **13.1 智能检索功能**

除了普通筛选，还应支持自然语言查询。

例如：

> @策略管理，帮我找出所有已经正式准入、适用于国内商品期货、交易周期在15分钟到60分钟之间、交易成本敏感性较低的策略。

系统首先将自然语言转换为结构化查询条件，再从真实资产数据库检索。

AI 不得凭记忆编造不存在的策略，也不能将候选策略混入正式策略查询结果。

# **十四、专业策略绩效排行榜**

我建议排行榜默认不以年化收益作为唯一排序依据。

系统应提供多个独立榜单。

## **STRATEGY PERFORMANCE**

示例排行榜

当前有效

Calmar榜

# **0****1**

商品期货中期趋势

正式有效

# **2.95**

# **0****2**

A股多因子组合

正式观察

# **1.88**

虚构数据排序演示。正式榜单必须在相同或经过验证的可比评价条件下生成。

## **14.1 正式榜单规划**

| 榜单           | 排序依据                 |
| -------------- | ------------------------ |
| 综合质量榜     | 八维正式评价             |
| 风险调整收益榜 | Sharpe                   |
| 收益回撤效率榜 | Calmar                   |
| 下行风险收益榜 | Sortino                  |
| 稳健性榜       | 稳健性专项评分           |
| 样本外表现榜   | 可比样本外绩效           |
| 实时模拟表现榜 | 可比前瞻性模拟绩效       |
| 低风险榜       | 最大回撤及尾部风险       |
| 资金容量榜     | 经验证的可执行容量       |
| 研发效率榜     | 研发成本、时间及有效成果 |

不同市场、不同杠杆、不同时间区间的策略不能简单混合排名。

正式系统默认先按市场、策略类别及评价协议划分可比组，再在组内进行排名。

# **十五、多策略深度对比中心**

与研发工作台中的多版本对比不同，这里主要比较不同策略之间的质量及风险特征。

MULTI-STRATEGY COMPARISON

合成对比数据

商品期货中期趋势

A股多因子组合

商品期货价差回归

八维雷达图仅用于视觉设计，未执行真实策略比较。

正式对比内容包括净值、回撤、八维评价、收益分布、交易成本、市场状态表现、容量、风险暴露、相关性及研究成本。

支持选择一个基准策略，展示其他策略相对基准的指标变化。

# **十六、策略相关性与重复策略识别**

这是策略资产管理中心中非常重要的资产质量控制功能。

AI 可能研发出许多名称不同、参数不同，但实际逻辑高度相似的策略。

系统不能把这些策略全部视为独立创新成果。

## **16.1 四维策略相似性**

| 相似性维度 | 检查内容                 |
| ---------- | ------------------------ |
| 代码相似性 | 策略代码及调用结构       |
| 逻辑相似性 | 信号、特征及风险机制     |
| 行为相似性 | 持仓、交易方向及交易时点 |
| 收益相似性 | 净收益序列及风险暴露     |

## **16.2 策略聚类可视化**

STRATEGY CLUSTER MAP

合成聚类示意

示意图展示策略族群，不代表实际聚类结果。

正式系统可以利用代码结构、策略特征、持仓行为和收益相关性建立策略家族。

但相关性较高不一定意味着策略重复，相关性较低也不一定意味着存在独立收益来源。因此，重复策略识别应综合多维证据，由策略管理 Agent 提出结论并接受审核。

# **十七、完整策略交付中心**

我认为正式策略的最终交付物不应该只是一份 Python 文件。

它必须是一套能够独立阅读、运行、验证和复现的完整策略工程。

## **STR-001-v1.0.0.zip**

正式策略交付包结构规范

README.md

策略使用说明及适用范围

manifest.json

文件哈希、签署及版本清单

strategy/

完整冻结策略源代码

config/

策略参数及风险配置

environment/

依赖及运行环境锁定

research/

研究假设、评价协议及迭代历史

backtest/

历史回测、净值及成交记录

evaluation/

八维评价及统计检验

robustness/

样本外及稳健性证据

audit/

授权范围内的独立审计报告

paper_trading/

实时模拟验证报告

risk/

风险画像、容量及适用限制

reproduction/

复现脚本及验证方法

knowledge/

已审核研究经验及证据引用

正式交付前必须执行完整性及权限检查。

## **17.1 导出类型**

| 导出方式       | 交付内容                   |
| -------------- | -------------------------- |
| 完整策略包 ZIP | 全部授权策略工程及证据     |
| Python 源代码  | 冻结版本策略代码           |
| YAML / JSON    | 参数及配置                 |
| PDF            | 策略说明、评价及审计报告   |
| HTML           | 可交互的策略分析报告       |
| CSV / Parquet  | 授权范围内的实验及成交数据 |
| 复现环境       | 依赖锁定及运行说明         |
| 证据清单       | 文件哈希及研究血缘         |

策略交付包不得包含 API 密钥、真实交易凭据、未授权行情及受保护的独立盲测数据。

# **十八、策略参数管理与导出**

## **STRATEGY PARAMETERS**

冻结配置示例

momentum_window

20

动量计算窗口

volatility_window

30

波动率计算窗口

risk_budget

0.01

示例风险预算

max_position

5

示例最大模拟持仓

cost_filter

true

交易成本过滤

正式策略参数为只读冻结版本。

复制示例 JSON 参数复制示例 YAML 参数参数仅用于展示导出交互，不是实际可运行的策略配置。

人工可以复制正式策略并创建新的研究分支，但不能直接修改正式资产中的冻结参数。

# **十九、策略全生命周期管理**

正式策略资产管理必须具备完整的状态机。

策略资格可失效，历史研究成果永久保留在授权的档案体系中。

## **19.1 生命周期状态定义**

| 状态     | 含义                         |
| -------- | ---------------------------- |
| 研发候选 | 尚未完成全部验证             |
| 待审计   | 等待独立验证                 |
| 模拟验证 | 正在执行G7                   |
| 待准入   | 等待G8最终签署               |
| 正式有效 | 已准入且资格有效             |
| 正式观察 | 资格有效，但存在需关注的异常 |
| 暂停复审 | 暂停新增风险及正常使用资格   |
| 资格撤销 | 不再满足正式资产标准         |
| 已替代   | 已有新版本接替               |
| 主动退役 | 基于管理决策退出使用         |
| 已淘汰   | 研发或验证失败               |
| 已归档   | 保留完整历史研究记录         |

主动退役、资格撤销和研发失败必须区分，不能全部归类为策略逻辑无效。

# **二十、正式策略持续监控中心**

正式策略通过 G8 后，应进入持续模拟运行和独立复审机制。

## **ASSET HEALTH MONITOR**

虚构监控快照

商品期货中期趋势

正常

资产运行健康度

## **96****/100**

近期滚动Sharpe示例

1.78

A股多因子组合

观察

资产运行健康度

## **72****/100**

近期滚动Sharpe示例

1.21

商品期货价差回归

暂停复审

资产运行健康度

## **48****/100**

近期滚动Sharpe示例

0.42

资产运行健康度不同于研发健康度及策略质量评分，具体评分规则尚待校准。

## **20.1 资产运行健康度**

建议新增一个专门用于正式策略的运行健康度模型。

| 评价维度         | 候选权重 |
| ---------------- | -------- |
| 实时绩效稳定性   | 25%      |
| 风险控制状态     | 25%      |
| 交易执行质量     | 15%      |
| 数据及运行稳定性 | 15%      |
| 审计证据有效性   | 20%      |

该评分只用于监控和资源排序，不能替代独立审计。

重大风险、有效审计否决或证据失效必须强制阻断资产资格，即使健康度分数仍然很高。

## **20.2 持续监控内容**

| 监控对象   | 主要检查                   |
| ---------- | -------------------------- |
| 策略绩效   | 滚动收益、Sharpe、回撤     |
| 信号质量   | 单笔期望及信号分布         |
| 成交质量   | 滑点、延迟、成交率         |
| 市场环境   | 波动率、趋势及结构变化     |
| 策略相关性 | 重复风险暴露               |
| 数据质量   | 数据完整性及来源变化       |
| 代码及依赖 | 冻结版本一致性             |
| 审计证据   | 有效期及失效事件           |
| 市场制度   | 费率、交易规则及保证金变化 |
| 运行成本   | 数据、计算及维护投入       |

# **二十一、失效策略淘汰机制**

策略淘汰必须基于证据，而不是因为最近几天收益不佳就立即删除。

## **21.1 失效原因分类**

![Chart](data:image/png;base64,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)

虚构统计数据。版本替代属于生命周期退出，不一定属于策略失效。

## **21.2 淘汰决策规则**

| 情况             | 处理           |
| ---------------- | -------------- |
| 短期轻微表现下降 | 观察           |
| 持续偏离预期     | 预警及原因分析 |
| 重大风险异常     | 保护性暂停     |
| 审计证据失效     | 暂停并重新审计 |
| 独立复审不通过   | 撤销正式资格   |
| 新版本替代旧版本 | 标记已替代     |
| 研究价值消失     | 退役或淘汰归档 |

正式策略失效后，系统必须保留原始策略代码、参数、准入记录、历史表现、失效证据及复审报告。

不能通过删除失败资产来美化策略库的整体表现。

# **二十二、重新审计与资格恢复**

## **ASSET REVALIDATION**

资格恢复模拟器

**商品期货价差回归**

STR-006 · v1.1.0

初始状态：暂停复审

原策略及历史证据完整

衰减原因已经独立确认

必要的重新验证全部通过

风险及市场条件重新满足

独立复审报告及签署有效

模拟存在有效审计否决

资格恢复条件

# **1****/5**

## **禁止恢复正式资格**

仅演示规则。真实系统不能通过前端勾选条件解除否决，必须由独立审计服务提交有效证据。

重新审计需要区分两种情况。

原策略代码及参数未改变，可以依据预注册复审协议重新确认其有效性；如果修改了策略代码、参数或核心逻辑，则必须创建新版本，重新执行受影响的验证关卡，不能直接恢复原版本资格。

# **二十三、策略知识沉淀机制**

这一模块将与下一阶段的长期记忆与自主进化中心深度联动。

策略资产不只是代码资产，也是研究知识资产。

**成功策略经验**有效逻辑及适用条件

**失败策略经验**失效原因及研究限制

**策略管理 Agent**提取候选研究知识

**独立知识审核**证据、适用范围及可信度

**长期研究知识库**版本化、可检索、定期重新验证

**后续自主研发**复用经验，减少重复实验及研发成本

## **23.1 策略知识类型**

| 知识类别     | 示例                     |
| ------------ | ------------------------ |
| 市场知识     | 某类市场状态下的统计现象 |
| 策略逻辑知识 | 特定信号的适用条件       |
| 参数知识     | 经验证的稳定参数区域     |
| 风险知识     | 策略失效及尾部风险特征   |
| 成本知识     | 特定交易频率下的成本限制 |
| 工程知识     | 成交模型及市场规则处理   |
| 失败知识     | 已验证无效的研究方向     |
| 组合知识     | 重复风险及相关性特征     |

## **23.2 知识档案示意**

STRATEGY KNOWLEDGE

KN-028 · 示例

## **短周期策略成本敏感性研究经验**

候选知识内容

部分短周期均值回归策略的毛收益可能无法覆盖保守成交成本，应在研究初期执行成本可行性筛选。

证据来源

STR-005 / v0.2.1 / G5失败报告

适用范围

对应研究市场、周期及成本情景，不得直接推广至所有均值回归策略。

知识状态

候选知识 · 待独立审核

独立验证次数

# **待验证**

知识可信度

# **未确定**

只有经过证据审核的经验才能成为正式研究知识。

AI 的解释、推测及未经验证的研究结论，必须保持候选状态。

# **二十四、策略资产研发价值分析**

除了策略自身的绩效，我建议增加一个研发成果价值分析模块。

它用于回答：整个 AI 团队消耗了多少资源，最终产生了多少真正合格的成果。

## **RESEARCH VALUE ANALYTICS**

虚构累计统计

累计研发项目

## **120**

正式交付版本

## **12**

累计研发成本

## **¥1,280**

单交付平均成本

## **¥106.67**

已审核研究知识

## **86**

知识复用次数

## **312**

研发成果漏斗

120

研究立项

82

完成基础回测

46

通过样本外

30

通过稳健性

21

通过独立盲测

14

通过模拟盘

12

正式交付

单交付平均成本包含该统计范围内成功及失败研究投入。漏斗为虚构同批次示例。

这个模块不应该成为 AI 的强制绩效考核指标。

如果某个月没有任何策略满足严格标准，AI 应如实报告零交付，而不是为了提高成功率而降低评价门槛。

# **二十五、核心数据模型**

| 数据对象            | 主要职责           |
| ------------------- | ------------------ |
| StrategyAsset       | 正式策略资产身份   |
| StrategyFamily      | 策略谱系及家族     |
| AssetVersion        | 资产版本及冻结证据 |
| AssetClassification | 多维策略分类       |
| AssetAdmission      | 正式准入记录       |
| AssetPackage        | 交付包及文件清单   |
| AssetPerformance    | 指定评价口径的绩效 |
| AssetMonitoring     | 持续运行监控       |
| AssetHealthSnapshot | 运行健康度快照     |
| AssetCorrelation    | 策略相关性         |
| StrategySimilarity  | 多维相似性         |
| AssetLifecycleEvent | 生命周期变更记录   |
| AssetReview         | 定期及异常复审     |
| AssetRetirement     | 退役及淘汰档案     |
| KnowledgeReference  | 关联研究知识       |
| ExportRecord        | 导出操作及权限记录 |

## **25.1 正式资产数据结构示例**

```
{
  "asset_id": "STR-001",
  "strategy_family_id": "FAMILY-001",
  "strategy_version": "v1.0.0",
  "strategy_name": "商品期货中期趋势",
  "market": "commodity_futures",
  "category": "trend_following",
  "timeframe": "60m",
  "asset_status": "active",
  "quality_score": 88.4,
  "admission": {
    "passed_gates": 8,
    "required_gates": 8,
    "audit_report_id": "AUD-004",
    "paper_report_id": "PAPER-002"
  },
  "monitoring": {
    "health_score": 96,
    "decay_status": "normal"
  },
  "package_status": "available",
  "live_trading_enabled": false,
  "is_demo": true
}
```

正式数据结构还必须包含真实代码哈希、协议版本、评价区间、审计签署及证据完整性状态。

# **二十六、前后端接口规范**

| 接口                               | 用途           |
| ---------------------------------- | -------------- |
| GET `/api/assets`                  | 策略资产列表   |
| GET `/api/assets/{id}`             | 资产身份证明   |
| GET `/api/assets/{id}/versions`    | 历史资产版本   |
| GET `/api/assets/{id}/performance` | 绩效数据       |
| GET `/api/assets/{id}/evaluation`  | 正式评价报告   |
| GET `/api/assets/{id}/audit`       | 授权审计结论   |
| GET `/api/assets/{id}/monitoring`  | 持续监控       |
| GET `/api/assets/{id}/lifecycle`   | 生命周期记录   |
| GET `/api/assets/{id}/reviews`     | 复审历史       |
| GET `/api/assets/{id}/knowledge`   | 研究知识关联   |
| GET `/api/assets/{id}/package`     | 交付包信息     |
| GET `/api/assets/ranking`          | 可比策略排行榜 |
| GET `/api/assets/correlation`      | 相关性分析     |
| GET `/api/assets/similarity`       | 策略相似性     |
| POST `/api/assets/comparisons`     | 策略对比申请   |
| POST `/api/assets/export-requests` | 资产导出申请   |
| POST `/api/audit-reviews`          | 独立复审申请   |
| WS `/ws/events`                    | 统一实时事件   |

不提供直接修改正式资产资格的普通前端接口。

## **26.1 刷新机制**

| 数据内容       | 刷新方式                 |
| -------------- | ------------------------ |
| 正式资产列表   | 准入及状态变更事件       |
| 资产绩效       | 新评价报告生成           |
| 排行榜         | 可比评价数据更新         |
| 持续监控       | 实时事件及定期计算       |
| 运行健康度     | 关键事件及候选30秒周期   |
| 策略相关性     | 新共同收益数据及定期计算 |
| 衰减预警       | 立即推送                 |
| 资格暂停或撤销 | 立即推送                 |
| 复审状态       | 实时事件                 |
| 交付包         | 新版本生成后             |
| 历史资产报告   | 不可变快照               |
| 研究知识       | 知识审核完成后           |

# **二十七、策略资产管理中心组件清单**

| 编号        | 组件             | 优先级 |
| ----------- | ---------------- | ------ |
| ASSET-UI-01 | 全局资产统计     | P0     |
| ASSET-UI-02 | 正式策略资产库   | P0     |
| ASSET-UI-03 | 候选策略档案     | P0     |
| ASSET-UI-04 | 历史淘汰档案     | P0     |
| ASSET-UI-05 | 策略分类及标签   | P0     |
| ASSET-UI-06 | 多维策略检索     | P0     |
| ASSET-UI-07 | 自然语言资产查询 | P0     |
| ASSET-UI-08 | 策略身份证明     | P0     |
| ASSET-UI-09 | 策略绩效排行榜   | P0     |
| ASSET-UI-10 | 专业绩效分析     | P0     |
| ASSET-UI-11 | 多策略深度对比   | P0     |
| ASSET-UI-12 | 八维评价对比     | P0     |
| ASSET-UI-13 | 策略相关性矩阵   | P0     |
| ASSET-UI-14 | 多维策略相似性   | P1     |
| ASSET-UI-15 | 策略家族聚类图   | P1     |
| ASSET-UI-16 | 完整策略交付包   | P0     |
| ASSET-UI-17 | 源代码导出       | P0     |
| ASSET-UI-18 | 参数配置导出     | P0     |
| ASSET-UI-19 | 证据完整性检查   | P0     |
| ASSET-UI-20 | 策略版本管理     | P0     |
| ASSET-UI-21 | 生命周期管理     | P0     |
| ASSET-UI-22 | 资产运行健康度   | P0     |
| ASSET-UI-23 | 持续模拟监控     | P0     |
| ASSET-UI-24 | 失效及衰减预警   | P0     |
| ASSET-UI-25 | 资格撤销及淘汰   | P0     |
| ASSET-UI-26 | 独立重新审计     | P0     |
| ASSET-UI-27 | 资格恢复检查     | P0     |
| ASSET-UI-28 | 策略知识沉淀     | P0     |
| ASSET-UI-29 | 研究证据血缘     | P0     |
| ASSET-UI-30 | 研发价值分析     | P1     |
| ASSET-UI-31 | 公共群聊联动     | P0     |
| ASSET-UI-32 | 资产导出审计     | P0     |

# **二十八、产品验收标准**

## **策略资产中心验收清单**

## **0****/****42**

正式资产准入

0/6

只有G1～G8全部通过的版本能够正式登记

有效审计否决阻止资产准入

候选策略与正式策略严格区分

正式资产绑定不可变策略版本

允许正式策略库为空

暂停或撤销资格后不得冒充当前有效资产

分类检索及排名

0/6

支持多市场多维标签筛选

自然语言查询基于真实数据库

不可比策略不进行误导性正式排名

缺失指标不使用虚假默认值

排行榜正确区分有效与历史资产

筛选及排序结果与后台一致

策略对比与相关性

0/6

多策略对比使用正确评价版本

收益序列时间区间正确对齐

相关性由确定性程序计算

不同策略状态明确标记

重复策略识别关联多维证据

组合分析不产生真实交易指令

交付与导出

0/6

策略交付包包含完整必要文件

代码及参数哈希校验通过

评价审计及模拟报告版本一致

导出包不包含密钥及盲测原始数据

复现脚本通过规定测试

导出操作具有完整审计记录

生命周期及持续监控

0/6

资产状态机符合权限及验证规则

衰减异常触发预警及复审

重大风险阻断新增模拟风险

失效策略保留全部历史档案

版本替代与策略失败明确区分

证据失效能够触发重新验证

复审及知识管理

0/6

原否决在复审期间保持有效

恢复资格需要独立有效证据

修改代码及参数创建新版本

候选知识与正式知识明确区分

知识关联真实研究证据

失败知识不会被自动推广为普遍事实

交互及系统安全

0/6

资产切换不混用版本数据

公共群聊关联正确资产

历史报告不可直接覆盖

未授权导出及操作全部拒绝

断线恢复及事件去重正确

系统不存在真实资金交易通路

复制验收记录42项功能验收要求，当前均待真实系统开发及测试。

## **非功能性验收目标**

| 项目             | 建议目标             |
| ---------------- | -------------------- |
| 首屏加载         | ≤3秒                 |
| 缓存资产切换     | ≤300ms               |
| 普通事件展示     | ≤3秒                 |
| 重大风险事件展示 | ≤1秒                 |
| 大规模资产检索   | 支持分页及索引查询   |
| 证据完整性       | 全部必要文件通过校验 |
| 未授权操作       | 全部拒绝             |
| 资产状态一致性   | 与后端权威状态一致   |
| 历史档案         | 不可直接覆盖         |
| 长时间运行       | 连续72小时稳定性测试 |

