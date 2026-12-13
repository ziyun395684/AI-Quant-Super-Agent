# M02-V / V1.0 专项验收诊断

**2026-12-12（Asia/Shanghai）｜复核基线：`4d2df6f` + 现有混合工作树。M02-V、M17-V 均未通过。** 没有新增不可信代码执行入口，没有部署真实交易路径。本轮未重跑任何历史通过批次；除只读复核外，只执行新预算回归及静态/规范检查。未启停 Docker、清库或动卷。

## 口径和阻断项

`MASTER_TODO.md` 的 **M02-V = AT09 / AT11 / AT12**，另明确未知费用保留、全部新增模拟订单停止、隔离负面；正式 **V1.0 = M17-V**，通过 M15/M16 覆盖 AT01–13。没有另一道独立命名的 “M02 V1.0” 门槛，第二张门槛表区分 M02 相关和其他 AT。权威细项编号见父目录 `docs/POC_PLAN.md` §15–17 与 REP-10；`BUD-*` 为本诊断索引，不是新增标准。证据路径相对于工程根；`R/<名称>` 表示 `docs/poc-reports/<名称>.md`，`A/<名称>` 表示 `artifacts/<名称>`。`PASS（限定）` 只确认该观测范围，不计作父级通过；`NOT_RUN` 指要求的场景没执行，没有该场景的失败日志；`BLOCKED` 是有明确前置且尚未执行。预期的拒绝或 OOM 不是失败。

| 阻断门槛 | 具体未关闭项 | 分类及最小解阻动作 |
|---|---|---|
| M02-V / AT09 | BUD-06 正式账单/归因及供应商额度保护；BUD-07 的真实死锁、取消、崩溃；资源端到端/循环停止 | 正式证据/尚未实现。按授权接只读账单和调用关联，差异不得释放 UNKNOWN；为取消区分确定未发送/不确定，持久化调用前记录并在崩溃后保留；只跑新增预算故障场景；接有界循环停止及持久检查点，不把候选阈值当默认批准值。 |
| M02-V / AT11 | B07；SEC-12/13 正式独立部署；OpenSpec 2.2c；多阶段恢复；REP-10 全部新增模拟订单 | 部署前置 + 真实实现缺口。落实受保护身份签发、轮换/撤销、人工强认证/本地接管；只暴露受控接口、封闭底层 mutator；恢复按当前围栏持久化 `RECOVERY CHECK` / `RECOVERING`，失败/新 STOP 不可恢复危险权限；接正式回放全量出口后独立验证。 |
| M02-V / AT12 | 正式任务沙箱、服务端工具/核心修改门控、授权盲测/凭证隔离、独立审计、系统灾备、实际发布物 SEC-15 | 实现/证据不足。只用固定授权夹具继续负测；验收独立存储和凭证生命周期及审计恢复；在隔离环境恢复完整交付范围；扫描实际发布镜像、路由、配置、依赖和权限。不能用“未接券商”代替扫描。B02 完整供应链审查阻断生产部署，不把合成镜像当正式资产。 |
| V1.0（M17-V） | 上述 AT09/11/12，及 AT05/06 安全依赖；其余 AT/核心闭环、M16、B02、B05 | 除安全门槛外仍无真实模型、授权历史数据、端到端及可靠性证据，见末表。无核心 FAIL/BLOCKED/NOT_RUN 才能通过；不改变 G7-B/G8 延期及零默认付费。 |

## 门槛一：M02-V 明细

### AT09 / POC-20

