# AI Quant Super Agent：开源项目源码级调研与复用决策 V1.0
日期：2026-12-17｜范围：二期自主量化研发（A 股、国内期货；历史研究，实时模拟和实盘延期）

## 1. 结论先行

本项目不应采用“整个 RD-Agent + 整个 AgentQuant + 整个 FactorMiner 拼成超级智能体”的架构。三个项目分别解决不同的局部问题，而且都有自己的数据、模型调用、日志、进化循环和评价口径。全部接入会造成三套研发协调器、多个预算入口、互相矛盾的策略准入标准。

**确定方案：保留 AQS 自研控制面与交易会计；优先复制经核查的纯函数、小型数据契约；对因子表达式引擎进行限定环境适配；RD-Agent 作为独立研究基准和后续可切换候选提议器，当前不替代 AQS 的 R1 主链。** 三个仓库均为 MIT（核对了固定提交的 LICENSE）；直接复制仅限机器可读清单许可的文件，保留许可及版权。第三方依赖、样例行情、模型权重和服务接口不因源码 MIT 自动获得同等许可。

本次不是完整系统验收：已经读取三个固定版本的仓库树、源码、依赖清单、授权文件，对 19 个选定源码文件进行了 Git blob 校验并保存到隔离临时审查目录，对若干纯计算/数据模块实际运行离线实验；没有安装三个完整工程，没有执行真实 LLM、真实行情联调或生产沙箱，不得把任何组件 PoC 当作真实自主盈利策略证明。

### 最终决策一览

| 目标能力 | 决策 | 立即复用内容 | 不直接搬运 |
|---|---|---|---|
| 自主立项/流程编排 | AQS 原有调度升级 | RD-Agent 的研究→研发→结果反馈拆分思路；后续可运行其独立对照 | RDLoop/QuantRDLoop 整体、会话/缓存、并行协调器 |
| 失败反馈上下文 | 采用小组件 | AgentQuant attempt_history.fold_attempt_history（有界包装） | 原实验状态、固定策略、LLM 调用、全量历史等 |
| DSR 和多重比较 | 采用数学核＋审计包装 | AgentQuant dsr.py；可选 bootstrap.py | Gate、Ledger 及其默认统计/晋升口径 |
| 公式挖掘 | 条件接入 | FactorMiner 类型表、解析器、表达式树，在隔离 worker 严格收窄 | 全局特征注册、直接运行原 parser、原 LLM/回测/准入 |
| 重复检测 | 条件接入 | FactorMiner canonicalizer.py 作提示，correlation.py 作辅助证据 | 以哈希或相关系数单独决定重复/合格 |
| 经验记忆 | 小型 DTO 及机制 | FactorMiner memory_store.py；参考 formation/evolution/skill_memory | 整体内存库/向量库、硬编码置信度或自动禁止方向 |
| 交易记录与准入 | 继续自研 | 原 AQS 快照、策略版本、试验登记、审计、安全、预算 | 三项目的账户、原始测试/盲测、正式准入 |
| A 股短线/国内期货 | AQS 专属 | 受限策略、市场规则与不同会计引擎 | 将截面因子收益、股票 top-k、主连回测冒充期货交易 |

## 2. 可追溯版本和证据等级

