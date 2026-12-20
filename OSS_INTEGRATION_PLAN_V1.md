# AQS 开源能力复用与集成施工方案 V1.0（DS 执行）
2026-12-17｜基线：MASTER_TODO_V3_2.md｜源码报告：OSS_SOURCE_RESEARCH_V1.md｜机器白名单：OSS_REUSE_LOCK_V1.json

## 0. 执行原则（强制）

本方案已经完成一次真实源码级选型和限定组件离线探针。不是第三方整包 E3/E4 通过证明。AI 不得重新进行大范围选型、复制所有目录、将第三方程序当 AQS 权威流程；不得让任何可选第三方能力成为 R1 或 R2 的全局阻塞。先按 R1-00 承接已开发内容；复用只改变“实现手段”，不改变 P2 需求、原数据/预算/审计/研究资格等硬门。V3.2 §4 为唯一调度；本文件定义施工细节，既有同等实证能力则核对、接线，不重复创建。

### 0.1 四种复用级别

| 标识 | 定义 |
|---|---|
| COPY_WITH_WRAPPER | 按锁定文件逐字复制到 vendor，增加非 vendor 包装、说明及定向负面测试，通过后才能接业务；失败使用 AQS 同契约实现 |
| OPTIONAL_COPY | 仅在对应阶段通过环境与性能/语义门后复制；缺依赖或测试失败不阻塞主链 |
| REFERENCE | 只学习源码的设计和接口，不把文件作为产品运行代码引入 |
| ISOLATED_POC | 完整第三方 repo 只允许在工程外独立一次性验证目录读取/测试，不进入主仓，不给真实资源默认权限；评估通过才启用返回受限候选的接口 |

### 0.2 已批准的默认路线

- R1：继续使用原 AQS 的任务、模型网关、PIT、策略注册、受限编译、自有股票会计、记忆；**不是** RD-Agent/Qlib 先跑通才能开始。R1-08/09 可立即选用 AgentQuant 历史摘要，缺失用 AQS 有界摘要。R1-09 最早闭环优先。
- R2：有界历史反馈 + 真实每期收益 DSR；增加可选 FactorMiner 受限信号计算及因子去重；记忆 DTO 附加 AQS 权限/证据；股票/期货仍各自会计。RD-Agent 独立 A/B 研究基准并行，条件满足才成为可选研究提议器，不调用其任意代码执行路径进入 AQS。
- R3：保持原运行引擎、管理界面、资格与验收；不开新的 UI、真实模拟或实盘范围。
- 许可：三个固定版本根 LICENSE 均 MIT，直接复制须随分发保留完整版权/许可。只使用锁内批准文件；原始数据、样例数据、图、权重、模型 API 与依赖分别审查。不要把第三方许可证改写为 AQS 自有许可。缺许可来源或 hash 不符即禁止复制。

## 1. 最小架构

```text
AQS Mission / task journal + lease/fence + approvals/STOP
             |
             +--> role router + BudgetLedger + restricted proposal schema
             |            |-- existing AQS A00/A01/A02/A04/A09 (default)
             |            `-- optional RD-Agent proposal sidecar (later; no direct provider)
             |
             +--> frozen protocol + PIT training/nonblind OOS snapshots
             +--> validated StrategySpec + AQS StrategyRegistry
             |       |-- native restricted engine (default)
             |       `-- FactorMiner restricted signal worker (optional CPU)
             +--> AQS stock / futures accounting, actual transactions
             +--> AQS evaluation / DSR / optional paired bootstrap
             +--> independent audit / sealed holdout / replay / R admission
             +--> existing experiment ledger + candidate archive + AQS Memory
                     |-- AgentQuant bounded history view (optional)
                     `-- FactorMiner experience DTO (optional)
