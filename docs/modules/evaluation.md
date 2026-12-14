# 专业策略评价中心 详细规格来源摘录
适用规则：DECISIONS、PRD 优先。以下 V1.1 增强覆盖 V1.0 基础；示例、候选参数和旧 API 非最终契约。实时行情、G7-B/G8 延期；旧 G7/G8 当前要求不得执行。

## 增强规格
# **第一部分：专业策略评价中心 V1.1**

## **一、统一底线与分类专项评价标准**

正式系统采用三级评价协议。

| 层级            | 制定者                 | 作用             |
| --------------- | ---------------------- | ---------------- |
| L1 全局硬性底线 | 人工管理者             | 所有策略必须遵守 |
| L2 分类评价标准 | AI提出，按授权规则审核 | 针对不同策略类型 |
| L3 项目专项标准 | 策略研究Agent          | 针对具体研究假设 |

三级标准必须在正式实验前锁定。AI 可以增加更严格的要求，但不得降低上级标准。

### **1.1 分类评价标准交互原型**

## **EVALUATION PROTOCOL**

分类评价协议

策略类型

日内趋势策略

| 指标          | 统一底线 | 分类标准 |
| ------------- | -------- | -------- |
| Sharpe        | ≥1.50    | ≥1.80    |
| Calmar        | ≥1.50    | ≥1.80    |
| 最大回撤      | ≤15%     | ≤12%     |
| Sortino       | ≥2.00    | ≥2.20    |
| Profit Factor | ≥1.30    | ≥1.40    |

**专项验证要求**

交易时段收益分布

趋势与震荡市场分组

成交延迟敏感性

日内风险暴露

正式实验启动后，评价协议不可直接修改。

具体数值为候选阈值，尚未经过PoC校准，不代表已经批准的正式准入标准。

如果策略同时属于多个分类，例如短线统计套利组合，则适用标准应在实验前明确合并，不能在实验结束后选择最容易通过的分类。

## **二、统计可信度增强模块**

V1.1 将统计可信度从辅助分析提升为必要评价环节。

| 检验项目   | 核心用途         | 必要输入                     |
| ---------- | ---------------- | ---------------------------- |
| PSR        | 夏普统计可信度   | 收益序列、基准夏普           |
| DSR        | 修正策略选择偏差 | 收益分布、试验数量及相关信息 |
| PBO        | 检查回测过拟合   | 完整候选策略表现矩阵         |
| 多重检验   | 控制假阳性       | 全部相关研究尝试             |
| Bootstrap  | 估计指标不确定性 | 收益序列及抽样协议           |
| 有效样本量 | 修正样本依赖     | 自相关及交易依赖信息         |
| 置信区间   | 衡量估计误差     | 对应指标及统计方法           |

### **2.1 统计检验控制台**

STATISTICAL VALIDATION

虚构报告 STAT-085

相关研究尝试

# **128**

有效试验数估计

# **42**

收益样本

# **756**

PSR

示例达标

## **97.2%**

DSR

示例未达标

## **91.8%**

PBO

示例达标

## **18.6%**

多重检验校正

证据不足

## **待完成**

Bootstrap置信区间

等待数据

## **待计算**

统计可信度尚未通过

即使历史绩效较好，必要统计检验未完成或不达标，也不能正式准入。

所有统计数值均为虚构演示，未执行实际DSR或PBO计算。

如果某种统计方法不适用于特定策略，必须由独立审计依据预注册规则确认适用性，并采用能够支持同等验证目标的替代方法。不得由研发 Agent 自行宣布豁免。

## **三、独立资金容量分析中心**

对于短线策略，我建议不仅评价策略能否盈利，还要评价它在不同资金规模下是否仍具备可执行性。

## **CAPACITY ANALYSIS**

资金容量模拟器

模拟资金规模

# **200****万元**

市场流动性情景

低流动性

正常

高流动性

冲击成本系数

1.0×

基准净收益

# **18.6%**

额外冲击成本

# **3.11****%**

情景净收益

# **15.49****%**

横轴：资金规模（万元）。采用假设的平方根冲击模型，仅演示交互，不构成真实容量估计。

正式容量报告应包含订单参与率、平均成交量、市场深度、冲击成本、成交率、资金利用率、保证金峰值及不同资金规模下的完整回测结果。

容量分析必须记录模型假设、适用市场、数据精度和可信区间。只有分钟数据时，不能假装已经精确模拟逐笔盘口成交。

## **四、策略相关性与组合风险分析**

未来如果 AI 研发出二十套策略，但其中十八套都依赖相同的市场趋势，那么我们实际拥有的独立收益来源可能非常有限。

因此，V1.1 正式增加组合风险分析。

## **PORTFOLIO RISK LAB**

组合风险模拟

模拟极端行情下相关性上升

**模拟组合资金分配**

股指动量

20.0%

商品趋势

20.0%

波动突破

20.0%

统计套利

20.0%

多因子

20.0%

估算组合年化波动率

# **11.94%**

最大单策略权重

# **20.0%**

资金权重自动归一化。相关系数及波动率为虚构输入，仅用于演示组合风险计算。

正式系统还需要提供滚动相关性、下跌行情相关性、尾部依赖、行业与品种集中度、风险贡献、共同因子暴露、组合最大回撤及保证金压力测试。

V1.1 只提供研究与模拟环境中的组合分析，不产生真实资金配置或交易指令。

## **五、完整评价报告与研究证据包**

每次正式评价都应生成一份可阅读的报告，以及一套能够支持独立复现的机器可读证据包。

## **EVAL-R001-v0.3.2.zip**

正式评价证据包目录规范

manifest.json

文件哈希、版本、来源及证据索引

evaluation_report.pdf

完整人工阅读报告

evaluation_report.json

机器可读评价结果

protocol/

预注册评价协议及分类标准

strategy/

冻结代码、参数及依赖版本

experiments/

全部相关实验及失败记录

performance/

净值、回撤、成交及绩效

statistics/

DSR、PBO及多重检验

robustness/

参数扰动及压力测试

capacity/

资金容量分析

portfolio/

相关性及组合风险分析

audit_refs/

授权范围内的审计报告引用

reproduction/

运行环境、复现脚本及说明

证据包必须支持完整性检查。对于受数据授权限制的原始行情，以及受保护的独立盲测数据，只能导出允许公开的引用和验证凭证，不能为了方便复现而突破权限边界。

## **六、评价中心 V1.1 新增需求编号**

| 编号     | 功能需求               | 优先级 |
| -------- | ---------------------- | ------ |
| EVAL-025 | 分类专项评价协议       | P0     |
| EVAL-026 | 多层评价标准约束       | P0     |
| EVAL-027 | 实验前协议锁定         | P0     |
| EVAL-028 | 完整试验集合统计检验   | P0     |
| EVAL-029 | 统计方法适用性审查     | P0     |
| EVAL-030 | 独立资金容量分析       | P0     |
| EVAL-031 | 策略收益相关性分析     | P0     |
| EVAL-032 | 组合风险及集中度分析   | P0     |
| EVAL-033 | 极端相关性压力测试     | P0     |
| EVAL-034 | 完整评价报告生成       | P0     |
| EVAL-035 | 可复现研究证据包       | P0     |
| EVAL-036 | 证据包完整性及权限检查 | P0     |

至此，专业策略评价中心 V1.1 的五项增强功能全部纳入正式设计。


## 基础规格
# **第二部分：专业策略评价中心 V1.0**

