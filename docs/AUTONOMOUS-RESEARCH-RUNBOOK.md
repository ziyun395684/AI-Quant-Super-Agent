# 自主研究的本地验收与交接

## 范围

T41 在新建的临时 SQLite 库中验证股票费用侵蚀和期货移仓成本两个合成场景。每个场景跑两轮，重开服务核对归档、失败原因、决策、实验身份、账本、风控、独立审计、回放和成本。第一轮由风险拒绝，审计及回放未执行。第二轮在新窗口改题，回放须对账一致，审计仍可为证据不足。没有实盘、真实价格、真实盲窗、研究级授予或付费通路。B12 仅在 [T37 核实的合约及日期](EXCHANGE-HISTORY.md)内解除。

## 本机复核范围

本轮交付对象是本机 DEV 工作区的受审输入快照。请按同一批次的 `release-inputs.json` 核对内容和路径，包括工作台构建文件、本机安装依赖锁与对应包。单独检出 Git 提交缺少这些材料时应返回 2。禁止补造缺失文件或替换旧收据。请使用本轮单独验证的干净实例重放，避免转移个人工作台库。

期货历史双轮另见 `exploration.prior_nonblind_futures`。其 `rolls` 仅统计候选在样本外发生的换月。`candidate_test_short` 只核实候选在样本外是否持有空头，训练期或固定对照的空头不计入。风险拒绝后可复核失败账本，不能登记为合格资产。工作台的股票实测结论只归股票栏。

历史真实双轮列在 `exploration.prior_real`。本次验收命令自身不做真实调用，保留 `real_execution=NOT_RUN`。已封存的短测时长按纳秒转换，不能抵作 24 小时或一周。配对结果不确定时显示 INCONCLUSIVE。早期观察中断仅保留在 `incomplete` 中，另核其原始日志，不计通过、不作验收断言来源。正式资格仍由独立逐候选流程裁定。

## 在干净实例重放

1. 使用审查过的本地提交及配套证据。可在新的本机目录检出该提交的干净副本。核对 Git HEAD 与交接中的 SHA。不要复制现有数据库、环境文件、账号、缓存或运行中工作目录。证据不进 Git。仅持有源码时将得到缺失报告。
2. 使用已配好的本机 Python 3.11 环境，版本和测试依赖对照 `requirements-test.txt` 和收据。以代码根为工作目录。下方 `$store` 指向同版本的只读本地证据根，允许与代码分开。既可直接使用原证据根，也可按每条 PASS 任务行的任务号和短名，仅复制其 `result.json` 和 `artifact_refs` 所列脱敏文件，保持相对路径，不使用链接。包括 T41 的 `checks.json` 及其引用。T16 仅读历史状态工件。不要从未核实的清单执行命令。
3. 在无外部连接的本地 PowerShell 会话执行。输出目录须为新的本地路径。每次重放产生新的数据库，关闭连接后清理，仅保留报告。省略输出参数时控制台打印自动分配的相对路径。

```powershell
$env:LAB_OFFLINE='1'
$env:AQS_PROFILE='LAB_OFFLINE'
$env:AQS_V33_LAB_HOST=$null
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='.'
$store=(Resolve-Path artifacts/v33).Path
python -B -m scripts.verify_autonomous_research --market ALL --evidence-root $store --output artifacts/v33/check-both
$LASTEXITCODE
python -B -m scripts.verify_autonomous_research --market STOCK --mission v33-lab-001 --require mechanism --evidence-root $store --output artifacts/v33/check-stock
python -B -m scripts.verify_autonomous_research --market FUTURES --evidence-root $store --output artifacts/v33/check-futures
python -B -m scripts.verify_autonomous_research --market ALL --strict --evidence-root $store --output artifacts/v33/check-complete
$LASTEXITCODE
```

`--mission` 仅为一个市场的新合成 Mission 指定 ID，不能打开同名历史宿主或为其背书。默认股票使用 fees，期货使用 roll。不要在命令行放入敏感内容。指定市场限制所读任务，公共输入仍须完整。

