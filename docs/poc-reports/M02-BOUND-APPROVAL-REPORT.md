# M02审批内容绑定与执行状态分离薄切片报告

**日期：** 2026-12-12（Asia/Shanghai）  
**需求依据：** 父目录 `docs/modules/safety.md` 第11、12.2、20节及SAFE-UI-46/47/48。  
**OpenSpec：** `m02-bound-approval-execution`，`@fission-ai/openspec@2.4.0`，仅机制切片；尚未归档。

## 交付

- 新增 `poc/security/approval.py` 持久化审批记录：规范JSON绑定内容、目标对象、变更版本、整数最小货币单位预算上限、UTC有效期，并保存SHA-256摘要。
- 申请与决策通过服务端`ServerAuthorizer`；申请动作由已定义角色矩阵显式准入，批准/拒绝/暂缓仍仅限既有`APPROVE_AUTHORIZATION`权限（人工管理员）。调用方不能传actor。
- 批准必须提供证据；审批状态（PENDING/APPROVED/REJECTED/DEFERRED/EXPIRED）与执行状态（NOT_STARTED/RUNNING/SUCCEEDED/FAILED）分离。过期审批拒绝并持久标记过期；内容、目标、版本、预算或有效期摘要不同即拒绝执行；运行及结果必须由宿主注入的可信执行证明回调验证，并匹配执行ID。
- 新增 `tests/unit/test_bound_approval.py` 4项SQLite机制/负向测试；扩展 `poc/security/authz.py` 申请权限矩阵。无新增依赖。

## 实际验证

- 环境：Python 3.11.17、SQLAlchemy 2.1.9、MySQL 8.4.13；单测为内存SQLite，集成测试只连接项目专属`aqs_poc_test`并使用合成审批记录。
- 全量单元：`conda run --no-capture-output -n p311 python -m pytest tests/unit -q`，退出码0，**31 passed**（2026-12-12）。此前首轮测试发现快照字段与表列不一致、后修正；测试随后发现测试本身重建了到期时间、改用同一冻结申请快照；最终全量回归通过。
- Ruff：本地锁定缓存中的Ruff **0.17.7**，`ruff check --fix poc/security/approval.py poc/security/authz.py tests/unit/test_bound_approval.py`退出码0；`ruff format ...`退出码0；随后`ruff check ...`全部通过、`ruff format --check ...`通过。首次Ruff发现未用导入及格式问题，修正后复核通过。
- OpenSpec：`npx --yes --package @fission-ai/openspec@2.4.0 openspec validate m02-bound-approval-execution --strict --no-interactive`：退出码0，严格验证通过。
- MySQL集成：`conda run --no-capture-output -n p311 python -m pytest tests/integration/test_mysql_bound_approval.py -q`，退出码0，**1 passed**。验证MySQL持久化、绑定偏差拒绝、并发双启动只允许一个RUNNING、执行证明及状态分离。`SELECT VERSION()`确认8.4.13。测试仅追加随机前缀合成审批记录，未清理数据库。
- git diff --check` exit 0；`conda run --no-capture-output -n p311 python scripts/validate_skills.py` exit 0，12/12。

## 限制及未验收

- MySQL专属审批机制集成已通过；未测试全量业务接线、审批审计链防篡改和完整生产schema迁移。另有控制审计链清空后初始化行为的MySQL场景仍NOT_RUN；其测试会触及既有共享PoC测试库中的控制审计记录，需先设计完全隔离且不清理既有数据的验证方式。
- 回调正确性、凭证生命周期/MFA、审批证据来源真实性、审批记录防篡改/统一安全审计链、HTTP/群聊入口、执行器部署隔离均未验证。模块是内部机制，不构成安全边界；批准只表明审批状态，绝不代表采购、升级或任何执行成功。
- 真实采购、真实订单和真实付费均未加入。完整SAFE-UI-46/47/48及M02-V、AT09/11/12和V1.0仍未通过；不归档变更。
- 余下M02前置任务仍包括独立控制服务/本地接管、身份源与强认证方案、MySQL审计链回归、沙箱及盲测隔离、外部费用对账和系统级验收。主机资源曾低于2GiB，恢复至门槛后已实测控制审计链MySQL读回/STOP-fencing路径；链清空重建拒绝的MySQL场景仍待安全隔离设计。