| 文档属性 | 内容                                     |
| -------- | ---------------------------------------- |
| 文档名称 | 专业策略评价中心设计规格书               |
| 文档编号 | AQS-UI-EVAL-001                          |
| 文档版本 | V1.0                                     |
| 编制日期 | 2026年12月11日                           |
| 上游需求 | PRD V1.0、数字大屏 V3.1、研发工作台 V1.1 |
| 核心目标 | 科学、客观、可复现地评价策略             |
| 评价体系 | 八维评价、硬性底线、八道验证关卡         |
| 适用市场 | A股、国内商品及金融期货                  |

## **六、评价中心的核心设计思想**

我不建议把评价中心做成一个简单的收益排行榜。

一套专业量化策略至少需要回答六个问题：

1. **收益能力**：策略扣除真实交易成本后是否具有正向收益能力？
2. **风险代价**：取得这些收益承担了多少风险？
3. **泛化能力**：策略离开原始研发数据后是否仍然有效？
4. **稳健程度**：参数、成本和市场环境发生变化后是否失效？
5. **统计可信度**：收益是否可能只是大量试验产生的偶然结果？
6. **实际可行性**：策略是否符合真实市场制度、流动性和执行约束？

评价中心必须将三种评分严格区分。

**研究机会评分**

# **91**

判断是否值得研究

**研发健康度**

# **92**

判断研发过程是否正常

**策略质量评分**

# **76.5**

判断策略的综合质量

虚构示例。三种评分具有不同含义，不可相互替代。

即使研究机会评分很高、研发过程十分健康，最终策略仍然可能被独立审计淘汰。

# **七、专业策略评价中心高保真交互原型**

以下原型支持切换策略、切换评价模块、查看八维评价、调整成本压力情景、比较样本内外表现，以及打开公共群聊。

为避免此前的内联可视化运行错误，继续采用原生交互组件实现。

# **AI QUANT** **EVALUATION LAB**

专业策略评价中心 / V1.0 PROTOTYPE

独立评价

选择评价对象

R-001 · 股指期货日内动量

## **股指期货日内动量**

IF · 5min · v0.3.2

样本外验证中

演示综合评分

# **76.8** **/100**

年化收益

# **18.60%**

Sharpe 夏普

# **1.82**

Calmar 卡玛

# **2.14**

最大回撤

# **8.70%**

Sortino

# **2.36**

Profit Factor

# **1.48**

综合评价

收益分析

风险分析

样本外

稳健性

统计检验

交易分析

准入检查

## **综合评价**

v0.3.2

收益能力权重 10%80风险调整收益权重 20%85风险控制权重 15%83交易质量权重 5%72策略稳健性权重 15%78样本外表现权重 15%65交易可行性权重 10%85统计可信度权重 10%58

**风险调整收益** **·** **85****分**

检查夏普、卡玛、索提诺等风险调整指标。

复制示例评价摘要

 AI 研发群聊 · 10 Agent

EVALUATION LAB V1.0 · 虚构数据 · 非正式评价报告 · 禁止实盘

建议你重点体验三个地方：切换不同策略观察八维质量差异，在稳健性页面调整成本倍数，以及在准入检查页面查看为什么高收益策略也可能被淘汰。

# **八、正式评价中心桌面布局**

评价中心应当比数字大屏更加专业，减少装饰性内容，将空间主要留给量化图表、评价证据和指标对比。

1920×1080 专业评价中心桌面布局线框图

| 区域       | 布局建议                       |
| ---------- | ------------------------------ |
| 顶部       | 策略、版本、实验及评价协议选择 |
| 核心指标栏 | 收益、夏普、卡玛、回撤等       |
| 左侧导航   | 各专业评价模块                 |
| 中央工作区 | 专业图表、数据表格、统计报告   |
| 右侧       | 八维评分、硬性标准、评价结论   |
| 底部       | 数据血缘、评价口径、报告导出   |
| 右下角     | 全局悬浮公共群聊               |

中央图表支持最大化、时间区间缩放、十字光标、多图联动及数据导出。

# **九、八维评价引擎详细设计**

继续沿用此前讨论的候选权重。

### **八维策略评价权重**

收益能力

10%

风险调整收益

20%

风险控制

15%

交易质量

5%

策略稳健性

15%

样本外表现

15%

交易可行性

10%

统计可信度

10%

综合评分公式：

\[ Q=\sum_{i=1}^{8}w_iS_i \]

其中 \(S_i\) 为各维度归一化后的评分，权重之和为1。

但真正的技术难点不是加权求和，而是如何将不同指标转换成科学、合理、可比较的维度分数。

## **9.1 指标归一化规则**

每项指标应预先定义最低可接受值、目标值、优秀值、指标方向及归一化函数。

以 Sharpe 为例，可以采用候选分段评分函数。

**Sharpe 归一化评分示例**

实际 Sharpe

# **1.82**

指标评分

# **69.6****/100**



0

1.5

2.5

4

候选评分函数，仅用于展示归一化机制，不是已批准的正式评价标准。

不同指标不能使用完全相同的归一化方式。例如最大回撤越低通常越好，而交易频率并非越高越好，胜率也不能脱离盈亏比单独评价。

## **9.2 缺失数据处理**

正式评价必须同时记录：

| 字段              | 含义                         |
| ----------------- | ---------------------------- |
| observed_score    | 已获得的维度评分             |
| coverage_ratio    | 已完成评价的权重覆盖率       |
| provisional_score | 临时综合评分                 |
| final_score       | 全部必要评价完成后的最终评分 |
| missing_metrics   | 尚未完成的指标               |
| blocking_reasons  | 阻止正式评价的原因           |

缺失统计检验、样本外数据或独立验证结果时，不允许直接赋予满分，也不允许悄悄删除相关权重后将临时评分作为最终评分发布。

# **十、专业收益与风险分析**

## **10.1 核心绩效指标体系**

| 分类         | 主要指标                               |
| ------------ | -------------------------------------- |
| 收益         | 累计收益、年化收益、超额收益、单笔期望 |
| 风险调整收益 | Sharpe、Calmar、Sortino、Omega         |
| 回撤         | 最大回撤、平均回撤、持续期、恢复期     |
| 波动风险     | 年化波动率、下行波动率                 |
| 尾部风险     | VaR、CVaR、最大单日亏损                |
| 交易质量     | 胜率、盈亏比、PF、连续亏损次数         |
| 资金效率     | 资金利用率、保证金占用、换手率         |
| 风险暴露     | 多空、品种、行业、市场状态暴露         |

所有指标均由独立的确定性程序计算，不让大模型直接估算。

## **10.2 核心指标计算口径**

夏普比率：

\[ Sharpe=\frac{\overline{r-r_f}}{\sigma(r-r_f)}\sqrt{N} \]

卡玛比率：

\[ Calmar=\frac{CAGR}{|MDD|} \]

最大回撤：

\[ MDD=\max_t\left(1-\frac{V_t}{\max_{s\le t}V_s}\right) \]

盈利因子：

\[ PF=\frac{\text{盈利交易总利润}}{|\text{亏损交易总亏损}|} \]

正式评价采用每日盯市净权益序列，统一处理交易成本、资金流入流出、期货保证金及交易日历。年化因子、无风险利率和评价周期必须记录。

分母为零、权益非正、样本量不足等情况应返回明确的不可计算状态，而不是制造一个极高的指标。

## **10.3 收益来源分析**