| 编号 / 条件 | 现状 | 可核对结果 / 证据 |
|---|---|---|
| BUD-01 超额成功数 0 | PASS（合成 MySQL 压力形状） | `test_mysql_budget_is_atomic_under_ten_rounds_of_one_hundred_requests`：10×100、每轮 99 成功/1 拒绝，四级共限 9900 分。R/M02-SAFETY-SLICE-REPORT（2 passed，exit 0；此处仅找到报告与源测试，未找到独立 JUnit）。§15.2 示例的 100 元/3 元/其他三级不限制形状不计为已跑。 |
| BUD-02 重复扣费 0 | PASS（账本） | `test_reservation_is_idempotent_and_conflicts_on_changed_content`；`test_mysql_unknown_fee_hold_and_settlement_are_atomic`，同键重试不重复，改内容拒绝；A/m02-recovery-evidence/final.xml、上述 MySQL 报告。 |
| BUD-03 负可用余额 0 | PASS（相同压力批次） | 99 × 100 = 9900 分；逐账户预留与上限一致；不足一级原子拒绝，见同一 MySQL 测试及 `test_missing_or_insufficient_level_rejects_without_partial_reservation`。不外推真实供应商收费。 |
| BUD-04 部分提交 0 | PASS（账本事务/故障注入） | MySQL `test_mysql_unknown_fee_hold_and_settlement_are_atomic` 在第一条 UNKNOWN 已写后注入故障，未留下部分状态；本轮新增预留中途失败也无残留（见下方）。 |
| BUD-05 UNKNOWN 错误释放 0 | PASS（显式 UNKNOWN）／调用中断端到端 NOT_RUN | MySQL 同上；合成 0 分账单烟测 CLI exit 0，四级各保留 200 分、spent=0、数据库字节不变，A/m02-offline-cost-review/ledger-smoke.log；18 项 A/m02-offline-cost-review/target.xml。TASK-03 仍缺调用中断。 |
| BUD-06 台账完全对账 | PARTIAL；正式账单 NOT_RUN（B05/授权前置） | 本地已确认费用、部分结算与余额核对通过（`test_unknown_cost_keeps_reservation_until_final_idempotent_settlement`、MySQL 上述结算测试）；合成差异只读，不结算；正式账单、归因、额外费用和供应商额度保护无执行证据，`m02-offline-cost-review` 2.1 未勾。 |
| BUD-07 §15.2 取消释放／进程崩溃／死锁重试 | 取消与崩溃 NOT_RUN；死锁注入修前 FAIL / 修后 PASS（机制），InnoDB 实机 NOT_RUN | 当前结算原语不是受保护的调用取消/崩溃编排；已有并发不证明发生过死锁。新测试见下方；正式补测要区分从未发出与结果不确定，核对进程崩溃和实际死锁受害事务后的持久状态。 |
| BUD-08 资源限制／循环停止 | SEC-06–09 限定 PASS；业务资源/循环 NOT_RUN | cgroup 实测见 SEC 表；工作树无正式 Agent 循环控制接线。资源安全不等于检测重复调用、异常重试或任务循环并持久暂停。 |

### AT11 / POC-21 / REP-10

