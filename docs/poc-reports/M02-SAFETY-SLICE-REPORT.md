# M02 Deterministic Safety Slice Report

- Date: 2026-12-12 (Asia/Shanghai)
- Scope: local SQLite mechanism tests only; not an M02 or V1 acceptance report.
- Runtime: project `p311` environment, Python 3.11.17, SQLAlchemy 2.1.9, pytest 8.3.3.
- Requirements: `openspec/changes/m02-independent-control-budget/specs/independent-safety-control/spec.md`; parent `docs/modules/safety.md` §§2–3.

## Delivered

`poc/security/control.py` provides a persistent singleton control state, fail-closed initial STOPPED state, stop and explicitly confirmed recovery, monotonically advanced fencing tokens, and actor/reason operation records. Protected callers must run the fence check and side effect in the same active transaction. Missing control storage is rejected. The code does not provide caller authentication/authorization, a local takeover endpoint, a separate control process/database, tamper-evident auditing, or prove MySQL row-lock behavior.

The M02 proposal/spec was corrected to the authoritative four budget levels: global monthly, global daily, project, and task. Per-Agent tracking is auxiliary and cannot substitute for those levels. `poc/budget/ledger.py` now implements SQLite-testable explicit accounts, atomic four-level reservation, content-bound idempotency, unknown-fee hold, confirmed settlement, and per-level ledger records. It is not yet validated against MySQL concurrency/locking; no provider is called and no real fees are processed.

## Evidence

| Command | Exit | Result |
|---|---:|---|
| `conda run --no-capture-output -n p311 python -m pytest tests/unit/test_safety_control.py -q` | 0 | 4 passed; SQLite durable file reopened via a new engine to verify STOPPED state/audit persists. |
| `conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py -q` | 0 | 4 passed; missing/insufficient scopes, no partial reservation, idempotency, unknown hold, and settlement checks. |
| `conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py tests/unit/test_safety_control.py -q` | 0 | 8 passed. |
| `conda run --no-capture-output -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q` | 0 | 13 passed. |
| `conda run --no-capture-output -n p311 python -m pytest --collect-only -q` | 0 | 37 collected; collection does not connect to MySQL. |
| `npm exec --yes --package=@fission-ai/openspec@2.4.0 -- openspec validate m02-independent-control-budget --strict --no-interactive` | 0 | Change valid. |
| `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet` | 0 | Configuration validates; no services were started/changed. |
| `git diff --cached --quiet` | 0 | No staged changes; user modifications remain unstaged. |
| `git diff --check` | 0 | Tracked diff whitespace check clean; new source and report whitespace/line lengths separately inspected. |
| `conda run -n p311 python -m ruff check poc/security/control.py tests/unit/test_safety_control.py` | 1 | NOT_RUN: Ruff is not installed in shared `p311`; no shared dependency was installed or modified. |

During development, an initial test attempt hit host access denial in pytest's default temp directory; the durable SQLite test now creates one random, test-owned file inside ignored `.pytest_cache` and removes only that exact file in `finally`. An earlier assertion also surfaced a missing-table SQLAlchemy error; it now maps to a fail-closed `SafetyControlUnavailable`. Final targeted and regression commands above pass. A concurrent `conda run` invocation also collided on a conda temp file; commands were rerun sequentially.

## MySQL/Docker scope

Read-only `docker inspect` on 2026-12-12 reported `aqs-poc-mysql` and `aqs-poc-redis` running/healthy, with MySQL runtime mapping `127.0.0.1:13306`. No connectivity/authentication query was made. Inspection of `tests/integration/conftest.py` shows session setup can create/use `aqs_poc_test`, create fixture tables and users, seed a row, and grant privileges; teardown disposes engines but does not drop the database/tables/users. Therefore MySQL integration was NOT_RUN until each target's persistent write and cleanup boundaries are explicitly reviewed. No service, credential, database, network, or Docker resource was changed, started, stopped, recreated, or cleaned; named volumes remain untouched.

MySQL budget concurrency, stop-vs-side-effect serialization, MySQL restart semantics, independent deployment, security authorization, and AT09/AT11/AT12 acceptance remain NOT_RUN/INCOMPLETE. SQLite tests prove only local deterministic behavior.

## Acceptance mapping (partial)

- AT09: SQLite proves explicit four-level insufficiency rejection, no partial reservation, unknown-fee reservation retention, and settlement accounting. MySQL 10×100 concurrency, resource controls and loop/circuit stopping: NOT_RUN.
- AT11: SQLite proves persistent stop state, explicit recovery, stale-token rejection and check-in-transaction API behavior. MySQL stop-vs-side-effect serialization, independently accessible human control, and simulated-order negative integration: NOT_RUN.
- AT12: This slice adds no live order/provider path and prints/uses no secret. Sandbox/file/network permissions, secret lifecycle, tamper-evident audit, backup/recovery and end-to-end negative tests: NOT_RUN. The local audit table is not claimed tamper-evident.


## 2026-12-12续跑复核

- 复核实现并增强重复UNKNOWN标记、重复同额结算的四级台账幂等断言。
- `conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py tests/unit/test_safety_control.py -q`：exit 0，8 passed。
- `conda run --no-capture-output -n p311 python -m pytest tests/unit tests/test_s0_environment.py -q`：exit 0，17 passed。
- `conda run --no-capture-output -n p311 python -m pytest --collect-only -q`：exit 0，41 collected（不建立数据库连接）。
- `npm exec --yes --package=@fission-ai/openspec@2.4.0 -- openspec validate m02-independent-control-budget --strict --no-interactive`：exit 0；`docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet`：exit 0；`git diff --check`：exit 0。
- `python scripts/validate_skills.py`：exit 0，项目Skills 12/12，OpenSpec生成Skills另行计数。
- 以上SQLite与配置证据不改变MySQL集成NOT_RUN结论；未连接/更改数据库或Docker资源，M02-V仍未通过。


