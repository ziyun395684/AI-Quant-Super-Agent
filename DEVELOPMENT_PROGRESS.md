# 开发进度（B2执行检查点）

## M00 工程接管 — PASS（2026-12-12，Asia/Shanghai）
- Git安全基线：根提交 `d775b34`；此前全工作区未提交文件已检查，未清理/覆盖。秘密目录 `.secrets/` 和 `.env` 均受忽略；提交前针对本地三份秘密值对暂存文本做匹配扫描，未发现泄漏。既有证据文件存在112条空白符诊断，作为未修改的基线报告保留，不阻断接管。
- 凭证轮换：本项目MySQL root、应用及受限测试身份已原子轮换；三项新值经本地MySQL连接验证。值未输出/入Git；保留项目数据卷。无其他容器或卷被操作。
- 环境：`conda run -n p311 python --version` → Python 3.11.17。该环境已有 SQLAlchemy 2.1.9、PyMySQL 2.2.8、pytest 8.3.3、redis-py 6.4.0；未修改共享环境。项目 `pyproject.toml`/`uv.lock` 尚未声明现存运行依赖，列为M01工程化任务。
- OpenSpec：项目局部声明固定 `@fission-ai/openspec` 2.4.0（`.tools/openspec/package-lock.json`），没有全局安装；本次检查未发现`.tools/openspec/node_modules`，本次CLI验证改用npm临时执行固定2.4.0版本；已初始化 `spec-driven`/Chinese/Codex，保留AGENTS.md及现有规则。CLI `doctor`退出0、`schema validate spec-driven`退出0。当前无已验证能力spec，未预填。
- 验证：`conda run -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` → 退出0，3 passed（0.04s）；`conda run -n p311 python -m pytest --collect-only -q` → 退出0，16 collected（0.43s）；`docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet` → 退出0。原有MySQL S1-01报告已核对，不重复842.66秒全套测试；报告限定DB13为单记录隔离恢复，不扩大解释。
- 提交：`d775b34` 安全初始基线；接管文档更新待独立提交。

## M01 关系库与事件总线 — PASS（限定本地PoC；2026-12-12）
- 依据：父目录`docs/S1 数据库及事件总线技术验证任务.md`第5节DB01–14、EVT01–16及`docs/modules/resources.md`；既有S1-01报告复用DB01–12/14证据，不重跑842.66秒回归。
- DB13：`conda run -n p311 python -m pytest tests/integration/test_db13_backup_restore.py -q -s` → exit 0，1 passed。对`aqs_poc_test`全部14表做逻辑dump、恢复到随机隔离schema并核对表/列结构及逐表行数；产物元数据在忽略目录`artifacts/db13/`，不是实例级灾备。
- 最新全回归：`conda run -n p311 python -m pytest tests/unit tests/integration/test_db13_backup_restore.py tests/integration/test_mysql_redis_events.py tests/integration/test_redis_noeviction.py -q` → exit 0，18 passed in 72.74s。真实MySQL/专属Redis集成包含回滚、1000事件全量对账及重建、pending接管、Redis停复、发布DLQ、坏envelope隔离、4消费者400事件并发、MySQL自动修复聚合版本缺口、relay进程terminate后租约接管。独立32MiB Redis容器验证noeviction；未对持久服务施压。
- EVT01–16矩阵已按实测更新：EVT03为单次relay进程故障注入；EVT10为单聚合缺口恢复；EVT14为隔离容器压力验证；EVT16为固定1000条批次权威Outbox/Stream/Inbox/副作用100%计数对账。以上均不代表生产SLO/全业务域规模。详细范围见`docs/poc-reports/M01-REDIS-OUTBOX-REPORT.md`及`ACCEPTANCE_CRITERIA.md`。
- 环境/配置：`docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet` → exit 0；本地OpenSpec变更验证待提交前复核。数据库/Redis为本项目专属健康服务；Redis命名卷保留。未改共享p311。
- OpenSpec change `complete-database-event-foundation`实施任务已实测完成；同步durable-event-delivery主spec并校验后归档。
- 风险边界：B02完整SBOM/CVE/许可证审查继续OPEN，仅阻断生产使用；本地合成PoC继续。B04/B05仍OPEN，后续按READY依赖开发。无真实AI/授权市场数据/真实订单/正式资格结论。
- 下一项：M02独立控制与预算，依赖M01已满足；实施前逐条读取安全控制完整规格及父目录原文，先做确定性控制服务/预算原子性薄切片。

## 阻塞与验收边界
- B03本项目测试密码泄露风险：RESOLVED（凭证已轮换并验证）。
- B06 OpenSpec：RESOLVED（项目本地CLI完成初始化及校验）。
- B01限定PoC测试库整库恢复RESOLVED；全实例/正式灾备非M01范围。B02完整CVE/许可证审查仍OPEN；B04/B05仍OPEN。无真实AI、授权市场数据、真实订单或正式资格的验收结论。


## B2.1 Skills增强包整合 — PASS（2026-12-12，Asia/Shanghai）
- 保护现有成果：基线`master` / `5b08784`；M00、M01状态和既有报告保留。整合前工作树已有AGENTS.md修改、12个项目Skill目录、B2.1文档、M02 OpenSpec变更和验证脚本，均未覆盖、删除、重置、清理或提交；未操作数据库、Docker容器或数据卷。
- Skills：`.agents/skills/`中的12个B2.1项目Skills均有唯一匹配name、描述及`SKILL.md`；另外保留7个OpenSpec官方生成Skills（共19个目录）。修正验证器将B2.1清单与官方生成Skills区分，`conda run -n p311 python scripts/validate_skills.py` → exit 0，12/12项目Skills通过。
- 规则与OpenSpec：AGENTS.md B2.1条款确认是流程约定，不赋予权限；Skills明确保留服务端/执行环境强制控制、零实盘、数据授权、费用审批、测试真实性等边界。M02计划留在`openspec/changes/`，现有M01已验证能力留在`openspec/specs/`；官方CLI 2.4.0严格验证M02 change通过。未发现与当前硬约束或OpenSpec分层规则冲突。
- Codex技能可发现性：项目目录结构、SKILL.md frontmatter及19项唯一名称均已验证；本次任务实际遵循python-quality、test-engineering、git-workflow和openspec-workflow工作流。Codex没有提供自动触发遥测，故自动触发准确率及其余场景的端到端调用记为PARTIAL/NOT_RUN，不虚报全套触发通过。
- 本次检查：`conda run -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` → exit 0，9 passed in 0.59s；`conda run -n p311 python -m pytest --collect-only -q` → exit 0，33 collected in 0.66s；不是M01全量集成回归。`git diff --check` → exit 0。既有M01全回归仅引用历史报告（18 passed），没有重复执行。
- OpenSpec：固定包声明/锁文件为2.4.0；截至2026-12-12检查npm官方registry `latest` 为2.4.0。当前无项目本地node_modules，使用`npm exec --yes --package=@fission-ai/openspec@2.4.0 -- openspec validate m02-independent-control-budget --strict --no-interactive` → exit 0；`openspec --version`→2.4.0。没有全局安装。
- 当前边界：M02预算/独立控制任务仍未实现；OpenSpec change仅计划且验证有效，不代表M02验收通过。下一会话从M02开始，按父目录安全规格及项目`security-audit`、`architecture-guard`、`test-engineering`技能实施薄切片；不重复已完成M00/M01，除非必要回归。
- 详细整合和逐项验证见`docs/B2.1-INTEGRATION-REPORT.md`。


## M02 独立控制与预算 — 进行中检查点（2026-12-12）
- 已确认权威需求：`docs/DECISIONS.md` D01–D10；`docs/modules/resources.md` V1.1 第2节、13–14节；`docs/modules/safety.md` 第2–3节。将预算层级冲突修正为全局月度、全局日度、项目、任务；Agent费用统计/调用限额是辅助控制，不能替代四级预算。OpenSpec严格校验通过。
- 已交付窄切片：`poc/security/control.py`新增fail-closed持久化控制状态、STOP/显式人工确认恢复、单调fencing token、actor/reason审计记录；危险副作用的fence检查要求在调用者同一活动事务中进行。新安装默认为STOPPED。实现不提供身份认证/授权、真正独立进程/本地接管通路或防篡改审计，也不证明MySQL并发锁语义；这些仍未验收。
- 单测证据：`conda run --no-capture-output -n p311 python -m pytest tests/unit/test_safety_control.py -q` → exit 0，4 passed（SQLite；文件重开模拟进程重启）。回归：`conda run --no-capture-output -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` → exit 0，13 passed。收集：`conda run --no-capture-output -n p311 python -m pytest --collect-only -q` → exit 0，37 collected；收集不连接MySQL。`npm exec --yes --package=@fission-ai/openspec@2.4.0 -- openspec validate m02-independent-control-budget --strict --no-interactive` → exit 0。`git diff --check` → exit 0。
- 测试过程透明记录：最初回归中新增重启测试遇到默认pytest临时目录访问拒绝，故改用项目`.pytest_cache`内唯一随机SQLite文件并在测试finally仅删除该测试文件；期间捕获到未初始化表的SQLAlchemy错误，已修复为fail-closed `SafetyControlUnavailable`，最终上述回归全通过。并行启动conda命令曾导致conda临时文件占用；改为顺序执行。Ruff未安装于共享p311（`python -m ruff`退出1），未安装/改动共享依赖，静态格式检查NOT_RUN。
- MySQL证据边界：只读检查显示 `aqs-poc-mysql` 与 `aqs-poc-redis` 当前running/healthy；MySQL运行时映射为`127.0.0.1:13306`。该状态不证明凭证认证、测试fixture DDL/清理范围或可用性。本轮未测试连接、未运行任何MySQL/Redis集成测试，未启动/重启/修改容器、网络、凭证、数据库或卷；M02的MySQL原子性及停止/副作用并发序列化仍为NOT_RUN。须先单独审阅精确测试fixture及其隔离/回滚边界，再执行对应集成验收；不将环境探测失败登记为产品阻塞。
- M02其余未完成：四级预算服务/未知费用保护；MySQL预算并发、控制fencing竞态；安全服务独立部署、权限/审批绑定、沙箱和AT09/11/12完整验收。不得因此标记M02-V通过或归档变更。当前OpenSpec任务2.1仅指SQLite确定性实现及单测已完成；2.2仍需MySQL证据。下一项优先实现SQLite可验证的预算账本切片，沿用四级正确层级；随后在充分审阅fixture清理边界后补MySQL集成证据。


### M02 预算账本SQLite切片 — 进行中（2026-12-12）
- 新增`poc/budget/ledger.py`：全局月度、全局日度、项目、任务显式账户；账户未配置或额度不足拒绝；规范请求摘要幂等；四级统一事务预留/结算；UNKNOWN保留原预留；整数最小货币单位；每级台账写入。未设置默认额度，不调用模型/供应商，不处理真实费用。
- 测试：`conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py -q` → exit 0，4 passed（SQLite）；与安全切片合跑`...pytest tests/unit/test_budget_ledger.py tests/unit/test_safety_control.py -q` → exit 0，8 passed。尚未执行MySQL多线程并发、唯一键竞态、deadlock/fault injection，也未验证MySQL事务语义，故OpenSpec 1.2保持未完成。
- OpenSpec任务1.1/2.1/3.1标记为已完成的仅是各自定义的本地薄切片/文档检查；任务1.2/2.2未完成。M02-V仍未通过。


### M02复核续跑检查点（2026-12-12）
- 复查当前Git工作树：保留AGENTS/进度/主任务文档修改、12个Skills及B2.1材料、M02 OpenSpec和本地实现；未暂存、提交、删除或覆盖任何已有修改。
- 本轮补强预算UNKNOWN/结算幂等审计断言：重复标记UNKNOWN不重复写台账，重复同额结算不重复写SETTLE记录；四个层级各恰好一条对应台账记录。
- 实测：`conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py tests/unit/test_safety_control.py -q` → exit 0，8 passed；`conda run --no-capture-output -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` → exit 0，17 passed；当前收集`conda run --no-capture-output -n p311 python -m pytest --collect-only -q` → exit 0，41 collected；`python scripts/validate_skills.py` → exit 0，项目Skills 12/12；OpenSpec 2.4.0严格验证、Compose config及`git diff --check` → exit 0。报告此前13 passed/37 collected为旧快照，以上为本轮复核后的结果。
- fixture边界复核确认现有MySQL integration fixture会持久创建/写入`aqs_poc_test`及用户/表，teardown不删除这些对象；未连接、未运行集成测试或更改任何数据库/容器/卷。MySQL原子预算、UNKNOWN恢复、控制fencing串行化仍为NOT_RUN，M02-V仍未验收，OpenSpec不归档。
- 下一步：在不触及MySQL前继续审查M02安全需求与本地实现缺口；任何真实MySQL验收必须先获得明确、可证明的隔离/清理边界，保持现有卷和数据完整。


#### M02账本原子故障注入复核（2026-12-12，更新状态）
- 新增SQLite单测，在写入UNKNOWN台账时注入一次失败，验证交易回滚后四级余额及RESERVE日志完整保留，再重试能成功进入UNKNOWN；这是本地事务机制证据，不替代MySQL原子性验收。
- 最新测试：M02专项`conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py tests/unit/test_safety_control.py -q` exit 0，9 passed；回归`conda run --no-capture-output -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` exit 0，18 passed；收集exit 0，42 collected。OpenSpec严格验证、Compose静态配置、Skills验证12/12和`git diff --check`均exit 0。此处结果覆盖同日稍早的8/17/41快照。
- 仍未运行MySQL/Redis测试；其fixture数据持久化边界未改变，因此未连接任何服务、不触及数据库/卷。M02-V未通过。


### M02四级预算账本MySQL验收切片（2026-12-12）
- 新增`tests/integration/test_mysql_budget_ledger.py`，直接针对`poc.budget.ledger.BudgetLedger`，没有复用旧测试辅助账本。预算测试仅向既有独立PoC库`aqs_poc_test`增加新表及UUID前缀合成行，不DROP/清空数据库、表或卷；现有通用fixture会幂等创建schema/表并执行项目测试用户GRANT，teardown只释放连接。数次失败尝试也留下各自唯一测试记录，未清理。无凭证输出。
- 实际服务证据：`aqs-poc-mysql`/Redis此前只读状态running/healthy，端口仅MySQL `127.0.0.1:13306`；主机可用内存检查约1.20GiB，MySQL容器45.41%（1.172GiB/1.2GiB限制），Redis 2.16%（256MiB限制）。未启停/重建容器。受限并发4 workers，无压力测试。
- 实测MySQL `8.4.13`，隔离级别`REPEATABLE-READ`，`innodb_lock_wait_timeout=50s`；SQLAlchemy `2.1.9`、PyMySQL `1.2.4`、pytest `8.3.3`（p311）。命令`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_budget_ledger.py -q` → exit 0，2 passed / 45.57s：10轮×100请求、每轮9900分限额精确产生99笔×100分预留、1笔拒绝，四级无超支；同键幂等/内容冲突；UNKNOWN状态额度保留；确认结算；在同一事务已写入一条UNKNOWN台账后注入客户端异常，验证事务回滚、余额和台账无部分提交后重试成功。
- 开发中曾有两次负面测试结果：首轮事件注入条件未匹配，未触发故障；调整为SQLAlchemy结构化`before_execute`后又发现导入模块/表命名混淆；修正后专项测试单独通过及全文件再次通过。另一次版本探测因`tests`非Python package而失败，改为向`sys.path`加入`tests/integration`加载受保护fixture后成功；无密码打印。
- SQLite专项9 passed；单元/环境回归18 passed；完整收集44项；OpenSpec严格验证、Compose静态配置及`git diff --check`均exit 0。OpenSpec任务1.2标记完成，仅代表预算账本MySQL切片验收。
- 尚未测MySQL STOP/fencing与副作用竞态，也没有模型供应商UNKNOWN对账集成或安全权限/审批、沙箱、独立部署负面验收。M02-V仍未通过，不归档。


### M02安全fencing MySQL竞态验收切片（2026-12-12）
- 新增`tests/integration/test_mysql_safety_control.py`，通过MySQL 8.4.13真实行锁检验STOP与危险副作用事务串行化：运行中事务先拿fence锁，STOP并发等待；事务完成后STOP提交；STOP返回后旧token的副作用操作抛`OperationBlocked`且无记录。命令`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_safety_control.py -q` → exit 0，1 passed（1.20s）。
- 使用单独新增的`aqs_safety_effects`合成测试表与随机ID；控制状态/审计及测试行保留，无DROP/清理。此测试验证同一MySQL控制表上的事务锁语义，不验证独立控制进程、本地人工接管界面、身份认证授权、审批绑定、防篡改审计或主机/沙箱隔离。
- OpenSpec任务2.2现标记完成（受限范围说明见任务）；与1.2预算MySQL测试一同完成模块切片。M02-01的其余安全需求及M02-V AT09/11/12总体验收仍未完成，未归档变更。


### M02安全审计链续跑检查点（2026-12-12）
- 按`python-quality`与`test-engineering`工作流检查新增安全控制。Ruff 0.17.7此前发现5个目标文件中18项诊断（15项自动修复，余项包含循环闭包变量未绑定及嵌套with）；已修复并绑定并发请求轮次/预算scope。命令对5个目标文件执行`ruff check`及`ruff format --check`均exit 0；`git diff --check` exit 0。
- 审查发现MySQL默认`DATETIME`秒精度可能使微秒级审计哈希在写入回读后不一致。控制审计写入现在先规范为UTC无时区秒精度再计算哈希和写入。另修复初始化时链表被整体清空后可能错误地按“首次迁移”静默重建的问题：仅当审计链表首次创建时允许回填旧审计；既有链表为空但历史审计存在则拒绝初始化。SQLite负向回归验证该拒绝，同时证明链损坏时紧急STOP仍可记录。该本地代码改动尚无MySQL验收，未宣称防数据库管理员篡改。
- 实测`conda run --no-capture-output -n p311 python -m pytest tests/unit/test_safety_control.py tests/unit/test_budget_ledger.py -q` → exit 0，12 passed；全单元/环境回归最新实际`conda run --no-capture-output -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` → exit 0，21 passed；收集命令`conda run --no-capture-output -n p311 python -m pytest --collect-only -q` → exit 0，48 collected（含27项集成测试，收集不连接服务）。新增单测验证首次审计链迁移保留既有审计精度、规范新记录时间精度。Skills脚本实际`python scripts/validate_skills.py` → exit 0，12/12。OpenSpec CLI实际版本2.4.0，`list`显示本变更在新增待验收任务前为Complete；`validate m02-independent-control-budget --strict --no-interactive` exit 0。任务2.3现列为未完成，避免把新代码标成已验收。
- 本轮资源检查主机可用内存初始1.42GiB，之后回归测试时降至0.64GiB，均低于AGENTS规定的2GiB重任务门槛；MySQL容器最新约553.4MiB/1.172GiB（46.11%），Redis约5.09MiB/256MiB（1.99%），二者保持running/healthy。为遵守资源约束，本轮未重复运行MySQL集成，也未启停容器、清理数据库/卷；MySQL审计哈希链兼容测试状态为NOT_RUN（原因：资源门槛），待可用内存达到2GiB再执行`tests/integration/test_mysql_safety_control.py`验证审计链MySQL时间精度；预算账本MySQL切片此前已通过，本轮不重复。测试库中先前生成的数据/表全部保留。
- 当前M02仍有独立控制进程/本地人工接管入口、可信身份与授权、审批证据绑定、高风险身份复核、沙箱/盲测隔离、外部费用对账及AT09/11/12系统验收未交付；未归档OpenSpec，不宣称M02-V或V1.0通过。下一安全任务是在满足资源门槛后验证MySQL审计链读回/回填，再基于权威SAFE规格设计服务端身份与紧停接管切片。