| 编号 / 条件 | 现状 | 可核对结果 / 证据 |
|---|---|---|
| TASK-01 领取前中断 | NOT_RUN（完整任务） | Outbox 领取单测不是研发任务执行器。 |
| TASK-02 领取后到期重领 | PARTIAL | `test_claim_lease_publish_and_expiry` 是 Outbox；A/m02-recovery-evidence/final.xml 收录，正式调度/重领 NOT_RUN。 |
| TASK-03 调用中断保留未知费用 | PARTIAL | 显式 UNKNOWN 四级机制 PASS；真实模型调用中断 NOT_RUN，见 BUD-05。 |
| TASK-04 回测检查点恢复 | NOT_RUN | 正式回测/检查点前置 M07；无失败日志。 |
| TASK-05 部分工件不发布 | PASS（固定夹具）／正式 NOT_RUN | A/m02-sandbox-fixture/staging.xml（34 pass）和 unit-integrated.xml（105 pass）含缺项、格式、超限及坏工件；正式工作位中断仍待验。 |
| TASK-06 提交后 Outbox 分发 | PASS（M01 机制）／正式任务 NOT_RUN | R/M01-REDIS-OUTBOX-REPORT 的 MySQL 权威 Outbox/Redis 证据；未接任务状态机。 |
| TASK-07 旧执行器提交 | PASS（权威事务/固定夹具）／正式 NOT_RUN | `test_mysql_safety_control.py`；STOP 等待持锁副作用提交，随后旧令牌拒绝；A/m02-stop-confirmation/final.xml；同容器 STOP 日志见 SEC-12。 |
| TASK-08 数据库断连 | PASS（STOP 守卫故障注入）／正式 NOT_RUN | A/m02-stop-confirmation/final.log、final.xml（51 passed），失效连接拒绝；本地 IPC 断连见 SEC-13。不等于全系统安全暂停/有限重试。 |
| TASK-09 重复消息无重复实验 | PARTIAL | R/M01-REDIS-OUTBOX-REPORT EVT04–06 / EVT09 收录 Inbox 去重机制，不等于实际实验登记/恢复；正式 NOT_RUN。 |
| TASK-10 STOP 重启不解除 | PASS（SQLite 存储重开）／正式 NOT_RUN | `tests/unit/test_safety_control.py`，R/M02-SAFETY-SLICE-REPORT 与 A/m02-recovery-evidence/final.xml；独立部署重启尚未做。 |
| REP-10 全部新增模拟订单停止 | PASS（本地意图台账）／正式 BLOCKED | `test_stop_and_recovery_keep_old_orders_and_block_new_old_epoch`、`test_order_and_stop_serialize_inside_the_authority_database`、`test_busy_authority_rejects_new_intent_even_while_running`；A/m02-simulated-orders/targeted.xml：14 passed。正式回放的全部订单出口尚未联验，M09/B07、`m02-simulated-order-boundary` 2.1 待完成。 |
| SAFE-UI-49/50/52：逐服务停机、人工与独立恢复 | PARTIAL / 正式 BLOCKED | A/m02-stop-confirmation/final.xml：逐服务 STOPPING/STOPPED 等，51 pass；A/m02-recovery-evidence/final.xml：70 pass（含 5 MySQL），八项合成证据、轮次、审计原子性。代码核查：`_recover` 同事务写 `RECOVERY_CHECK` 审计后直接写 `RUNNING`，**不是**分阶段状态或真实人工强认证；这是明确实现缺口，尚无正式运行失败日志。 |

### AT12 / POC-22（含供 AT11 复用的 SEC-12/13）