```

唯一权威：Mission、Task、审批/停止、BudgetLedger、Snapshot、FrozenProtocol、StrategyVersion、Experiment/Attempt、独立 Gate、策略资产、记忆全部由 AQS 持有。第三方只能计算、建议、提供证据，不能创建正式资产、决定 R、直接写 AQS 数据库或变更配置/安全阈值。

## 2. 精确复制白名单与技术锁

仓库及 commit 以 OSS_REUSE_LOCK_V1.json 为准；以下是核心批准路径和目标（不得自行扩大）。AQS 根目录以实际存在的 pyproject/poc 为准；目标路径是新增建议，如本机已有同名整合实现，核验后复用，禁止覆盖。

| 编号 | 上游源路径 | 目标路径 | 模式 / 阶段 |
|---|---|---|---|
| AQ-HIST | AgentQuant/src/agent/attempt_history.py | poc/_vendor/agentquant/attempt_history.py | COPY_WITH_WRAPPER / R1-08/09 |
| AQ-DSR | AgentQuant/src/gate/dsr.py | poc/_vendor/agentquant/dsr.py | COPY_WITH_WRAPPER / R2-05S/F |
| AQ-BOOT | AgentQuant/src/gate/bootstrap.py | poc/_vendor/agentquant/bootstrap.py | OPTIONAL_COPY / R2-05S/F |
| FM-MEM | FactorMiner/factorminer/memory/memory_store.py | poc/_vendor/factorminer/memory_store.py | COPY_WITH_WRAPPER / R2-06 |
| FM-PARSE | FactorMiner/factorminer/core/{types.py,expression_tree.py,parser.py} | third_party/factorminer_worker/upstream/factorminer/core/ 原路径 | OPTIONAL_COPY / R2-03 |
| FM-INIT | FactorMiner/factorminer/{__init__.py,_lazy_exports.py,core/__init__.py} | 同 worker 独立路径 | OPTIONAL_COPY / R2-03 |
| FM-CAN | FactorMiner/factorminer/core/canonicalizer.py | 同 worker 独立路径 | OPTIONAL_COPY / R2-03、R2-06 |
| FM-CORR | FactorMiner/factorminer/evaluation/correlation.py | 同 worker 独立路径 | OPTIONAL_COPY / R2-05S、R2-06 |
| RD-REF | RD-Agent/rdagent/...（锁内 reference） | 不复制到 AQS runtime；工程外验证目录 | REFERENCE / O-05 |
| LICENSE | 各 LICENSE | third_party/licenses/{agentquant,factorminer,rdagent}/LICENSE | 随所复制组件保留，独立验证保留上游许可 |

不复制 AgentQuant 的 gate.py、ledger.py、backtest、模型 provider、src 顶层包；不复制 FactorMiner 的 RalphLoop/HelixLoop、LLM、memory_policy 及整个 memory/evaluation 库；不复制 RD-Agent 的 bandit.py、QuantRDLoop、FactorFBWorkspace、Qlib 内部账户/回测配置至 AQS 生产代码。

### 2.1 复制过程（用户本地 Windows PowerShell + p311；仓库外下载）

1. `git status --short --branch`，`git rev-parse HEAD`；记录真实工作树，不 reset/clean，不覆盖已存在未知文件。不默认提交/push/CI。
2. 把 OSS_REUSE_LOCK_V1.json 放在 AQS 根 `third_party/OSS_REUSE_LOCK_V1.json`（先确认本地路径）。源验证目录要在工程根以外，例如 sibling `aqs-oss-review`，每个仓库一个子目录；仅 clone/fetch 官方 GitHub URL，不执行 repo 中脚本，不读 .env，不导入真实数据库。
3. 每次只获取当前任务所需仓库（下列以 AQ 为例），锁定 commit，不用 main 漂移。网络错误先记录；不得禁用 TLS、绕过代理或要求用户提供 GitHub 权限给未知服务。一次网络失败、一次不同的安全修复；超过上限按 V3.2 冻结。若 Git 拉取失败但可信官方 API 可用，可下载固定 commit 的单文件原字节并验证 Git blob。

```powershell
# 从 AQS 工程根执行；若目录已存在，先检查 remote/HEAD，不覆盖
$review = Join-Path (Split-Path (Get-Location).Path -Parent) "aqs-oss-review"
$repo = Join-Path $review "agentquant"
$commit = "11eb7bdde027061e06fd083882059b317f5d37f7"
New-Item -ItemType Directory -Force $review | Out-Null
# 仅在 $repo 不存在时执行 init；已存在时必须核查 remote
git init $repo
git -C $repo remote add origin https://github.com/OnePunchMonk/AgentQuant.git
git -C $repo fetch --depth=1 origin $commit
if ($LASTEXITCODE -ne 0) { throw "Pinned fetch failed; preserve evidence and use fallback" }
git -C $repo rev-parse FETCH_HEAD
# FETCH_HEAD 必须完全等于 $commit；不必 checkout，不执行 hooks/代码
git -C $repo cat-file -t $commit
# 必须返回 commit
```

FactorMiner commit d0be2b5c129fe04fcc5432449d7a451c42aafe25，RD-Agent commit 484776c211e4fbbeef03e0ec00d6bbee7362a4f4；每次从 lock 读取 URL 和 commit，不手工选择其他分支。固定 Git 对象而非网络浮动 raw main。Windows PowerShell 重定向可能改变字节，禁止 `Get-Content | Set-Content` 拷源码。本交付已提供可执行的 `oss_import_locked.py`，放入工程 `scripts/oss_import_locked.py`，优先使用现成工具，不要求 DS 再实现一遍。原文件和许可复制前先 dry-run，核查输出，再加 --apply：

```powershell
python scripts/oss_import_locked.py --lock third_party/OSS_REUSE_LOCK_V1.json --project-root . --repo agentquant --source $repo --select src/agent/attempt_history.py
# 只有前一步通过、确认路径后才执行：
python scripts/oss_import_locked.py --lock third_party/OSS_REUSE_LOCK_V1.json --project-root . --repo agentquant --source $repo --select src/agent/attempt_history.py --apply
```

工具按选定文件自动包含许可，optional 文件另需 --enable-optional，可重复 --select，自动追加原始/目标 hash receipt。只允许 lock 中批准目标前缀，不覆盖已修改文件。若命令中止，检查已写文件及 receipt 后重新 dry-run；不宣称整个复制事务原子。工具在独立临时 Git 夹具验证了 dry-run、实际复制/许可/哈希、重复幂等、reference 拒绝、局部变更保护、错误 blob 拒绝；尚未使用用户本机上游完整仓库做复制。工具核心逻辑下列示意，仅供审阅：

```python
# 核心校验示意；使用同批交付的完整 oss_import_locked.py，不重新实现。
from hashlib import sha1, sha256
from pathlib import Path
import json, subprocess
def git_bytes(repo: Path, commit: str, path: str, expected_blob: str) -> bytes:
    # commit/path 只能从可信本地 lock 读取；不允许模型提供命令、路径参数。
    blob = subprocess.check_output(
        ['git', '-C', str(repo), 'show', f'{commit}:{path}'],
        timeout=30,
    )
    identity = sha1(b'blob ' + str(len(blob)).encode('ascii') + b'\0' + blob).hexdigest()
    if identity != expected_blob:
        raise ValueError('UPSTREAM_BLOB_MISMATCH')
    return blob