### M02身份授权薄切片检查点（2026-12-12）
- 按`security-audit`、`architecture-guard`、`test-engineering`和`python-quality`流程，根据父目录SAFE规格第9节创建OpenSpec变更`m02-control-plane-identity`（proposal/design/spec/tasks）。CLI固定版本`@fission-ai/openspec@2.4.0`实际验证严格通过；任务1.1/1.2机制实现及1.4报告任务已记录（当时状态）；后续应用服务机制任务1.3已完成，但HTTP API及真实身份源仍未接入；变更未归档。
- 新增`poc/security/authz.py`、`tests/unit/test_authz.py`。身份仅来自宿主注入的可信认证器；不接收请求自报角色/操作者。策略默认拒绝，并按SAFE第9.1矩阵收紧专业Agent到申请类权限；因尚无资源级授权不授予任务暂停。明确真实订单、盲测原始数据、删除审计证据、解除审计否决对所有层级均拒绝。
- 最新命令`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` → exit 0，24 passed。Ruff 0.17.7通过`poc/security/authz.py`及`tests/unit/test_authz.py`的check/format；OpenSpec CLI 2.4.0 `validate m02-control-plane-identity --strict --no-interactive` exit 0。证据报告：`docs/poc-reports/M02-IDENTITY-AUTHZ-REPORT.md`。专项测试为合成认证映射机制证明，不证明真实身份源安全。
- 主机余量此前1.34GiB，低于≥2GiB门槛；未运行MySQL集成/压力测试，未操作容器、数据库、数据卷。M02审计链MySQL兼容验证继续NOT_RUN；M02身份API接线、生命周期/强认证方案、审批绑定、独立控制及沙箱/盲测验收未完成。M02-V、V1.0均未通过。
- 下一执行项：待资源允许重跑既有`tests/integration/test_mysql_safety_control.py`最新审计链精度验收；并行推进M02受保护身份源/API接线需求，不宣称本轮纯策略切片已形成认证边界。

### M02安全控制应用服务身份接线续跑（2026-12-12）
- 在可信角色策略之上新增`poc/security/application.py`，对外应用服务只接受opaque credential；紧停、恢复均先认证/授权；STOP审计actor由已认证主体派生，调用方actor/role不能覆盖。总指挥只允许保护性STOP，不允许恢复；恢复要求人工管理员及显式确认。低层`SafetyControl`仍为内部基础设施接口，HTTP路由/部署隔离需后续接入确保不直连。
- 新增`tests/unit/test_safety_control_authz.py`并扩展OpenSpec `server-authz`场景，任务1.3标记完成（限应用服务机制范围）。最终`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` → exit 0，27 passed；Ruff 0.17.7四个目标文件check/format通过；OpenSpec 2.4.0 strict validate exit 0；`git diff --check` exit 0。详见M02身份授权报告。
- 主机可用内存降至约1.13GiB，MySQL审计链回归仍不运行；没有容器或数据库操作。OpenSpec change未归档；真实身份源、MFA/轮换/撤销、HTTP控制面、本地接管、部署强制入口、独立安全服务及完整AT验收仍未完成。

### M02审批内容绑定与执行状态分离续跑检查点（2026-12-12）
- 已读取SAFE规范审批绑定相关条款并按`openspec-workflow`、`architecture-guard`、`security-audit`、`python-quality`、`test-engineering`流程新增`m02-bound-approval-execution` proposal/design/spec/tasks。OpenSpec固定CLI `@fission-ai/openspec@2.4.0`严格验证exit 0；任务1.1–1.4标记完成（机制切片范围），未归档。
- 新增`poc/security/approval.py`、`tests/unit/test_bound_approval.py`，扩展`poc/security/authz.py`申请动作权限。覆盖精确绑定与变更拒绝、审批证据、server-side decision auth、到期拒绝并持久标记、可信宿主执行开始/结果证明、重复或不匹配执行状态拒绝。此为SQLite持久化机制，非HTTP入口、身份源、执行器或防篡改审计边界；报告`docs/poc-reports/M02-BOUND-APPROVAL-REPORT.md`。
- 最终验证：`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` exit 0，31 passed；本地Ruff 0.17.7对三个目标文件`check`/`format --check`通过；`git diff --check` exit 0；`conda run --no-capture-output -n p311 python scripts/validate_skills.py` exit 0，12/12；OpenSpec strict validate exit 0。修复过程中的初始测试/lint失败已纠正并由最终绿测覆盖。
- 最新主机FreePhysicalMemory约0.95GiB，低于重型MySQL任务门槛。M02审计链MySQL读回精度及新审批账本MySQL schema/并发集成均NOT_RUN；没有运行集成/压力测试，没有操作Docker、数据库或数据卷。V1.0与M02-V均未通过。
- 下一执行点：主机可用内存达到2GiB后，先运行既有`tests/integration/test_mysql_safety_control.py`完成已实现审计链MySQL精度检查；随后为审批账本增加专属隔离MySQL集成测试。资源限制期间可继续处理不依赖该集成前置的M02独立接管/安全契约工作，但身份源与高风险复核方案未定项必须登记为阻塞，不可虚构认证能力。

### M02安全控制与审批账本MySQL实测续跑（2026-12-12；更新此前NOT_RUN状态）
- 内存恢复至2GiB以上后，读取`docker-operations` Skill、核对专属`aqs-poc-mysql`/`aqs-poc-redis`资源及测试代码的数据写入范围；MySQL为8.4.13、内存使用约46%，仅对既有PoC测试schema写入随机合成记录，未删除/清空数据库或卷，也未操作其他项目容器。
- `conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_safety_control.py -q` exit 0，1 passed。覆盖MySQL审计链写入回读验证与STOP/fencing事务竞态。此前审计链相关MySQL状态由NOT_RUN更新为该范围PASS；清空审计链后初始化拒绝场景仍NOT_RUN，因不可在共享既有测试schema删除链数据。OpenSpec 2.3保持未完成。
- 新增`tests/integration/test_mysql_bound_approval.py`，`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_bound_approval.py -q` exit 0，1 passed；MySQL 8.4.13实际验证绑定偏差拒绝、并发执行启动单赢家、可信执行证据及审批/执行状态分离。测试插入记录为合成和随机唯一，无清理操作。细节已更新至`docs/poc-reports/M02-BOUND-APPROVAL-REPORT.md`及OpenSpec任务。
- 运行中主机可用内存曾达2.63GiB，单测/集成完成后不追加压力任务；之后重新遵守实时资源阈值。以上集成不证明独立进程/服务部署、真实身份源、执行器真实性、统一防篡改审计或M02-V。M02-V和V1.0保持未通过。
- 下一任务：继续M02独立人工接管及全模块安全控制契约的薄切片；任何涉及高风险二次身份复核仍以B07未决身份政策为依赖，不绕过。MySQL审计链清空重建拒绝需先设计隔离且保留现有数据的测试方案。

### M02审计链MySQL fail-closed初始化续跑检查点（2026-12-12）
- 按`test-engineering`、`docker-operations`流程先复核Git状态及资源：工作树已有修改/未跟踪Skills、报告、OpenSpec和实现全部保留；可用内存约2.12GiB，未进行重负载，也未操作其他项目资源。
- 实际运行`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_audit_chain_initialization.py -q -s` → exit 0，1 passed in 0.65s，MySQL 8.4.13。隔离schema `aqs_audit_integrity_42bf7417b734` 中保留一条合成审计记录、空审计链，实测初始化拒绝且原记录不变。schema及数据有意保留；没有DROP、清理、容器/卷操作。
- 据此更新`openspec/changes/m02-independent-control-budget/tasks.md` 2.3的限定子场景为完成，并在`docs/poc-reports/M02-SAFETY-SLICE-REPORT.md`补充准确命令、结果、环境、范围及证据。该PASS仅涵盖链丢失时fail-closed机制，非数据库管理员防篡改或系统级安全验收；M02-V/V1.0仍未通过。
- 下一步：检查剩余M02 READY且不依赖真实身份源/B07政策的安全机制任务；继续小切片实现和真实测试。身份源、MFA、高风险复核等未决项不得假定解决。文档更新后待复跑OpenSpec三项strict validate、目标Ruff及`git diff --check`。
- 后续复核完成：`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` → exit 0，31 passed；隔离MySQL审计链初始化集成重跑 → exit 0，1 passed。Ruff 0.17.7使用项目`.tools/uv/cache`中已存在的本地可执行文件（未安装/修改p311）对4个目标文件执行`check`及`format --check`均通过；`openspec validate` 2.4.0对`m02-independent-control-budget`、`m02-control-plane-identity`、`m02-bound-approval-execution`均`--strict`有效；`git diff --check` exit 0（仅提示既有CRLF转换警告）。

### M02逐服务紧停确认检查点（2026-12-12）
- `m02-stop-confirmation` 限定切片：新库/显式旧库迁移进STOPPING；紧停立即关闭新副作用，MySQL锁定当前读防止旧快照绕过；清单及本轮回执必须完整精确匹配，只有全部确认才STOPPED。缺清单/回执、旧轮次、连接失效、AUTOCOMMIT均不放行；数据与Docker卷保留。
- `tests/unit` 与两份MySQL专项最终回归51 passed（47单元、4实际MySQL 8.4.13），exit 0；失败复现、修复和最终证据见`docs/poc-reports/M02-STOP-CONFIRMATION-REPORT.md`。已核对B2.1适用工作流，未重做M00/M01。
- M02-V / V1.0仍未通过。SAFE-UI-52下一步：验证独立恢复检查与当前停止轮次、有效期、人工确认分离；真实检查提供方与受保护身份仍不得用合成测试替代。独立服务/沙箱和完整安全验收保持待办。

### M02独立恢复证据门禁检查点（2026-12-12）
- `m02-recovery-evidence`：应用层人工恢复默认拒绝无独立证据；从受信宿主端口读取SAFE-UI-52八项，验证完整、通过、时间和当前停止围栏，在权威事务复核并与恢复原子写审计摘要。读取期间新STOP、证据错误及审计写失败皆不开放。
- 最终回归70 passed（65单元、5真实MySQL 8.4.13），exit 0；证据、复现命令和边界见`docs/poc-reports/M02-RECOVERY-EVIDENCE-REPORT.md`。合成提供方不是真实检查来源；独立部署、B07、恢复分阶段、沙箱、AT09/11/12完整验收均未通过。
- 下一执行点：验证独立的沙箱隔离/资源限制候选，不使用本地Bridge降低隔离要求；后续在身份和真实检查源前置具备后验证逐步恢复及模拟订单保护。M02-V保持未通过；不跨过依赖宣布M03/V1.0完成。

### M02 / POC-22 容器沙箱首个实机探针（2026-12-12）
- `infrastructure/sandbox-probe/run.ps1`：通过具有固定基线的实际Docker运行与错误tmpfs限值负对照（基线exit 0、对照预期exit 1，外层exit 0）。实测隔离网络、非root/caps/seccomp、只读根和tmpfs，以及cgroup限值下发；不运行未知代码、不挂载项目和密钥、不删除容器/卷。证据 `docs/poc-reports/M02-SANDBOX-PROBE-REPORT.md`。
- 后续：为执行器设计授权输入/输出及停机接口；在资源门槛允许运行有硬上限的CPU/内存/PID/墙钟负向矩阵，验证数据库与秘密不可达。SAFETY/POC-22与AT12均保持PARTIAL；B07继续OPEN。
- 最新B2.1 `conda run --no-capture-output -n p311 python scripts/validate_skills.py` exit 0，12/12，另发现7个OpenSpec Skills。开发证据已更新，不重做M00/M01。独立证据校验器及单测本地提交 `a5096d5`；探针及报告本地提交 `7a88338`。停机/恢复应用接线和整体验收文档仍保留于混合工作树，未一并提交或推送。

### M02 / POC-22 资源限制实机矩阵（2026-12-12）
- `infrastructure/sandbox-probe/resources/run.ps1` 最终 exit 0、5/5：CPU 限流计数 +4、32 MiB OOM 退出137、第7个进程创建拒绝、宿主在2,260 ms发出终止且2,587 ms确认退出、正常对照466 ms未被误杀。前一次因可用内存跌破2 GiB按规程中止，未放宽门槛。
- `docs/poc-reports/M02-SANDBOX-RESOURCE-ENFORCEMENT-REPORT.md` 汇总实机版本、命令、容器证据、失败和修正。OpenSpec `m02-sandbox-resource-enforcement` 只覆盖固定合成验收工具；SEC-06–09局部通过不替代AT12或M02-V。无数据库、卷或既有业务改动。
- 下一执行点：实现任务授权绑定的只读输入／独立输出白名单及停机契约，先合成验证；正式沙箱入口、数据库/秘密可达专门对照、独立恢复来源与B07仍未验收。

### M02 / POC-22 任务工件边界检查点（2026-12-12）
- 资源矩阵、证据报告和独立 OpenSpec 本地提交 `d0fafcd`，不含既有用户修改，未推送。
- 继续实现 `poc/security/sandbox_artifacts.py`：只校验可信清单中的任务/执行/围栏、逻辑输入输出槽、输入长度与摘要及输出配额。23专项、88全单元（均 exit 0），Ruff及OpenSpec严格校验通过，证据 `docs/poc-reports/M02-SANDBOX-ARTIFACT-BOUNDARY-REPORT.md`。
- `m02-sandbox-artifact-boundary` 首项已实测，真实暂存/挂载和独立停机/写出口封锁未测试。下一执行点是固定夹具宿主暂存，验证限量读、拒绝非普通文件、只读输入和独立输出；不开放候选代码入口，不将传入围栏匹配视为独立授权。
- 工件契约、单测、证据报告和对应OpenSpec独立本地提交 `aeb4b8c`（未推送）；M02进度与验收矩阵保留在原有混合工作树。

### M02 / 固定夹具及独立控制续跑（2026-12-12）
- 完成固定合成输入/输出的实机宿主暂存、退出后限量读取与类型/链接拒绝；新增仅固定镜像/脚本的 Docker 探针。容器只读输入及隔离输出尚未实跑：两次门禁分别 467,072/1,471,856 KiB，低于 2 GiB，退出码 2，未启动容器。
- 本地独立控制进程实际强制终止固定 worker、确认退出后回执；在 SQLite 权威事务内对已完成的合成工件检查围栏再发布，实测失联默认拒绝、并发顺序及恢复后旧围栏拒绝。最终回归 105 passed，exit 0，证据见 `docs/poc-reports/M02-FIXED-FIXTURE-CONTROL-REPORT.md`。本轮未操作现有数据库或 Docker 卷。
- OpenSpec `m02-sandbox-artifact-boundary` 2.1a/2.2a 已过限定实测，2.1b/2.2b 保持未完成。内存恢复后先跑固定挂载实测，再联验同一容器的强制停止/写出口封锁以及独立安全服务。M02-V / V1.0 未通过；保持不可信代码入口关闭，不重做 M00/M01。
- 宿主适配器、固定 Docker 探针及宿主测试作为独立提交 `02670c8` 保存（未推送）。依赖现有未跟踪 `poc/security/control.py` 的跨进程验收、OpenSpec 更新及混合进度文件保留在工作树，未并入该提交。Ruff、B2.1 Skills 12/12 与 OpenSpec strict 校验通过。
- 后续实际进展：内存恢复，修复 Docker `local` 日志压缩与单文件上限冲突后，固定只读挂载实跑 exit 0（Docker 29.6.2，仅读取获授权输入，两种写入内核拒绝，实际输出校验和兄弟哨兵均通过）。OpenSpec 2.1b 通过。没有将之前两轮预检作为实际运行结果。
- 已继续实现 `scripts/m02_sandbox_fixture_stop_probe.py` 将固定 Docker `hold` 夹具与专属 SQLite 权威围栏联测；前置资源随后波动，两次退出 2（2,083,944/1,816,048 KiB），未启动 STOP 夹具。2.2b 保持未完成；下次先验证容器强制停止/写出口封锁，再验证受保护部署。无入口开放、数据库清理或卷删除。

### M02 / STOP 回执加固与同容器实机续跑（2026-12-12）
- 强制停机证据绑定 Docker 容器 ID、SIGKILL/`wait` 和退出状态；探针不把 OOM、错容器或超时当停妥。故障回归使用真实 SQLite 读回 STOPPING/PENDING 与零发布行（Docker 回复模拟），最终 135 条单元测试通过。只读核对真实保留的 SIGKILL/OOM 容器状态：退出码同为 137，只有前者通过回执谓词，不重做资源 PoC。
- 联验实机已创建固定容器并核对挂载，但临启动前内存跌至 2,014,156 KiB（门槛 2,097,152 KiB），exit 2，未启动，未验收 STOP/写出口。证据见 `docs/poc-reports/M02-FIXED-FIXTURE-CONTROL-REPORT.md`；独立回执谓词和单测提交 `0f526b2`，探针接线/流程测试依赖混合工作树，未将其及既有改动一并提交。
- 下一执行点：内存稳定满足门槛后运行固定 STOP 探针，继续受保护的控制服务/发布端验收；不以单元、历史容器状态或 Created 容器替代。M02-V、V1.0 未通过，继续关闭不可信代码入口。

### M02 固定容器 STOP 实机及模拟订单台账（2026-12-12）
- 受信宿主注入的 SQLite 合成意图台账校验同事务围栏、精确幂等和默认拒绝；实际持久读回 STOPPING/STOPPED、恢复旧围栏与订单/STOP 串行。14 项专项、149 项全单元均 exit 0，`docs/poc-reports/M02-SIMULATED-ORDER-BOUNDARY-REPORT.md`。独立代码/输入单测/证据提交 `eb596b3`；与既有未跟踪控制实现联测的测试保留在工作树。OpenSpec 本地 2/3；受保护正式回放未验收。
- 内存回升后实机运行同一固定夹具，最后启动前 2,735,972 KiB，Docker 29.6.2。STOPPING 等待当前容器、SIGKILL 后 578 ms 同 ID 确认 137 非 OOM、有效输出三条停机/旧围栏路径 SQLite 零发布，exit 0。证据 `artifacts/m02-sandbox-fixture/docker-stop-resume-20261212-183556.log` 及固定夹具报告。OpenSpec 2.2b 已通过；2.2c 受保护部署失联/并发仍未验；B08 本次固定联验解除，不取消后续启动门槛。
- 下一 M02 验收点：B07 受保护控制身份/恢复边界确认后，验证独立部署中失联时写出口默认拒绝，以及真实人工恢复和全部正式回放订单路径。继续关闭不可信执行入口；M02-V / V1.0 不勾选。

### M12 只读控制台（2026-12-12）
- 依据 M12 只依赖 M00，交付独立 React/TS/Vite 壳和候选同源 HTTP/WS 接线；未接入中心显示未接入，无合成数字冒充业务。锁文件重装、生产构建、Edge 9 项真实浏览器合成 E2E 和 OpenSpec strict exit 0，覆盖多分辨率、状态、重连补拉去重与撤销清除；见 `docs/poc-reports/M12-READONLY-CONSOLE-REPORT.md`。局部本地提交 `952b1e4`，未推送。
- M12-02 已实现；M12-01/M12-V 部分完成。下一执行点为真实受授权的只读快照/事件接线及复验，不把固定夹具当业务服务。M13 的业务验收与其他依赖不能跳过。