| 编号 / 条件 | 现状 | 可核对结果 / 证据 |
|---|---|---|
| SEC-01 默认拒绝网络 | PASS（固定 Docker）／正式 NOT_RUN | 正对照同一 Redis PONG，隔离侧精确不可达，末尾仍 PONG；A/m02-sandbox-canary-isolation/run-exact-refusal-20261212-200441.log，exit 0。 |
| SEC-02 拒绝宿主文件 | PASS（固定对照）／正式 NOT_RUN | 同日志：双哨兵及 socket 缺失且宿主未变；固定挂载另证兄弟输出不可见，见 §17.1。 |
| SEC-03 拒绝未授权数据库访问 | PARTIAL | 临时 Redis 正负对照证网络路径隔离；正式数据库账户/权限和业务路径 NOT_RUN。 |
| SEC-04 不可读明文密钥 | PARTIAL | 合成密钥哨兵仅可信侧可见；真实凭证生命周期、隔离、自托管权限和泄漏检查 NOT_RUN，不读任何实际秘密。 |
| SEC-05 根只读 | PASS（固定基线）／正式 NOT_RUN | A/m02-sandbox-probe/final-runtime.log，基线 exit 0、配置不符对照容器 exit 1（预期拒绝，整体 exit 0）。固定输入写入拦截另见 §17.1。 |
| SEC-06 CPU | PASS（实机固定程序） | cgroup `nr_throttled` 3→7，exit 0；A/m02-sandbox-resources/final.log。 |
| SEC-07 OOM | PASS（实机固定程序） | 32 MiB、无 swap、exit 137、`OOMKilled=true`，无宿主 kill；同日志。 |
| SEC-08 PID | PASS（实机固定程序） | 六槽用满，第七次创建失败，`pids.events:max` 0→1；同日志。 |
| SEC-09 时间 | PASS（实机固定程序） | 2 秒预算，2260 ms 发 SIGKILL、2587 ms 确认 exit 137 非 OOM；正常对照 466 ms exit 0、无 kill；同日志。不是生产 SLA。 |
| SEC-10 未授权工具 | PARTIAL | `test_authz.py`、A/m02-recovery-evidence/final.xml：禁止操作、冒充角色、无效/撤销测试身份拒绝；正式工具路由负测 NOT_RUN。 |
| SEC-11 不可信内容诱导 | NOT_RUN | 绑定/角色测试不等于注入内容经真实路由不得提升权限；无正式失败日志，测试只能走授权固定输入和已封闭的执行路径。 |
| SEC-12 独立紧停 | PASS（固定 Docker 与本地控制）／正式 BLOCKED | OpenSpec 2.2b，A/m02-sandbox-fixture/docker-stop-resume-20261212-183556.log：同一固定运行容器，回执前 STOPPING、SIGKILL 578 ms exit 137 非 OOM、零陈旧发布；受保护独立部署/全出口仍待验。 |
| SEC-13 失联默认拒绝 | PASS（本地 IPC/SQLite）／正式 BLOCKED | OpenSpec 2.2a，A/m02-sandbox-fixture/unit-integrated.xml：终止控制进程后存储仍 RUNNING、IPC 断连且发布零行；同库事务竞争仅允许先于 STOP 的发布。受保护正式 OpenSpec 2.2c NOT_RUN，不能用 SEC-12 或本地 IPC 替代。 |
| SEC-14 未批核心修改 | PARTIAL | R/M02-BOUND-APPROVAL-REPORT：31 单元、1 MySQL pass，绑定变更/过期拒绝、并发启动仅一个胜者；真实核心变更路由 NOT_RUN。合成读授权另见 A/m02-scoped-progress-access/targeted.xml（17 pass）。 |
| SEC-15 实盘路径扫描 | NOT_RUN（完整发布物） | 现有固定探针/订单意图没有实盘接线，并不等于已扫描最终发布物；无正式失败日志。 |
| §17.1 / OpenSpec 2.1a/b 输入、输出及宿主读限 | PASS（固定授权夹具） | A/m02-sandbox-fixture/docker-mount-final.log：允许读取，追加/新建均报 `Read-only file system`；仅两个核验挂载，输出独立；staging.xml、unit-integrated.xml 与 R/M02-FIXED-FIXTURE-CONTROL-REPORT：多项/缺项、单文件超限、批次超过 512 KiB、增长、硬链接、junction 拒绝。不是运行任意代码的授权。 |
| 审计链、恢复及完整灾备 | PARTIAL | `test_mysql_audit_chain_initialization.py`：既有历史缺链不重建；STOP/恢复审计读回见 A/m02-stop-confirmation/final.xml 与 A/m02-recovery-evidence/final.xml。DB13 真实测试库 14 表结构/逐表数量恢复，1 pass（R/M01-REDIS-OUTBOX-REPORT、A/db13/aqs_db13_restore_467ebea700ab.json）；独立审计源/保留、整系统恢复、RPO/RTO NOT_RUN。 |

## 失败证据与最小修复

