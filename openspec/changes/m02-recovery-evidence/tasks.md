## 1. 实现
- [x] 1.1 建立八项恢复检查与严格证据校验；拒绝缺失、未知、失败、跨轮次和时间错误。
- [x] 1.2 应用接口默认拒绝无可信证据源；对通过的证据在权威事务再次校验并写摘要审计，验证并发新STOP时拒绝旧证明。

## 2. 验收
- [x] 2.1 确定性单元+应用测试、MySQL真实事务及原子审计验证；以合成材料仅证明机制。
- [x] 2.2 OpenSpec严格校验、Ruff、进度及范围记录；真实证据来源、身份和分阶段恢复未验收不归档。

## 3. B2.2 跟进（截止 M17-V）
- [x] 3.1 SAFE-UI-52 恢复证据采集前后重验同一凭证、主体及权限。合成撤销、降权、替换均修前 FAIL（3）、修后拒绝，状态与恢复审计不变；见进度与 `artifacts/m02-recovery-reauth/`。
- [ ] 3.2 SAFE-UI-49/50/52、AT11 2.2c：PARTIAL/BLOCKED。逐服务分阶段恢复已在 3.5 实现并验证；剩余未验收部分为正式撤销与事务提交之间的约束、B07 身份来源/强认证、真实独立证据源与受保护部署，M04/M06/M09 确认各出口联动后补验。
- [x] 3.3 SAFE-UI-52：恢复证据时间若转换后超出 UTC 可表达范围，则统一拒绝为 `InvalidRecoveryEvidence`，不向调用方泄漏 Python 转换异常；修前两个边界失败，修后关联回归 26 项通过，详见 `DEVELOPMENT_PROGRESS.md`。不关闭 3.2。
- [x] 3.4 SAFE-UI-52：MySQL 停机时间四舍五入可误拒同秒有效证据，改用 `STOP_COMPLETE` 链内精确 UTC 时间。回归覆盖停机前 1 微秒仍拒绝、停机后同秒可恢复及原子回滚。MySQL 2 项与单元 50 项通过。旧 MySQL 确认记录按可能停机时点的上界校验。正式接线见 3.2。
- [x] 3.5 SAFE-UI-49/50/52、AT11 2.2c：实现持久化 RECOVERING 分阶段恢复——`begin_recovery` 提交证据摘要审计并推进围栏、各服务写入待释放回执，`confirm_released` 逐服务围栏确认，`finalize_recovery` 全部释放后提升，`abort_recovery` 重新进入 STOPPING 要求新停止确认；中断后 `initialize` 保持 RECOVERING 且拒绝运行。本地验证（p311，2026-12-14）：`tests/unit/test_m02_phased_recovery.py` 6 项、`pytest tests/unit` 531 passed，MySQL `test_mysql_safety_control.py`+`test_mysql_recovery_evidence.py` 5 passed（提升前失败落在 RECOVERING），Ruff 变更文件通过。不关闭 3.2。
- [x] 3.6 SAFE-UI-49/50/52、AT11 2.2c（本地关闭切片）：`SafetyControl` 默认封闭全部低层写入口（`stop`/`acknowledge_stopped`/`begin_recovery`/`confirm_released`/`finalize_recovery`/`abort_recovery`/`recover`/`recover_with_evidence`/`set_operation_mode`），仅 `SafetyControlApplication`（内部授权标记）或显式 `local_fixture=True` 夹具可写；`test_m02_control_write_closure.py` 3 项验证默认拒绝且状态/审计不变、夹具路径保留、应用接口可完成停机/模式切换/恢复。本地测试与脚本夹具同步显式标记 `local_fixture=True`。受保护身份、正式证据源与生产部署仍见 3.2（B07），不关闭 3.2。