| 仓库 | 基线（完整 commit） | 版本/许可 | 核查覆盖 |
|---|---|---|---|
| [microsoft/RD-Agent](https://github.com/microsoft/RD-Agent/tree/484776c211e4fbbeef03e0ec00d6bbee7362a4f4) | `484776c211e4fbbeef03e0ec00d6bbee7362a4f4` | release 1.0.0 / MIT | 920 个文件树条目中的文件（非全读）；15 个源码/配置/许可路径 |
| [OnePunchMonk/AgentQuant](https://github.com/OnePunchMonk/AgentQuant/tree/11eb7bdde027061e06fd083882059b317f5d37f7) | `11eb7bdde027061e06fd083882059b317f5d37f7` | pyproject 0.3.3 / MIT | 191 个文件路径；14 个源码/配置/测试/许可路径 |
| [minihellboy/factorminer](https://github.com/minihellboy/factorminer/tree/d0be2b5c129fe04fcc5432449d7a451c42aafe25) | `d0be2b5c129fe04fcc5432449d7a451c42aafe25` | pyproject 0.1.0 / MIT | 541 个文件路径；18 个源码/配置/许可路径 |
| [AQS develop](https://github.com/ziyun395684/AI-Quant-Super-Agent/tree/2d4f2a00866591d078630e986b8684e368efdfae) | `2d4f2a00866591d078630e986b8684e368efdfae` | pyproject 0.1.0 | 701 个文件路径；关键模块复核，与 V3.1 原方案对照 |

证据等级 E0=README/论文描述；E1=固定版本源码、调用链或测试用例静态核查；E2=下载选定原文件、校验 blob、离线小样本实际执行；E3=完整依赖、本地独立运行、同目标同数据集真实研发闭环；E4=接入 AQS 后真实模型、授权行情及独立审计。当前只有 E1/E2，任何项目均未达到 E3/E4。以下路径引用均指上述固定提交。原始论文：RD-Agent(Q) https://arxiv.org/abs/2505.15155；FactorMiner https://arxiv.org/abs/2602.14670。FactorMiner 这里研究的是 minihellboy/factorminer 这个公开实现，不能把论文所有实验声称为其已复现结果。

## 3. RD-Agent(Q) 源码核查

### 3.1 调用链

- `rdagent/app/qlib_rd_loop/quant.py` 30–155：QuantRDLoop 初始化因子/模型各自 proposal、coder、runner、summarizer；direct_exp_gen 选择 factor/model，调用 coding→running→feedback。main 有 step_n、loop_n、all_duration，支持 session load。确实实现研发循环，不是一个单纯行情工具。
- `rdagent/components/workflow/rd_loop.py`：RDLoop 的 _propose、_exp_gen、coding、running、feedback、record，包含人机交互接口；AQS 只借鉴步骤职责，不拷贝运行生命周期。
- `rdagent/scenarios/qlib/proposal/quant_proposal.py` 50–179：支持 bandit/llm/random 三种方向选择，按既往实验和 action 构造上下文，并从模型 JSON 生成 QlibQuantHypothesis；仅在 AQS 允许的受限策略空间内复现这种反馈思想。
- `rdagent/core/proposal.py`：Hypothesis、ExperimentFeedback、Trace、父子实验与选择逻辑；AQS 已有 Mission、任务状态、冻结协议、版本/证据登记，故不要复制 Trace 持久化。
- `rdagent/components/coder/factor_coder/factor.py` 99–210：FactorFBWorkspace.execute 把数据链接到 workspace，调用 factor.py（subprocess、shell=True），读取 HDF 产物；缓存键依赖 data_type 与代码，不能作为 AQS 带 PIT 快照/数据哈希/审计的证据标识。生成程序不能在 AQS 主进程或拥有用户密钥/盲数的容器中直接运行。
- `rdagent/scenarios/qlib/developer/factor_runner.py`：QlibFactorRunner.develop、calculate_information_coefficient、deduplicate_new_factors；因子运行及去重与 Qlib 数据、实验 workspace 耦合。
- `rdagent/scenarios/qlib/experiment/factor_template/conf_combined_factors.yaml`：csi300、TopkDropoutStrategy、LightGBM、默认 train/valid/test 与交易费用，标签有未来 close 引用（必须仅用于训练标签，禁止成为决策输入）。默认 test 段并非 AQS 独立密封盲测，不能按迭代反馈反复拿它做正式最终评价。
- `rdagent/oai/llm_utils.py` 与 proposal 中 APIBackend 调用说明存在自己的 LLM 调用入口，必须替换或隔离，禁止绕过 AQS 预算/授权/停止控制。

### 3.2 实测缺陷和迁移决定

`rdagent/scenarios/qlib/proposal/bandit.py` 21–52、84–108：发现年化收益字段带一个尾随空格，正常键输入得 0；sharpe 实际为 ARR / -MDD（非通常 Sharpe），负数 MDD 经取负后正向进入奖励；只要用默认奖励可能误导研发方向。更新后验也需要按数学公式和独立测试复核，不能当现成最优策略调度器。

使用 .2 年化、-.1 最大回撤的构造输入离线执行：
- 正常字段名：arr=0、mdd=-0.1、sharpe=0；
- 人为带空格字段名：arr=0.2、mdd=-0.1、sharpe=2；reward vector 回撤分量为 +0.1。
这不是市场实测，而是源代码行为探针。**整个 bandit.py 禁止进入运行时复制白名单。**

### 3.3 使用边界与原因

- AQS R1 要自主发现、任意合法受限短线策略中的两轮交易会计，不只是截面选股因子/模型。RD-Agent 不能自动补齐 A 股 T+1、停牌、涨跌停、历史复权、真实撮合时点、国内期货乘数/保证金/换月。
- pyproject Python>=3.10，requirements 含 litellm、langchain、pyarrow、pandarallel、docker、mlflow、prefect 等；官方运行文档 Linux/Docker 路径。不能把 requirements 合并进 AQS p311 主环境。
- 接入路径：R1 复用原 AQS 任务与角色路由，借鉴 stage pattern；R1 后单独锁定 RD-Agent 在 WSL2/Linux 环境做离线/授权模型对照实验；只允许经过 AQS 严格 schema 验证的候选 spec 和溯源元数据回流。不允许把其回测结果直接标 R 或提交主策略库。未接通时 AQS 继续自研链。
- E1 主循环核查，E2 bandit 探针，完整 RD-Agent/Qlib 未部署（环境无 Qlib/Docker CLI，Git HTTPS 访问遇到证书链问题；已通过 GitHub API 查阅固定源码，不得关闭 TLS 验证来绕过）。

## 4. AgentQuant 源码核查

### 4.1 可复制的小组件

- `src/agent/attempt_history.py` 12–98，fold_attempt_history：保留每次尝试索引、分数、参数摘要并挑选最佳/最差/最近扩展内容；摘要超字符预算抛 ValueError。对 AQS 是低耦合纯标准库，实际测得 3 条尝试全部可查，其中失败的 sharpe 保持 null，预算 10 时显式报错。注意 char_budget 只统计摘要和 repr 展开，不等于最终 JSON 字节/模型 token 预算，存在长参数/非有限评分/理由中的不可信文本；AQS 需要规范化、分页/有界摘要及最终序列化上限。
- `src/gate/dsr.py` 12–32：expected_max_sharpe、deflated_sharpe_ratio，纯 math/statistics，适合做统计核；每期 Sharpe，非年化。实测 SR=门槛时 0.5；同 0.01 方差，2 次约 0.0519755，20 次约 0.1900708；n_obs=1 返回 0；NaN 输入返回 NaN。后者不能当合法评分。包装层需严格校验、统一期间、真实有效样本数/偏度/峰度，统计不足 NOT_EVALUATED。
- `src/gate/bootstrap.py`：paired_max_t_exceedances 与 circular fixed-length block 采样；可选 NumPy 小组件，配对且固定随机种子。实测相同 2×8 构造数据、block=2、999 次、seed=7 得相同 (t=19.000000000000004, exceedance=0)。这里只是确定性小试，不能解释为 p=0 或金融有效性；包装使用 (+1)/(B+1)，配对 ID、相同窗、缺失、零方差、相关性、样本不足须独立校验。
- 内部 gate 测试文件 `tests/test_gate.py` 有错误试验、DSR、tamper、seed coverage 等测试设计；本次仅阅读，并未跑 upstream 全量 pytest。

### 4.2 不直接复制

- `src/gate/gate.py` 25–169：Gate.evaluate 依候选/基准 scores 与 ledger 自动计算 maxT；protected scores 作为参数进来，缺失回拒。这不是独立安全域。_dsr_check 允许 effective_n_obs，但 evaluate 调用未传入，默认 k seeds × n_obs；重复种子共享市场窗口会高估样本量。使用正态默认 skew/kurt，不能当 AQS 正式 DSR。gate 可配置跳过 DSR，且接收外部 protected_candidate；禁止映射 promote→AQS 正式准入。
- `src/gate/ledger.py`：JSONL 哈希链、fcntl 文件锁、外部 expected_head/count 校验。Windows 主环境 fcntl 不可用；AQS 已有冻结协议、试验登记、事务及审计体系。只借鉴 append-only/checkpoint，不能建立第二权威账本。
- `src/agent/episode_splits.py` 导出合成 OHLCV、切分及成本；`src/backtest/pit_view.py` 封装局部时间截断；这些不是交易所 PIT/独立盲域的充分实现。
- `src/agent/selection.py`、`src/memory/models.py` 用于候选评分和经验记录参考。AgentQuant 原 pyproject 包要求 numpy>=1.26,<2.0，AQS 主工程不需要整仓安装；离线本次 numpy=2.3.5，仅 bootstrap 小模块通过该样本，不证明全包兼容。DSR、fold 以 p311 标准库接入优先。

## 5. FactorMiner 源码核查

### 5.1 可复用能力和源码

- `factorminer/core/parser.py` 203–363，typed DSL token/递归解析、feature/operator registry；`factorminer/core/types.py` 定义算子、参数范围与特征表；`factorminer/core/expression_tree.py` NumPy 二维 (资产, 时间) 面板信号计算。
- `factorminer/core/canonicalizer.py` 38–115、151–213，SymPy 规范化与 MD5；适合候选相似度/去重建议，不能做证据哈希或行为等价判定。
- `factorminer/evaluation/correlation.py` 17–101，截面 rank/correlation；不足 5 个联合有效观测时返回 0，退化方差也贡献 0；需独立覆盖率/有效横截面数与非有限输入检查，不能把缺证据当不相关。
- `factorminer/memory/memory_store.py` 15–167：经验状态、成功模式、失败方向、洞察及 version；数据 class 可独立复制作为进出适配 DTO。序列化实测可往返；默认 confidence 等没有 AQS 来源证明或权限，必须外层附证据、范围、失效日期和层级。
- `factorminer/memory/formation.py`、`factorminer/memory/evolution.py`：用分类/统计提炼经验，合并、衰减、重新分类和剪枝；`factorminer/architecture/skill_memory.py` 的 TransferableSkillMemoryPolicy 包装检索、形成、演进、可迁移研究技能；仅参考，避免自动永久屏蔽因子或升 L2/L3。
- `factorminer/core/ralph_loop.py` 实现 retrieve→generate→evaluate→library update、预算和持久化；`factorminer/agent/factor_generator.py` 有 LLMProvider、批量候选和解析重试。已存在 AQS Mission 与统一网关，故不复制整个 loop 和 provider。
- `factorminer/agent/output_parser.py` 可从 LLM 文本提取公式，但 AQS 采用严格 JSON 和统一契约，不使用宽松文本提取。

### 5.2 离线实测（关键发现）

在 Python 3.12.16 / NumPy 2.3.5 / pandas 2.2.3 / SymPy 1.14.0 上，母体为两资产五时点的构造数组。测试结果：

| 输入/测试 | 上游实际表现 | AQS 接入要求 |
|---|---|---|
| Mean($close,3) | 前两时点 NaN，随后真实均值；新增未来柱不改变旧值 | 保留 warmup 空值，不交易 |
| Unknown($close) | SyntaxError | 拒绝 |
| Delay($close,-1) | 允许解析且计算，最后时点出现第一时点的值 | 必须在执行前拒绝非正延迟，不能信任 parser |
| Delay($close,0) | 运行时报 shape 错误 | 执行前拒绝 |
| Mean($close,3,4) | 多余参数 4 静默丢弃，实际变为 Mean(...,3) | 严格参数数量，禁止静默清洗 |
| Mean($close,3.5) | 接受，计算与窗口 3 相同 | 要求整数窗口 |
| Mean($close,0) | 允许，输出全 NaN | 拒绝零窗口 |
| Add(a,b) vs Add(b,a) | canonicalizer 识别相同 | 可作辅助指纹 |
| Div(x,x) 与常数1，x全0 | 除法实际0，常数实际1；符号规范化分别为 1 与 1.000…，哈希不同 | 符号化与缺失/安全除法语义不等价；必须真实行为复核 |
| 6资产同序与反序 | Spearman 为 +1/-1 | 考虑正负同质、样本/时间对齐 |
| 4资产与自身 | 返回 0.0 | NOT_EVALUATED，不可判新颖 |
| ExperienceMemory roundtrip | 对象序列化/反序列化相同 | 映射 AQS 记忆中心，禁止独立权威库 |

第一批探针曾因断言“负延迟必须被拒绝”退出码 1；随后将负面样例改为观察、复核实际行为，成功完成第二批（exit 0），并未修复上游。不是所有测试通过，**未修补的 parser 不允许生产接入**。源码原因：parser 294–300 对参数映射未严格检查额外参数；OperatorNode 和表达式运行时未在 parse 边界完整约束，窗口被数值转换。canonicalizer 79–82 使用 SymPy simplify + MD5，必须限制公式大小/耗时，不参与数据/策略证据唯一身份。

### 5.3 版本与适配边界

FactorMiner pyproject requires-python >=3.12，AQS 用户本地 p311。即使部分纯模块语法可在 3.11 运行，也不视整包支持。大 worker 若选用，独立 Python 3.12/CPU 环境，禁止 GPU、MCP、LLM provider、数据下载等可选依赖或能力，禁止安装 all extras。只装算子/面板所需 numpy/pandas，canonicalizer 可选 SymPy。没有可用 3.12 时保留 AQS 解释器和原去重；R1 不等待。AQS 期货短线不能单用因子面板替代交易规则与合约会计。

## 6. 对现有 AQS 的实际差距核对

基线 develop HEAD 为上表的 2d4f2a...，不是用户本机当前工作树。用户已决定一期未验收直接进入二期；以下现存代码不是已正式验收的证明。

| 原模块及已核查入口 | 现状与下一步 |
|---|---|
| poc/research/llm_hypothesis.py，generate_hypothesis_with_model 180–245 | 先创建固定 template，再由模型替换 statement；失败 fallback 标 template_fallback。需增加真正策略规格/假设选择自由度，保留原入口人工兼容，不将模板换文案当自主策略。 |
| poc/research/local_strategy_forge.py，StrategyLogic、generate_strategy_code、_Program、forge_strategy | 已有受限 AST 解释器与自检；R1 应扩展最小策略 DSL 并接实际回测，绝不能直接改为 RD-Agent 任意 Python 子进程。 |
| poc/research/local_daily_experiment.py 86–140，run_registered_local_experiment | 已登记冻结快照、配置、结果 hash，但调用 accounts_at_next_close，config 为 FixedThreshold。必须真实消费冻结候选策略版本，而非只在参数/标签层变化。 |
| poc/research/local_strategy_registry.py，LocalStrategyRegistry，validate_strategy_code | 保留版本、组件、变更，附 vendor 版本与 spec digest；不新造 registry。 |
| poc/research/synthetic_experiment_register.py，FrozenProtocol、SyntheticExperimentRegister.claim_start/finish | 保留原试验账本/状态/证据，DSR、多重检验由其导出所有尝试及统计 series。 |
| poc/memory/local_research_memory.py，record_local_experiment_memories/search_local_memories | 已有实验档案记忆与检索；扩展成功/失败/证据等级和 scope，外部 DTO 不替代存储。 |
| poc/scheduler/task_state.py，Task.claim/heartbeat/write_checkpoint/succeed/fail/pause/cancel | 原任务状态、租约与恢复保留，Mission 自动调度用真实 handler，不复制 RDLoop/RalphLoop。 |
| poc/model_gateway/role_router.py，RoleModelRouter.invoke 224–344 | 真实传输已有配置/审计，仍要接预算预留、授权、停止/fence 和 idempotency。禁止外部 provider 直接使用真实 Key。 |
| poc/budget/ledger.py，BudgetLedger.reserve/mark_unknown/settle | 保留四级账本及对账，禁止引入另外一套决定额度的 budget tracker。 |
| poc/backtest/local_daily_robustness.py，run_local_robustness；poc/backtest/local_daily_close.py | 现成 robustness baseline 使用 FixedThreshold，需改为真实 strategy/spec 再做 OOS；不可直接以外部 top-k 返回替代。 |

## 7. 环境与实验审计记录

本机审查执行环境（并非用户 Windows）Python 3.12.16，numpy 2.3.5，pandas 2.2.3，sympy 1.14.0；scipy 可用，pytest、torch、Qlib、SQLAlchemy 和 Docker CLI 在此次探查中不可用。Git 直连因证书链失败（exit 128），未关闭验证；GitHub connector 读取 commit 和 tree，按 commit 获取文本并用 git blob SHA1 验证 19 个本地选定源文件。没有调用或申请模型付费、没有修改用户仓库或启动真实交易。探针包括原函数 DSR、bootstrap、历史摘要、公式解析/执行、符号化、相关性、记忆 DTO、bandit 指标映射。结果为上文的具体观察；完整项目安装及单测矩阵未执行，依赖冲突是静态分析而非完整 resolver 结果，无法据此估计节省工期百分比或保证收益。

## 8. 给 DS 的后续工程计划

本报告不授权 AI 再次自由选型。读取同批交付的 OSS_INTEGRATION_PLAN_V1.md（固定任务与适配契约）、OSS_REUSE_LOCK_V1.json（文件与哈希白名单）、MASTER_TODO_V3_2.md（唯一现行研发调度入口）。优先执行 R1 自主股票闭环，复制模块按其对应切片滚动接入；不等待整仓部署成功。新增第三方模块访问不等于正式安全门放行。所有许可证、缺陷、测试、适配和回退记录按新计划落入仓库第三方清单与相关 OpenSpec。附带实际复制脚本 oss_import_locked.py，已在隔离的合成 Git 仓库上测试 6 类操作（dry-run 零写入、选定文件字节与许可证正确复制、重复幂等、拒绝 reference、保护已改文件、错误 Git blob 拒绝）；未在用户 Windows 主机或真实 checkout 运行。
