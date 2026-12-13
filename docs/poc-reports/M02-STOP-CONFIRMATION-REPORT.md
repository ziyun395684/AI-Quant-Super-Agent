# M02 逐服务紧停确认验收（2026-12-12，Asia/Shanghai）

**限定机制 PASS（L1–L3）；M02-V / V1.0 未通过。** 关联 OpenSpec `m02-stop-confirmation`、SAFE-UI-49/50 和 AT11；SQL守卫失联负向测试也部分覆盖 SAFE-UI-51。未启动真实执行服务、未运行真实模拟订单端到端、未接入真实身份或密钥服务。

| 场景 | 状态 | 实测证据 |
|---|---|---|
| 初始化拒绝危险操作、已知服务全确认方可停止 | PASS | SQLite持久状态、重启、部分确认、重复无额外日志；拒绝未知/格式错误/旧轮次、拒绝缺失清单或回执重建。 |
| 旧库迁移先封锁，不复用旧运行状态 | PASS（SQLite） | 旧 `RUNNING`/`STOPPED` 不能开放；显式迁移产生新围栏及 `STOPPING`，不删除历史。 |
| STOP与危险提交串行化 | PASS（MySQL） | 持锁在途事务先提交，随后STOP返回STOPPING，随后旧令牌写入数量为0。已建立REPEATABLE READ旧快照的事务同样不能绕过守卫。 |
| 并行确认与时间顺序 | PASS（MySQL） | 两种服务、三个并发提交（含一个重复）；当前轮次仅两条回执日志、恰好一次完成，旧轮次/大写冒用拒绝。重建进程内对象后持久状态可读，显式恢复生成新令牌。 |
| 权威连接异常不放行 | PASS（MySQL） | 实际PyMySQL连接在事务中被失效，阻断守卫；AUTOCOMMIT 虽有SQLAlchemy逻辑事务也拒绝。不等于安全服务进程失联/网络分区验收。 |
| 审计链丢失 | PASS（限定） | MySQL隔离旧库已有审计条目但链空时迁移拒绝，控制/旧历史保留；SQLite双表为空时禁止运行，紧停不重锚并继续拒绝确认。 |

## 复现与证据

- Node 22.23.1 / npm 10.9.8，Python 3.11.17、pytest 8.3.3、SQLAlchemy 2.1.9、PyMySQL 1.2.4，MySQL Community Server 8.4.13。实测入口为 `127.0.0.1:13306` 的 `aqs-poc-mysql`，最终运行前主机空闲 2,193,204 KiB（2.09 GiB），容器内存46.60%。
- 最终命令：`conda run --no-capture-output -n p311 python -m pytest tests/unit tests/integration/test_mysql_safety_control.py tests/integration/test_mysql_audit_chain_initialization.py -q -s --junitxml=artifacts/m02-stop-confirmation/final.xml` → exit 0，51 passed（47单元、4 MySQL），4.24秒。stdout `artifacts/m02-stop-confirmation/final.log`。仅新增并保留合成schemas `aqs_control_eacb104e7df7`、`aqs_control_cdd07ceb572e`、`aqs_control_9d7f7855a30b`、`aqs_control_2739934b9571`；未删除数据库或卷、未改现有业务数据。凭证由既有受保护fixture注入，无明文输出。
- 中间回归 `artifacts/m02-stop-confirmation/verification.xml` exit 1（50 pass / 1 fail）：连接失效场景在捕获预期拒绝后错误地尝试提交失效事务；修正测试上下文让拒绝退出事务并回滚，保留失败证据。此前不含连接失效用例的 MySQL 中间回归 `mysql.xml` 仅3项通过，不替代最终证据。
- 项目局部 Ruff 0.17.7：`ruff check` 和 `ruff format --check` 针对 `poc/security/{control,application}.py`、`tests/unit/test_safety_control{,_authz}.py`、`tests/integration/{test_mysql_safety_control,test_mysql_audit_chain_initialization,conftest}.py`；均 exit 0；另运行 `git diff --check` → exit 0。OpenSpec `npm exec --yes --package=@fission-ai/openspec@2.4.0 -- openspec validate m02-stop-confirmation --strict --no-interactive` → exit 0；apply指令回读7/7。

## 部署边界及后续

- `acknowledge_stopped` 仅可信宿主测试/内部调用，不能作为公开入口。当前证据是对由调用者提供的回执进行SQL管理，不证明真实服务已经停机；B07、独立服务部署、独立恢复证据、分阶段恢复、沙箱、模拟订单保护及AT09/11/12完整验收均未通过。刚启动旧版本时不得接入该状态库，不自动迁移现在的PoC共享schema。
- Hash链是当前SQL证据之一，不证明数据库管理员无法协同篡改表/证据，也未验证长链性能。当前完整链锁定扫描仅用于小规模机制切片；不能将耗时作为生产SLO。MySQL故障仅断开连接，不进行服务器或网络破坏。
- 回退只保留运行封锁并回退代码，不反向改写历史、不映射未经确认的STOPPING为STOPPED，不删除表、schema或卷。