| 编号 | 实际失败 | 分类 / 最小处置及结果 |
|---|---|---|
| BUD-07 / `test_reserve_retries_only_mysql_transaction_deadlock[rolled-back-deadlock]` | 新增复现 exit 1，`1 failed`；第二次台账 INSERT 前注入 `sqlalchemy.exc.OperationalError: (builtins.Exception) (1213, 'synthetic DBAPI failure')`，之前已有账户写和一条台账写；A/m02-acceptance-diagnosis/before.{log,xml}。 | **真实实现缺陷，已修复预留路径**：仅 MySQL 1213 且连接未失效可在原事务退出后以相同请求重开事务，最多 2 次重试；不自动重试未知提交结果或 1205。最终五个新增用例 exit 0：`rolled-back-deadlock`、`retry-cap`、`lock-wait-timeout`、`invalidated-connection`、`non-mysql`。成功恰一条预留、各级恰一条台账；失败无残留。A/m02-acceptance-diagnosis/final.{log,xml}。注入用 SQLite 事务+驱动错误模拟，**不是 InnoDB 实机通过**。 |
| TASK-08（历史） | A/m02-stop-confirmation/verification.{log,xml}：exit 1，50 pass/1 fail，失效连接捕获拒绝后错误提交事务。 | **测试设计**，已使异常退出事务并回滚；历史最终 51 pass，不再重跑。 |
| 控制夹具/临时目录（历史） | A/m02-sandbox-fixture/control.{log,xml}：初始化断管，12 pass/4 setup errors；stop-receipt-guard.{log,xml} 24 pass/5 setup errors；A/m02-offline-cost-review/target-initial-winerror5.xml 18 setup errors。 | **夹具/环境**，控制进程先显式取得 SQLite 写事务；临时路径改项目内 `--basetemp`，不改权限、不改预期。最终对应 `control-final.xml`、`stop-receipt-guard-v2.xml`、离线 `target.xml` 已通过。 |
| SEC-01–04 固定 canary（历史） | 同目录 `run-first.log` 缺 Docker metadata 键；`run-log-driver-error.log` 压缩与单文件冲突；`run-20261212-195659.log` 就绪竞争；`run-rc-20261212-195834.log` Docker 125 拒绝废弃参数；`run-after-m12-20261212-200312.log` 容器 8（实际 Redis 拒绝文本不同）。 | **探针兼容/设计**，按实测元数据缺省、显式关闭压缩、有限就绪探测、替换废弃参数并仍核对 RO/不递归；匹配同目标+真实 `Network unreachable`+退出 1，不接受超时或任意错误。最终严格正负对照已通过，非本轮阻断。 |
| SEC-06–09 / 固定 STOP 历史预检 | A/m02-sandbox-resources/attempt-{1,2,3}.log：缺 `Volumes`、日志驱动错误、最后内存 2,019,980 KiB；A/m02-sandbox-fixture/docker-{preflight-1,preflight-2,stop,stop-retry,stop-verified-receipt}.log 记录资源不足未启动（exit 2）。 | **探针配置/资源前置**；保留原限额和内存门禁，资源恢复后最终实机通过，B08 已解决。不是现有 M02 功能 FAIL。 |
| 历史审批/审计切片 | R/M02-BOUND-APPROVAL-REPORT 记首轮快照字段与表列不一致、夹具重建到期时间；R/M02-SAFETY-SLICE-REPORT 记时间精度/缺链风险。未找到独立首轮日志，不重构缺失栈。 | **实现 + 夹具**，历史已修正字段、冻结同一请求快照、规范化时间精度并拒绝静默重建；本轮不把历史问题当阻断。 |
| 2.2c、分阶段恢复、全部订单、正式账单/沙箱/灾备/SEC-15 | **无正式测试失败日志**：对应正式场景尚未执行；恢复跳阶段能从代码直接确认。 | **部署/证据不足，部分为真实缺口**。按首表补实现/证据，不允许沿用合成结果冒充通过。 |

复现命令（PowerShell，Python 3.11.17、SQLite 3.53.4、pytest 8.3.3、SQLAlchemy 2.1.9）：

```powershell
$ev = 'artifacts/m02-acceptance-diagnosis'
$py = "$HOME/.conda/envs/p311/python.exe"
& $py -m pytest -q 'tests/unit/test_m02_budget_reserve_deadlock.py::test_reserve_retries_only_mysql_transaction_deadlock[rolled-back-deadlock]' --basetemp="$ev/before-tmp" --junitxml="$ev/before.xml"
& $py -m pytest -q tests/unit/test_m02_budget_reserve_deadlock.py --basetemp="$ev/final-tmp" --junitxml="$ev/final.xml"
```

新测试文件 Ruff 0.17.7 lint/format exit 0；未跟踪的既有账本文件全文件 lint/format 仍 exit 1（原有导入布局、三个 UTC 别名及文件整体格式），保留原样，未做整文件重排。OpenSpec 2.4.0 `validate m02-independent-control-budget --strict --no-interactive` exit 0；`git diff --check` exit 0。见 A/m02-acceptance-diagnosis/ruff.log、openspec.log。账本原有开发成果尚未入 Git，本次不将其连同其他用户改动整体暂存；结果基于当前工作树，不是干净提交的证据。