### M02 精确资源授权（2026-12-12）
- `SyntheticProgressReader` 可信宿主只读适配器：角色门控后只读取对当前匹配主体、凭证引用、项目有效的进度。实测跨项目、过期、读前撤销、凭证引用变化、服务/SQLite 不可用均无披露；17 专项 / 166 全单元 exit 0，OpenSpec strict 与 Ruff 通过。证据 `docs/poc-reports/M02-SCOPED-PROGRESS-ACCESS-REPORT.md`，局部提交 `d850165`；角色联测使用现有混合工作树，未暂存既有身份代码。
- `m02-scoped-progress-access` 本地 2/3。B07 仍 OPEN，不部署权限/资源接口，不开放不可信执行入口。下一步在受保护部署验证真实身份生命周期、授权审计和独立控制失联／并发写出口；现有固定夹具不重复运行。

### M12 重连补读／撤权回归（2026-12-12）
- 区分 WebSocket 握手和成功同步：补读未完成保留过期提示，权限撤销立即清空指标并忽略挂起的响应。`npm run build`、Edge 11 项 E2E、OpenSpec strict 均 exit 0，证据 `artifacts/m12-refresh-guard/`，本地提交 `ab73850`。仍缺真实授权快照/事件服务，不勾 M12-01/M12-V、AT10。

### M02 离线费用差异复核（2026-12-12）
- 新增合成账单 SQLite 只读复核 CLI；18 专项、184 全单元，以及现有账本烟测通过。UNKNOWN 预留对照 0 分合成账单仍需复核，四级各保留 200 分且账本文件未变。证据见 `docs/poc-reports/M02-OFFLINE-COST-REVIEW-REPORT.md`，OpenSpec `m02-offline-cost-review` 2/3。
- AT09 仍 PARTIAL，真实账单来源与成本归因未验。受保护部署仍依赖 B07；测得空闲物理内存 1,656,280 KiB，未为下一沙箱对照启动容器。先检查仅依赖 M00 的 M12 可独立交付项；保持不可信执行入口关闭，M02-V / V1.0 未通过。

### M12 临时快照错误有限补读（2026-12-12）
- 已连接通道的 502/503/504 最多额外补读两次；永久故障不保留旧指标、403 拒绝后不再请求。生产构建、14 项真实 Edge + 回环合成 HTTP/WS 通过，证据见 `docs/poc-reports/M12-READONLY-CONSOLE-REPORT.md`；M12 本地 4/5，正式快照/事件授权仍未验。
- 下次可执行点：到达内存门槛时优先继续固定沙箱的数据库／秘密不可达对照（仅合成、只读，不复跑已通过的 STOP/I/O）；受保护部署 2.2c、真实人工恢复和完整正式订单路径须等 B07。M03 等依赖 M02 的里程碑不提前启动。
- 收尾复核：OpenSpec `validate --all --strict` 12/12、项目 Skills 验证器 12/12，均 exit 0。M12 后空闲物理内存回升（2,190,884–2,383,700 KiB），项目 MySQL／Redis 分别为 47.03%／1.98%；仅检查未启动新容器，执行下一固定对照前仍需重过门槛。

### M02 固定合成资源隔离与 M12 独立进展（2026-12-12）
- M02 新增固定探针。排除 Docker 29 挂载参数、日志配置和 Redis 就绪差异后，资源回升时正负对照最终 exit 0：双哨兵正侧可读、负侧缺失且无 Docker socket，正侧 PONG、负侧精确 `Network unreachable`、末尾 PONG、宿主文件不变；三个完整 ID 均退出、非 OOM。日志 `artifacts/m02-sandbox-canary-isolation/run-exact-refusal-20261212-200441.log`，详见合成隔离报告。18 专项、202 全单元、Ruff、OpenSpec strict 13/13 均通过；保留独立容器、网络和卷数据。
- M12 新增在同一连接有界追平落后通知修订号的投影。两个 Edge 场景在修复前均复现，修复后生产构建及完整 E2E 16/16（回环合成 HTTP/WS）通过。持续落后不显示旧数据；已有回退/撤权保护通过回归。证据 `artifacts/m12-revision-catchup/`，M12-V 未验。
- 下一安全执行点：B07 身份与凭证生命周期及人工强认证边界确认后做受保护部署 2.2c 的失联/并发写出口、真实人工恢复、正式模拟订单路径及真实盲测/密钥隔离验证。M12 的真实快照/事件接入也不得绕过服务端授权；M03 等依赖 M02 的正式工作仍不开启。AT09/11/12 保持 PARTIAL，M02-V 和 V1.0 未通过，不可信执行入口继续关闭。


## 2026-12-12 M02-V / V1.0 专项诊断检查点

- 已复核 AT09/11/12、POC-20/21/22、REP-10 及 M17-V 全部 AT；已通过的固定夹具、资源限制、独立本地控制与订单意图均引用原始证据，不重跑。M02-V/M17-V 不勾选；不可信执行保持关闭。
- 发现并修复实际缺口：预算预留收到 MySQL 1213 时原先直接失败。现在只在已退出原事务、连接未失效时用同请求最多重试两次，不自动重试 1205 或连接失效。新专项修前 exit 1（1 failed），最终 exit 0（5 passed）；只证明注入/四级无残留机制，真实 InnoDB 争用 NOT_RUN。证据 `artifacts/m02-acceptance-diagnosis/`，见 `docs/poc-reports/M02-ACCEPTANCE-DIAGNOSIS.md`。
- 下一条独立验收：新建合成 schema，针对真实 1213 做一次有界事务死锁与四级对账专项；内存门槛不满足时不启动重任务，转向无外部依赖的循环暂停/检查点。正式 2.2c、分阶段人工恢复和 REP-10 仍待 B07 与实际业务接线；不降低验收条件。

## B2.2 接管及独立开发检查点（2026-12-12，Asia/Shanghai）
- 此检查点覆盖历史条目中“等待 M02-V 后启动后续开发”的调度表述；旧证据与正式运行限制不变。M02、AT09/11/12 仍 PARTIAL；逐项补验见 `BLOCKERS.md` 的 B2.2 索引及相应 OpenSpec，最终截止 M17-V。
- M03-01 G-A 局部交付：固定进程内模型网关、L0–L4 限定路由、权限范围、默认零预算、价格版本与四项合成计量、有界缓存、未知不回退/不结算。`openspec/changes/m03-offline-model-gateway/` 1.1/1.2 完成，四级持久认领/真实账单/外发、Mock 服务与 LiteLLM 候选未验。无供应商 SDK 或传输入口。
- M02 SAFE-UI-52 窗口缺陷：授权凭证在等待独立恢复证明期间若被撤销、降权或换主体，历史实现仍会恢复。新增负测修前 3 failed（exit 1），修后受影响的授权/恢复 29 passed（exit 0）；没有恢复审计或状态变动。第二次校验仍不代表正式身份与事务提交原子化。现有未跟踪应用/测试承载修复，保留为工作树变更，不把既有用户代码混入新提交。
- M04-01 G-A 局部交付：纯任务状态机，修订/代次栅栏、检查点、恰在到期时拒绝、暂停/恢复/取消和有限退避。实际 MySQL、Outbox、执行器及安全权威未接；`openspec/changes/m04-task-state-machine/` 持续开放。
- 复查证据（既有 p311 Python 3.11.17 / pytest 8.3.3 / SQLAlchemy 2.1.9）：`python -m pytest -q tests/unit/test_m03_offline_gateway.py tests/unit/test_m04_task_state.py --junitxml=artifacts/m04-task-state-machine/affected.xml` exit 0（32：M03 20、M04 12）。M02 `python -m pytest -q tests/unit/test_safety_control_authz.py tests/unit/test_authz.py tests/unit/test_recovery_evidence.py --junitxml=artifacts/m02-recovery-reauth/affected.xml` exit 0（29）；修前 `-k rechecks_same` 的 JUnit/日志同目录 `before.*`。只运行新增或受影响测试。
- 下一 READY：M04 任务状态持久化事务 CAS 与合成 Outbox 接线，或 M05 合成 PIT/快照；M02 真实 InnoDB 1213 专项等待资源门槛再次满足。真实 API、真实费用、敏感数据、正式订单和未验收危险权限保持关闭。

### 同轮补验：M02 真实 InnoDB 预算死锁
- `python -m pytest -q -s --tb=short tests/integration/test_m02_mysql_real_deadlock.py -o junit_family=xunit1 --junitxml=artifacts/m02-mysql-real-deadlock/verified-final.xml` exit 0，1 passed。MySQL 8.4.13、PyMySQL 1.2.4；首次 ledger 已写一笔后与另一事务发生真正的死锁（原生 1213 一次），同键重试四级总共持久四笔、仅一个预留，每级 125 分预留/0 已花，重复请求返回同一记录。专属合成 schema `aqs_control_dda6d4a5515c` 保留；未改容器配置及卷。
- 初次夹具主键自增与 0 冲突（1062/exit 1，`run.*`），随后复核捕获底层及包装异常重复（exit 1，`final.*`）；固定主键和仅收录原生 DBAPI 结果后通过，最后去除断言的 SQLAlchemy 弃用用法并做受影响回归。临运行 2,523,496 KiB 可用；没有重跑历史压力批次。正式取消、进程崩溃、结算和 M02-V 不关闭。

### 同轮续跑：M04 合成事务日志与本地提交
- 第一版纯规则与 M03 离线网关分别本地提交 `fc99599` / `e0525ef`，未推送。随后实际实现 SQLite 合成任务快照与 M01 Outbox 的同事务 CAS；两连接同修订抢占只能一胜，注入 Outbox 故障快照回滚，关闭重开读回租约和检查点，未启动 relay 或执行器。
- `python -m pytest -q --tb=short tests/unit/test_m04_task_journal.py --basetemp=artifacts/m04-task-journal/pytest-8b3f2f93cd80453082feb065bc41d509 --junitxml=artifacts/m04-task-journal/final.xml` exit 0，3 passed。默认宿主 pytest 临时目录不可访问，第一次 3 setup errors/exit 1（`targeted.*`），改独立项目证据目录，不改共享权限。
- 下一 READY：M04 隔离 MySQL 任务 CAS/Outbox 定向联验（资源达标），或 M05 合成 PIT/快照。正式任务执行者、独立 STOP、消息重投副作用和 M04-V 尚未验，M17-V 保持未通过。

### 续跑：M05 合成时点数据（2026-12-12，Asia/Shanghai）
- M04 MySQL 任务专项 NOT_RUN：可用物理内存复查 1,094,684 / 1,531,216 KiB，未达 2 GiB；未增容器负载。恢复条件不变。
- 本地提交 `3e6744e`：M05-01 局部 G-A，合成精确键 PIT（迟发、修订与隔离）及 SQLite 内容寻址快照；专项 11 passed，Ruff 与 OpenSpec 校验通过。证据 `docs/poc-reports/M05-SYNTHETIC-PIT-REPORT.md`，正式 AT03/M05-V 开放项见对应 OpenSpec；无真实源或交易。
- 下一 READY：M06 固定合成预注册/实验台账，验证冻结输入、失败保留及 M05 快照引用，不接执行器。

### 续跑：M06 预注册和实验台账
- 本地提交 `45ff817`：M06-01 局部 G-A，接入本地 M05 快照验证，登记冻结协议、逐次尝试和不可变终态；专项 6 passed，Ruff/OpenSpec 通过。证据 `docs/poc-reports/M06-SYNTHETIC-REGISTER-REPORT.md`，正式 AT02/AT12/M06-V 补验见变更 tasks。
- 下一 READY：M07 固定合成逐步 PIT、金标准现金/费用/权益对账；双引擎及正式规则不由本地切片替代。

### 续跑检查点：M07 本地会计基准、M02 恢复证据修复
- 本地提交 `5a663b6`：M07-01/02 局部 G-A。逐步读取 M05 独立时点快照，禁止迟到信号倒填；固定合成下一收盘代理的现金、费用与权益手算对账。专项 7 passed、Ruff/OpenSpec 通过，证据 `docs/poc-reports/M07-SYNTHETIC-ACCOUNTING-REPORT.md`。不是正式撮合或双引擎，AT04/M07-V 开放。
- 本地提交 `91658a6`：M02 SAFE-UI-52 UTC 边界错误。p311 Python 3.11.17 / pytest 8.3.3：`python -m pytest -q --tb=short tests/unit/test_recovery_evidence.py -k unrepresentable_utc --junitxml=artifacts/m02-recovery-timestamp/before.xml` 修前 exit 1（2 failed，UTC 转换溢出）。修后 `python -m pytest -q --tb=short tests/unit/test_recovery_evidence.py tests/unit/test_safety_control_authz.py --junitxml=artifacts/m02-recovery-timestamp/affected.xml` exit 0（26 passed）。Ruff 0.17.7 最终 `ruff check`/`ruff format --check` 同两项文件 exit 0，OpenSpec 2.4.0 校验 `m02-recovery-evidence` exit 0。仅拒绝无效证据，不改变授权/有效期；M02 保持 PARTIAL，分阶段恢复和部署联验仍开。
- M05 最终 JUnit 对应 `--basetemp=artifacts/m05-synthetic-pit-snapshots/pytest-b9115d7b-07be-4543-b773-925087c8875e`。
- 下一 READY：实现 M05→M06→M07 固定合成业务接线（冻结快照清单/参数、计算前登记、成功或失败证据持久化），不执行用户或 Agent 代码。M04 MySQL 专项须复查物理可用内存（本轮最后 1,654,968 KiB，低于 2 GiB）；满足既有门槛再补跑。不开放真实模型、费用、真实数据、盲测或订单权限；M17-V 尚未通过。

## B2.2 启用后续跑检查点（2026-12-12，Asia/Shanghai）

- M03 局部 G-A，提交 `5d439ac`。独立固定 Mock 子进程实测响应、发出前取消、发出后取消和到期回收，24 项受影响测试通过。运行边界选择无监听端口的标准输出，合成预算替身记录预留。LiteLLM 1.113.3 已核对公开元数据，隔离运行对照仍待验，见 `docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md` 和 OpenSpec 2.1b/2.2/2.3。
- M02 保持 PARTIAL。AT11/12 内部审计读回现核对当前停止状态要求的链尾，修复同时缺失 `STOP_COMPLETE` 与链项时仍通过的问题。p311 Python 3.11.17 / pytest 8.3.3：`python -m pytest -q --tb=short tests/unit/test_safety_control.py -k valid_prefix --junitxml=artifacts/m02-audit-tail/before.xml` 退出 1，1 failed。修后 `python -m pytest -q --tb=short tests/unit/test_safety_control.py tests/unit/test_safety_control_authz.py tests/unit/test_recovery_evidence.py --junitxml=artifacts/m02-audit-tail/affected-final.xml` 退出 0，50 passed。Ruff 0.17.7 检查与格式、OpenSpec 2.4.0 严格验证通过。修复位于原有未跟踪控制实现和测试中，保留在工作树，未将用户既有内容混入提交。MySQL 受影响定向验收与正式独立部署仍开放。
- M05→M06→M07 合成研究闭环，提交 `a704e52`。计算前持久化有序快照、参数和唯一认领，终态证据同事务写入。实测重开金标准权益、PIT 拒绝留档、并发重投唯一认领及写入故障回滚。p311 执行 `python -m pytest -q --tb=short tests/unit/test_m06_m07_close_experiment.py tests/unit/test_m06_synthetic_experiment_register.py tests/unit/test_m07_synthetic_close_accounting.py --basetemp=artifacts/m06-m07-close-experiment/pytest-b3bb3313 --junitxml=artifacts/m06-m07-close-experiment/final.xml`，退出 0，17 passed。首次试跑的 basetemp 父目录缺失，退出 1（17 个 setup errors，`affected.xml`）；改为已存在的本地证据父目录。Ruff/OpenSpec strict 通过，正式 AT02/04/12 继续由 OpenSpec 追踪。
- M04 TASK-01/02/06：`python -m pytest --collect-only -q tests/integration/test_mysql_task_journal.py` 收集 1 项，退出 0。两次可用物理内存分别为 2,050,812 / 2,017,488 KiB，均低于 2 GiB，未执行 MySQL，未改容器或卷。OpenSpec 1.3 登记为 NOT_RUN，恢复条件与正式接线按任务追踪。
- M08 AUD-06 / AUD-UI-029 局部 G-A，提交 `c41476f`。合成台账覆盖同谱系的区间重叠、相接边界、重开与异载荷竞争。`python -m pytest -q --tb=short tests/unit/test_m08_synthetic_blind_exposure.py --basetemp=artifacts/m08-synthetic-blind-exposure/pytest-310db12e --junitxml=artifacts/m08-synthetic-blind-exposure/targeted.xml`，退出 0，4 passed。Ruff/OpenSpec strict 通过，正式补验和触发见 `m08-synthetic-blind-exposure` 2.1/2.2。
- 下一 READY：M08 固定合成冻结提交摘要与版本不符拒绝（POC-18 AUD-04），随后 M09 虚拟时钟与合成重投去重（REP-01/02），或在内存满足且专属 MySQL 健康时补验 M04 1.3 和 M02 审计尾部受影响用例。M17-V 尚未通过。B05、B07 仍开放，真实模型、真实费用、敏感数据、盲测执行与危险权限保持关闭。

## B2.2 续跑：MySQL 合成复验、冻结提交和回放时钟（2026-12-12，Asia/Shanghai）

- M04 1.3 G-A，提交 `1e06e7a`。项目 MySQL 健康、仅监听 `127.0.0.1:13306`、容器内存占用 47.14%，运行前主机可用物理内存 2,174,748 KiB。p311 / pytest 8.3.3 `python -m pytest -q -s --tb=short tests/integration/test_mysql_task_journal.py --junitxml=artifacts/m04-mysql-task-journal/first.xml`，退出 0，MySQL 8.4.13 实测 1 passed，保留独立合成 schema。两个并发认领仅一个提交、Outbox 故障回滚、重开读回和版本对账通过，正式 Worker/独立 STOP/业务效果仍见 2.1。
- M02 SAFE-UI-52 与 AT11/12。MySQL 初次链尾回归 1 passed，但关联恢复因 `DATETIME` 秒级舍入误拒同秒有效证据，合计退出 1（`artifacts/m02-audit-tail/mysql.xml`）。在 `STOP_COMPLETE` 哈希链项绑定微秒 UTC，旧 MySQL 记录按可能停机时点上界校验，无 schema 改动。`python -m pytest -q -s --tb=short tests/integration/test_mysql_recovery_evidence.py --junitxml=artifacts/m02-audit-tail/mysql-final.xml`，退出 0，MySQL 8.4.13 的 2 项通过，实测截尾拒绝、停机前 1 微秒拒绝、同秒有效证据及审计事务回滚。`python -m pytest -q --tb=short tests/unit/test_safety_control.py tests/unit/test_safety_control_authz.py tests/unit/test_recovery_evidence.py --junitxml=artifacts/m02-audit-tail/precision-sqlite.xml`，退出 0，50 passed。M02 继续 PARTIAL，修复和测试保存在原有未跟踪文件中。
- M08 AUD-04 局部 G-A，提交 `e8674eb`。SQLite 按提交号和候选版本冻结代码、参数、依赖、协议的摘要。重开及精确重投通过，任一工件不符、未知提交与同号竞争均按契约处理。`python -m pytest -q --tb=short tests/unit/test_m08_synthetic_audit_submission.py --basetemp=artifacts/m08-synthetic-audit-submission/pytest-22bfaa31 --junitxml=artifacts/m08-synthetic-audit-submission/targeted.xml`，退出 0，7 passed。正式冻结工件与独立执行器联动仍见 2.2。
- M09 REP-01/02 局部 G-A，提交 `65477b2`。冻结 M05 合成快照顺序，持久化虚拟时钟，复开后精确重投不推进，竞争只允许一次推进。`python -m pytest -q --tb=short tests/unit/test_m09_synthetic_replay_clock.py --basetemp=artifacts/m09-synthetic-replay-clock/pytest-edfda07e --junitxml=artifacts/m09-synthetic-replay-clock/targeted.xml`，退出 0，4 passed。时钟游标进入账本的原子接线、撮合与正式 AT06 在 OpenSpec 继续追踪。
- 本轮各变更 Ruff 0.17.7 检查及格式最终通过，OpenSpec 2.4.0 strict 验证通过。下一 READY：按 M10-01 建立同一候选冻结版本的证据准入核对，明确否决/缺证/失效拒绝，再推进 M11 知识失效与回退。真实模型、真实费用、敏感数据、盲测执行及危险运行权限仍关闭，M17-V 尚未通过。

