## 1. 全局模式权威（本地机制）

- [x] 1.1 AUT-013、SAFE 权限表「切换全局运行模式」：实现持久化全局运行模式（全自主研发/人工指导/人工审批）、生效范围与修订号；初始化默认全自主研发，重复切换幂等；切换须人工确认并经服务端授权（仅人工管理员），变更追加 `MODE_CHANGE` 审计且不使停止/恢复尾部失效。实现 `poc/security/control.py` 的 `operation_mode`/`set_operation_mode`、`poc/security/application.py` 的 `switch_global_mode`；测试 `tests/unit/test_m02_operation_mode.py` 6 项；本地全量 `pytest tests/unit`（p311）569 passed / 45.45s；ruff 通过。

## 2. 正式接线（未完成）

- [ ] 2.1 模式效果级拦截与运行中任务迁移：（本地切片已实现：`poc/replay/simulated_order_gate.py` 的 `ApprovalGatedSimulatedOrderJournal` 在审批模式要求已批准、未过期且目标/内容绑定该合成订单意图的批准，全自主/人工指导直接记录，紧急停止仍立即拒绝；测试 `tests/unit/test_m02_order_mode_gate.py` 5 项，2026-12-14；运行中任务检查点迁移本地切片已实现：`poc/scheduler/mode_migration.py` 的 `ModeCheckpointGate` 在安全检查点写入当前模式修订号、紧急停止立即阻断，测试 `tests/unit/test_m04_mode_checkpoint.py` 3 项；真实订单与 L3 升级仍开放）真实订单、付费采购、L3 升级按人工指导/人工审批模式要求绑定审批；运行中任务在安全检查点完成模式迁移，紧急停止立即生效。责任 M02+M04/M03；受保护身份源、真实审批链路与部署就绪后补验，不替代 M02-V 与 M04 任务 9.2。

- [x] 2.2 付费调用效果级拦截本地验证：`poc/security/paid_call.py` 的 `PaidResearchGate.authorize` 在审批模式要求已批准、未过期、额度覆盖的绑定批准后才调用 `BudgetLedger.reserve`；全自主/人工指导模式直接按预算限额预留。测试 `tests/unit/test_m02_paid_call_mode.py` 6 项；全量 `pytest tests/unit`（p311）589 passed / 49.71s。真实订单与 L3 升级的效果拦截、任务检查点迁移仍待受保护身份与 M04 任务权威接线（见 2.1）。