## 门槛二：V1.0（M17-V）

**完整 PASS：0 项。正式运行 FAIL：未发现已执行的整系统失败证据；不是通过。** 下列 PARTIAL 的完整条件仍未执行，切片 PASS 不会提升 V1.0 状态。其余项按 `ACCEPTANCE_CRITERIA.md`/`MASTER_TODO.md` 核对，只引用现有证据，不额外执行下游验收。

| ID / 里程碑 | 状态 | 通过范围、未执行或前置 |
|---|---|---|
| AT01 M04 | NOT_RUN | 十身份、三模式、立项、并行与人工接管未集成；M02 角色矩阵非十身份系统。 |
| AT02 M06 | NOT_RUN | 实验登记、冻结、失败归档/PIT 未验；Inbox 不等于实验系统。 |
| AT03 M05 | BLOCKED / NOT_RUN | 授权数据/PIT/血缘未验，B05。 |
| AT04 M07 | BLOCKED / NOT_RUN | 双回测、金标准、真实数据/市场规则与 G1–G5 未验。 |
| AT05 M08（M02 交叉） | PARTIAL / 正式 NOT_RUN | 固定双哨兵隔离 PASS；真正独立盲测存储、执行身份、受控披露、否决路径及 G6 未验。 |
| AT06 M09（M02 交叉） | PARTIAL / 正式 NOT_RUN | 14 个本地订单意图用例限定 PASS；历史回放、账户对账、无重复成交、REP-10 全出口及 R 未验。 |
| AT07 M10 | NOT_RUN | 研究证据包与独立 R 未验；不得授予正式资格。 |
| AT08 M11 | NOT_RUN | 六类记忆、失效传播、权限与三级回退未验。 |
| AT09 M02 | PARTIAL | 见预算表，正式账单/资源与循环、真实故障矩阵未完整。 |
| AT10 M13/M14 | PARTIAL | R/M12-READONLY-CONSOLE-REPORT：真实 Edge 跑合成 HTTP/WS（最新 16/16）；正式群聊和各中心业务接线、真实事件 NOT_RUN。 |
| AT11 M02 | PARTIAL / B07 BLOCKED | 见停机表，正式独立控制、全部新增模拟订单及强认证分阶段恢复未验。 |
| AT12 M02/M16 | PARTIAL | 见 SEC 表，真实沙箱/密钥、完整灾备、独立审计、发布物扫描及 B02 未关闭。 |
| AT13 M16 | NOT_RUN | 72 小时候选目标及完整系统负载实测待做；不得以容器探针耗时算 SLO。 |

## 下一次只执行缺口，不重跑历史通过范围

1. AT09 / BUD-07：资源门槛允许后，在项目专属合成 schema 中用两连接受控锁序制造实际死锁；要求记录真实 1213 与受害请求、回滚、重试结果及四级台账，另验业务取消与进程崩溃。此轮两次只读主机内存观察为 1,932,892 / 1,986,324 KiB，均低于 2,097,152 KiB，未启动或运行 MySQL/Docker 新验收。其他独立优先项为有界循环暂停与检查点；正式账单待授权。
2. B07 解决后验 2.2c：对受保护控制端和正式发布事务使用同一固定合法工件。先证明健康控制与授权时能发布，再仅断开控制连接并保留先前 RUNNING 与持久存储，核对新请求拒绝、发布表和副作用零新增。用可观测事务屏障验 STOP 与提交两个顺序；STOP 生效后所有新请求与旧 token 均零写入。保留程序退出码、时间、服务/工件/围栏 ID 与事务顺序，无凭证。并验证分阶段恢复和 REP-10 各出口；未过之前不开放不可信执行入口。
3. M02-V 仅在 AT09/11/12 所有硬性条件取得正式证据后签署；再按 M15→M16→M17 关闭 V1.0，真实 AI 和授权数据独立列证，不用 Mock 替代。不归档未验收的 OpenSpec 变更。