## B2.2 续跑：研究证据与知识失效（2026-12-12，Asia/Shanghai）

- M10 D03 / AT07 局部 G-A，提交 `dc13d20`。按同一冻结版本核对 G1–G6、G7-A 与独立 R，任何否决、缺证、重复、时点错误或证据替换均拒绝。R 绑定有时间和工件引用的规范摘要，预检不生成资格。p311 / pytest 8.3.3：`python -m pytest -q --tb=short tests/unit/test_m10_synthetic_admission.py --junitxml=artifacts/m10-synthetic-research-evidence/targeted.xml`，退出 0，18 passed。
- M11 MEM-UI-26/27 / AT08 局部 G-A，提交 `1ca5648`。SQLite 冻结已存在且当时可用的依赖；单查询沿全部上游复核失效，列出可见的下游影响并保留历史。`python -m pytest -q --tb=short tests/unit/test_m11_synthetic_knowledge_lineage.py --basetemp=artifacts/m11-synthetic-knowledge-lineage/pytest-20db4838 --junitxml=artifacts/m11-synthetic-knowledge-lineage/targeted.xml`，退出 0，4 passed，涵盖传递失效、缺失/未来依赖、重投与并发重绑。
- 两组 Ruff 0.17.7 检查/格式及 OpenSpec 2.4.0 strict 通过。正式独立 R、证据包、受保护检索与业务失效传播仍分别由两个变更的任务 2 跟踪。下一 READY：M11-02 受信合成变更分类及逐版本回退机制，从 L3 不得自动激活开始，随后推进 M14 固定命令的主线接线。M02 仍 PARTIAL，正式 M17-V 未通过，敏感数据、真实模型、真实费用和危险操作入口保持关闭。

## B2.2 续跑：能力版本切换与群聊指令草稿（2026-12-12，Asia/Shanghai）

- M11-02 POC-23 / AT08 局部 G-A，提交 `b088cdf`。从合成冻结清单差异分级，核心或权限变化优先归 L3 且本地拒绝。L2 需要独立测试引用，预检绑定候选与当前修订；SQLite 串行切换并追加已激活版本的回退历史。p311 / pytest 8.3.3：`python -m pytest -q --tb=short tests/unit/test_m11_synthetic_evolution.py --basetemp=artifacts/m11-synthetic-evolution/pytest-e6558bec --junitxml=artifacts/m11-synthetic-evolution/targeted.xml`，退出 0，5 passed。真实工件提取、审核身份、部署及回退待正式接线。
- M14 CHAT-UI-18/19 / AT10 局部 G-A，提交 `4f7847a`。固定中文单目标暂停命令在宿主范围检查后读取 SQLite M04 当前任务并复核可暂停状态。草稿携带当前修订，M04 快照和 Outbox 均无写入。`python -m pytest -q --tb=short tests/unit/test_m14_synthetic_control_preview.py --basetemp=artifacts/m14-synthetic-control-preview/pytest-c4dc141a --junitxml=artifacts/m14-synthetic-control-preview/targeted.xml`，退出 0，8 passed。正式复合命令、权限确认、独立执行和回执待验。
- 两组 Ruff 0.17.7 检查/格式和 OpenSpec 2.4.0 strict 通过。下一 READY：M15-02 将既有 M04、M05–M07、M08–M10 合成机制贯通到可追溯的固定测试主线，覆盖失败、否决及零资产。正式 M15-V、M17-V 仍须真实输入、受保护权限和全验收；M02 继续 PARTIAL，危险入口保持关闭。

## B2.2 续跑：M15 固定合成研究交接（2026-12-12，Asia/Shanghai）

- M15-02 / POC-24 局部 G-A，提交 `6af7549`。M04 单次任务从 M06/M07 持久终态交接，重开后可用原租约及修订写回，陈旧重投不增加 Outbox。成功实验、审计冻结候选、同序 M05 回放计划与 G3/G7-A/R 精确对照。资金限制触发的实验失败留档；否决、无 R、证据或快照损坏、引用或顺序不符均阻断预检。合成门禁材料由测试宿主提供，预检无资格写入。
- p311 Python 3.11.17 / pytest 8.3.3：`python -m pytest -q --tb=short tests/unit/test_m15_synthetic_research_handoff.py tests/unit/test_m09_synthetic_replay_clock.py --basetemp=artifacts/m15-synthetic-research-handoff/pytest-8cb453da --junitxml=artifacts/m15-synthetic-research-handoff/final.xml` 退出 0，8 passed。Ruff 0.17.7 检查及格式、OpenSpec 2.4.0 对 M15/M09 严格验证均退出 0。未启动外部模型或使用真实市场数据。
- 下一 READY：M16-01/B02 检查现有发布锁和已固定的本地镜像，从可复现 SBOM/许可与漏洞扫描证据开始。M15-V、M17-V 仍未通过，正式 G-B 缺项见该变更任务 2，M02 保持 PARTIAL。

## B2.2 续跑：M16 供应链与合成恢复（2026-12-13，Asia/Shanghai）

- M16-01 局部 G-A，本地提交 `5269d09` 和 `ceda848`。五份候选清单生成并对账。OSV 查 58 个公开版本化依赖无匹配。随后 Grype 0.122.1 使用有效 v6.1.10 离线漏洞库，并按 Alpine 3.22、Oracle Linux 9 重扫固定 Redis/MySQL SBOM，退出 0，分别匹配 1 条与 119 条。原始报告、工具和范围见 `docs/poc-reports/M16-SUPPLY-CHAIN-REPORT.md`。B02 仍 OPEN，待适用性审查、修补候选复扫、许可及正式产物审阅。
- M16-01/AT12 合成恢复专项：在线备份到独立文件，再恢复到第三份 SQLite 文件，完整性与外键检查通过。恢复后读得先前持久实验结果、任务租约及原 Outbox，交接后与原库按版本和载荷对账，陈旧重投拒绝。p311 / pytest 8.3.3 `python -m pytest -q --tb=short tests/unit/test_m15_synthetic_research_handoff.py -k m16_restore --basetemp=artifacts/m16-synthetic-restore/pytest-bffd235a --junitxml=artifacts/m16-synthetic-restore/targeted.xml` 退出 0（1 passed）。Ruff 0.17.7 和相关 OpenSpec 2.4.0 strict 退出 0。正式灾备、RPO/RTO 及完整系统恢复仍按 M16-V 跟踪。
- 下一 READY：从上游公开候选和实际链接组件入手核对 B02 高严重度适用性，对选定的固定修补候选离线复扫，保留当前运行环境和卷。正式发布、M16-V、M17-V 尚未通过，M02 保持 PARTIAL。

## B2.2 续跑：M16 镜像修补候选（2026-12-13，Asia/Shanghai）

- 本地提交 `e0e1899`。官方同版 Alpine 与 MySQL 标签解析到原固定平台对象。Redis Bookworm 固定候选直扫 263 条，未采用。基于原 Alpine 构建固定 zlib 和扩展六包候选；Grype 0.122.1 同库同方式，原 37 条，逐步降至 36 和 5 条，扩展版 0 Critical/High。两个候选分别以无网络、临时数据目录实际运行 `smoke.sh`，均退出 0，认证、AOF 重启、Stream 接管及 `noeviction` 通过。扩展版首次内存预检 1,753,360 KiB 退出 2，未启动；回升后二次构建、扫描和测试通过。完整命令、摘要、证据见 `docs/poc-reports/M16-SUPPLY-CHAIN-REPORT.md`。
- 原 MySQL 镜像直接扫描 53 条，其中两条 Critical 均位于 `mysqlsh` 自带 Python 包；还发现独立 RPM 匹配。直接和 SPDX 扫描编目不同，保留两份证据。项目 Compose 和访问数据库的现有工具保持原状。B02 尚需余项处置、实际发布物审查及许可审核。
- 本地提交 `a7a23dc`。独立 MySQL 镜像构建用 `rpm -e --test mysql-shell` 后移除该可选包，保留启动、SQL、健康及备份 CLI。直扫 53→28，Critical 2→0，9 条 High RPM 尚存。首次脱网启动因夹具的客户端认证环境影响临时服务退出 1；修正限定变量和最终服务就绪检查后，内存复查 1,579,540 KiB，退出 2，未重跑容器。命令、版本、退出码和证据见供应链报告。OpenSpec strict 通过，运行/备份恢复仍待补验。
- 下一 READY：内存达到 2 GiB 后补 MySQL 候选的断网启动及合成逻辑恢复，核验 RPM 的发行版修补及复扫；并继续不依赖该环境的发布证据工作。M02 PARTIAL，B02 仍 OPEN，M16-V、M17-V 未通过。


## B2.2 续跑：M03 LiteLLM 候选对照（2026-12-13，Asia/Shanghai）

- 核对 M03 已提交的固定离线网关/进程夹具代码及历史证据；本轮专项重验 `python -m pytest tests/unit/test_m03_offline_gateway.py -q --junitxml=artifacts/m03-offline-model-gateway/current-recheck.xml`，当前 Windows Python 3.12，exit 0，20 passed。无代码改动，不重复扩跑 M04 历史批次。OpenSpec CLI 固定调用 `@fission-ai/openspec@2.4.1`；`openspec validate --all --report findings --no-interactive` exit 0，26/26。
- M03-02 1.113.3 Windows wheel 同哈希校验；61 项隔离哈希锁及 OSV 快照无匹配，临时 Python 3.12 环境仅二进制哈希安装。固定本地 Mock 同语义成功，合成用量与 ProcessFixture 对齐；HTTP 500 下唯一尝试且无重试，loopback guard 观察到 0 外部连接。Ruff 0.17.7 检查/格式、py_compile 均通过。证据、失败修复和边界见 `docs/poc-reports/M03-PROCESS-FIXTURE-REPORT.md`。
- M03-01 G-A 与 M03-02 POC 候选局部任务完成；不据此关闭 M03-V。生产授权、M02预算原子接线、正式审计/账单、真实数据授权均未验，见 OpenSpec 2.2–2.3。LiteLLM 不加入生产依赖，wheel 许可范围未作法律确认；本轮不触碰 M02 未提交改动。下一 READY：从 M05 G-A 未完成子任务继续（检查当前任务状态及合成 PIT 快照）；M02-A/B/V 与 M17-V 状态不变。


## 2026-12-13 — M09 deterministic synthetic limit matcher

- Added `poc/replay/synthetic_matching.py`: deterministic synthetic-only OHLC limit matching, BUY/SELL limit semantics, strict event/availability-time guards, tick-size rounding, volume sufficiency, fee calculation and deterministic SHA-256 fill identity.
- Added `tests/unit/test_m09_synthetic_matching.py` with 10 focused cases covering buy/sell touch, gap-open price improvement, untouched limit, insufficient volume, future availability, same-bar rejection, invalid OHLC and determinism.
- Added `docs/poc-reports/M09-SYNTHETIC-MATCHING-REPORT.md` documenting scope and limitations. This is a local deterministic matching slice only; it does not provide a broker route, production account ledger, partial fills, queue priority or real-market validation.
- GitHub commits on `develop`: `05c4a7d` matcher, `a93f8d0` tests, `a7be52c` report. CI result pending at the time of this progress entry; do not mark M09-V or AT06 passed.


## 2026-12-13 — M09 synthetic account ledger

- Added `poc/replay/synthetic_ledger.py`: persistent synthetic cash/long-position ledger; weighted-average cost; exact-fill idempotency; fill identity conflict rejection; cash sufficiency and sell-position checks; atomic account/position/fill/ledger writes under SQLite `BEGIN IMMEDIATE`.
- Added `tests/unit/test_m09_synthetic_ledger.py` (8 cases): buy accounting, sell/realized P&L, duplicate delivery, identity conflict, insufficient cash rollback, oversell rollback, idempotent account creation, reopen persistence.
- Added `docs/poc-reports/M09-SYNTHETIC-LEDGER-REPORT.md`. Important boundary: ledger effects are not yet atomically committed with the replay cursor; futures margin/shorting/corporate actions and any real broker route are excluded. This is not M09-V.
- CI prior to this batch: run 49074468128 succeeded (Python 3.11 unit suite and frontend build). New ledger tests await the next CI run.


## 2026-12-13 — M09 atomic replay runtime

- Added `poc/replay/synthetic_runtime.py`: a trusted local SQLite coordinator commits the replay cursor, effect receipt, optional fill identity, account cash, positions and ledger entry in one `BEGIN IMMEDIATE` transaction.
- Exact tick redelivery is a no-op; a conflicting payload for an already accepted tick is rejected. Failed account effects roll back the cursor and account together. Reopen restores both from the same DB.
- Added `tests/unit/test_m09_synthetic_runtime.py` for atomic commit, duplicate delivery, rollback, conflicting retry and reopen recovery.
- Added `docs/poc-reports/M09-ATOMIC-REPLAY-RUNTIME-REPORT.md`. Local SQLite G-A only; no distributed DB, independent safety service, formal market rules, futures margin or broker route. M09-V / AT06 remain open.
- CI surfaced two incorrect fee expectations in the previous ledger tests: test helper used a 10% fee while assertions expected 0.1%. Corrected the fixture to 0.1% and aligned sell cash/realized-P&L expectations. The prior CI run was 351 passed, 2 failed; rerun pending.


## 2026-12-13 — M08 synthetic review ledger

- Added `poc/audit/synthetic_review.py`: typed PASS/REJECT/INCONCLUSIVE review records bound to candidate, synthetic reviewer identity, frozen submission digest and evidence digest. PASS with hard failures and REJECT without hard failures are rejected.
- Added SQLite append-only review journal with exact-retry idempotency, conflicting review-ID rejection, SHA-256 predecessor chain and integrity verification for modified manifests, deleted chain entries and orphan records.
- Added `tests/unit/test_m08_synthetic_review_ledger.py` (8 focused tests) and `docs/poc-reports/M08-SYNTHETIC-REVIEW-LEDGER-REPORT.md`.
- Boundary: local synthetic record integrity only; not independent process/identity authority, blind-data isolation, tamper-proof storage or formal qualification. M08-V / AT05 remain open. CI pending.


## 2026-12-13 — M08 synthetic audit coordinator

- Added `poc/audit/synthetic_review_service.py`: binds frozen candidate submission, complete G1–G6/G7-A evidence, replay-plan digest and blind-exposure overlap to an append-only review record.
- PASS requires all seven gates to be current and passing with no recorded blind overlap; nonpassing/expired evidence yields INCONCLUSIVE; blind overlap yields REJECT with a hard-failure code. Candidate artifact or G7-A digest mismatch is rejected.
- Added `tests/unit/test_m08_synthetic_audit_service.py` (8 focused cases) and `docs/poc-reports/M08-SYNTHETIC-AUDIT-COORDINATOR-REPORT.md`.
- The review remains synthetic and does not authenticate an independent reviewer, protect blind market data or grant research qualification. M08-V/AT05 remain open. CI pending.


## 2026-12-13 — M10 synthetic strategy asset registry

- Added `poc/assets/synthetic_registry.py`: immutable candidate/code digest registration; CANDIDATE → SYNTHETIC_REVIEWED transition requires persisted M08 synthetic PASS and binds review manifest digest; ARCHIVED and INVALIDATED lifecycle states; invalidated assets cannot be resurrected or promoted; append-only lifecycle event receipts with idempotency/conflict checks.
- Added `tests/unit/test_m10_synthetic_registry.py` (7 focused tests) and `docs/poc-reports/M10-SYNTHETIC-ASSET-REGISTRY-REPORT.md`.
- Boundary: synthetic review only, no formal R/production qualification, no trading permission, SQLite fixture only; cross-module invalidation propagation remains open. M10-V / AT07 remain open. CI pending.


## 2026-12-13 — M11 synthetic six-class memory store

- Added `poc/memory/synthetic_store.py`: implements PRD MEM-001–006 categories (WORK, EXPERIMENT, MARKET, STRATEGY, ENGINEERING, HUMAN_DECISION); source/experiment digest, owner, visibility, timestamp, confidence and status metadata.
- Supports SHARED, PRIVATE (owner-only), RESTRICTED (A06 fixture-only) visibility. New memories are PENDING; accepted review moves to VALID; unaccepted review remains REVIEW; invalidation blocks future retrieval. Point-in-time reads exclude not-yet-created memories.
- Added `tests/unit/test_m11_synthetic_store.py` (8 cases) and `docs/poc-reports/M11-SYNTHETIC-MEMORY-STORE-REPORT.md`.
- Boundary: local SQLite fixture; agent IDs/reviewer are not authenticated identities; no vector search or full transitive lineage integration. M11-V / AT08 remain open. CI pending.


- M11 CI follow-up: an earlier run against an intermediate commit failed because the initial memory-store implementation did not yet preserve historical validity and the reviewer-return path used the reviewer's ACL rather than the owner context. Corrected the current implementation: additive `invalidated_at` migration, point-in-time reads before invalidation, and owner-scoped internal return after review. Added explicit historical-read and legacy-schema migration tests. The intermediate failure remains recorded; the corrected tree requires a fresh CI result before G-A is marked complete.


## 2026-12-13 — M04 ten-agent role roster and deterministic routing

- Added `poc/scheduler/agent_roster.py`: explicit A00–A09 PRD role identities, ten typed work categories with exactly one default owner, per-role tool allowlists, A06-only blind-data/research-approval declaration, and prohibition on agent permission changes.
- Added `tests/unit/test_m04_agent_roster.py` (15 cases) and `docs/poc-reports/M04-TEN-AGENT-ROUTER-REPORT.md`.
- Router returns deterministic assignment metadata only; it does not invoke models, execute tools, start workers or provide an authentication boundary. M04-V / AT01 remain open. CI pending.


## 2026-12-13 — M10→M11 synthetic invalidation bridge

- Added `poc/research/synthetic_invalidation_bridge.py`: durable outbox intent precedes M10 asset invalidation; linked M11 knowledge is invalidated idempotently; pending propagation can be drained after interruption; conflicting event IDs are rejected.
- Added `tests/unit/test_m10_m11_invalidation_bridge.py` (4 cases) and `docs/poc-reports/M10-M11-SYNTHETIC-INVALIDATION-BRIDGE-REPORT.md`.
- Boundary: sequential retryable SQLite fixture, not a single distributed transaction; no production event bus or full transitive invalidation. Formal M10/M11 acceptance remains open. CI pending.


## 2026-12-13 — M04 synthetic agent dispatcher

- Added `poc/scheduler/agent_dispatcher.py`: connects A00–A09 deterministic role routing to durable task journal claim/lease; supports heartbeat, checkpoint, success and failure transitions; enforces tool allowlists before claim and validates dispatch receipt against task/lease identity.
- Added `tests/unit/test_m04_agent_dispatcher.py` (5 cases) and `docs/poc-reports/M04-SYNTHETIC-AGENT-DISPATCHER-REPORT.md`.
- Boundary: local synthetic journal; no LLM invocation, worker process, tool execution or production identity. Work type persistence/recovery remains open. CI pending.