![Chart](data:image/png;base64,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MAIO4Bt2wTxcEzABEzABEzCB6SDgUZjApAg4gJ8UeR/XBEzABEzABEzABEzABDaDgAP4zYA2XZt4NCZgAiZgAiZgAiZgAm0i4AC+TVfb52oCJmACVQJum4AJmIAJNJKAA/hGXjYP2gRMwARMwARMwAQmR8BHniwBB/CT5e+jm4AJmIAJmIAJmIAJmMBIBBzAj4TLK08XAY/GBEzABEzABEzABNpHwAF8+665z9gETMAETMAETMAETKDBBBzAN/jieegmYAImYAImYAImYALjJTANR3MAPw1XwWMwARMwARMwARMwARMwgQUScAC/QFBezQSmi4BHYwImYAImYAIm0FYCDuDbeuV93iZgAiZgAu0k4LM2ARNoPIHNCuC/853v4IMf/CDe8pa34F3vehc+97nPYfXq1QnGY489hgsuuAAnn3wyzjrrLNx5553Jnyutd/755+Omm27KLmsTMAETMAETMAETMAETMIEFEhg5gP/a176GT3ziE9h1111T8H7CCSfg+uuvx3e/+110Oh1cfPHFWL58Oc477zwcc8wxuOiii6CgPo9H626//fY46KCDssvaBEzABEzABEzABEzABExggQRGCuAViF9++eV43vOehze+8Y3Yb7/9cOyxx+KMM87AoYceikceeQR33HEHjjvuuBTEy6eg/q677krDUf+1116L448/HkuXLk0+VyZgAiYwGgGvbQImYAImYALtJjBSAH/rrbfi4YcfTgF6RHTJ5WB8/fr1WLJkCXbeeefUt2LFimQ/8MADyb7hhhtS5n7vvfdOtisTMAETMAETMAETGBsBH8gEZoTASAH8D3/4QzzpSU/CLrvsgieeeAIKzJWVr7JYs2ZNysTLp+y7gvvtt98eDz30EK677rqUfVefsvHah9oWEzABEzABEzABEzABEzCBhREYKYC///77U0b9s5/9LN773vemL7K++93vxqc+9SmsW7cOCtR32GEH3Hfffeno9957Lx5//PEU8F9zzTU44IADsO222+Lss8+Gbrs57bTTcOmll6Z759MGC6h0O06W6urZJ13133333ZBPUvXLzlL1D1t/mD/vQ7q6H9lZqv6777574HhG3f+o6+exSC9kPFovS3X97JOu+oeNZ7H8Ol6W6nGzT7rqH/W42j5LdT/ZJ70Q/6jHHXV9jSNLdTyj7mfU9fMxpRdyXK2XZSHrjzqeYevnY0pXjys7S9U/6n7qXj+PUXqc49TxstRx3GHc6vbnc5JeyHkNG4+2z7Il+6l7/3mM0m0Yp84zy0LON68rXV1fdhb770oxijlMF4fq9cjtkQJ4Zcw1yRWon3POOfjYxz6Wfm3m29/+NhSg65aZo48+OgXll112GS688EIcdthhiAjcfPPNOOqoo6B76HfbbTece+65OOWUU9IXYG+//fY8HmsTmEkC+jRKJxYxd+uZ7OxXuyrZH9G7fl4notef18/9WWd/xOD1Iwb78/b9OmLw+hG9/rxdRK8/jyf3Z539EYPXjxjsz9v364je9XN/RK9/2HHz+v16U+tHDN5//36yHdG7/jD/3HHrWT8ft19v6rjD1h/mj+gdf97/Yq3fv59sR2zZcfN++nUef8Ro++/fT7YjFmc/eX9Z53FmO+tR/Xm7ft2U/fSP27YJNJnAwAD+kksuSV9S1RdVJX/0R3+UznH33XfHXnvthZe//OXYaqutkm///ffHHnvsgVtuuSXZRxxxRArqd9ppJ5x00knQr9RcffXVOPjgg6Hs/G233YZDDjkkBfXaTvvUm4K08QKqPffcE1mqq2efdNWvY8gnqfplZ6n6h60/zJ/3IV3dj+wsVf+w/Qzz531IL2Q/Wi9Ldf3sk676Rz2uts+ykP0M2/+o/nxM6epxZWep+uvefz6m9EKOq/UkGld1ffmyDPIPW3+YX/uapv14nBt/vhrGZ1L+UefPsPWH+Yed12Ktv1j7aco4h52v/Rt/3LWWT/nioPPPUrqSyj7p5Cgr2VlKV1LZJ50cZSU7S+lKKvukk6OsZGcpXUlln3RylJXsLKUrqeyTTo6ykp2ldCWVfdLJUVays5SupLJPOjnKSnaW0pVU9kknR1nJzlK6kso+6eQoq367dGNgAP+KV7wCn/zkJ7vy5je/Oa2vzPuqVauwdu3aZKvaeuutU2CuL7DKluhgyrbrV2r0kaGCdgX2epeun5jccccdtVoK4iMC99xzT7JdmYAJmIAJmIAJmIAJmIAJbJzAwAB+2CYHHnhg+vLq97///e4qjz76KHSv+8qVK7u+3FDAfsUVV+Dwww+H+iMiBf/6JRuto36JsvCyLTNPwCdoAiZgAiZgAiZgAiawhQRGCuCf+tSnpn/A9KUvfSl9UXXDhg3Q77oriFeGvX8surf9wQcfRO5Ttn7ffffFjTfemL64qsBfX4xVxr5/W9smYAImYAImMEfALRMwARMwgUxgpABePwn56le/Ot0y8/73vx9vetOb8MUvfhHy6V74vFNp3VJz5ZVXpuz7NttsI1cS/RMn3VZz+umnQ1+E1T972meffVKfKxMwARMwARMwARMwARNYVAIzuLORAnid/3bbbYe3vvWtOO+88/DhD38YH/3oR/G85z1PXT0SETjxxBNx5JFH9vj1T55OPfXU9As0Z555ZvqSa0T0rGPDBEzABEzABEzABEzABExgMIGRA/i8G2XV9Uszy5Yty64erf/Iql+dke7poCGf7onXPmi6mEAbCPgcTcAETMAETMAETGBRCGx2AL8oR/dOTMAETMAETMAENkHA3SZgAibQS8ABfC8PWyZgAiZgAiZgAiZgAiYw1QQWHMBP9Vl4cCZgAiZgAiZgAiZgAibQEgIO4FtyoX2aJjBBAj60CZiACZiACZjAIhJwAL+IML0rEzABEzABEzCBxSTgfZmACQwi4AB+EBX7TMAETMAETMAETMAETGBKCTiAX8CF8SomYAImYAImYAImYAImMC0EWhfAr127FldddRXuuOOOLboGP/3pT/HQQw8taB9PPPEEbrvtNui/0+YNNI5vfetbkM4+6+kh0Ol0cP311+PrX//6Fg1K1/cnP/lJz7Xf2A7/9V//FatWrequonF8//vfh/bRdbox1QT0ONc1u/POOzXOebJu3br0/KNr29/5ta99DZJ+/yBb+7mKz2U/+tGPUvcDDzyAK664Anq+SQ5XEyOgx73mwWIOwNd3MWlO1770GNZjWY/p/pEt5LrrMd8fY2g/2varX/0qBu1X/RuTW265JcVKjz/+eIpfBj1fDdpex9K5aPtB/fYtHoFWBfB6Uj3rrLPwpje9CRs2bFgwxYsuugif/vSn8dhjj3W3ueCCC/C2t72ta2+s8c1vfjP9V9pqEKYH7G/+5m/iS1/60sY2xb333otjjjkGe++990ZF62jdje7MnQsmEBH4whe+gDe/+c24//77F7Tdt7/9bfy3//bfUnCWN7jxxhvx4he/OF3H7BumH374Yfyn//Sf0pNmXkdPhh/84Afx/ve/f5NPwu985zs3OkfyHLryyivz7q1HJKAXMc2Hu+++G7fffnuaI//rf/0vvOc978Gv/dqvYc8994T+ud1BBx2Et7zlLQPfeH33u9/Fy1/+8vSi2H/4P/qjP4Kk3y9bc+Gqq67C//7f/zuJjvs7v/M7+PjHP57sP/3TP8Vv/dZv4TOf+UyytZ5fREVuvPLoo4+m6/vLv/zLyG/i9NxwyCGHDHx8LvS5+wc/+EH6D+YLTRyN96x9tC0hcMMNN+CMM87oSd4U+wMWct2vvvpqnHDCCfOeb7TtOeecM3C/ef/D9Oc///k0pv/7f/8vXvKSl+DXf/3Xu/N52DbyKwGlc9H2si31EVhS366na8+PPPII3vCGN+B3f/d3oRfQfffdFxHRlQ984AMDB6wXzf322w+f/OQnsfvuu0MPBr3bHbjyAKde8P/yL/8Sv/Irv5K2z6vo+Hojcckll2w0MFMWR4GdXpyVmRsk6tM6Wjfv33rhBPQm6j//5/+MflEGXvIf/sN/mNenN2/KeFSPst1226Un0P333z+9Ycsv3tV1Nta+9tprU/cv/MIvJK1q+fLleNe73gU9wStolG+YKLA86aSTUgZ30Dz5h3/4B/zMz/yMM7TDAC7Arzfuu+66Kw444ID0xvrtb397em6QX9ftc5/7HB588EGsWbMGl156KbRudbd6PvjsZz+Lo446CnoOUN9HPvKR7vPQn//5n0MSUTw36Xpqnc0RBfZ+Ed0cclu2zZOe9CT87bFzL8gAABAASURBVN/+LQ477DA885nPxN/93d+l+aCkkZIC1cfmqM/dCsie+9znznsjsNA3AVt2Zt56MQko0FU8oded//7f/zu+853v4K1vfeu81xolcP7t3/4N7373u1Pfn/3Zn/UMQ4nJ//E//gde8YpXYPvtt8e///f/HouRpFm5cmU6zuGHH45vfOMbePazn40XvOAFPQmqtIKriRGY+QBeQa0+VtaTngJvBTl6EZXoCVUvnj/3cz+H17/+9QMvgrJpenK85pproBfDv/mbv0mTeeDKA5x6UOrBdPTRR6cX/JwFlf793//99JG33iDIlihLo2xNdVdLlixJgcAee+yBQaIgQetUt1msdhv2oyy55kj/uYq15sVTn/rUni59EnPxxRfPy8zrOiqQ05Ot5pYyoZp/PRsPMTQ3zz///BT4602m5kKWlzD7oTcDCvqyT/qP//iP5+1NT+Aa9yB5ylOegq222mreNnYsnMDJJ58MPXfoFrof/vCH0K0yH/3oR7HLLrukT1r0Yrdy5cqhO9T6esOoN+8RkdZ773vfm/ap/f7H//gfIVFbctFFF6V1VOm5SM8PelMn2zK9BLbZZhucffbZ+OIXv4hDDz00DVS3bf67f/fvcMQRR0DZeX0iO+pzt9bX88PHPvYxVOW0006D3jikA7lqFQF9KpcTTXrO+PGPfzwwSaPXrT/4gz9IbygzIMUaek7R60m/nHrqqfinf/onKD468MAD8Sd/8ie45557oDsH/Gl/JjhZPdMBvDKWCnr0YqlAXR9vf/Ob30wvlgqYlNnUx9V/9Vd/hX322WfelVBW+7/8l/8CZS4VkL3whS/EP//zP+MXf/EXoYz+vA36HHpnfO655+IpDJx+/ud/Hgr+q9kX3V/9L//yLz0ZUwWSesBUd6UHnt6F6536IFGf1qlu4/ZoBI499tj0BKUnqU984hPplgh96iL7vPPOgz6hUVuigO3JT35y9wB60tQ2enLUddhrr72gLKsCM2ViJd2VhzT05vC6666Dsrg6VnWeaI5orlR9auuTgf7d6Y3FoDkin7I7ekPZv43t8RDQPPnDP/xDKIh7+tOfnm6X0idwCuh1u4tEGVaJ2hLNQb3I5hHqkxjdTqXsnXwrVqyAPvlRu1/03KVbdfr9Y7RbfaiISJ+06PlAIJ72tKel79XcfPPN0Jv9hTwvaLuqKEh/6Utfiv/v//v/ekRzSm8aquu6Pd0Ett5663RLlF5T9NysT2uUiZddldNPPz3NF73uyK+kUj4zxShnnnkmlCDUc0r2V/Vtt92Gl73sZdhxxx3xjne8AzfddFO3W3NQQblu96u+IVT7t3/7t7HDDjuk20JlK8GkTH9+s6g3DXruiYjuJ4gRkd5IXn311Xjf+97X448o1jvuuOOgBEh3EG5sNoGZDuCVhbzsssug+0D18dKv/uqv4jWveU26r1lBuDKvur9LHw0NIqiMl7In+kjqec97Xsq8y6d1lRHNT8yyB4mCMn0crr6lS5emB4OysrpPepCoTw+yaoZNT8q692y33XbTbgaK+rSO1h24gp0LJqA3ZroP/fjjj0/zRhtqDh188MF45Stfme5H1LXUm0EFT+rXmzvNE92TrDmhj8Xlj4h0O4We5PRkLd8guf3229M97qtXr07dK1euhN5oDpoj8n34wx+G1lW2PW1QVnoT8pznPKe05ivNKz0O+j9RmL+mPcMI6JaWiOKFKKLQem5QdlU6ovBFFLr6YqU3aHrjdeKJJ6YsmL6wrOyXXuz+/u//HpKf46eBErUV3OvFUi/SeTzK4Gt+aD4pCaEvqW3sUxW9YdPzX97eun4Cuk1Gb/p1ffRGS7dJKMmiT+Z0G4SCNb0pl0+S/dVbI/J2euOdpbpu9klr/1q//jPzEeokkLPd/ZlwvTkb9L0HJQSUgNR2/ePSpzv6BEjb6g2jbudSYuC1r31t/6rpU1l9T6v/TaGep5TYzG8YtS8lMaUVa+i5S3P3rrvuQpbf+73fg5KVej180YtehH333Re6eyH3SyuRqdfEeQOZ57BjUwRmOoDXyesjRwUuCrI0aZQN/5//83+m7Jfeyb7uda+DMvVat1+0vtZRgKXAR5NTT8q6L16ZVr077d8m29pG75x1+032bY7Wi7UCNr3z3phoHa27Ocdo+zbKPuhFUN9V0BOWrrGyC894xjMSmt/4jd9IX1jU/ePKcijjoWBdQb1WUECvN4R6ovrrv/5rKMuq71moT28INI80B2X3iz6l0RerFZBpbvb3j2Jrrm5sjuS+YW9YRzlWW9fVpyx6EarKl7/85fTlVemqX+38YqUAS88fShg8//nPh+aUgjl9X0LXXxlZJQo0F5UcULCm23X0hizPMzHfeeedoQBfwb0+QdSbOAX1Cvi1b803faQuW/de69NHvVHQtpbxENBziD7V1XXT7ZO6Dj/7sz8LZS/1OqJEkuaRkkkS+TWyf/zHf5RKotcYbafsaXKwUqJGc0TPJzRTUb/W0/rJ4aqxBHT7nR67epNflb/4i79Iyb/qiSl41+11+p6L5pv69Fqix/33vve9FN985StfgX7YQLdr6blnWOJGySDNU33iJ9F3d5QY2HbbbdMPd+h5TPvX93sU6Os2ZNl6TdP3ApUoleh1UM9Leg5TLHIcM+0K5nUb2VOe8pTu7b+63TAitAvLFhKY6QBeE03ZED3p6R3jr/3ar+F1r3sd9Asw+ihStyAoKNPPLGniSvTTjnpw6MGgj5YU3Ovdrz5O0rtdtfWkqX1o0qq/KtpG2+o+ND1RK9uSr5EyZcru/u7v/m76Mm2/Vp/W0frapx6YETHwY6iIwX5to221D8vCCOjNlrKnynbqzZ1uf1GgVN1ab9b08aZuZ9CTq+4D1M9raa5onom5rvmznvUsKJDT9vIpkNcLr36ZQnZV9DFi3oduldCczMfUG7/++ZFtjVPzNq87KCscMXh+RMz59djI+7BeGAG9MOlxXxUlCfTiJV31q51frPQGTS9uCrROOeWU9GsxymRp/uTMmOaXbrnTC6a+O6HnET1/6FO5PDo9hyn4V1Ytv+DnN2ZKGOiNgD5q15zQPhTg69aNvL11/QSUmdQX0v/rf/2v0POAjqhfJVLAo3a/yK9P9Pr9snX98/UdpNWv9SzNJ6DX/mqgq+cPiZ5XBn3HTW/0lSxSQkDPK4offuu3fgv6xE6JA92ap0+S9dy0MTp6ntGbfwX/eo7Sm349J2nu6o4DfSlfSS29kdAteXpO69+fnsf0CZJeJ3/pl34pdWtea37qjYY+UU5OV4tKYGYDeE0oZSZ0H6iCWt33peBaHzkqEFL2SgG8Jrcm7uWXX57erSpQ17tP3V6jF0M9sfaLfoFCE14vkv192kbb6sVV993n2yx01RSs6d2pvsQ0SNSndbSuHrgKLHUeCv70IFWWXfbGRNtoW+3DsjACyrTr+uvWF32yoic/vZkbJAqclDHTE13OUOj2pf55kG1lUrWfbFe1vvCq4Ez3z+/Ljxqro9XtVIPmiHx6UtYbg7y+niDznNAc0VzRnMm+YVr3ReZ9WG+agN68V9+A5bY+rlawLJ19Va03eLoGei7QpzSaX3oTpv2pTy/CevFVAK/ngDwS3RKlF8xs61YuZV+VUdN80XOVvpOj+SVR5k3Pb8rk6gVY2V694dSbyrwP6/EQWLp0aXqTpu+06HrrNUNv3PSapNebLHoeUcCkZI+y8uMZnY8yjQR0K52SOBFzSZaIgJJLCqKrY44I6Eumuq1TfgXaSgLpi/XKeit4ln8hojf5evOvN4h685+/36XXphzP6Hnm1ltvhWKmQfvULWF6HdOn0zqHvI7uzdcYNff1xiL7rReHwMwG8BGRfs1BL2QKpPVRte5J18eaeqFTpl2BjyatRL/0oRdTfZytd5j61RoFc3rh7Re90A4LkrSNto0I6M0BKotefHXrhR5kg0R9WqeySWrqRViBozI71cCg2ta3whVEpA1cjUQgIqAspeZEfmGV1rzQR9x6kZWdRfc75ydIPfnpY8/+OSJb101PgPoCqux+0ZdcNVA9+UpX5Xd+53cwaI7IpzeImsfV9dXWE6TGqiBfAXx1flTbup1D61tGI6CfDq2+ActtPXcoay6dfVWtN3h6XtCtLLrNSevqlgp9wV7JAt0v/fa3vz39BKmyYXrhVMa+f3TK2OfnKGW0/s//+T/pvvk8L/WRefbrC2f6yFvzs38/tsdDQI9HfQdKb/R1PZXR1H3BylBmOe6446BPhxX06NOd/pHptUZvyoaJ+vu3sd1MAsNiCr1+7LTTTvNOSvFFRHT9mmfydR19DX3iq9cBJayqXXqOGLR/zVndbqk3FroFR586K46qbqu2koZKZuqWPwXs8mWJCChZoU+nFcTr+S33WW+MwML6ZjaAz6evoPbCCy9M918p6/6hD30IykjpNglNJgVVCuyVAdMk1T1eedtBWh9b6Z2mspfKgmr/g9Yb5FNApyC8/0sq2dZtEwrE+7dVdvi+++5LvyVfDQyqbb3rHrRt/75sDyagJys9wShoz6KP//SRprIS2SetQGrwXua8+khTGXY9WSpg1r3Jc70bbynY021feV4M0rpnsX8vepOn3+vVl5eqc6O/rV866t/W9qYJ6A2/ni/6RS+wur9Uur9Ptt7g6Y25gi19GqhMqx7PSiToDZc+Htf/idAXzfQcoAy6gr2ISLfPKQGh0enFWYGe2srOay5K9ImiEhVvfOMbu7+k9KpXvUqrWSZIQLfR6Nc78mNfb9b633Rpbuj2hP5h6k29svL6pKW/r2qrX+tp/arf7eknoNcFBdQSZdh1L7oCXdlV0Sd7+rUYvb7LLz1K3CES+hRIzx2ag3qekU+S557eRMrO+83zSckgxUcan14PI0KrdUXxkL78quct/cJNRG+/VlRGX59a61NCvRHV65v8li0nMPMBvF70dMuB7gf7f//v/6Xf2dZHz8p2635SBe4KlvTiqi98RMyfgBmzJp4+ttItKpqwypLq91H1M5N6oc7rDdN6EOrLtLr3WPdRV0U+bZcfQGpLtF/9bJz0MNF9s8og6wGqbSyTJaDrpFtglAHVnNJ99XojoMA6P2FubITaXk/kuv2mOkdyW0+qg/ajN3F6EdD2g0TZWQWQCug3dnz1WRaXQERAgbvePOXgWi9oup89Xyvd4qc3+J/+9KehAD/78yc1w0akQFEv8rq2w9axf7wE9PjUpyC6jUlf9NPRlb3UffF6w5XlPe95T/c+ea2TRfdD6xc/9L9C9CZNt1kpIaC23hRI1NZ+dN31Ope3tW4GAd2WoudyiW5h0ffqdM1lV0XxirLnShrKr0/09EncQs5St+0pgFaQrecT3fqrZELeVtlz9cvWmwMlgBSnZJ/mcUSkn1GWT+PQDz7o+Um3A+rHG3SPvhIOOlbE4J+RfMELXgC9nuk2QH3qpMBfx7RsGYGZD+CFRz/tp9ta8pOctIIdBfXucrMTAAAH4klEQVT6mTVlzvTPUyKGB++33XYb9EZAE1xf1tA97gqodM+XHlCShUxKvbPVA0FvAqoin8al8VYlIubdioPKogdlzuzro7BKl5sTIKAnPL0ov/nNb4ZecPXEJa05poBNt74s9A2fPtaszpHc1kelg05Nc2uQP/v0ZK05ohf87LMeHwFl3PQLD3oe0RebdT90vmZKDugTQgV7+oKyXqj1CxP9b+j7R6ufiNR805fzFdDpuUlvBPrXsz1eArrtQPcM69aCfGT9WpBu0dRPwWbRm3plRfM6Wet1ST/jp9cdXU/dB63XGz3fK9mkoE6f8inY0r70iXLedgq0h7AAAvq0X7dESvTcrOBWj3t9WVQ+faqmBJDe8OuHNuST6GcjFS8s4BDQ642eF3LQru/d6FY/venXXJLWL6tpbuqTXiU19R0bBeX5f4ro00W9dumOBd2aKb8SBkpe6g3k3/7t30JvQHRroETz/sgjj+zx6ecmNWd1PP36lp7jFjJ+r7NxAjMfwGuS6t3qVVddBWWy9JGjAhg9ODSZ9KSo2xwGYdKLp4JjBfe6l1lvBPTxtrbX+gq4X/3qV6efGFSGVT/vpsy+jqn+QaIHgB6oekBURT69iA/aZmM+PfCU1dM74Y2t577hBBQEVa9FbitDoo+/dW2yL2sFYtUXXr3I6sVY80C3RegFXF/eyUfVHNN8021a+mKi7hfc1PXW8fPxqlpzN+93oVpPvvpUQE/og+61Xeh+vN7mEVCwpeeRM844Awrq9JG0bu3Tc4pufdIbPb2I655pvbDrBVsfe7/hDW9IP+VWParuxdftMtqPXvD1RX3ZJ5xwAvR8pechBf/6xzCal9Vt3a6fgLKU+jK5fnNbn4zmI+o5QMG3Aqosuj2vPxjTY1XPE8q46mdEFXwpw6lbJyIi/VMeJZJ0C6dei3SLlYJ4fcciH8u6GQR0rfXpux7Heg3X76fnW1wUXygxqDPRrxgpaajkj+IS+QaJEgKaL/o+16D19P0pvW4pUaD5pO/N6PlG965rLNpGQbneOOj5RfNVAbpu2VTmXW8sIwJKQOi7gvrVG91+o8RQTjDpNVCfIFV9Op6+N6Y3C/rUMWJ4snTQedk3mMBsBvA8V01E3ZOl+0v1blLBlF4gNSH14qnsux40EYMnkt6p6h8Y5My9gjz9xreeSLn7nqKfTlKWVT8zqSBJD5CeFSqGMrR6M5G/eJa1fPkXaCqrz2vqzYFe1HUbhN4x60smesFeyH3Z83ZmRyKgYFtPWP2i33LWbUn6lKW/T7c16SNPzTN9CVFPXgrcdbuMbtXSJzxp55VKT8j6IpC+sa8nUj3JVrrnNfUinedHVetLtPNWHuDQvYt6otU8UcZDT8J6TOhJfsDqdo1AQD8VqueWiOJXIvQco0zVsF2IueaGrql+yUEvslpXt0Iou6qPuPVdF734yS+t66dgULdd6NYoZbn0oqgXTN1Lqttt9GZOAby+w6GAXbdtKDum8enFVmP64z/+Y+3SMiYCShjpcacAaNghlRjQc4juK9Zrja6r1tXzia6hrp0ylREBXVvNL2U2tY6CIP2qjf5XhWw992sO6Tsasi3NIKDvQygI1nOyPrHVm209xhVP5DPQ41e3yOqWFd2yq1uylAgYFitoruiL8noDqOeciEjfo4kotL5End9Y6jlC6+i2nXw8zT/drqU+vS7qWIqBPvWpT0HJB316qGBf487bWE+OwMwG8AqW9E5St7XoY0YF1cqOK6uhX3nYFHJlKZUBU8CtTJk+LtrYNhHFr94oW1ud3MqgaOLrgaUXXAVuyrLlDEzW8im735+N6T9mREBP8Hry1qcHysDrzchCzql/X7YLAnpi1EeTo4iuo7LZmmfKpuv2CGXY9YUy+Yo9D66VTdHHoMq45DU035ThUMZOwZ3mngK4PD+qWkGgnkjztsO0Xtj186maJ3qzoPNTFmfY+vYXBBZSi7++p6CPjPXCqzdlm3rs6sWyf9/KnGs/ug1GgXm1X49p3Q+vL94ro6UXd30UrWy+rqtuuak+1+RtNf80NxXQKTjUR9e5z7p+AsqK6zYDPZbz0fTcry/y6bEtnxIDb3/726GEkr6bkl9fdO2ULNB80qczWlfzRq9d+gRZtuaCvl+T3yAos6l/QqdEg/otzSCgwFlJIL0x0y1weW4MGr2eG/R9Pb05V6xQvY1S362R5O2UrFTMo2TfIPnABz6QgnoF53oTUX3e0vzT9/z06U41CaV96k2njq9PjSIiH26e1nno9av6k7jzVrJjUQjMbAAvOnonq8yjnuBkjyp6kGhCj7pddX0dX1/a0JOwxqFMyqB9yqcXY+nq9oPaytYo4yvJH00NWs++8RDQddUXeLbkaHqCVlCoT3giApoLetM3aJ8K9of1VdfXuDQ/NE8kmjfVfrc3n4Aep3rhE1dp2ZuzN73Y6Xlq2Lbq1/OQ+nXNRz2Wtt3csemYlsUhoMdifmxrjxHFY1zzR49n+bLoeum6ZVtarx/SkoiY972oaj+8TJLAgo8dUXzhM2J4MNy/M80jzY+qX/NHUvUtpB0RUDzSv25EzJtf4KLnH70uRWx8vBHF3PbrDaHVXGY6gK+ZnXdvAiZgAiZgAiZgAiZgAmMn4AB+7MhrPqB3bwImYAImYAImYAImMNMEHMDP9OX1yZmACZjAwgl4TRMwARMwgWYQ+P8BAAD//wqMPxwAAAAGSURBVAMAky4Mor8pwwYAAAAASUVORK5CYII=)

固定资金口径的虚构收益贡献示例，合计净贡献18.6个百分点。

对于国内期货，必须区分真实合约交易收益与连续合约研究数据的拼接差异。连续合约换月跳空不得被错误计入策略利润。

# **十一、样本外验证中心**

这是判断策略能否泛化的核心模块。

## **11.1 时间序列滚动验证**

### **Walk-forward 滚动验证示意**

训练

隔离区

样本外

隔离区长度根据标签跨度、持仓周期和特征计算方式确定。

## **11.2 滚动窗口绩效**

![Chart](data:image/png;base64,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)

| 评价内容       | 示例结果 |
| -------------- | -------- |
| 样本外窗口数   | 6        |
| 正夏普窗口     | 5        |
| 负夏普窗口     | 1        |
| 窗口夏普中位数 | 1.26     |
| 最差窗口夏普   | -0.31    |
| 独立盲测       | 尚未执行 |

虚构滚动验证结果。窗口夏普中位数不能替代完整样本外净值序列计算出的夏普。

系统应重点展示最差窗口及失效市场环境，而不只是平均结果。

还必须明确区分：

- 研发训练集。
- 研发验证集。
- 受控样本外验证集。
- 独立审计盲测集。
- 实时模拟盘数据。

样本外数据一旦被用于调整策略，就不再是该新版本真正未见过的数据。独立盲测数据则必须由审计服务实施物理或逻辑权限隔离。

# **十二、策略稳健性评价中心**

## **12.1 参数敏感性分析**

我希望 AI 寻找的是一个稳定的参数区域，而不是历史表现最好的孤立参数点。

**稳定参数区域**

相邻参数表现较为一致，具备进一步验证价值。

**孤立最优参数**

单个参数表现突出，但邻近参数迅速失效，需警惕过拟合。

正式热力图应具有参数轴、实际指标数值、统一色阶、无效实验标识，并允许点击任意参数组合查看对应实验。

## **12.2 压力测试场景**

| 测试场景     | 验证目标                   |
| ------------ | -------------------------- |
| 手续费增加   | 成本敏感程度               |
| 滑点增加     | 成交价格恶化               |
| 成交延迟     | 信号有效期                 |
| 成交率下降   | 流动性依赖                 |
| 参数扰动     | 参数稳定程度               |
| 随机漏单     | 执行鲁棒性                 |
| 市场剧烈波动 | 极端行情风险               |
| 保证金提高   | 资金及杠杆风险             |
| 涨跌停及停牌 | 市场制度约束               |
| 数据短暂中断 | 异常处理能力               |
| 不同品种     | 跨品种适应性               |
| 不同市场状态 | 趋势、震荡、高低波动适应性 |

## **12.3 蒙特卡洛与 Bootstrap 分析**

### **策略收益路径不确定性**

合成路径示意，并非真实蒙特卡洛计算结果。

正式分析需要考虑交易序列相关性，优先验证区块 Bootstrap 等保留时间依赖的方法，而不是无条件打乱全部交易顺序。

报告至少应输出终值分布、最大回撤分布、亏损概率、风险分位数和模拟方法假设。

# **十三、统计可信度与过拟合检测中心**

我认为这一部分是整个评价系统最需要认真建设的模块。

因为 AI 可以非常快速地生成策略、搜索参数和反复回测。如果不控制多重试验问题，研发速度越快，反而可能越容易找到偶然表现优异的策略。

## **13.1 多重试验风险演示**

## **为什么必须保存全部实验？**

假设所有检验的零假设均成立，且各次检验相互独立。

独立检验次数

## **100**

单次检验显著性水平

1%

5%

10%

至少出现一次假阳性的理论概率

# **99.41****%**

真实策略实验通常具有相关性，不能直接将该理论概率解释为实际策略过拟合概率。

因此，AI 不得只提交最佳策略的回测报告，还必须保存整个研究搜索过程。

## **13.2 统计检验功能**

| 检验方法         | 主要作用                             |
| ---------------- | ------------------------------------ |
| DSR              | 校正策略选择偏差及非正态收益影响     |
| PBO              | 评价策略筛选过程的过拟合概率         |
| PSR              | 评价真实夏普超过指定基准的统计可信度 |
| Bootstrap        | 估计收益及风险指标置信区间           |
| 有效样本量       | 考虑收益序列依赖                     |
| 多重检验校正     | 控制大量研究尝试造成的假阳性         |
| 自相关分析       | 检查收益序列依赖性                   |
| 收益偏度及峰度   | 检查非正态及尾部风险                 |
| 市场状态分组检验 | 判断收益是否集中于特定环境           |

DSR、PBO 等方法必须具备相应输入数据和适用条件。尤其 PBO 需要完整、可比较的候选策略表现集合，不能仅凭单个策略净值计算。

## **13.3 统计评价报告字段**

| 字段                   | 说明                 |
| ---------------------- | -------------------- |
| trial_count            | 全部相关研究尝试数量 |
| effective_trial_count  | 估计有效独立试验数量 |
| sample_count           | 原始样本数量         |
| effective_sample_count | 有效样本量           |
| return_skewness        | 收益偏度             |
| return_kurtosis        | 收益峰度             |
| psr                    | 概率夏普指标         |
| dsr                    | 修正夏普可信度       |
| pbo                    | 回测过拟合概率       |
| confidence_intervals   | 指标置信区间         |
| correction_method      | 多重检验校正方法     |
| assumptions            | 统计方法适用假设     |
| calculation_version    | 计算程序版本         |

# **十四、交易可行性与容量分析**

由于我们的目标包含短线策略，交易可行性不能只作为附属指标。

## **14.1 成本与交易频率分析**

![Chart](data:image/png;base64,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)

固定交易行为下的简化成本情景示例。正式结果必须来自重新执行的回测。

## **14.2 交易容量分析**

策略在10万元资金规模下可能表现良好，但资金规模扩大后，成交冲击和流动性限制可能使收益显著下降。

**资金容量情景模拟**

简化假设模型，不代表真实市场容量估计。

策略资金规模

## **100****万元**

假设额外冲击成本

# **1.50****%**

情景净收益

# **17.10****%**

演示采用平方根形式的假设冲击成本。真实容量分析需要成交量、订单规模、市场深度及经过校准的冲击模型。

正式交易分析还需展示持仓时间分布、交易时段贡献、成交率、撤单及未成交情况、换手率、平均每笔成本、最大连续亏损及实际市场制度限制。

# **十五、策略准入决策中心**

这一模块负责汇总评价证据，但最终正式准入仍然必须经过独立审计。

## **15.1 三层决策体系**

**第一层：硬性底线**

收益、风险、数据质量、安全及市场制度

**第二层：AI 专项评价协议**

策略类型相关的更严格验证要求

**第三层：独立审计与实时模拟盘**

八道验证关卡及最终签署

全部满足允许正式准入

任一硬性条件失败拒绝或继续研究

## **15.2 准入决策模拟器**

### **策略正式准入模拟器**

策略综合质量评分

# **92**

人工硬性指标全部达标

AI专项评价标准全部达标

数据质量及代码安全通过

样本外验证通过

稳健性及统计检验通过

独立盲测通过

实时模拟盘通过

最终审计签署完成

硬性条件满足数量

# **4****/8**

禁止正式准入

即使综合质量评分达到100分，只要存在未满足的必要条件，就不能进入正式策略库。

交互模拟器，不具备实际审计或批准权限。

正式系统不提供“人工强制通过”按钮。

人工可以要求复核、补充研究、重新验证或者终止项目，但不能直接改变客观实验结果和独立审计结论。

# **十六、专业策略排行榜与横向比较**

评价中心需要同时支持正式策略、模拟盘策略、研发候选和淘汰策略的查询，但不能将它们混为一个无差别收益排行榜。

## **STRATEGY RANKING**

虚构数据

策略状态

正式策略

排序依据

Calmar

| 策略名称                 | 年化  | Sharpe | Calmar | 回撤 |
| ------------------------ | ----- | ------ | ------ | ---- |
| 商品期货中期趋势正式策略 | 24.8% | 1.92   | 2.95   | 8.4% |
| A股多因子组合正式策略    | 17.3% | 1.76   | 1.88   | 9.2% |

正式产品默认仅展示已准入策略。排名前必须检查市场、评价区间、风险及资金口径是否可比。

## **16.1 建议增加策略相关性分析**

如果未来 AI 研发出了十套合格策略，但它们本质上都是同一种趋势逻辑，那么这十套策略并不意味着拥有十种独立的收益来源。

因此评价中心还应支持策略间相关性分析。

### **策略收益相关性矩阵**

虚构相关系数。S01与S02相关性较高，值得进一步检查是否存在重复风险暴露。

相关性应基于共同时间区间、统一频率及可比的净收益序列计算。低相关性也不能单独证明策略组合在极端行情中具有良好的风险分散效果。

此功能建议纳入 P1，后续与策略资产管理中心和组合风险管理模块联动。

# **十七、评价报告自动生成**

每次正式评价完成后，系统应生成不可变的标准化报告。

## **量化策略综合评价报告**

EVAL-085 · 报告结构示意

01 策略基本信息与研究背景

02 研究假设及预注册评价协议

03 数据来源及质量检查

04 策略版本与运行环境

05 核心收益及风险指标

06 完整资金净值与回撤分析

07 样本外及滚动验证

08 参数敏感性与压力测试

09 统计可信度与过拟合检验

10 交易成本及执行可行性

11 八维评价与硬性标准

12 失败条件及风险提示

13 独立审计状态

14 实验复现及证据血缘

建议支持 PDF、HTML、JSON、CSV 和完整研究档案 ZIP 导出。

其中 JSON 用于程序间交换评价结果，PDF 用于人工阅读，完整研究档案则用于后续复现及独立审计。

# **十八、核心数据模型**

评价中心不应该自行维护一套与研发工作台不同的策略数据，而应使用统一的权威数据对象。

| 数据对象              | 主要用途               |
| --------------------- | ---------------------- |
| EvaluationProtocol    | 锁定评价标准及计算口径 |
| EvaluationReport      | 保存指定版本的评价结果 |
| MetricResult          | 单项指标及计算状态     |
| DimensionScore        | 八维评价分数           |
| EquitySeries          | 每日盯市净权益         |
| DrawdownSeries        | 回撤时间序列           |
| WalkForwardResult     | 滚动样本外结果         |
| RobustnessResult      | 参数及压力测试结果     |
| StatisticalTestResult | 统计检验结果           |
| ExecutionAnalysis     | 成交及交易成本分析     |
| CapacityAnalysis      | 资金容量分析           |
| AdmissionDecision     | 正式准入状态           |
| EvidenceReference     | 评价证据关联           |

## **18.1 评价报告数据结构示例**

```
{
  "evaluation_id": "EVAL-085",
  "project_id": "R-001",
  "strategy_version_id": "VER-032",
  "experiment_id": "EXP-085",
  "protocol_version": "PRO-001",
  "dataset_snapshot_id": "DS-002",
  "calculation_version": "METRICS-1.0",
  "evaluation_status": "provisional",
  "metrics": {
    "sharpe_ratio": 1.82,
    "calmar_ratio": 2.14,
    "max_drawdown": 0.087,
    "dsr": null,
    "pbo": null
  },
  "final_score": null,
  "admission_status": "pending",
  "blocking_reasons": [
    "STATISTICAL_TEST_PENDING",
    "INDEPENDENT_AUDIT_PENDING",
    "PAPER_TRADING_PENDING"
  ],
  "is_demo": true
}
```

这里特别保留了 `null` 状态，用于明确表达尚未完成的统计检验及最终评分，而不是填充虚假的默认数值。

# **十九、前后端接口与刷新机制**

## **19.1 API 接口草案**

| 接口                                     | 用途             |
| ---------------------------------------- | ---------------- |
| GET `/api/evaluations`                   | 评价报告列表     |
| GET `/api/evaluations/{id}`              | 评价报告详情     |
| GET `/api/evaluations/{id}/metrics`      | 核心绩效指标     |
| GET `/api/evaluations/{id}/dimensions`   | 八维评分         |
| GET `/api/evaluations/{id}/equity`       | 净值曲线         |
| GET `/api/evaluations/{id}/drawdown`     | 回撤曲线         |
| GET `/api/evaluations/{id}/walk-forward` | 样本外验证       |
| GET `/api/evaluations/{id}/robustness`   | 稳健性结果       |
| GET `/api/evaluations/{id}/statistics`   | 统计检验         |
| GET `/api/evaluations/{id}/execution`    | 交易可行性       |
| GET `/api/evaluations/{id}/capacity`     | 容量分析         |
| GET `/api/evaluations/{id}/admission`    | 准入检查         |
| GET `/api/evaluations/{id}/lineage`      | 研究证据血缘     |
| POST `/api/evaluation-requests`          | 申请重新评价     |
| POST `/api/comparison-requests`          | 申请统一条件比较 |
| GET `/api/strategies/ranking`            | 策略排名         |
| WS `/ws/events`                          | 统一事件订阅     |

## **19.2 实时刷新机制**

| 数据内容     | 刷新方式             |
| ------------ | -------------------- |
| 评价任务状态 | 实时事件             |
| 回测绩效     | 实验完成后           |
| 八维评分     | 评价报告生成后       |
| 样本外结果   | 每个验证窗口完成后   |
| 压力测试     | 每个测试情景完成后   |
| 统计检验     | 计算完成后           |
| 独立审计     | 审计状态变化         |
| 策略排行榜   | 新报告发布或状态变化 |
| 模拟盘评价   | 按评价周期更新       |
| 历史评价报告 | 固定快照，不自动覆盖 |

用户正在查看历史评价报告时，后台产生新报告，只显示新版本提醒，不强制刷新正在阅读的历史数据。

# **二十、专业评价中心组件清单**

| 编号    | 组件                 | 优先级 |
| ------- | -------------------- | ------ |
| EVAL-01 | 评价对象及版本选择器 | P0     |
| EVAL-02 | 评价协议及口径展示   | P0     |
| EVAL-03 | 核心绩效指标         | P0     |
| EVAL-04 | 八维评价雷达图       | P0     |
| EVAL-05 | 维度评分及指标明细   | P0     |
| EVAL-06 | 净值及基准分析       | P0     |
| EVAL-07 | 回撤及尾部风险       | P0     |
| EVAL-08 | 收益贡献分析         | P0     |
| EVAL-09 | 样本外滚动验证       | P0     |
| EVAL-10 | 参数敏感性分析       | P0     |
| EVAL-11 | 成本及执行压力测试   | P0     |
| EVAL-12 | 蒙特卡洛及 Bootstrap | P0     |
| EVAL-13 | 统计可信度分析       | P0     |
| EVAL-14 | 多重试验及过拟合检查 | P0     |
| EVAL-15 | 交易行为分析         | P0     |
| EVAL-16 | 国内市场制度检查     | P0     |
| EVAL-17 | 资金容量分析         | P1     |
| EVAL-18 | 硬性标准及准入检查   | P0     |
| EVAL-19 | 策略绩效排行榜       | P0     |
| EVAL-20 | 多策略横向对比       | P0     |
| EVAL-21 | 策略相关性矩阵       | P1     |
| EVAL-22 | 评价报告生成及导出   | P0     |
| EVAL-23 | 研究证据追溯         | P0     |
| EVAL-24 | 公共群聊上下文联动   | P0     |

# **二十一、评价中心验收标准**

## **专业评价中心验收清单**

## **0****/****35**

指标计算正确性

0/5

夏普、卡玛等指标通过独立基准测试

净值、回撤、收益来自同一实验

交易成本及资金口径正确

无效指标返回明确不可计算状态

评价规则版本可追溯

八维评价

0/5

维度评分与归一化规则一致

权重计算正确

缺失数据不生成虚假最终评分

AI无法擅自降低人工底线

高评分无法抵消硬性否决

样本外及稳健性

0/5

样本内外数据严格隔离

滚动验证区间正确

参数热力图关联真实实验

成本压力测试重新执行回测

Bootstrap方法及随机种子可追溯

统计可信度

0/5

全部相关试验完整登记

DSR计算具备必要输入

PBO计算具备完整候选集合

多重检验方法明确记录

统计结果包含适用条件及限制

交易可行性

0/5

A股T+1及涨跌停约束正确

期货使用真实合约计算成交

换月拼接差异不计入实际利润

手续费及滑点可追溯

保证金及合约乘数正确处理

审计及准入

0/5

独立盲测数据不向研发团队泄漏

审计否决不可绕过

新版本不继承失效的审计结论

未完成模拟盘不得正式准入

评价报告与原始证据一致

交互及数据安全

0/5

策略及版本切换不混用数据

历史报告保持不可变

不可比策略禁止误导性排名

公共群聊正确关联评价对象

实时事件断线恢复及去重正确

复制验收记录35项功能验收要求，当前均待真实系统开发及测试。

## **非功能性要求**

| 项目             | 建议验收目标           |
| ---------------- | ---------------------- |
| 首屏加载         | ≤3秒                   |
| 缓存评价报告切换 | ≤300ms                 |
| 普通状态更新     | ≤3秒                   |
| 大规模净值序列   | 支持分段加载及降采样   |
| 图表缩放         | 不阻塞安全控制         |
| 指标复现         | 满足预注册数值误差容限 |
| 报告导出         | 关联完整版本及证据     |
| 长时间运行       | 72小时稳定性测试       |
| 数据权限         | 未授权访问全部拒绝     |