### 最新追加的SQLite事务故障注入

`tests/unit/test_budget_ledger.py::test_unknown_transition_rolls_back_all_levels_when_ledger_write_fails`在本地SQLite驱动写UNKNOWN审计行时故障注入。目标命令`conda run --no-capture-output -n p311 python -m pytest tests/unit/test_budget_ledger.py -q` exit 0，5 passed；专项安全+账本 exit 0，9 passed；单元/环境回归 exit 0，18 passed；全量收集 exit 0，42 collected。异常确认没有部分状态更新，解除注入后重试完成状态转换。仅为SQLite机制证据，MySQL事务隔离、锁和死锁行为依然NOT_RUN。OpenSpec严格校验、Compose配置、Skills 12/12及Git whitespace检查均exit 0。


## MySQL预算账本集成验收（2026-12-12）

此前本报告中的MySQL预算NOT_RUN状态已由新的模块级验收更新（安全fencing仍NOT_RUN）。`tests/integration/test_mysql_budget_ledger.py`调用真实`BudgetLedger`并连接项目PoC MySQL：`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_budget_ledger.py -q` → exit 0，2 passed / 45.57s。环境为MySQL 8.4.13、REPEATABLE-READ、锁等待50秒，SQLAlchemy 2.1.9、PyMySQL 1.2.4、pytest 8.3.3。10轮×100请求以四级共同限额9900 cents运行，每轮精确99成功/1拒绝；未知费用保留预算、同键重试幂等、不同内容冲突、确认结算及台账正确；中途台账INSERT故障在一个UNKNOWN记录实际执行后注入，事务回滚未留下部分状态，之后可重试成功。

运行前审查确认fixture只在`aqs_poc_test`创建表、写合成随机前缀数据及项目用户权限，teardown只释放连接，不删除数据库对象。本次及前序失败尝试产生的唯一测试行均保留；未清库、DROP表、删除卷、启停容器或输出凭证。运行前内存约1.20GiB可用，MySQL容器使用45.41%限制内存，故仅执行4线程 bounded concurrency，不做资源压力测试。此结果只验收预算账本MySQL切片，非安全系统验收；M02-V仍未通过。


## MySQL控制 fencing 竞态验收（2026-12-12）

`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_safety_control.py -q` → exit 0，1 passed（1.20s；MySQL 8.4.13）。真实数据库中危险操作事务锁定控制状态行后，另一个线程执行STOP并阻塞到副作用事务提交；STOP返回后，旧fence尝试插入副作用被拒绝，未留下第二条副作用记录。OpenSpec任务2.2仅按此SQL事务切片标记完成。随机 synthetic row 和新增`aqs_safety_effects`表保留，不清理数据库。

此证据不证明人机独立进程、身份/角色认证、审批绑定、审计防篡改、沙箱、故障恢复或完整AT11。M02-V仍未通过。


## 2026-12-12续跑：审计链防静默重建及资源门槛

- `poc/security/control.py`现将MySQL秒精度时间规范化后用于审计哈希，并区分首次创建审计链表与既有表链记录缺失。SQLite负向测试：删除链记录后再次初始化抛`AuditIntegrityError`；后续紧急STOP仍可执行但链验证保持失败。对应`tests/unit/test_safety_control.py`；新单测另外验证首次链迁移可回填并保留历史时间戳精度。
- `conda run --no-capture-output -n p311 python -m pytest tests/unit/test_safety_control.py tests/unit/test_budget_ledger.py -q` → exit 0，12 passed；全单元/环境回归→21 passed；收集48项；Ruff 0.17.7目标文件检查及格式检查、Skills 12/12、OpenSpec 2.4.0 strict、`git diff --check`均通过。
- MySQL审计链读回验证**NOT_RUN**：测试前主机可用内存最低0.64GiB，最近1.40GiB，低于AGENTS规定2GiB门槛；未运行新MySQL集成回归。不得把本地SQLite证明扩展为MySQL哈希链或DB管理员防篡改证明。

## 2026-12-12续跑：MySQL既有审计链丢失时拒绝初始化

- 运行前主机可用内存约2.12GiB；仅执行轻量集成测试，既有项目MySQL容器继续运行，未启动/停止容器或清理数据库/卷。
- 命令：`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_audit_chain_initialization.py -q -s`；exit 0；结果 `1 passed in 0.65s`；实际MySQL 8.4.13。
- 测试新建隔离schema `aqs_audit_integrity_42bf7417b734`，预置一条合成审计记录且不创建链记录，验证`SafetyControl.initialize()`抛出`AuditIntegrityError`；断言审计记录仍在且链未被静默重建。测试保留schema供检查，不执行DROP。证据：pytest终端输出及`tests/integration/test_mysql_audit_chain_initialization.py`。
- 该结果更新OpenSpec任务2.3中“既有链表为空时拒绝重建”限定子场景为PASS；不代表完整审计防篡改、DB管理员威胁抵御、独立控制进程、身份/审批完整接入或M02-V，仍未通过。

复核命令：`conda run --no-capture-output -n p311 python -m pytest tests/unit -q` exit 0，31 passed；Ruff 0.17.7（项目已有缓存执行文件）对4个相关目标文件check和format --check通过；三个现存M02 OpenSpec变更均以`@fission-ai/openspec@2.4.0`严格验证有效；`git diff --check` exit 0。首次尝试从共享p311调用`python -m ruff`因未安装退出1，随后改用项目已缓存的Ruff二进制验证成功；未修改共享环境。