## 2026-12-13 — M10 synthetic research dossier export

- Added `poc/assets/synthetic_dossier.py`: deterministic JSON export binds candidate/code digests, lifecycle events, invalidation reason and exact M08 review manifest digest. Excludes source code bytes and blind raw data; embeds explicit synthetic/non-qualification/no-live-trading limitations.
- Added `tests/unit/test_m10_synthetic_dossier.py` (4 cases) and `docs/poc-reports/M10-SYNTHETIC-RESEARCH-DOSSIER-REPORT.md`.
- Boundary: not a signed/tamper-proof production artifact; asset lifecycle chain and formal R remain unverified. CI pending.


## 2026-12-13 — M04 dispatcher and M10/M11 integration batch

- Added `poc/scheduler/agent_dispatcher.py`: deterministic A00–A09 route is connected to durable task journal lease lifecycle (claim, heartbeat, checkpoint, succeed/fail). Tool allowlist is checked before claim; wrong-task and stale leases are rejected. Added 5 focused tests and report. No LLM invocation or autonomous worker process.
- Added `poc/research/synthetic_invalidation_bridge.py`: durable outbox intent before M10 asset invalidation, retryable propagation to linked M11 memory, idempotent drain. Added crash-recovery, duplicate and event-conflict tests. Local sequential outbox only.
- Added `poc/assets/synthetic_dossier.py`: deterministic redacted research dossier binds candidate/code digests, lifecycle events and M08 review digest; no source bytes or blind raw data. Added 4 tests.
- CI results: M11 corrected review-return implementation commit `3f5c79c` passed full Python and frontend jobs. The first invalidation-bridge run exposed two test assertions using enum identity against string-valued state; corrected to value equality and narrowed the expected exception. Current latest batch CI must pass before marking these new slices complete.


## 2026-12-13 — M04-01 / AT01, AT05 role boundary correction
- Read MASTER_TODO, AGENTS, BLOCKERS, ACCEPTANCE_CRITERIA and agent-orchestration skill. Raw blind data must remain within isolated execution; no agent, including A06, receives raw-read permission from the fixture roster. Role mapping is immutable. A06 retains review metadata capability only; not a production authorization grant.
- Updated roster regression tests; CI pending. M04-V, M08-V and AT01/05 remain open. B07 and isolated blind execution remain blockers. Next READY: durable assignment binding and M09 account/order integration; detailed parent design files unavailable in repository, no formal acceptance inferred.


## 2026-12-13 — M04-01 durable assignment binding
- First routed claim stores work type, agent and tool set in the same transaction as task lease and Outbox event. Subsequent claims must match, including after restart. Direct unbound claim of a bound task is denied. Existing unbound fixture tasks remain compatible.
- Added restart/reroute regression. CI pending; no protected identity or worker execution, AT01/AT11 and M04-V remain open. Next: receipt validation and M09 integration.


## 2026-12-13 — M04-01 receipt policy verification
- CI runs 49081771657, 49082033250 and 49082243399 completed successfully. Durable assignment baseline verified by CI.
- Journal validates first binding against canonical role policy; dispatcher compares receipt work type, tools, agent and task identity to persisted binding. Added forged-tool and invalid-first-binding negative tests. New CI pending. Synthetic fixture only; no authenticated worker or production safety boundary. M04-V remains open.


## 2026-12-13 — M04-01 dependency gating (AT01/AT11)
- Prior receipt-policy CI 49082565088 succeeded. Added immutable creation-time dependencies in task journal; only existing parents allowed, bounded fan-in 64, no self or duplicate edges, claim requires all parents SUCCEEDED in the task transaction. Restart and failed-parent regression tests added.
- CI pending. This is a synthetic dependency gate, not event-driven wakeup or automatic downstream cancellation. M04-V remains open; next READY M09 integration and bounded discussion.


## 2026-12-13 — M09-01 replay account and order binding
- M04 dependency CI 49082665631 succeeded. M09 runtime now binds account and fill-run namespace on first use, rejects account switching, future fills and repeated order effects across ticks. Binding and effects share cursor transaction. Existing consumed legacy runs fail closed on new ticks until explicit migration. Added three negative tests; CI pending.
- AT06/AT11 remain open: caller-supplied fill is not proof of matching against frozen OHLC, independent safety and legacy migration not implemented. Next READY: authoritative matching input and safety gate.


## 2026-12-13 — M09-01 shared ledger accounting
- Prior CI 49084307859 passed. Extracted one transaction-owned accounting implementation for standalone ledger and replay runtime; runtime rejects preexisting fill rather than advancing cursor without new effect. Snapshot reads use a single transaction. Added negative regression; CI pending.
- Existing fee accounting convention retained for compatibility (buy fee reduces cash but is not included in realized P&L); net realized P&L correction and migration, frozen OHLC binding and independent safety remain open. AT06/AT11 not signed.


## 2026-12-13 — M09-01 net fee accounting
- Shared ledger CI 49084421102 passed. New synthetic accounts use NET_V2 cost policy: buy fee included in weighted average acquisition cost, sell fee deducted from realized proceeds. Existing populated accounts without policy reject new fills pending explicit migration; no historical rewrite. Updated expected values and added partial/flat reconciliation test. CI pending. Weighted average rounding residuals, mark-to-market, frozen OHLC and safety integration remain open; AT06/AT11 not signed.


## 2026-12-13 — M09-01 account valuation
- NET_V2 CI 49084827665 succeeded. Added consistent-snapshot mark-to-market valuation, equity, realized/unrealized/net PnL and explicit reconciliation residual. Missing, extra or nonpositive marks reject. Added five parameterized regression cases; CI pending.
- Marks are caller-supplied synthetic inputs, not frozen PIT evidence. Rounding residual is reported, not eliminated; independent safety, authoritative market binding and G7-A remain open. Next READY: frozen market input and safety integration.


## 2026-12-13 — M05/M09 frozen close valuation adapter
- Prior account valuation CI 49084951825 passed. Existing M05 snapshots contain close ticks only, not OHLC/volume; do not fabricate matching evidence. Added content-addressed PIT close mark adapter, explicit tick conversion, missing-symbol and delayed-ingestion rejection, four tests. CI pending. Valuation adapter assumes quiescent fixture account; atomic valuation and frozen OHLC schema, safety gate remain open. AT03/AT06/AT11 remain open.


## 2026-12-13 — M05-01 / M09-01 frozen OHLCV fixture
- Prior frozen-close CI 49085051155 passed. Added immutable content-addressed OHLCV observation with dataset version, cutoff, ingestion, tick and volume validation; SQLite persistence and digest verification. Four regression tests, CI pending.
- Single-bar fixture only, no source licensing, revision selection, authoritative replay plan binding or safety integration. AT03/06 remain open. Next READY: bind ordered OHLCV IDs and matching policy to replay plan before execution.


## 2026-12-13 — M09-01 frozen matching plan
- OHLCV CI 49085211197 succeeded. Added immutable ordered OHLCV plan with frozen fee rate, dataset version, run identity, content hash and strict cutoff order; matching reads persisted bars rather than caller-supplied fills. Four regression tests; CI pending.
- Pure matching fixture only, no cursor/account transaction or independent safety gate. Existing runtime remains separate; no formal AT06/G7-A claim. Next READY: atomic plan-driven account effects and safety gate.


## 2026-12-13 — M09-01 frozen plan execution
- CI 49085302796 passed. Added synthetic frozen-plan execution adapter with account binding, cursor, receipt and ledger effects in one SQLite transaction; deterministic matching from persisted OHLCV, duplicate order rejection and restart/rollback tests. CI pending.
- Separate fixture from legacy close clock; no protected safety gate, persistent order submission or full market rules. Standalone ledger remains accessible. AT06/AT11 and G7-A open. Next: independent stop gate and unified execution boundary.


## 2026-12-13 — M02/M09 guarded execution adapter
- CI 49085404209 passed. Added trusted local SQLite guarded adapter using existing SafetyControl and same physical transaction for matching effects. Rejects different authority database; STOP/stale fence regression added. CI pending.
- Offline unguarded fixture remains callable, protected deployment and all order exits not closed; AT11/REP-10 and G7-A remain open. Next: seal fixture bypass and persist order intent.


## 2026-12-13 — M02/M09 execution boundary hardening
- Guarded adapter CI 49085624519 passed. Removed public unguarded `advance` method; unprotected execution now explicitly private fixture helper, while public execution path is `advance_guarded` requiring SafetyControl and same SQLite transaction. Tests updated to call fixture helper only and assert public bypass is absent.
- Python-private helper is not a security boundary; package is still local PoC, not deployed protected service. All external/application callers must use guarded adapter. AT11/REP-10 and M02-V remain open. CI pending.


## 2026-12-13 — M02/M09 unguarded API regression correction
- CI 49085808948 failed: 463 passed, 3 failed; all failures were stale test calls to removed public `advance` API (AttributeError), not execution logic. Updated remaining fixture calls to explicitly private `_advance_fixture`; public API remains guarded-only. Frontend build passed. Rerun pending.


## 2026-12-13 — M02/M09 unguarded API regression correction
- CI 49085808948 failed: 463 passed, 3 failed; all failures were stale test calls to removed public `advance` API (AttributeError), not execution logic. Updated remaining fixture calls to explicitly private `_advance_fixture`; public API remains guarded-only. Frontend build passed. Rerun pending.


## 2026-12-13 — M02/M09 order lifecycle and CI correction
- CI 49085808948 failed with 463 passed/3 failed due to stale fixture tests calling the removed public unguarded replay advance API. Updated all remaining fixture calls to explicitly private helper. Rerun pending.
- Added safety-fenced order lifecycle RECORDED→MATCHED/REJECTED/CANCELLED, immutable terminal state, evidence digest/reason-code validation, idempotent exact terminal receipt and STOP rejection. Added three authority integration tests. CI pending.
- Lifecycle is a synthetic local intent/evidence record, not broker execution or independently authenticated service. AT11/REP-10/M02-V remain open.


## 2026-12-13 — M02/M09 guarded order lifecycle batch verified
- CI 49086153771: Python 3.11 unit tests PASS; frontend typecheck/build PASS. It includes correction of stale test calls after removing public unguarded `advance` API.
- Added M02 order intent lifecycle under SafetyControl: RECORDED→MATCHED/REJECTED/CANCELLED, terminal immutability, exact retry idempotency, MATCHED SHA-256 evidence binding, reason-code validation and STOP/fence enforcement. Three focused authority tests passed in full unit suite.
- Updated OpenSpec tasks in m02-independent-control-budget and m09-synthetic-replay-clock. These are local synthetic G-A slices, not REP-10 complete order-path proof or M02-V/M09-V. Independent identity/process, all outbound side effects and formal G7-A remain open.


## 2026-12-13 — M02/M09 guarded order lifecycle CI verified
- CI run 49086153771: Python 3.11 unit tests PASS; frontend typecheck/production build PASS. It verified guarded-only public replay execution and RECORDED→MATCHED/REJECTED/CANCELLED lifecycle with STOP/fence checks.
- Follow-up run 49086348725: Python 3.11 unit tests PASS; frontend typecheck/production build PASS. Added REJECTED/CANCELLED terminal-state, exact retry, noncanonical reason and unknown status tests.
- OpenSpec M02 task 4.1 and M09 tasks 6.1/6.2 marked complete for this synthetic G-A slice only. No OpenSpec change archived. Production protected identity, all order exits, AT11/REP-10 and M02-V/M09-V remain open.


## 2026-12-13 — M10 lifecycle evidence and M10→M11 propagation hardening
- Prior CI 49086450162 passed for M02/M09 order lifecycle. Added M10 asset event payload digest verification and lifecycle projection reconstruction; dossier export now fails closed on missing/tampered/inconsistent event history. Added two tamper tests.
- Added M10→M11 partial propagation retry test and private-memory link rejection; canonicalized outbox timestamps to UTC.
- CI 49086791046 failed one test assertion only (expected message regex "digest" did not match the broader fail-closed lifecycle error); 473 tests passed, frontend build passed. Assertion corrected in commit 30e38bb. Latest CI run 49086930511 pending. M10/M11 formal acceptance remains open.


## 2026-12-13 — M10/M11 G-A slice CI verified
- CI 49086930511: Python 3.11 unit tests PASS; frontend typecheck/production build PASS. This run includes asset lifecycle payload digest + state projection verification, dossier fail-closed tamper tests, M10→M11 partial propagation retry and private-memory link rejection, and UTC outbox timestamp normalization.
- OpenSpec M10 task 6.1 and M11 task 5.1 checked for these synthetic G-A slices only. M10 formal provenance/qualification, M11 protected ACL/event-bus/transitive lineage, and M08 independent review remain open.


## 2026-12-13 — M08→M10 synthetic admission pipeline
- Added explicit orchestration from frozen M08 submission/G1–G7-A review to M10 asset promotion. Only PASS binds exact review manifest digest and promotes; INCONCLUSIVE/REJECT never promote. Three pipeline tests added; CI pending.
- Synthetic reviewer fixture and synthetic G7-A only; no real independent reviewer, formal qualification, approved threshold or M10-V. M08/M10 formal blockers remain.


## 2026-12-13 — M08/M10/M11 integration batch CI verified
- CI 49086930511 PASS: asset lifecycle event payload digest verification and projection reconstruction; dossier rejects missing/tampered history. This includes M10 dossier integrity tests and M11 outbox partial-retry/private-link tests.
- CI 49087186624 PASS: M08 synthetic review coordinator connected to M10 asset admission pipeline. Only PASS attaches exact review manifest digest and promotes; REJECT/INCONCLUSIVE preserve candidate state. Python unit tests and frontend typecheck/production build both PASS.
- OpenSpec M10 dossier task 4.1, M10 lifecycle integrity 6.1, M11 propagation retry/scope 5.1, and M08→M10 pipeline 5.1 recorded complete for synthetic G-A slices. Formal M08 independent review, M10 research qualification, M11 production ACL/event-bus/transitive lineage and M15 E2E remain open. No OpenSpec change archived.


## 2026-12-13 — M15 synthetic research delivery orchestration
- Added one M15 service connecting frozen M08 review → M10 candidate promotion → integrity-verified redacted dossier export. REJECT/INCONCLUSIVE never produce a dossier and never promote the candidate. Three integration tests added; CI pending.
- Fixed synthetic G-A slice only; does not cover live opportunity scanning, protected worker identity, actual dual-engine backtests, independent production audit, real research qualification or AT01–12/M15-V.


## 2026-12-13 — M15 synthetic review-to-delivery batch CI verified
- CI 49087997855: Python 3.11 unit tests PASS; frontend typecheck/production build PASS.
- New M15 orchestrator connects M08 frozen review, M10 asset admission and verified redacted dossier. PASS binds review digest, promotes and exports; REJECT/INCONCLUSIVE neither promote nor export. Three integration tests passed.
- M15 G-A task 3.1 recorded complete. Formal M15 AT01–12, actual opportunity scanning, protected roles, live/authorized data, real dual-backtest, independent audit and M15-V remain open. No OpenSpec change archived.


## 2026-12-13 — M15 integration CI failure correction
- CI 49088388094: 481 passed, 2 failed. One was a stale test tuple unpack after setup gained dependencies; the other exposed wall-clock coupling in asset-memory link validation. Updated link API to require explicit timezone-aware as_of, removed implicit system clock from this path, and corrected fixture unpack. Frontend build passed. Rerun pending.


## 2026-12-13 — M15/M10/M11 deterministic link-test correction
- CI 49088574325: 476 passed/7 failed. Six failures were existing M10/M11 tests not updated for the new explicit point-in-time `link(..., as_of=...)` contract; one was a stale M15 setup tuple unpack. Updated all affected fixtures to supply explicit NOW and corrected unpack. Frontend build passed. Rerun pending.


## 2026-12-13 — M15 delivery and invalidation integration verified
- CI 49088719036: Python 3.11 unit tests PASS; frontend typecheck/production build PASS. Validated M08 review→M10 asset admission→redacted dossier and subsequent M10→M11 invalidation propagation from the same delivery service.
- Explicit point-in-time timestamp is now required when linking asset-memory dependencies; no hidden wall-clock dependency. Added integration test that invalidates a delivered asset and linked memory via durable local outbox.
- M15 task 3.2 marked complete for synthetic G-A only. This is not distributed event-bus atomicity, production ACL or formal M15-V.


## 2026-12-13 — M04 durable route recovery
- Added dispatcher recovery path that reads immutable assignment from task journal, revalidates current role/tool policy and reclaims only under the same Agent/work type/tool set. Added restart/retry and missing-binding tests. CI pending.
- Does not start an autonomous worker or invoke a model; M04 formal worker/event-wakeup and independent identity remain open.


## 2026-12-13 — M04 durable task wake-up G-A slice
- Added idempotent Outbox→Inbox task wake-up consumer for READY/RETRY_WAIT states and persistent lease-based wake-up queue with expiry/reclaim and owner-fenced acknowledgement. Two tests cover duplicate event delivery and expired lease reclaim. CI pending.
- Local SQLite synthetic queue only; no Redis Streams relay, real worker/model invocation, authorization or full M04-V.


## 2026-12-13 — M04 durable event wake-up G-A verified
- CI 49089251258 initially failed because tests used a fixed midnight timestamp earlier than task Outbox creation time; fixtures were changed to derive claim time from the event timestamp. (Initial run ID: 49089251258.)
- Added durable task wake-up consumer over M01 Outbox/Inbox: only READY/RETRY_WAIT events enqueue; duplicate event delivery is idempotent; wake-up claims use leases with expiry/reclaim and owner-fenced acknowledgements.
- Added durable ACKED state, same-owner idempotent acknowledgement retry, no reclaim after acknowledgement, additive schema migration for existing local tables, and claim-race fencing.
- Final CI 49089573274 PASS: Python 3.11 unit tests and frontend typecheck/production build. OpenSpec M04 tasks 6.1/6.2 checked for local synthetic G-A only. No actual Agent process, LLM call, Redis relay, protected identity or M04-V claim.

- CI 49089141041 PASS: durable Agent route recovery after restart; retry claims use persisted Agent/work-type/tool binding and revalidate current role policy. OpenSpec M04 task 5.1 checked for synthetic dispatcher G-A; actual worker/model execution remains open.


## M04 wake-up sequence and generation hardening
- Consume non-ready task events through Inbox without enqueuing, preventing version gaps on retry transitions. Acknowledgements require the lease generation, including same-owner reclaim. Updated existing callers and added two regression tests. CI pending. Queue remains a notification mechanism, not an authorized worker; dependency wakeup, backoff timing and actual worker integration remain open.


## M06/M15 terminal outcome reconciliation
- Prior M04 CI 49091611385 passed. Added explicit recovery of committed synthetic experiment outcomes after lost completion response, preserving existing strict transition API. Successful and failed outcomes reconcile without duplicate Outbox events; mismatched terminal results and lease generations reject. Three regression tests added; CI pending. Local single-attempt fixture only, not authenticated worker recovery or expired-lease takeover.


## M07 independent batch arithmetic and reconciliation
- Prior M06/M15 CI 49091822111 PASS. Added independent batch arithmetic for the fixed close fixture, exact full-result reconciliation with existing sequential accounting, and seven parameterized regression cases. CI pending. Shared snapshot reader and fixed strategy only; not a production dual engine, no vectorized dependency, no formal AT04 or G1–G5.