## 读结果与退出码

- 0 表示本次离线机制核查完成。查看 `report.json` 的总状态和每市场五栏，尚有实机、真实或资格缺口时保持 PARTIAL。完整范围用 `--strict`、`--require-complete` 或 `--require complete`。缺项退出 1。引用损坏、过期、重放失败或输入非法退出 2。不可用旧目录接收新结果。
- `tasks` 对照当前 43 行计划与收据。未选市场以 OUT_OF_SCOPE 列在旧项映射。已确认任务有文件损坏时记 RECHECK。查看 `gaps.json`、对应市场 JSON 及其摘要。每轮可顺着 mission、decision、roles、calls、protocol、attempts、ledger、risk、audit、replay、archive、memory 与 previous 查证。期货合成路径没有模型请求。股票使用本地 MOCK，预留量与货币金额分列。
- `trace` 与 `legacy_coverage` 保留 §9 的迁移边界、95 项承接、196 项原始需求追踪、OpenSpec 未勾选数和 BLOCKERS。原追踪沿用已登记状态，不能从自动化通过数推断需求或旧父项已验收。核对 `engineering` 的分级用例总量、构建、扫描、规范、迁移和回滚摘要。该组引用为冻结的发行验证，命令本身只重跑选定市场的合成链路。
- 工程栏只报告本地证据。远端 CI 当前未验，历史红灯另列。探索栏区分合成机制与真实双轮。增量栏须有独立配对结果，持续运行栏区分虚拟时间与实际观察。资产栏不给资格。没有期货专属观察时不得套用股票结果。

## 失效、复原与交接

每次重算源文件、配置、规范、追踪、任务收据和逐件工件摘要。请使用完整的本地检出或受控源码包，包含隐藏的构建配置、公开占位模板、两份工作流、OpenSpec 工具清单和锁文件。代码目录无须 Git 元数据。核查器先对照审核时从版本库核实的文件名集合，发现新增或缺失即拒绝复用。通过后才读取内容，文本统一换行，二进制按字节核对。打包、Compose、镜像、测试、脚本、前端、扫描、文档及规范等输入不按扩展名筛选。只接受公开的根目录 `.env.example` 模板，禁止复制私有环境设置。

排除依赖安装目录、构建产物、缓存及本地验收工件。进度、交接和 START_HERE 是可变记录，不参与工程摘要。任务表另按实时状态、任务卡及迁移规则验证。验收基线清单由已审提交固定，避免收据引用自己。发行时须将受控输入与 Git 版本化清单逐件核对，独立复验干净实例，保留清单和命令。信任起点为已审提交中的 `tools/aqs_v33/verification_baseline.json`。清单绑定源码、任务卡和迁移映射、工程核查及收据。计划状态按当前行重读。工件变化后不得重签旧证据，需由相应任务重新验收，保留旧失败，按新审核版本配套更新清单。核查器不修改任务表，不执行收据中的命令。

验证故障时在另一份隔离副本中仅移走一份 T39 工件，重跑 ALL 应退出 2 并指出 T39，单选 STOCK 仍可核实。只在隔离代码副本中改变业务源码，重跑应报告 SOURCE_PLAN_OR_BASELINE_INVALID。恢复时使用相同已审版本的原件重新建副本，在新路径重算并核对摘要。不要清空已有库、回退共享分支或自动重启外部任务。

迁移证据限合成唤醒表与队列旧库。行为回滚限合成能力版本，未验生产迁移、真实恢复时长和跨服务事务。报告无法独立核实、授权不足或遇安全边界时停止并交人工复核。用 `python -B -m pytest tests/unit/test_v33_verifier.py -k v33_t41 -q` 复跑定向用例，用 `python -B tools/aqs_v33/check_plan.py --receipts` 从原证据根检查任务收据。两者都不能替代主审。
