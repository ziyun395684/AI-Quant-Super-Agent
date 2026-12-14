# Tasks

## 1. 原子四级预算

- [x] 1.1 实现显式预算账户、预留、幂等键及台账模型；SQLite单测验证参数边界、缺账户拒绝及内容冲突拒绝（2026-12-12；不含MySQL并发验收）。
- [x] 1.2 实现四级原子预留、未知费用保留、确认费用结算；MySQL 8.4.13集成验证事务中途故障回滚、10轮×100并发请求不超额、未知结算保留额度及确认结算（2026-12-12；仅覆盖此账本模块，不代表M02-V通过）。

- [x] 1.3 预算预留仅对 MySQL 1213 已回滚死锁以相同请求在新事务有界重试；注入实测修前 1 failed、修后 5 passed，确认回滚无残留，不重试 1205、失效连接或非 MySQL（不代表真实死锁实测）。
- [x] 1.4a POC-20 §15.2 实际 InnoDB 1213：MySQL 8.4.13 独立 schema，第一次预留已写一笔台账后，两条连接真实争用；收到一次原生 1213，重试后总尝试写入五笔、持久化仅四笔和一份预留。四级余额、幂等和无残留通过，`artifacts/m02-mysql-real-deadlock/verified-final.xml`（exit 0）。
- [ ] 1.4b POC-20 §15.2 明确未发送时的取消释放、调用崩溃后的费用保留：NOT_RUN；已有合成 UNKNOWN/1213 不替代。M02+M03 在持久调用权威、授权及预算接线后补验取消与崩溃；截止 M17-V，见 `m03-offline-model-gateway` 2.2。

## 2. 独立控制与 fencing

- [x] 2.1 实现持久化运行/紧停状态、单调令牌、显式恢复和事务内危险操作校验；SQLite单测验证旧令牌及重启后紧停拒绝（2026-12-12，MySQL并发串行化仍由2.2验收）。
- [x] 2.2 MySQL集成验证停止与副作用事务串行化；持锁副作用提交前STOP不能返回，STOP返回后旧fence副作用被拒绝（MySQL 8.4.13，2026-12-12；不代表独立控制进程/权限验收）。
- [x] 2.3 限定子场景验收完成（2026-12-12）：MySQL 8.4.13 STOP/fencing及审计链读回（`tests/integration/test_mysql_safety_control.py`，1 passed）；SQLite拒绝静默重建单测；另在新建且保留的隔离schema `aqs_audit_integrity_42bf7417b734` 验证既有审计记录而链表为空时 `SafetyControl.initialize()` fail-closed（`tests/integration/test_mysql_audit_chain_initialization.py`，1 passed）。实际命令：`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_audit_chain_initialization.py -q -s`，exit 0；不删除schema/数据。仅证明该机制及MySQL场景，不证明DB管理员防篡改或独立安全服务，不代表M02-V。

- [x] 2.4 AT11/12 审计链读回回归（SQLite）：链项与 STOP_COMPLETE 同时缺失而其余前缀有效时，校验失败。修前 1 failed，修后关联 50 passed；见 `artifacts/m02-audit-tail/`，真实部署及外部独立审计仍待补验。
- [x] 2.5 AT11/12 链尾截断用例补验：MySQL 8.4.13 隔离 schema 中复现真实双表尾部删除后的拒绝，见 `artifacts/m02-audit-tail/mysql-final.xml`。正式独立部署仍待补验。

## 3. M02切片验收

- [x] 3.1 记录AT09/11/12映射、限制及OpenSpec任务；p311回归、Compose配置、OpenSpec严格验证及Git暂存检查完成（2026-12-12；MySQL及系统级验收保持未通过）。

## Workflow follow-up

- M02全量安全验收完成后同步主spec并归档；此切片不代表M02-V通过。




## 4. Synthetic order intent lifecycle G-A slice (2026-12-13)

- [x] 4.1 Persist RECORDED→MATCHED/REJECTED/CANCELLED lifecycle under the same SafetyControl authority transaction; require SHA-256 evidence digest for MATCHED, canonical reason for REJECTED/CANCELLED; terminal state immutable and exact retries idempotent. Implementation: `poc/replay/simulated_order_journal.py`; tests: `tests/unit/test_m02_simulated_order_authority.py`. GitHub Actions run 49086153771 PASS. This is local synthetic intent journaling only; AT11/REP-10/M02-V remain open.

## 5. Budget warning and low-priority restriction (2026-12-14)

- [x] 5.1 PRD BUD-008 / §16.5：`poc/budget/ledger.py` 增加 75% 预警、90% 受限、100% 耗尽状态与 `usage()` 查询；受限层级拒绝低优先级新预留并继续允许高优先级预留；零额度层级直接报告耗尽。测试 `tests/unit/test_budget_usage_states.py` 6 项；本地全量 `pytest tests/unit`（p311）575 passed / 36.46s。预警仅提供查询信号，未接通知渠道；熔断后的任务停止与安全状态保存属 BUD-012，待独立控制接线。

- [x] 5.2 PRD BUD-008/012、§16.5：`poc/budget/ledger.py` 在结算使任一级达到上限时写入 `aqs_budget_circuits` 熔断行，熔断期间拒绝全部新预留；`configure` 将上限提高到当前已用额度之上时关闭熔断，相等不关闭。测试 `tests/unit/test_budget_circuit.py` 5 项；全量 `pytest tests/unit`（p311）580 passed / 41.55s；MySQL 集成 `tests/integration/test_mysql_budget_ledger.py`+`test_mysql_budget.py` 3 passed / 102.22s。熔断后的自动任务停止与通知仍待独立控制接线。

- [x] 5.3 PRD BUD-009：`poc/budget/ledger.py` 增加 `attribution(tier, since=, until=)`，按层级与范围键汇总窗口内已确认费用（仅 SETTLE 记账行），排除未结算预留与 UNKNOWN 费用；校验层级与时间窗口参数。测试 `tests/unit/test_budget_attribution.py` 3 项；全量 `pytest tests/unit`（p311）583 passed / 48.86s；MySQL 预算集成回归 3 passed。效率评价（BUD-010）仍需真实研究指标，未实现。