## M06/M07 mandatory synthetic reconciliation
- Prior CI 49092016845 PASS. Experiment execution now requires exact dual-path reconciliation before successful evidence commit; versioned evaluation reference and result schema, distinct durable failure reason for mismatch, two integration tests. Existing protocol IDs frozen under v1 cannot silently change evaluation reference; use a new protocol ID. CI pending. No formal dual engine or AT04 claim; mismatch field details currently exception-only.

## 2026-12-13 — M06/M07 cross-session checkpoint
- Previous exact reconciliation CI 49092399087 PASS (commit 2cfc580f). Added structured mismatch fields and atomic diagnostic evidence linked to failed attempt, plus success/no-diagnostic and rollback regressions. Code/test head c9274a8; CI not yet verified. No formal AT04/AT02 acceptance.
- UI baseline archived in prototypes/aqs-high-fidelity-v2.0.html and prototypes/README.md. Resume via develop, MASTER_TODO, OpenSpec tasks, and CI; next verify diagnostics and old schema compatibility. Queue remains to reconcile against actual evidence.

## 2026-12-13 — diagnostic integrity and batch CI checkpoint
- Prior code c9274a8 CI 49093228493 PASS. This batch rejects missing/changed diagnostics on terminal retry, prevents retroactive annotation of legacy failures, and adds exact retry, additive migration and tamper regressions. CI pending. Local synthetic G-A only.
- AGENTS.md now requires one multi-file commit and one CI per coherent batch. Next verify CI, then reconcile queue against actual evidence and continue M04/M09. No formal acceptance or OpenSpec archive.

## 2026-12-13 — M04 retry notification batch
- Prior diagnostic integrity batch CI 49093409597 PASS. M04 event schema v2 carries relative delay, queue defers retries and supersedes older READY notifications on newer lifecycle events. Added delay boundary and stale lease tests. CI pending. Legacy retry events require explicit migration; dependency-triggered wakeup, actual worker and protected authorization remain open. Queue calibration deferred until task evidence is reconciled.

## 2026-12-13 — M04 V2 contract correction
- CI 49093545291: 509 passed, 1 failed in journal payload key assertion; frontend build PASS. Updated expected V2 fields and delay value, rejected zero-delay retry, strengthened claim CAS and added reopen supersession regression. One batch commit; CI pending. Legacy retry migration, dependency wake-up and queue calibration remain open; no formal M04 acceptance.

## 2026-12-13 — M04 dependency-aware wake-up batch
- CI 49093783786 PASS: prior V2 event contract correction 510 Python tests and frontend build passed.
- Added prerequisite-state query to task journal and dependency gate to wake-up claim. Durable child notification is retained while parents are unfinished and becomes claimable after success; regression covers premature claim denial and release. CI pending. No worker invocation/authorization or formal M04-V.

## 2026-12-13 — CI frequency policy and M04 import correction
- CI 49093889381 failed during Python collection because task_wakeup.py contained a literal `\\n` in an import line; frontend build passed. Fixed import in this batch.
- CI trigger policy changed: remove automatic push trigger; retain pull_request to develop and workflow_dispatch. Full CI is manually dispatched once per coherent 3–5 small-task batch or completed module; PR checks remain automatic. Added rule to AGENTS.md. This commit needs one manual full CI dispatch after batch completion.

## 2026-12-13 — M04 dependency classification
- Added read-only dependency status classification: WAITING while prerequisites are active, READY only when all succeeded, BLOCKED when any prerequisite failed/cancelled. Claim remains fail-closed. Added regression coverage for waiting, failed parent, and success release.
- CI policy update committed separately: direct pushes no longer trigger full CI; pull requests to develop and manual workflow dispatch remain. Current batch should be manually dispatched after this batch is complete. CI run not yet triggered; PR merge remains gated by CI.

## 2026-12-13 — M04 import repair and transitive dependency status
- CI 49096643365 confirmed failure: Python collection found literal `\\n` in task_wakeup.py import; frontend build passed. Fixed the actual backslash-n and verified fetched source contains separate import lines.
- Extended dependency classification transitively across ancestor chains; failed/cancelled ancestor blocks all descendants, unfinished ancestor leaves them WAITING. Added nested DAG regression. CI pending; no direct push CI by policy.

## 2026-12-13 — M04 dependency integration correction
- Read-back identified remaining literal newline in initialization, missing claim gate, and early return hiding failed ancestors. Corrected all three; journal-origin notifications now check dependency eligibility, blocked rows do not consume claim limit, parent events replay in sequence. Standalone synthetic notification fixtures remain separate; no actual worker authorization. CI pending; legacy notification migration and bounded scan remain open.

## 2026-12-13 — M04 legacy notification migration batch
- Backfill legacy notification journal binding from retained Outbox identity, add scan index, stream candidates, persist BLOCKED on terminal prerequisite failure. Added migration regression. No CI dispatched; historical retry delay reconstruction, bounded scan fairness, worker integration remain open.

## 2026-12-13 — key-path reset and M09 replay recovery
- MASTER_TODO review: M00/M01 limited acceptance complete; M02–M16 remain partial/open; M17 not accepted. M04 accumulated unverified changes; stop optional refinements and prioritize regression closure. Queue BATCH-01 M09 remains ready pending evidence; do not mark complete without CI.
- M09 runtime now checks contiguous receipt coverage and frozen snapshot identity before advancing/retrying; three corruption regressions added. CI pending. No real orders/data/model access.
- Read-back of actual CI workflow shows push trigger still present; earlier claim of removal was incorrect. Keep automatic develop CI for this consolidated verification batch; avoid further pushes until results inspected.

## 2026-12-13 — consolidated regression correction
- CI 49098314422: 517 passed / 2 failed; frontend PASS. Both failures caused by creating wakeup scan index before adding legacy status column. Moved index creation after additive migration. No new optional M04 scope. Full regression pending.

## 2026-12-13 — M08/M10 admission integrity batch
- CI 49098483326 PASS for M04 migration correction and M09 receipt coverage. Added frozen code digest check before admission review and audit ledger hash consistency on exact retry, with two regression tests. CI pending; no formal qualification. Candidate identity binding beyond code digest remains open.

## 2026-12-13 — M10 dossier verification at delivery boundary
- CI 49098683509 PASS for prior M08/M10 code binding and review-chain retry integrity.
- Added independent dossier verification at consumer boundary: digest, canonical JSON, expected asset identity and mandatory no-blind-raw-data/no-live-trading limitations. M15 now refuses tampered or safety-weakened dossier; tests added. CI pending. Checksums do not authenticate issuer; formal signing remains open.

## 2026-12-13 — M10/M11 invalidation recovery
- CI 49098836469 PASS for dossier verification and M15 delivery boundary. Added serialized pending-intent link gate, competing invalidation rejection, accurate completion count and injected outage/reopen recovery tests. CI pending; local SQLite only, no production bus or formal qualification.

## 2026-12-13 — 原始需求逐项对账启动
- 基线 a80fb5c328c749451c8f3acf4ce6f71b26788f91，CI 49099064585 PASS。初轮记录将 PRD 编号统计为211；后续独立核对更正为 PRD 与索引各196个唯一编号、集合一致（含16项TBD），见 docs/PRD-REQUIREMENT-TRACE-INDEX.md。仅为初步映射，尚未逐条验收。
- 仓库无 docs/modules/；缺失来源线索和范围未知项见 docs/SPECIFICATION-GAPS.md。原文与未编号条款仍待恢复/核查。下一轮按 B2.2 独立 READY 规则推进。

## 2026-12-13 — 开发智能体交接
最后业务 CI 49099064585 PASS；后续仅文档。M02 分阶段恢复仅源码核查，未实施、未测试，无会话内未提交代码。接管入口 docs/DEVELOPER-HANDOFF.md。

## 2026-12-13 — 非破坏性仓库整理
统一根 README、文档导航与接管入口；保留旧 README 原文于 docs/archive。澄清实际根目录和历史路径。未移动业务代码、未修改 CI、未更改验收状态。

### 仓库整理验证增量（2026-12-13）
- 基线：远端 develop SHA `3f44d3328900d55f4eeadc063192fa4e087b8e82`；在独立干净 worktree 工作，原 master 工作区及修改保持不动。
- PASS：p311/Python 3.11.17 单元测试 525；前端 Node v22.23.1/npm 10.9.8 安装、TypeScript检查和 Vite 构建；项目Skills验证12/12；OpenSpec CLI 2.4.0严格校验26/26（修复仅编号结构）。
- PARTIAL：Markdown本地链接扫描223文件，发现S1-01报告15条证据链接在develop快照缺失；证据文件仅见于原master工作区，不从该工作区直接搬运。PRD/追踪编号196项一致、16 TBD仍不代表完整需求验收。
- BLOCKED/NOT_RUN：原始 `docs/modules/` 从远端develop/main/source-import及可见Git历史均未恢复；全历史秘密扫描、集成/真实业务及M17-V未运行/未通过。OpenSpec工具依赖 `npm audit` 3 high（0 critical），未盲目降级固定工具；前端 npm audit 为0。
- 详见 `docs/DEVELOPER-HANDOFF.md` 的“仓库整理接管增量”及 `BLOCKERS.md` B09/B10。此记录不改变 M00/M01 限定PoC、M02–M16未闭合、M17-V未通过的验收状态。


## 2026-12-13 — 本地仓库整理续跑（证据链接恢复）

- 基线：独立本地 worktree `C:\Users\hbq\.codex\worktrees\repo-cleanup\aqs-poc`，分支 `develop`，HEAD `5e4bf13e20f1198114c703e28157f6a46a784500`；工作树起始干净。初次 `git fetch` 遇 TLS EOF；改用 HTTP/1.1 重试成功，刷新后的 `origin/develop` 与 HEAD 同为该 SHA。随后独立 `git ls-remote` 再遇 TLS EOF；未推送。原工作区 `master` HEAD `5ceec2395a47729eb3b90f65a4ab8ae0df960cc9` 有12个已跟踪改动文件、81个仅本地新增路径，保持未修改。
- 将 `S1-01-MYSQL-REPORT.md` 引用的15个历史证据文件复制到独立 develop worktree；源/目标逐文件 SHA-256 一致。新增 `S1-01-evidence/README.md` 记录来源、散列与使用边界。仅常见凭证模式扫描未命中，不等于完整秘密或许可审查。B10 在提交、远端回读和干净克隆重验前保持 OPEN。
- 本地链接静态扫描：228个 Markdown/HTML 文件、0个缺失相对链接（脚本未覆盖所有 Markdown 扩展语法）。
- 固定 OpenSpec CLI 2.4.0：`openspec validate --all --strict --report findings`，exit 0，26/26通过、0项发现。项目技能验证：`python scripts/validate_skills.py`，exit 0，12/12通过。
- Python：首次 pytest 默认临时目录落在 `%TEMP%\pytest-of-hbq`，因 Windows 权限导致 setup error；`conda run` 输出阶段还发生 GBK 编码异常，故不作为测试结果。改用 `C:\Users\hbq\.conda\envs\p311\python.exe`（Python 3.11.17，pytest 8.3.3）及仓库 ignored 路径 `artifacts/pytest-tmp` 后，`python -m pytest tests/unit -q --basetemp artifacts/pytest-tmp` exit 0，525 passed（34.56s）。
- 前端：Node v22.23.1、npm 10.9.8；`npm ci` exit 0，审计0漏洞；`npm run build`（`tsc --noEmit` + Vite）exit 0。`git diff --check` exit 0。
- 仅对本地文档/历史证据进行整理；不代表 M02–M17 或 V1.0 验收。OpenSpec工具依赖告警 B09、缺失原始模块规格/B04、全仓与全历史秘密扫描、CI及正式集成仍未完成或未运行。原始规格缺失清单已独立整理于 `docs/SPECIFICATION-GAPS.md`。
- 下一步：审阅本地证据目录与差异；网络可用时刷新远端并做干净克隆链接重验；随后继续需求—OpenSpec—代码—测试证据对账，不触碰 master 用户修改。

### 2026-12-13 — 本地整理续跑：依赖告警与配置复核
- 依赖复核：当前固定 OpenSpec CLI 2.4.0 的 `npm audit` 为 3 high / 0 critical；隔离安装 2.4.1 后执行严格全量 OpenSpec 校验为 26/26 PASS，但依赖审计仍为 3 high / 0 critical（`skills` → `tar` 7.x；多项公告涉及 `<8.0.0`，另有 `<8.0.2`）。升级 2.4.1 无法消除告警；审慎保留已固定工具链，不做2.0降级或不兼容 major override。B09 保持 OPEN。
- 整理 `.gitignore`：合并重复的导入项目规则，保留秘密、缓存、运行数据、全 `/artifacts/`、本地工具目录等忽略边界；没有删除或清理本地产物。
- 对新增 S1-01 证据做常见秘密字样检索，仅发现报告说明性文字提及本地 secret，不发现凭证值；这不是全面扫描。Gitleaks/Detect-Secrets及全历史扫描仍 NOT_RUN。
- 本批变更尚未提交（按用户要求等待 GitHub 仓库清空后再决定提交）；未推送、未清空任何 GitHub 内容。

### 2026-12-13 — 本地整理验证复核
- 文档链接：忽略生成目录及 HTML 根路径 `/...`（应用运行时路径）后，扫描228个 Markdown/HTML 文件、58条相对引用，缺失0。
- 配置语法：9个 JSON、31个 YAML 和1个 TOML解析通过；Compose 历史候选 YAML 使用 Docker Compose `!reset` 扩展，复核扫描器按该扩展解析后31/31通过。解析通过不等于部署或供应链验收。
- `.gitignore` 语义核验：`.env.example` 保持可跟踪；`.env`、`.secrets`、数据库、数据/工件、OpenSpec本地依赖继续忽略。`git diff --check`、项目技能12/12、OpenSpec严格校验26/26均通过。
- 本轮只改整理配置与跟踪文档；未改业务代码，因此未重复运行525项单元测试或前端构建（两者在本整理工作树先前已通过，详见上方记录）。不运行CI、不提交、不推送。
- OpenSpec/MASTER_TODO 初步状态对账（仅元数据）：CLI 当前列出25个开放变更、1个归档变更；开放变更tasks共161项，110项已勾选、51项未勾选，4个变更全勾选。该计数不等于需求验收；MASTER_TODO 阶段勾选为聚合门槛，不能按 checkbox 一对一对比。逐个关联原始需求、实现、测试和验收证据仍未完成，维持未完成并不得据此归档。
- 文档/脚本入口复核：未发现完全相同的 Markdown 文档；根 `README.md` 为正式入口，`PROJECT_README.md` 明确为迁移占位导向，`B2.1/B2.2-INSTALL.md` 是发行/安装说明而非当前运行手册。`scripts/` 探针/验证工具有测试、报告或其他脚本引用；未确认废弃项，未删除脚本。


## 2026-12-13 — OpenSpec/代码/证据对账续跑（仅本地整理）
- 按当前 `openspec list --json` 与 `m02-recovery-evidence` 变更核对任务文本、`poc/security/application.py`、`poc/security/recovery.py`、`poc/security/control.py` 和对应单元/MySQL集成测试。结论：证据完整性、围栏绑定、事务内重验及摘要审计已有局部实现/测试；恢复仍在当前 `recover_with_evidence` 原子事务中从 STOPPED 直接进入 RUNNING，未见持久化 RECOVERING/分阶段释放状态。
- 此状态与 OpenSpec 自身的非目标和未完成项一致：`m02-recovery-evidence` 3.2 仍未勾选，注明 PARTIAL/BLOCKED，并要求 B07 受保护身份/独立证据源/部署、M04/M06/M09出口联动就绪后补验。没有把合成证据、单元测试或 MySQL局部机制扩写成正式恢复验收；未改代码或任务勾选。
- 本次只做只读对账，未重跑业务测试（代码未修改；此前525项记录范围不变），无新测试结果、无CI。仍需对25项开放变更逐项完成任务—需求—实现—测试—证据核查；当前仅完成M02恢复切片的复核，不能称全面对账完成。
- 对本轮追加交接记录后做轻量复核：229个 Markdown/HTML 文件、58条相对链接，缺失0；OpenSpec 2.4.0 `validate --all --strict --no-interactive --report findings` 26/26 通过；`git diff --check` exit 0。没有执行全量业务回归或CI。


## 2026-12-13 — 原始模块规格本地恢复
- 在 `D:\quantity\ownerquanty\AI-Quant-Super-Agent\docs\modules` 找到11份原始设计输入文件，复制到当前 develop 整理 worktree 的 `docs/modules/`。逐文件对比源/目标 SHA-256，11/11 一致；哈希清单和适用边界见 `docs/modules/README.md`。没有改动源 master 工作区。
- 规格含 V1.1 增强、候选项与延期能力提示；DECISIONS D01–D10、PRD及安全硬约束优先。恢复文件不等于需求实现/验收。研发工作台 V1.0 原文、附件/版本历史和未编号范围仍未确认，B04保持 OPEN；`SPECIFICATION-GAPS.md`、`BLOCKERS.md`、docs导航和本交接已修正为当前状态。
- 本地整理改动仍未提交/推送。


### 2026-12-13 — 本地整理续跑：工具链与证据可移植性
- 刷新 `origin/develop`：fetch exit 0；本地 HEAD 与远端跟踪分支均为 `5e4bf13e20f1198114c703e28157f6a46a784500`。工作树含既有整理改动及本轮更新，未提交/推送。
- B09本地处置：项目局部 `.tools/openspec/package.json` 添加 `overrides.tar=8.1.8`，锁文件重建；Node 22.23.1、npm 10.9.8。`npm ls` 显示 OpenSpec 2.4.0 → skills 1.9.0 → tar 8.1.8；`npm audit --json` 0漏洞；CLI版本2.4.0；`openspec validate --all --strict --no-interactive` 从仓库根 exit 0、26/26。仅关闭本地工具依赖树告警范围，不等同发布供应链安全验收；升级时须复核 override。
- 状态对账发现：26项OpenSpec内容（1个已验证spec+25个开放change）中，78条已勾选任务路径引用有21条目标不在develop跟踪快照，均指向被忽略的 `artifacts/`。对应历史报告/源码测试存在部分可追踪材料，但原始工件逐份敏感信息和许可审查未完成；故不复制或解除忽略。已将该可移植性缺口并入B10；checkbox仍仅为历史实施状态，不等于可从干净clone复现或正式验收。
- M02分阶段恢复仍PARTIAL/BLOCKED：OpenSpec 3.2未勾选；实现缺少持久化恢复中间态及按阶段释放，本轮只读核查、未改业务代码、未重跑测试。
- 下一步：完成缺失工件报告的逐路径 crosswalk 与敏感数据边界评估；复核全部活跃change文档中的需求/代码/测试路径存在性及状态一致性；随后执行配置、链接、技能、秘密扫描可用性和最终差异检查。

- 工程验证续补：`conda run --no-capture-output -n p311 python -m pytest tests/unit -q --tb=short --basetemp artifacts/pytest-tmp`，Python 3.11.17，525 passed / exit 0 / 30.80s。`frontend` 执行 `npm ci`、`npm run build`（含 `tsc --noEmit`）及 `npm audit --audit-level=high`，均 exit 0；构建成功、0漏洞。
- 文档/配置静态核查：241份 Markdown/HTML，62条相对路径引用，缺失0（忽略 node_modules、缓存、artifacts；运行时根路径及外链不纳入）；8 JSON、30标准 YAML、1 TOML解析通过。唯一历史 Compose overlay 含 `!reset`，单独作为完整项目解析会报缺 base service，组合 `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml -f docs/poc-reports/S1-01-evidence/tcp-proxy.compose.candidate.yaml config --quiet` exit 0；正式 Compose `infrastructure/compose.poc.yaml config --quiet` exit 0。`git diff --check`通过（仅有Git CRLF转换提示）。未找到 gitleaks/detect-secrets 工具，全面及全历史秘密扫描仍NOT_RUN。
- 根目录另有既存未跟踪 `package-lock.json`（86字节、空 `packages`，且根目录无 `package.json`）；因其为接手前遗留未跟踪文件，未擅自删除或纳入依赖入口，待最终确认归属。

