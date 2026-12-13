# M02 独立恢复证据门禁（2026-12-12，Asia/Shanghai）

**限定机制 PASS（L1–L3）；M02-V、V1.0、真实独立检查验收未通过。** 关联 `m02-recovery-evidence`、SAFE-UI-52、安全规格§15、AT11。使用合成证据和测试身份连接真实MySQL；没有任何真实检查服务、真实身份或市场数据被接入。

| 验收场景 | 结果 |
|---|---|
| 人工不能自填检查、默认拒绝缺来源 | PASS：公共应用方法参数不接收证据；无读取器、读取器无结果或超时、未全部停止、未人工确认、非管理员均拒绝，不开放危险操作。 |
| 八项完整且时效合格 | PASS：枚举、恰好匹配、明确True、摘要格式、观察时刻与停止完成的顺序、证据有效时窗均检查；缺项、重复、错误类型、未来、过期拒绝。同一清单排序/时区不影响摘要。 |
| 读取期间另一次STOP | PASS：SQLite在读取端口窗口提交并确认新一轮STOP，旧证据不能恢复，也不写RECOVER或RECOVERY_CHECK。MySQL另测错误围栏拒绝。 |
| 事务原子性 | PASS（实际MySQL）：注入RECOVER审计写前异常。之前的证据摘要审计、状态变更均回滚；正常重试恰好新增证据摘要及恢复审计，经哈希链验证，当前围栏可通过守卫。 |

## 复现

- Python 3.11.17 / pytest 8.3.3 / SQLAlchemy 2.1.9 / PyMySQL 1.2.4 / MySQL 8.4.13。入口为本项目 `aqs-poc-mysql` loopback。测试前主机空闲2,633,380 KiB（2.51 GiB），单项目容器46.75%内存使用率。
- `conda run --no-capture-output -n p311 python -m pytest tests/unit tests/integration/test_mysql_safety_control.py tests/integration/test_mysql_audit_chain_initialization.py tests/integration/test_mysql_recovery_evidence.py -q -s --junitxml=artifacts/m02-recovery-evidence/final.xml` → exit 0，70 passed（65单元、5实际MySQL），5.07秒。运行输出 `artifacts/m02-recovery-evidence/final.log`；新增5个合成隔离schema，保留不清理（`aqs_control_fdbcbd41c2f1`、`aqs_control_87daa4288b9e`、`aqs_control_f48940c89c6d`、`aqs_control_715f21113499`、`aqs_control_a15b76b6d2a7`）。未改既有测试数据和业务库，未重启容器或删除卷。
- 项目局部Ruff 0.17.7 `check`、`format --check` 对`poc/security/{control,application,recovery}.py`、`tests/unit/{test_recovery_evidence,test_safety_control_authz}.py`、`tests/integration/test_mysql_recovery_evidence.py`均exit 0；`npm exec --yes --package=@fission-ai/openspec@2.4.0 -- openspec validate m02-recovery-evidence --strict --no-interactive` exit 0；`git diff --check` exit 0。

## 限制与下一项

- 只验证读取端口和证据门禁；来源真实性、来源配置和撤销需要受保护的独立执行服务提供真实证据。控制服务、数据、预算、检查点、模拟账户、权限/沙箱、审计等真实检查来源，以及根因和安全管理员身份审查仍未验收。期限由来源声明，不假定生产期限。
- 下一步并行推进无需B07的沙箱资源/出站隔离候选验证及恢复安全契约。待真实来源身份和权限方案确定，再接受保护的检查并完成 `RECOVERY CHECK`/`RECOVERING`分阶段释放，实测模拟订单保护。既有低层无证据原语仅限显式可信本地PoC；不得暴露。没有证据提供方时应用层会拒绝恢复；不能靠回退为旧的宽松应用实现来开放。
- 未对M02-V/V1.0勾选，不归档当前变更；未部署任何真实交易通路。