# 1) assert repo origin 与 lock URL 一致；validate commit type。
# 2) 仅允许 lock action 为 license/copy_with_wrapper/optional_copy_with_wrapper/
#    optional_copy_isolated 且显式 --enable-optional（可选）与 --select 对应文件。
# 3) 先 verify 所有 selected 及相应 LICENSE，再写；路径 resolve 必须在工程根，
#    拒绝 symlink/path traversal；不覆盖非相同文件（变更走明示 patch）。
# 4) write_bytes，重算 sha256 与 Git blob；输出 receipt，dry_run 不写。
# 5) 不执行上游内容、不写 lock、不读取 SECRET 或外部源码运行配置。
```

记录 `third_party/OSS_IMPORT_RECEIPTS.jsonl`：upstream repo、commit、source path、git blob、original SHA256、目标 path、目标 SHA256、许可 path、import_time、import task、是否 optional、执行结果。原文件尽量不改；对 parser 的必要安全修补使用独立 wrapper 或明确 patch（如必须修改 vendor，保留原始 SHA256、patch、修改后 SHA256、测试和版权；不得把修改后 bytes 宣称为原版）。新增包的空 __init__.py 自有。写 `third_party/NOTICE.md`，登记第三方版权、许可、固定版本、引入理由/边界和补丁。锁中的 action=reference 无 destination，不得复制到业务路径。RD-Agent PoC 可取独立完整 repo，但仍不得将其复制入 AQS。

### 2.2 导入失败时

- AQS 已存在等价函数、通过下面对应验收：优先用现有代码，记录 REUSED_NATIVE；不用复制来凑任务。
- 上游不可取/哈希不符/许可缺失：本次可选依赖记 BLOCKED_EXTERNAL；不能从不明镜像、随机 fork 捞代码，不能手录一大段未经验证源码。
- 默认 fallback：fold 用 AQS 有界摘要；DSR 用独立自研数学核且同等统计验收（若短期不能证明则 NOT_EVALUATED 不授 R）；bootstrap 非充分证据则保守拒绝；FactorMiner 用 AQS 受限 AST/原特征，不将缺失当“全部新增策略可用”；记忆使用原 AQS 结构；RD-Agent 跳过 PoC。不改原安全门。

## 3. AQ-HIST：反馈摘要接入（最先做）

关联 O-01（R1-08、R1-09、R2-01/P2-07.1/07.2）。输入从既有实验登记/结果证据读取，不从模型编造。建议新增 `poc/research/oss_history_adapter.py`，代码调用从原 A00/反馈 handler，不新造 MemoryStore。

### 3.1 契约
输入 AttemptSummary[]：attempt_id、mission_id、protocol_id、spec_digest、snapshot_digest、status、created_at、scope、metric_context_digest、可选 perf{actual_oos_sharpe, total_return, drawdown}、failure_code、evidence_digest。显式禁止盲测收益/参数、secret、文件路径、原模型 reasoning/不可信提示、未授权项目记录。只有相同研究范围、版本和时点可读。normalize：有限数才进入 score；missing→null；参数仅白名单 id/简短数值；最长字符串 256 字符；不可信 error 仅分类和截断摘要。按稳定排序及 attempt_id 映射 `fold_attempt_history` 的 attempt_index 到 AQS ID；不能丢失原 ID。char_budget 默认技术建议 6000，max_full_records 4；实际网关 Token 上限更低优先。超过目录预算使用确定性当前窗口（例如最近 16、最佳/最差各 1；去重，不超 20），保存完整账本单独可寻址，标 excluded_count/truncated=true；若仍超限减为有界分页摘要，绝不能死循环、反复调用模型或默默丢历史。最终 JSON UTF-8 字节和实际 tokenizer 预检；失败转 NO_OP/上下文不足而非越过预算。

输出 FeedbackContext {context_version, mission_id, eligible_attempts[], selected_attempts[], excluded_count, truncation, source_evidence_digests[], context_digest}，合规状态 FAIL 不代表系统死掉，继续合法不同候选；硬安全失败触发 STOP。接入后模型仅看到允许的摘要。以原 AQS 失败/成功证据作为真实输入，修改第一轮反馈引起第二轮选择变化；若模型未授权则明确使用 mock。

测试 AQH-01：3 尝试含无分数失败且都能按 ID 查；AQH-02：超预算时有界降级且全历史留账；AQH-03：NaN/Inf/超长恶意文本拒绝或净化，盲域字段零出现在 prompt；AQH-04：同输入 digest 确定一致；AQH-05：反馈替换导致不同选择/停止（R1-09 实际业务而非文字示例）。通过前默认 native fallback。

## 4. AQ-DSR / AQ-BOOT：统计评价的真实复用

关联 O-02、R2-05S/F（P2-05.3/05.4）。建议 `poc/evaluation/oss_statistics.py`（若已有同类模块则扩展）。DSR 数学函数是计算核，**不能复制 Gate.evaluate，当作独立审计或策略晋升**。

### 4.1 DSR 适配
从已冻结协议和实际交易净权益中导出 ReturnsSeries（periods_per_year、时间索引、同频率无缺失的净收益、交易费、数据和 spec 摘要、起止、预注册试验族），禁止从 LLM 文本取 Sharpe。所有试验含失败、取消、重复、无效参数保留台账，统计子集明确；未知尝试数、试验族混淆或不完整即 NOT_EVALUATED。记录总尝试数、可用于分布估计的有效数、失败数、排除原因及保守处理。不能只保留赢家，不能把重复市场窗口的多个随机种子计为独立观测。策略净收益序列统一期间，按每期均值/标准差估计 Sharpe，年化输入先除 sqrt(periods_per_year)；用真实偏度与非超额峰度定义、方差与真实有效观测数，须在独立统计规则冻结后计算。无风险收益口径也冻结。样本数、方差、有限性、n_trials>=2、skew/kurt/denom、相关性和自相关影响无法证明时 NOT_EVALUATED；禁止使用默认 252、正态假设、多 seed × n_obs 隐式凑数。正式 DSR 阈值按已确认标准；未确认只报指标，不让概率默认 0.95 自动晋升。输出 {status, reason, n_trials_total, eligible_trials, n_effective, period, sr_per_period, hurdle, dsr, skew, kurtosis, test_family_id, source_digests, methodology_version}，任何字段不合法失败关闭。

### 4.2 Bootstrap 适配（可选）
隔离数值组件；基准候选的配对时间窗/seed ID 必须逐一核对，相同数据/费用/严格开发协议，不能仅按数组长度配对。可选 iid 或 circular block 由预注册统计方案决定；固定长度区块不是泛化的 stationary bootstrap。传入有限差值矩阵，候选索引合法，B/随机 seed/block length 先冻结，零方差/过少配对/时间重叠导致独立性未知时保守不足证据。输出 observed_t、exceedance_count、B、corrected_p=(exceedances+1)/(B+1)、方法/版本/输入 digest。只提供 P2 评价证据；PBO、多重比较其他检验、盲测、独立审计仍各自验收。不得为了过门改变 B/阈值/试验族。

验收 AQD-01：数学中心0.5，n=20 的门槛高于 n=2；AQD-02：NaN/Inf、零方差、n<2、缺数据、有效样本不明拒绝；AQD-03：同市场窗的多 seeds 不倍增有效样本；AQD-04：全部尝试入账且失败不隐去；AQD-05：年化与每期口径一致（有定义才换算），实际净收益而非 ARR/MDD；AQB-01：同 seed 固定输出，p 不报告 0；AQB-02：错误配对键、退化矩阵、预注册不匹配拒绝。股票/期货分开用实际收益核验，不得使用股票结果替代期货。无 NumPy 时保留 native/NOT_EVALUATED，不能影响 R1。

## 5. FM-PARSE / FM-CAN / FM-CORR：隔离因子计算（条件性）

关联 O-03、R2-03；FM-CORR 也关联 O-04/R2-06。R1 继续原 AQS 受限 AST。Python 3.12 独立 CPU worker 内由锁复制最小文件，不在 AQS 主 p311 修改 sys.path、不 pip install factorminer[all]，不将 AQS 主工程升 Python。先做 dependency-only 隔离环境（已安装可复用，不自动改他人环境），numpy/pandas 按锁定的可用版本安全解决；sympy 仅需 advisory canonicalizer；未解决两次即冻结。使用纯 NumPy evaluator，不导入 LLM/MCP/GPU。worker 必须满足原沙箱、资源与 STOP 门；仅开发测试合成数据可用 LAB。

### 5.1 安全语法（第一版必须收窄，不直接信任原 parser）
AQS 接收严格 JSON AST 或严格 DSL 文本并转换成内部 AST，定义精确算子、参数和特征白名单。建议首轮 8 个算子 Add/Sub/Mul/Div/Neg/Mean/Delay/Delta（可使用更小但有两个实际不同合法候选）。特征仅 {open, high, low, close, volume} 中数据契约授权字段；复权和其他数据必须有 PIT 版本。允许有限常量；禁任意 Python、属性、函数名自定义、文件、网络、globals、exec/eval、动态注册特征；长度<=1024、深度<=8、节点<=64，窗口为整数 [1,60]（Mean 用 2..60），精确 arity 与 param 数。不自动接受上游 parser 的默认参数或额外参数。JSON AST schema 先强验证；生成规范公式时按上游确定映射，有且仅有规定参数。若允许文本入口，用自有严格 tokenizer/parser 或在锁定 parser 本地补丁中对 trailing_numbers 逐项检查数量、范围、整数、有限性，禁止变换前丢参数；还要再次遍历 AST 确认 feature、arity、参数和值。**只检查返回树不够，因为上游已静默丢弃额外参数。** 负延迟、零窗口、分数窗均拒绝。Div 的零分母/NaN 行为按 AQS 明确口径，例如输出 missing，不可将上游 0 当交易信号；wrapper 要么在计算节点落实该语义，要么先禁 Div（fallback）。warmup/缺失/停牌信号为 NOT_READY，实际交易由 AQS 确定性处理。

### 5.2 Worker 数据/输出契约
建议 `third_party/factorminer_worker/worker.py`（自有薄封装）+ `poc/research/signal_engine_adapter.py`，输入仅用冻结的许可面板：
```json
{"schema_version":1,"request_id":"...","mission_id":"...","snapshot_digest":"...","spec_digest":"...","partition":"TRAIN_OR_NONBLIND_OOS","as_of":"...","features":["close","volume"],"assets":["S1","S2"],"timestamps":["..."],"expression":{"op":"Mean","args":[{"feature":"close"}],"window":3},"limits":{"max_rows":500000,"timeout_ms":5000}}
```
实际面板经 AQS 安全 staging（同 snapshot、固定时间/资产索引、PIT、只读）。worker 只获得本次必要分区，不获得所有数据路径；禁止拥有其他市场、盲测、API keys、主 DB、Docker socket、主机文件、网络、凭证。实际资源上限以 AQS 安全配置为准，默认 CPU/内存/超时受限；示例参数是技术默认不是突破既有资源硬限。输出状态 OK/REJECTED/NOT_READY/TIMEOUT、明确的时间/资产索引和有限 signal/missing mask、request_id、spec/snapshot/worker_version/engine_digest、输出 SHA256、用时；不含 order、positions、资格、回测得分。AQS 在信号消费时严格核对键、shape、时间、版本、摘要，无非有限值（缺失显式）。不能读 worker 的任意路径或 pickled 对象。输出 shape 与 as_of 超前一律拒绝。信号→目标仓位由 AQS StrategySpec/会计在合法下一可成交时点执行；worker 不直接决定现金或订单。承接已有本地解释器，因子引擎仅新增受限 feature，不是新市场交易执行器。

### 5.3 去重与风险
精确 spec digest=SHA256 canonical JSON+engine_version+语义版本；canonicalizer 仅给 advisory equivalence，限输入/timeout，返回符号化 String/提示；MD5 不作 AQS 安全证据。真实行为/收益指纹在同数据与版本对比。对 Spearman 辅助，先对齐相同资产、时间和有效 mask，每期联合样本至少 5 个且非零方差、有效时间窗与覆盖率符合冻结规则；含不充分样本/NaN/Inf 不给新颖结论。用 abs corr 与方向辨别，负相关同样可能是同质；截面均值会抵消不同市场状态，需分窗/行为/收益证据。期货不同横截面不直接套此函数。仅用于预筛，不能将相关性阈值代替独立审计。

验收 FM-01：Mean close 手算、warmup、实际双候选信号和 AQS 交易差异；FM-02：负/零/分数窗口、多余/缺少参数、未知算子、任意 Python、超深/超长拒绝；FM-03：append future invariance、横截面缺失、非有限、PIT 和 mask；FM-04：超时/STOP/逃逸/路径读/网络权限负面实测、输入输出 digest 对齐；FM-05：0/0 不能用符号等价假判；FM-06：6 资产同/逆序 1/-1、不足 5 资产为 NOT_EVALUATED；FM-07：不可用 worker/版本不一致时保持 native 路径，任何指标和资格不冒充。仅当全部适用负面通过且实际产生不同交易，开启 feature_flag，默认仍 off，双跑结果对账再按原 L2 资格处理。不做全包升级。

## 6. FM-MEM：结构化经验与自主进化

关联 O-04（R2-06）。复制 memory_store.py 作为隶属 AQS 的 DTO/转换，不另建 SQLite、向量存储或无证据的成功库。AQS 原 `record_local_experiment_memories` 与 `search_local_memories` 扩展而非重写。上游四类内容映射：
- MiningState -> 按 market/family/mission 聚合尝试统计，不作为研究资产状态；
- SuccessPattern -> L1 研究经验（候选在指定训练/非盲窗口通过某局部评价，不能宣称盈利）；
- ForbiddenDirection -> FailurePattern / 可复验软约束；安全硬否决仅 AQS 独立规则，普通研究失败不是永久禁止；
- StrategicInsight -> L1 候选经验，需来源证据；L2 经过回放/测试审计，L3 人工审批依旧保留；历史盲测只允许已批准结论类别，不泄漏分数或原因细节。

每条记录必须 {memory_id, kind, market, strategy_family, dataset_version, protocol_id, attempt_ids, source_evidence_digests, scope, observed_at, valid_until, confidence_method, support_count, counterexamples, status, tier, version}。默认 confidence=unknown；上游 confidence=1.0 或 success_rate 不直接采信，先由 AQS 独立根据成功/失败记录统计。无证据/过期/越权记录拒绝检索用于自动决策；归档与更新幂等、失效传播；新数据/市场变化可解除旧普通失败的软阻断，但禁止重跑已消耗盲窗。失败经验在同域有限窗口内缩小重复搜索；下一轮在有新证据时复验，或改方向，或正确停止。参考 formation/evolution 而不是复制硬编码分类/置信度更新。

验收 FMM-01：成功/失败/取消/NO_OP 全登记；FMM-02：DTO roundtrip 与 AQS 源记录一致；FMM-03：跨市场、过期、无证据、盲域泄漏拒绝；FMM-04：同 evidence_digest 去重与重启幂等；FMM-05：已知失败反馈改变实际下一轮选择，新证据允许复验；FMM-06：不能自动 L2/L3、不能改权限/核心代码、不能覆盖独立审计决策。

## 7. RD-Agent：独立 PoC 与接入边界

关联 O-05（R1-09 后开始）。**当前判断不采用完整 RD-Agent 替代 AQS 主链，不复制其生产代码。** 用它验证“已有成熟研究循环是否值得成为可选研究引擎权威之外的提议器”；通过才允许后续接入。别让 DS 在这个项目安装上消耗多批次，限制两次实质尝试/30min 诊断/跨两批，正常安装/测试运行须另设墙钟超时与资源预算。

1. 独立 Linux/WSL2 Docker 或 venv，固定 commit；检查源与锁、依赖树、许可，无密钥、盲数据、AQS 卷。官方 `rdagent/app/qlib_rd_loop/quant.py` main 支持 loop_n/step_n/all_duration；先读锁定源码和帮助确认真实参数。示例目标（仅经过 X-01/P0 安全验证且配置/授权齐备时执行）：在独立环境以 `python -m rdagent.app.qlib_rd_loop.quant --loop_n 2 --all_duration 10m` 测试入口；all_duration 的具体格式先从锁定 LoopBase 实现确认，若不接受不得盲改；必须有外层独立 10 min kill。禁止直接执行未经扫描的安装脚本、sudo 或挂 Docker socket 供生成代码用。完整 Qlib 依赖不能安装则标 BLOCKED_EXTERNAL/INTERNAL，不动主环境。
2. 初次 LAB 使用固定 mock/null model、构造/合法本地非盲小样本；若原框架不支持注入模型且无法用极小 adapter 安全兜底，不得用真实 key 顶替 mock。可先做入口/配置/纯计算测试，完整闭环仍 NOT_RUN。所有模型预算按 X-01/X-02 授权，默认零真实费用；必须通过 AQS 网关或等价受控代理，每次 request reservation、attempt id、费用/结算/UNKNOWN、STOP/fence，对上游 provider 直连阻断。
3. A/B 冻结统一 snapshot / universe / train/validation（仅非盲）/手续费、任务目标/模型预算/尝试和时间上限/seed；若 RD-Agent 只能跑截面因子，则只比较共同因子/信号任务，不能直接比较 AQS 短线策略收益；保留真实完整日志与全部失败。记录每个有效不同候选、重复率、成功/失败状态、成本/调用次数、运行耗时、可复现性和反馈驱动差异。不能以 Sharpe/收益一个指标决定接入。没有实际模型授权时仅 LAB 结论。
4. 禁止 upstream 自己的 test window 作为 AQS 正式盲域；最终测试数据不挂载。原回测指标只作外部对照，不可标 R。
5. **可接入的明确接口**：只让其 export ProposalEnvelope {proposal_id, mission_id, source_engine, engine_commit, hypothesis, feature_formula_or_restricted_spec, rationale_summary, evidence_refs, model_call_ids, source_artifact_digest}; 默认 source_engine=RDAGENT_POC，只有 strict schema、scope、证据引用、有限值、长度、无未来/任意代码等核验通过后经 AQS 立项流程。自由 Python、Qlib 模型对象、pickle、代码文件不导入。alpha/模型无法映射受限策略时返回 UNSUPPORTED_SPEC，保持 AQS native，不尝试用万能 Python 执行。AQS A00 唯一决策，AQS 预注册冻结和账户引擎重算；只在有真实支持且同任务基准有复用收益（性能/能力/成本至少一个且安全与可复现不退化）时默认可选 off 开关。O-05 可以 CLOSED_REFERENCE_ONLY 而 R1/R2 正常继续，不算研发失败。

验收 RDP-01 锁定版本/环境及许可；RDP-02 未授权/STOP 零模型传输、隔离负面测试；RDP-03 冻结两个有效不同研究候选、实际开发窗运行及反馈，不允许模板假成功；RDP-04 与 AQS 同口径对照记录（不支持共同任务→明确 N/A）；RDP-05 仅白名单 proposal 回流，拒绝任意代码/数据/重复/不可复现输出；RDP-06 失败回到 native、无权修改独立审计。此次没有达到以上 E3/E4；执行时不得预填 PASS。

## 8. 任务/证据和退出条件（V3.2 §4 调度）

| 切片 | 何时 | 明确交付 | Fallback |
|---|---|---|---|
| O-01 AQ-HIST | R1-00 后，R1-08/09 前或同批；不抢占 R1 | import receipt、wrapper、AQH-01..05；实际上下文接 R1 用例 | native 有界 view |
| O-02 AQ-DSR/BOOT | R1-09 后；与 R2-05S/F 同步 | 标准库 DSR + wrapper，统计负面用例；bootstrap 可选；实际市场收益验收由父项 | native 同能力；证据不足 NOT_EVALUATED |
| O-03 FM-PARSE/CAN | R1-09 后，R2-03 可选 | 独立 worker、严格 validator、FM-01..05/07 | native DSL |
| O-04 FM-MEM/CORR | R1-09 后，与 R2-06 同步；相关性要求市场适用性 | DTO+原记忆契约、FMM-01..06；corr 可选独立验收 FM-06 | native 记忆/去重，缺相关统计 NOT_EVALUATED |
| O-05 RD-Agent | R1-09 后，最低优先级可并行 | 同一冻结目标/预算下隔离 PoC、决策记录、符合条件可选 proposal adapter | CLOSED_REFERENCE_ONLY / BLOCKED_EXTERNAL |

所有 O 的状态包括 NOT_STARTED、READY、WAIT_DEP、IN_PROGRESS、PASS_COMPONENT(明确子功能/档位)、PARTIAL、FALLBACK_NATIVE(等价行为实测)、CLOSED_REFERENCE_ONLY、BLOCKED_INTERNAL/EXTERNAL、VERIFY_PENDING；上游复制完成不等于组件业务通过。O 是可关闭的复用支线，不是任何 R/X 的硬依赖。R/X 自身的能力验收（例如 DSR/PBO、盲域、资格）依旧有效且不降级；使用 native 不免验。无安全 fallback 时只冻结对应能力，仍推进其他 READY。每批在 DEVELOPMENT_PROGRESS + V3.2 §4.3 记录 O 编号、源 commit/blob、目标 SHA256、哪些原测试与实际集成已运行、限制/负面测试证据、未验项、下一条可执行任务。各组件只在已验核相应接口/档位后启用，不按复制的文件数报开发进度。

### 8.1 最短第一批交付（避免原地转圈）
R1-00 接管/检查真实工作树 → 先跑现有股票实验与受限策略测试（只受影响用例） → R1-01/02 建真实 handler 与安全 mock 门 → 若有时间 O-01 把 AQ-HIST vendor 复制/受限 wrapper 初版做完。没有网络则保持主链，采用 native 摘要，下一批做 R1-03..05。不要先跑 RD-Agent、FactorMiner 全量环境安装；R1-09 的两轮业务计算仍最优先。

### 8.2 禁止 DS 自行改变的东西
- 不重做三套 Agent Runtime，不将上游全库、代码生成/执行或模型服务植入主进程；禁止盲数、真实凭证、未授权外部服务、资源开放。
- 不用因子 IC 或 top-k 收益冒充完整短线交易；不越过 A 股与期货实际会计规则。
- 不用库内 PASS、promote、样本分数、缓存/报告冒充 AQS 原八门及正式资格；不以复制、文档、低风险单测数量宣告自主研发成功。
- 未使用某个上游项目不代表二期不能完成；只要 AQS 真实功能满足原验收，就应继续。