## 2026-12-14 — 仓库整合到本地（GitHub 待删除）
- 两套并行历史（本地 master 与 GitHub develop/main/source-import）无共同祖先，本次收敛为单一本地仓库：`develop` 为唯一开发线，历史线保留为 `archive/local-master` 895c33b、`archive/source-import` 2416304、`archive/github-main` d683edd；移除 `.codex` 下两个工作树，`develop` 解除上游跟踪。
- 内容核对：93 个未提交路径全部已存在于 `develop`（7 个以 `develop` 较新版本为准，未用旧副本覆盖）；`archive/local-master` 相对 `develop` 的 118 文件差异全为新增/更新，无回退；GitHub `main` 文件树与 `develop@5e4bf13` 逐字节相同。`git fsck` 无不可达提交；`.gitignore` 凭证排除规则保持有效。整合前全历史 bundle：`../aqs-git-archive-20261214.bundle`（`git bundle verify` 通过，含全部本地与远端 refs）。
- 验证：p311 `pytest tests/unit -q --basetemp <临时目录>` → 525 passed / exit 0（86.66s）。默认 `%TEMP%\pytest-of-hbq` 报 `PermissionError WinError 5`，属本机临时目录权限问题，与代码无关，须显式传 `--basetemp`。
- 布局、删除 GitHub 后的命令与核对结论见 `docs/REPOSITORY-LAYOUT.md`。未向任何远端推送。

## 2026-12-14 — M02 分阶段安全恢复（本地开发）
- 实现持久化恢复中间态：`poc/security/control.py` 新增 `RECOVERING` 状态与 `safety_service_release_ack` 表；`begin_recovery` 在权威事务内提交证据摘要（`independent evidence sha256:<digest>`）到哈希链审计、推进围栏并写入各必需服务 PENDING 释放回执；`confirm_released` 逐服务按围栏确认（幂等、旧围栏拒绝）；`finalize_recovery` 仅在全部释放且审计有效时提升 RUNNING；`abort_recovery` 复用 `stop` 重新进入 STOPPING，要求新的停止确认。`initialize` 在重启后保持 RECOVERING 并继续拒绝运行；`_recover` 改为按阶段独立事务执行，失败或崩溃只会停在 STOPPED/RECOVERING。`poc/security/application.py` 的 `recover_global_run` 增加中断后续跑，且在采集证据前后与提升前各重验同一凭证/主体/权限。
- 测试：新增 `tests/unit/test_m02_phased_recovery.py` 6 项（中间态持久化与副作用封锁、逐服务围栏释放、重启续跑、中止后旧证据/旧释放拒绝、审计篡改阻断、应用层全阶段审计尾）。`pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full3 -p no:cacheprovider`）→ 531 passed / exit 0 / 60.47s。MySQL 真实事务（先 `docker compose -f infrastructure/compose.poc.yaml up -d mysql redis`，容器健康、端口 127.0.0.1:13306）：`test_mysql_safety_control.py`+`test_mysql_recovery_evidence.py` → 5 passed；提升前失败落在 RECOVERING 且可续跑。全量 `pytest tests/integration` → 35 passed / exit 0 / 733.16s。Ruff（项目局部 `.tools/uv` 的 `uvx ruff`）：变更文件 check/format 均通过；全仓历史告警 188 条不在本次范围，未被 CI 采用。
- OpenSpec `m02-recovery-evidence`：spec 新增分阶段释放场景，design 记录阶段设计与审计绑定，任务 3.5 勾选并限定 3.2 剩余范围（正式撤销/身份来源/独立证据源/受保护部署）。`openspec validate m02-recovery-evidence --strict` → valid。
- 边界：全部为合成证据与本地 PoC；仍无真实身份来源（B07）、真实独立证据提供方、逐服务独立进程释放或系统级验收，AT11 仍 PARTIAL。未提交/推送，按本地节奏等候批次提交。

## 2026-12-14 — M04 有界研究讨论（本地开发）
- 实现 `poc/scheduler/discussion.py`：讨论会话声明议题、目标、结束条件与参与身份（A00–A09 子集），单次最多 5 轮、每轮最多 8 条发言；每轮结束时若无新增证据或只是重复既有结论（发言指纹归一化后比对），会话转为 BLOCKED，阻断后继续发言抛 `DiscussionBlocked` 要求总指挥重新评估；轮次耗尽同样阻断。结论只能由 A00 闭合，可附已记录发言标识作为分歧（审计方意见原样保留），并可按十身份路由生成结构化任务草稿（唯一责任 Agent）；支持中止。全部状态写入 SQLite（会话/参与人/发言/任务草稿四表），并在同一事务向 M01 Outbox 追加 `synthetic.discussion.{opened,statement,round_closed,blocked,concluded,abandoned}` 有序事件，重启后可继续读取与闭合。
- 测试：新增 `tests/unit/test_m04_task_discussion.py` 9 项（参数与身份校验、轮次上限阻断、无新证据阻断、重复结论阻断、非总指挥拒绝闭合、分歧与结构化任务、重启续跑、事件版本严格递增）。`pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full3 -p no:cacheprovider`）→ 540 passed / exit 0 / 32.56s。Ruff（`.tools/uv` 的 `uvx ruff check/format`）变更文件通过。
- OpenSpec `m04-task-state-machine`：spec 新增“有界研究讨论”Requirement 与 3 个 Scenario；tasks 新增 7.1（已勾选，附实现与测试证据）与 8.1（真实接线：定向分发、模型调用与 Token 费用记账、与任务日志实际建任务、人工干预联验）。`openspec validate m04-task-state-machine --strict` → valid。
- 边界：纯本地合成机制，不调用模型、不执行工具、不授权限；定向上下文分发、Token/费用归属、真实 Worker 与任务日志接线、受保护身份仍开放（8.1，截止 M17-V）。未提交/推送，按本地节奏等候批次提交。

## 2026-12-14 — M04 七级优先级与幂等去重（本地开发）
- 依据 `docs/modules/resources.md:727-776` 七级任务优先级（TASK-P0 安全 → P6 后台优化）与 `docs/modules/safety.md:300-316` 权限矩阵（调整优先级：人工/总指挥可执行，专业 Agent 仅可申请），在 `poc/scheduler/task_state.py` 新增 `Priority` 与 `Task.reprioritize`（终态任务拒绝调整），在 `poc/scheduler/task_journal.py` 新增 `aqs_synthetic_task_dedupe`、`create(priority, dedupe_key)`、`claim_next`、`set_priority`。领取顺序为优先级再就绪时间，依赖未成功、额度耗尽或租约冲突的候选被跳过，优先级不突破任何门槛；`set_priority` 仅接受总指挥并以 CAS 追加 `synthetic.task.priority_changed`；同一幂等键的未完成工作复用既有任务且不产生新行/事件，进入终态后才允许新尝试；旧快照缺失 `priority` 时按进行中研发读取。
- 测试：新增 `tests/unit/test_m04_task_priority.py` 6 项；M04 相关 48 项通过；全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full4 -p no:cacheprovider`）→ 546 passed / exit 0 / 32.72s。Ruff（`.tools/uv` 的 `uvx ruff format/check --fix`）三个变更文件通过。
- OpenSpec `m04-task-state-machine`：spec 新增「七级优先级与幂等创建」Requirement 与 3 个 Scenario；tasks 新增 9.1（已勾选，含实现与测试证据）与 9.2（AUT-013 三种自主运行模式，待 M02 全局模式权威与受保护身份）。`docs/PRD-REQUIREMENT-TRACE-INDEX.md` 的 AUT-008 更新为本地机制已验证。
- 边界：纯本地 SQLite 合成机制，无真实 Worker、预算联动、跨模块调度公平性或健康度加权；AUT-013 三种模式未实现。未推送，按本地节奏提交一次。

## 2026-12-14 — M09 回放完成摘要接入 G7-A 证据（本地开发）
- 动机：M15 交接与 M10 准入测试里的 G7-A 工件此前直接取自回放时钟的冻结计划摘要，M09 实际撮合/账户账本运行结果没有进入证据链，回放跑完且账本一致无法被证据引用。
- 实现：`poc/replay/synthetic_runtime.py` 新增 `completion_digest(run_id, *, account_id)`，在只读连接内复验冻结计划摘要，要求全部时点已消费、回执序号 1..N 连续且账户绑定一致，再把计划摘要、版本、回执与账户现金/已实现盈亏/持仓/账本条目数规范化后取 SHA-256；未完成的运行、账户不符或回执缺口一律拒绝。
- 测试：新增 `tests/unit/test_m09_m10_replay_admission.py` 4 项（未完成拒绝、账户绑定与可复现、账本状态不同则摘要不同、摘要作为 `Gate.G7_A` 工件通过 M10 结构校验）。全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full5 -p no:cacheprovider`）→ 550 passed / exit 0 / 39.72s。Ruff（`.tools/uv` 的 `uvx ruff format/check`）变更文件通过。
- OpenSpec `m09-synthetic-replay-clock`：spec 新增「回放运行完成摘要可作为 G7-A 证据引用」Requirement 与 3 个 Scenario；tasks 新增 7.1（已勾选，附实现与测试证据）。`openspec validate m09-synthetic-replay-clock --strict` → valid。
- 边界：仍是本地合成回放与结构校验，未接真实撮合、独立证据源或正式 G7-A 判定；M15 交接的 `replay_digest` 仍来自回放时钟，切换到完成摘要需后续批次显式改装。

## 2026-12-14 — M15 交接绑定 M09 运行时完成摘要（本地开发）
- 动机：上一批让 M09 回放运行能产出可引用的完成摘要，但 M15 交接仍只核验回放时钟计划摘要；回放跑完但账本状态不符的运行也能作为 G7-A 工件通过。
- 实现：`poc/research/synthetic_research_handoff.py` 的 `SyntheticResearchHandoff` 新增关键字参数 `runtime` 与 `replay_account`（必须成对提供，否则 `ValueError("replay runtime and account must be provided together")`）；配置后 `check_candidate` 用运行时 `completion_digest` 校验 G7-A 工件（摘要同时绑定冻结计划、回执与账户现金/持仓/账本），仅时钟计划摘要会被拒绝；未配置时保持既有契约。G7-A 不匹配的错误改为 `G7-A evidence refers to different replay evidence`。
- 测试：`tests/unit/test_m15_synthetic_research_handoff.py` 新增 1 项（运行时摘要作为 G7-A 通过、计划摘要被拒、成对参数校验），文件 8 项通过；全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full6 -p no:cacheprovider`）→ 551 passed / exit 0 / 35.77s。Ruff（`.tools/uv` 的 `uvx ruff format/check --unsafe-fixes`）变更文件通过，并顺带修正该测试文件既有的 C408/RUF059 提示。
- OpenSpec `m15-synthetic-research-handoff`：spec 新增「回放证据绑定运行时账本」Scenario；tasks 新增 3.6（已勾选，附证据）。`openspec validate m15-synthetic-research-handoff --strict` → valid。
- 边界：仍为本地合成证据绑定，未接真实撮合、独立证据源或正式 G7-A 判定；默认接线（未传 runtime）仍接受计划摘要，正式启用需在 M15-V 联调时统一。

## 2026-12-14 — M08/M09 运行时绑定与缺行情阻断（本地开发）
- M08：`SyntheticAuditCoordinator` 新增成对参数 `runtime`/`replay_account` 与 `review(..., replay_run_id=...)`；绑定后 G7-A 必须由 `SyntheticReplayRuntime.completion_digest` 派生，调用方摘要不符、回放未完成或未登记均抛 `AuditCoordinationRejected`；未绑定保持旧契约。测试 `tests/unit/test_m08_audit_runtime_g7a.py` 7 项。
- M09：`SyntheticReplayRuntime.advance_tick` 在携带成交时校验冻结快照含该标的行情点（`SYNTH-…` → `SYN_…` 与既有关口映射一致），缺失即抛 `ReplayRuntimeConflict("frozen snapshot lacks market data for the filled instrument")` 并随事务整体回滚。测试 `tests/unit/test_m09_replay_missing_market_data.py` 2 项。
- 验证：全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full7 -p no:cacheprovider`）→ 560 passed / exit 0 / 72.75s；ruff check/format 变更文件通过。OpenSpec `m08-synthetic-blind-exposure` 6.1、`m09-synthetic-replay-clock` 8.1 已勾选并附证据，两变更 strict 校验通过。
- 边界：均为本地合成证据绑定与行情完整性阻断，不含真实授权行情、独立审计身份、盲测隔离或正式 G7-A/G-A 结论。

## 2026-12-14 — M05→M09→M08→M10→M15 合成贯通（本地开发）
- 新增 `tests/unit/test_synthetic_research_loop.py`（3 项）：同一 SQLite 内 M05 冻结快照 → M09 回放运行时（含一笔合成成交）→ M08 协调器用运行时完成摘要派生 G7-A → M10 晋升 → M15 档案导出并校验摘要。反例覆盖回放未完成与调用方自带摘要两种绕过。
- 验证：全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full8 -p no:cacheprovider`）→ 563 passed / exit 0 / 39.11s；ruff 通过。OpenSpec `m15-synthetic-research-handoff` 任务 4.1 与 spec 场景已登记，strict 校验通过。
- 边界：这是合成接线证据，不写研究资格、不接真实行情或独立审计，也不代表 M15-V。

## 2026-12-14 — M02 全局运行模式权威（本地开发）
- 实现 `poc/security/control.py`：单行表 `safety_operation_mode`（mode/scope/revision/updated_at）、`operation_mode()`、`set_operation_mode(mode, *, actor, reason, human_confirmed, scope="global", now=None)`；初始化补默认全自主研发；切换须显式人工确认，真实变更追加 `MODE_CHANGE` 审计，重复提交幂等；`_chain_valid` 尾部校验跳过非状态操作，停止/恢复证据语义不变。`poc/security/application.py` 新增 `switch_global_mode`，仅 `Action.CHANGE_GLOBAL_MODE`（人工管理员）。
- 测试：`tests/unit/test_m02_operation_mode.py` 6 项（默认值、人工确认、权限拒绝、审计与链校验、幂等、重开持久化与篡改检测）。
- 验证：全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full9 -p no:cacheprovider`）→ 569 passed / exit 0 / 45.45s；ruff 通过；新变更 `m02-global-operation-mode` strict 校验通过。
- 边界：仅模式权威与审计；效果级拦截（真实订单/付费采购/L3 升级按模式加审批）与运行中任务检查点迁移属任务 2.1，待受保护身份与部署就绪；M04 任务 9.2 仍开放。

## 2026-12-14 — M02 预算预警与低优先级限制（本地开发）
- `poc/budget/ledger.py` 增加 `usage_of()`/`usage()` 与 75%/90%/100% 三档状态（OK/WARNING/RESTRICTED/EXHAUSTED），按已确认支出加未结算预留计算；受限层级拒绝低优先级新预留（`reserve(..., low_priority=True)`），高优先级不受影响；零额度层级报告耗尽。
- 测试 `tests/unit/test_budget_usage_states.py` 6 项；全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full11 -p no:cacheprovider`）→ 575 passed / exit 0 / 36.46s（首轮 `test_m02_fixture_control_process.py` 在全量负载下偶发失败一次，单独与二次全量均通过，判为既有进程时序抖动）。
- 边界：仅账本级阈值与预留门禁，未接通知渠道、未接任务停止（BUD-012 预算耗尽安全状态保存待独立控制接线）。

## 2026-12-14 — M02 预算耗尽熔断与恢复（本地开发）
- `poc/budget/ledger.py` 增加 `aqs_budget_circuits` 表：结算使任一级达到上限时写入熔断行，熔断期间 `reserve()` 拒绝全部新预留（含低优先级）；`configure()` 把上限提高到当前已用额度之上时关闭熔断，相等仍保持熔断；新增 `circuit(tier, scope_key)` 查询。
- 测试 `tests/unit/test_budget_circuit.py` 5 项（开熔断、阻断、补额恢复、部分结算不开熔断、重开数据库仍有效）；全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full12`）→ 580 passed / exit 0 / 41.55s；MySQL 预算集成 3 passed / 102.22s。
- 边界：熔断仅作用于付费预留账本；自动停止相关任务、通知渠道及 BUD-012 的全局安全状态快照待独立控制接线。

## 2026-12-14 — M02 研发成本归因（本地开发）
- `poc/budget/ledger.py` 增加 `attribution(tier, *, since, until)`：按层级与范围键汇总窗口内已确认费用（仅 SETTLE 行），排除未结算预留与 UNKNOWN 费用；校验层级与窗口。
- 测试 `tests/unit/test_budget_attribution.py` 3 项；全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full13`）→ 583 passed / exit 0 / 48.86s；MySQL 预算集成回归 3 passed / 100.78s。
- 边界：仅聚合账本事实，效率评价（BUD-010）需要真实研究指标，未实现。

## 2026-12-14 — M02 审批模式付费调用拦截（本地开发）
- `poc/security/paid_call.py` 新增 `PaidResearchGate`：读取持久化全局运行模式，审批模式下要求已批准、未过期且额度覆盖的绑定批准，之后才调用 `BudgetLedger.reserve` 完成原子预留；全自主/人工指导模式直接按预算限额预留。拒绝原因：无批准、非 APPROVED、已执行、超额度、已过期；预算不足仍由账本拒绝。
- 测试 `tests/unit/test_m02_paid_call_mode.py` 6 项；全量 `pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full14`）→ 589 passed / exit 0 / 49.71s；ruff 通过。
- 边界：只覆盖付费调用预留这一效果；真实订单、L3 升级与运行中任务检查点迁移仍需受保护身份与 M04 任务权威（`m02-global-operation-mode` 2.1、M04 9.2）。

## 2026-12-14 — M05 本地日线数据接入（本地开发）
- `poc/data/local_daily.py`：`read_daily_csv`/`freeze_local_daily` 把用户提供的本地日线 CSV 冻结为 `FrozenOHLCV` PIT 快照；日线在自身交易日 15:00（Asia/Shanghai）收盘后才可用，价格须在最小变动价位上，OHLC/代码/成交量非法整份拒绝。
- 测试 `tests/unit/test_m05_local_daily_ingestion.py` 5 项：合成 CSV 的冻结/可见性/价位/字段校验，以及对 `D:\操盘\_bt\data\600000.csv` 的真实文件端到端冒烟（1,199 根，文件缺失时 skip）。
- 边界：数据来源、许可、正式交易日历与 DATA-01–09 验收仍属 B05；本项只证明本地 CSV → PIT 快照的机制。

## 2026-12-14 — M07 本地日线驱动固定收盘夹具（本地开发）
- `poc/backtest/local_daily_close.py`：`build_close_version` 把本地日线导出转成逐日 PIT 快照（`SYNTH-<代码>`，收盘后可用的 `CloseRevision`），`run_local_close_backtest` 复用既有 `accounts_at_next_close` 记账，成交只发生在下一收盘。
- 测试 `tests/unit/test_m07_local_daily_backtest.py` 5 项：分币刻度、逐日成交与费用/权益手算、区间过滤与最少两日校验、`600000.csv` 2025 上半年真实区间冒烟（约 120 个决策点）。
- 边界：单标的手算夹具，不是双引擎，不替代 AT04/BT-003～014；数据授权仍属 B05。

## 2026-12-14 — M06 本地日线登记实验（本地开发）
- `poc/research/local_daily_experiment.py`：`run_registered_local_experiment` 把本地日线区间冻结为 M06 协议输入，登记协议/尝试，运行 M07 固定收盘夹具，完成结果以证据摘要写回同一 SQLite 登记库。
- 幂等性：登记时间取最后一个冻结收盘，重复相同请求返回同一协议/尝试/证据；参数或区间不同而复用同一标识则 `RegistrationConflict`。
- 证据：`tests/unit/test_m06_local_daily_experiment.py` 4 项（含真实 CSV 2025 年一季度区间冒烟）。
- 边界：合成夹具实验，不替代 AT04/AT05 的正式双引擎、OOS 划分与八维评价；数据授权仍属 B05。

## 2026-12-14 — M06 登记证据接入 M10 准入（本地开发）

- 新增 `poc/research/registered_experiment_evidence.py`：`experiment_artifact(register, *, protocol_id, attempt_id)` 只返回已完成、仍有证据载荷的尝试摘要（未完成 → "attempt has not finished"，失败/取消 → "failed or cancelled attempt cannot back a gate"，缺证据 → "completed attempt has no evidence payload"，未登记 → "attempt is not registered under the protocol"）；`gate_evidence_from_attempt(...)` 构造 PASS 门证据并拒绝早于完成时点的观察窗口。
- 测试 `tests/unit/test_m06_m10_registered_evidence.py` 5 项：本地日线登记实验的完成摘要作为 G5 工件并参与 `prerequisite_digest`/`check_research_evidence`，替换为伪造工件时独立 R 覆盖校验失败；未完成、失败、未登记、早于完成的引用均被拒。
- 命令与结果：`pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full17 -p no:cacheprovider` → 608 passed in 48.78s（p311）；ruff format/check 通过；`openspec validate m06-synthetic-experiment-register --strict` → valid。
- 边界：仍为合成夹具证据，不构成真实研究资格；AT02、RES-004/009/010/012 等正式验收保持开放。

## 2026-12-14 — 本地日线驱动 M09 回放（本地开发）

- 新增 `poc/replay/local_daily_replay.py`：`run_local_replay(csv_path, *, database, run_id, account_id, initial_cash="1000000", threshold_ticks=700, start=None, end=None) -> str`——按 `build_close_version` 构建逐日收盘快照并写入快照库，`SyntheticReplayRuntime` 逐日 `advance_tick`，收盘价（以分计）不低于阈值时在当日撮合一笔买入，最后返回 `completion_digest`；不足两个交易日抛 `LocalReplayRejected`。
- 测试 `tests/unit/test_m09_local_daily_replay.py` 7 项：完成摘要可复现、跨库一致、阈值改变账本与摘要、窗口校验、未完成运行拒绝、本地回放摘要可作 G7-A 工件。
- 命令与结果：`pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full18 -p no:cacheprovider` → 615 passed in 72.12s（p311）；ruff 通过；`openspec validate m09-synthetic-replay-clock --strict` → valid。
- 边界：合成撮合与固定账本，不构成真实成交或正式资格判定。

## 2026-12-14 — 本地日线全链路贯通（本地开发）
- 新增 `tests/unit/test_local_data_research_loop.py`（3 项）：`D:\操盘\_bt\data` 导出的日线 CSV → M05 `freeze_local_daily`/`FrozenOHLCVStore` → M06 `run_registered_local_experiment` → M07 `run_local_close_backtest`（证据摘要可复现）→ M09 `run_local_replay`（完成摘要作 G7-A）→ M08 `SyntheticAuditCoordinator`（绑定运行时）→ M10 晋升 → M15 档案导出。
- 反例：单日窗口在 M06/M09 均在任何证据产生前拒绝；登记证据与独立 M07 复跑摘要逐字节一致。
- 测试：`pytest tests/unit`（p311，`--basetemp %TEMP%\aqs-pytest-full17 -p no:cacheprovider`）618 passed / 93.80s；ruff check/format 通过。
- 边界：合成固定夹具 + 本地 CSV，不构成研究资格、真实成交或 M15-V；未推送。

## 2026-12-14 — A股日线交易约束切片（M07-02 本地机制）
- 新增 `poc/backtest/local_daily_constraints.py`：`limit_band`/`limit_prices`（主板10%、创业板/科创板20%、北交所30%、ST 5%，按分 `ROUND_HALF_UP`）、`classify_day`/`classify_local_daily`（停牌/涨停/跌停/正常与可买可卖判断，首日无前收盘不限）、`TPlusOneInventory`（当日买入次日才可卖，FIFO 扣减）、`ConstraintRejected`。
- 测试 `tests/unit/test_m07_local_daily_constraints.py` 6 项（含真实 `D:\操盘\_bt\data\600000.csv` 1199 个交易日全部分类，均为正常）；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full18 -p no:cacheprovider` → 624 passed / 57.16s（p311）；ruff check/format 通过；`openspec validate m07-synthetic-pit-accounting --strict` → valid。
- 边界：仅约束分类与 T+1 库存库，尚未接入撮合/回测循环；历史制度变更、ST 标记、新股无涨跌幅期与期货保证金/换月仍属 M07-02/AT04 正式验收。

## 2026-12-14 — 本地回放接入 A 股买入约束（M09 本地机制）
- `poc/replay/local_daily_replay.py`：`run_local_replay` 增加 `enforce_constraints: bool = True`，逐日按前一收盘计算状态，涨停或停牌日不提交买入；停牌日另有撮合器零成交量拒绝兜底。正常日与既有测试行为不变。
- 测试 `tests/unit/test_m09_local_daily_replay.py` 新增 2 项（涨停日不成交且账本与无信号一致；停牌日各路径均不成交）；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full19 -p no:cacheprovider` → 626 passed / 134.58s（p311）；ruff 通过；OpenSpec `m09-synthetic-replay-clock` 任务 7.3 + 新 Requirement。
- 边界：M07 固定收盘夹具未接入约束；T+1 在单向买入回放中无效果；正式 M09-V 仍未通过。

## 2026-12-14 — 固定收盘夹具接入 A 股交易约束（M07 本地机制）
- `poc/backtest/synthetic_close_accounting.py`：`accounts_at_next_close` 增加可选 `eligibility: Sequence[tuple[bool, bool]] | None`（每步可买/可卖），被阻止的成交目标不执行并保留待成交；`units += traded` 取代直接赋值，无约束时等价原行为。
- `poc/backtest/local_daily_close.py`：`run_local_close_backtest` 按 `classify_local_daily` 传入每日可买/可卖，涨停/停牌不买、跌停/停牌不卖。
- 测试 `tests/unit/test_m07_local_daily_backtest.py` 新增 2 项（涨停跳过买入次日成交；跌停跳过卖出次日成交）；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full20 -p no:cacheprovider` → 628 passed / 98.52s（p311）；ruff 通过；OpenSpec `m07-synthetic-pit-accounting` 任务 3.7 + 新 Requirement。
- 边界：仍为合成固定夹具，真实制度与期货规则、M07-02/AT04 正式验收保持开放。

## 2026-12-14 — 档案按持久记录重放校验（M15 交付边界 / M10 档案）
- `poc/assets/synthetic_dossier.py`：新增 `SyntheticDossierExporter.verify_replay(dossier, *, expected_asset_id)`，先 `verify`，再按 `dossier.created_at` 从资产与评审账本重新导出并逐字节比对。
- `poc/assets/synthetic_research_delivery.py`：`deliver` 改用 `verify_replay`。
- 测试 `tests/unit/test_m10_synthetic_dossier.py` 新增 2 项（重算摘要伪造档案被拒、失效后陈旧档案被拒）；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full21 -p no:cacheprovider` → 630 passed / 89.05s（p311）；ruff 通过；OpenSpec `m15-synthetic-research-handoff` 任务 4.3 + 新 Requirement。
- 边界：仍为合成档案校验，正式授权披露、受保护身份与资格保持关闭。

## 2026-12-14 — 本地日线 walk-forward 样本外评估（M07）
- 新增 `poc/backtest/local_daily_walk_forward.py`：`run_walk_forward(csv_path, *, store_path, config, train_days, test_days, thresholds)` 按滚动窗口用训练窗口选择最优阈值、随后测试窗口原样评分；测试窗口不重叠；`walk_forward_evidence`/`walk_forward_digest` 提供确定性证据。
- 测试 `tests/unit/test_m07_local_walk_forward.py` 3 项；受影响 `test_m07_local_daily_backtest.py` + walk-forward 共 10 passed；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full22 -p no:cacheprovider` → 633 passed / 96.55s（p311）；ruff 通过；OpenSpec `m07-synthetic-pit-accounting` 任务 3.8 + 新 Requirement。
- 边界：合成固定夹具与合成阈值网格的机制切片，非正式 G4 门禁、无八维评价与真实制度/成本模型。

## 2026-12-14 — 本地回放双向成交与 T+1/卖出约束（M09 本地机制）
- `poc/replay/local_daily_replay.py`：`run_local_replay` 在收盘价低于阈值且持有多头持仓时提交卖出；卖出前经 `TPlusOneInventory.sellable(day)` 检查（T+1 硬规则，关闭约束开关时仍生效）；启用约束时跌停/停牌日不卖出并在后续可卖日重试，卖出后持仓归零。
- 测试 `tests/unit/test_m09_local_daily_replay.py` 新增 2 项（阈值上下往返买入卖出并实现正盈亏、跌停日延迟卖出受约束 9.40 vs 不受约束 9.45）；受影响测试 23 passed；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full23 -p no:cacheprovider` → 635 passed / 52.58s（p311）；ruff 通过；OpenSpec `m09-synthetic-replay-clock` 任务 7.4 + 新 Requirement。
- 边界：单一固定阈值策略的 1 手多空往返，日均单 tick；无止损/仓位管理，正式 M09-V 仍未通过。

## 2026-12-14 — walk-forward 证据接入本地全链路 G4 工件（M07 测试接线）
- `tests/unit/test_local_data_research_loop.py`：本地闭环增加 `run_walk_forward` 两折滚动评估，G4 工件绑定 `walk_forward_digest`，经 M10 评审与档案导出 PASS；测试 3 passed。
- 边界：测试级接线；正式 G4 门禁与八维评价仍未验。

## 2026-12-14 — 讨论结论登记为任务日志任务（M04 本地切片）
- `poc/scheduler/discussion.py`：`SyntheticDiscussion` 可注入 `SyntheticTaskJournal`；`conclude` 指定任务类别时，在讨论事务提交后按类别映射七级优先级（审计/风险/总指挥/机会/研发）并以 `discussion:<session>` 幂等键创建就绪任务，返回 `journal_state`。
- 测试 `tests/unit/test_m04_task_discussion.py` 新增 1 项（10 项通过，含优先级与就绪状态）；受讨论结论与任务日志同文件下的事务顺序约束。全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full27 -p no:cacheprovider` → 636 passed / 85.43s（p311）；ruff 通过；OpenSpec `m04-task-state-machine` 任务 8.1 保留开放并记录本地切片。
- 边界：仍为合成机制；正式 G-B 接线（定向分发、模型费用记账、人工干预与循环检测）未验。

## 2026-12-14 — 固定收盘夹具接入 T+1 库存（M07 本地切片）
- `poc/backtest/synthetic_close_accounting.py`：`accounts_at_next_close` 在传入 `eligibility`（启用交易约束）时维护 `TPlusOneInventory`，按上海时区交易日记账；同日买入的持仓当日卖出被截断为 0，未卖出单位保留并可在后续交易日重试；未传 `eligibility` 时路径不变。
- 测试 `tests/unit/test_m07_synthetic_close_accounting.py` 新增 1 项（同日多事件下约束模式第 4 步卖出被 T+1 阻止、次日卖出，无约束模式当日卖出）；受影响 28 passed；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full28 -p no:cacheprovider` → 637 passed / 103.05s（p311）；ruff 通过；OpenSpec `m07-synthetic-pit-accounting` 任务 3.10 + 新 Requirement。
- 边界：本地日线适配器每日一个决策点，T+1 主要作为夹具不变量防线；正式 M07-02/AT04 仍未通过。

## 2026-12-14 — 合成订单意图的审批模式效果级门禁（M02/M04 本地切片）
- 新增 `poc/replay/simulated_order_gate.py`：`ApprovalGatedSimulatedOrderJournal` 包装合成订单日志；审批模式要求已批准、未执行、未过期且 target/content 精确绑定该订单意图的 `ApprovalBinding`，否则在写入前抛出 `SimulatedOrderRejected`；全自主与人工指导模式直接记录；紧急停止经底层控制仍立即拒绝。
- 测试 `tests/unit/test_m02_order_mode_gate.py` 5 项；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full29 -p no:cacheprovider` → 642 passed / 94.57s（p311）；ruff 通过；OpenSpec `m02-global-operation-mode` 2.1 记录本地切片并新增 Requirement，`m04-task-state-machine` 9.2 记录门禁切片；strict 校验通过。
- 边界：合成订单本地机制，真实订单、L3 升级拦截与运行中任务检查点迁移仍未验，不替代 M02-V/M04 9.2。

## 2026-12-14 — 运行中任务在安全检查点迁移全局模式（M04/M02 本地切片）
- `poc/scheduler/task_state.py`：`Task` 新增 `mode_revision`；`write_checkpoint` 可选接收 `mode_revision` 并校验非负整数，旧快照按 0 兼容。`poc/scheduler/task_journal.py` 的 `Command` 透传 `mode_revision`。
- 新增 `poc/scheduler/mode_migration.py`：`ModeCheckpointGate.checkpoint` 在全局安全控制处于运行状态时以当前全局模式修订号提交任务检查点，紧急停止立即以 `OperationBlocked` 阻断，不打断步骤内执行。
- 测试 `tests/unit/test_m04_mode_checkpoint.py` 3 项；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full30 -p no:cacheprovider` → 645 passed / 51.16s（p311）；ruff 通过；OpenSpec `m04-task-state-machine` 新增 Requirement，9.2 与 `m02-global-operation-mode` 2.1 记录本地切片。
- 边界：本地机制；受保护身份、真实订单、L3 升级拦截与正式 AUT-013 接线仍待就绪，不勾选 9.2。

## 2026-12-14 — 本地日线回放回撤自动暂停（M09/M07 本地切片）
- `poc/replay/local_daily_replay.py`：`run_local_replay` 新增可选 `max_drawdown_pct`（正 Decimal 比例）；每日以收盘价估值、跟踪权益峰值，回撤达到阈值后暂停提交后续订单并保留持仓，`None` 保持原行为，零/负/非法阈值以 `LocalReplayRejected` 拒绝。
- 测试 `tests/unit/test_m09_local_daily_replay.py` 新增 2 项（回撤后暂停且与无阈值路径产生不同账本、非正阈值拒绝），共 13 项；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full31 -p no:cacheprovider` → 647 passed / 78.30s（p311）；ruff 通过；OpenSpec `m09-synthetic-replay-clock` 任务 7.5 + 新 Requirement。
- 边界：本地合成回放机制，不替代 M09/AT06 的正式风控、实时行情与独立风险权威验收。

## 2026-12-14 — PRD 196 项需求—OpenSpec—代码—证据逐项对账（MASTER_TODO 行19）
- 新增 `docs/PRD-REQUIREMENT-EVIDENCE-AUDIT.md`：覆盖 `docs/PRD.md` 全部 196 个编号（与 PRD 编号集合一致），逐项给出状态、OpenSpec 变更、代码/测试证据与缺口；统计：已验证（本地合成）25、部分（本地合成）99、未实现 54、阻塞（外部依赖）2（SIM-001、NFR-015，B05）、待决策 16（TBD-001–016）。
- 同步 `docs/PRD-REQUIREMENT-TRACE-INDEX.md` 196 行核查状态，修正原索引 BUD-012 重复与 BUD-008 缺失；`MASTER_TODO.md` 行19 勾选；`BLOCKERS.md` B10 补充：远端仓库已删除、15 个 S1-01 证据文件已提交本地 develop `eabd809`，B10 保持 OPEN（剩余为 21 条已勾选任务的忽略产物工件边界）。
- 新增 `tests/unit/test_prd_evidence_audit.py` 4 项：对账覆盖 PRD 全部编号且状态合法；非未实现/非待决策/非阻塞行引用路径存在；TBD 均为待决策；追踪索引状态与对账一致。`pytest tests/unit/test_prd_evidence_audit.py -q --basetemp %TEMP%\aqs-pytest-audit -p no:cacheprovider` → 4 passed（0.13s，p311）。
- 全量回归：`pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full32 -p no:cacheprovider` → 651 passed / 53.07s（p311）；`.tools/uv/bin/uvx.exe ruff check` 与 `ruff format --check` 通过（修正 `re.M`→`re.MULTILINE` 与格式后重跑该测试 4 passed / 0.09s）。
- 边界：对账仅表示本地代码/测试证据现状，不代表正式验收（G-A/G-B/M17-V）通过；未逐条重读父目录全部原始模块正文，状态依据现有代码、测试与 OpenSpec 盘点判定。
## 2026-12-14 — 凭证/全历史、配置与供应链安全扫描（MASTER_TODO 行20）
- 新增 `scripts/validate_security_scan.py`、`tests/unit/test_security_scan_rules.py`（3 项）与报告 `docs/SECURITY-SCAN-REPORT.md`；更新 `MASTER_TODO.md` 行20、`BLOCKERS.md` B03/B09 说明。
- 凭证/全历史：离线扫描 544 个跟踪文件与 234 个提交全部新增行（11 类模式）→ `PASS tracked=544 history_commits=234 patterns=11 placeholder_allow=3 rotated_history_allow=1 warnings=7`（退出 0）。当前树无凭证字面量；唯一历史字面量为本地归档分支 `archive/local-master` 的 `d775b34` 中 `docs/poc-reports/S1-01-evidence/mysql-connectivity-check.py`，按 M00/B03 已轮换且不在 develop HEAD，不改写历史。
- 配置：compose 镜像 digest 固定、凭证经 `_FILE`/secrets 文件注入、端口仅回环、资源与日志限制齐备；各 Dockerfile 基础镜像 digest 固定或 scratch，RPM 以 sha256 checksum 下载；工作流 `contents: read`；残余警告 7 处（GitHub Actions 按 tag 固定而非 SHA）。
- 供应链：`.tools/openspec` 固定 CLI 2.4.0 + `tar` override 8.1.8，`npm audit --json --prefix .tools\openspec` 0 漏洞（high 0）；`frontend` `npm audit --json --prefix frontend` 0 漏洞；`uv lock --check` 退出 0（Resolved 6 packages）。B09 维持 RESOLVED（本地工具树范围）；B02 正式 SBOM/CVE/许可审查仍 OPEN（M16 1.3e/2.1 开放）。
- 验证：`pytest tests/unit/test_security_scan_rules.py -q --basetemp %TEMP%\aqs-pytest-secscan -p no:cacheprovider` → 3 passed / 10.54s；全量 `pytest tests/unit -q --basetemp %TEMP%\aqs-pytest-full33 -p no:cacheprovider` → 654 passed / 66.93s（p311）；`.tools/uv/bin/uvx.exe ruff check` 与 `ruff format --check` 通过（新脚本与测试）。
- 边界：静态扫描与配置核查，不等于 B02/M16 正式供应链验收；不审计宿主/Docker daemon 及 `.secrets/` 内容。
