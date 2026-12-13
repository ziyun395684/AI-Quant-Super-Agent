# M01 Redis/Outbox 实测报告（PASS：限定本地PoC范围）

- 日期：2026-12-12（Asia/Shanghai）。这是B2-M01本地合成数据技术验证，不是生产验收或V1完整验收。
- 环境：Windows PowerShell；Conda `p311` / Python 3.11.17；项目锁定SQLAlchemy 2.1.9、PyMySQL 1.2.4、redis-py 6.4.0。共享环境未修改。
- MySQL：专属`aqs-poc-mysql`；既有S1-01证据复用DB01–12/14，不重复842.66秒全套回归。DB13本轮覆盖当前`aqs_poc_test`全部14表。
- Redis：专属`aqs-poc-redis`，版本7.4.12，镜像digest `sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe`；仅映射`127.0.0.1:16379`，AOF、认证、`noeviction`及专属命名卷。B02供应链审查未完成，因此仅本地合成PoC使用，禁止生产使用。
- 密钥通过项目忽略目录中的受保护secret文件注入；报告、SQL产物、命令输出和Git均不记录凭证值。

## 实现及验收结果

| 范围 | 结果及证据 |
|---|---|
| MySQL权威Outbox | 业务变更和事件同事务；租约领取、发布标记、退避重试、持久发布DLQ。Redis不作为事件权威。 |
| Redis Streams/Inbox | 至少一次投递；消费者事务Inbox幂等；聚合版本连续性校验；MySQL提交后ACK；坏envelope先持久隔离再ACK。 |
| 缺口恢复 | 缺失聚合版本从MySQL权威事件补回Stream，随后按序消费。 |
| Redis丢失重建 | 从MySQL Outbox重建测试Stream，重放不重复副作用。 |
| DB13 | `conda run -n p311 python -m pytest tests/integration/test_db13_backup_restore.py -q -s` → exit 0，1 passed。完整逻辑dump恢复至随机隔离schema，核对14表、列结构和逐表行数。证据元数据与dump位于忽略目录`artifacts/db13/`；不是实例级灾备/RPO/RTO测试。 |
| EVT03 | 子relay领取2秒租约后由测试terminate；等待租约过期，由替代owner发布和消费。单次故障注入，不代表HA/SLO。 |
| EVT07/08 | 停止/恢复仅操作本项目Redis服务；不可用期间Outbox未丢失，服务恢复后补发。命名卷保留。 |
| EVT09 | 消费者pending经`XAUTOCLAIM`由替代消费者接管，副作用/InBox提交后ACK，再次接管无重复副作用。 |
| EVT11/12 | EVT11限无效envelope格式/类型隔离；合法事件的业务handler异常继续留pending。EVT12限发布重试达到上限后写MySQL DLQ，不声称覆盖所有业务失败。 |
| EVT14 | 固定digest的一次性隔离Redis容器（32MiB容器内存、8MiB maxmemory）在压力写入时拒绝超限命令，且`noeviction`保留sentinel；未对持久PoC Redis施压。 |
| EVT15 | 4个并发消费者并发处理400条合成事件，核对副作用和Stream计数；单轮正确性验证，不是容量/SLO。 |
| EVT16 | 固定1000条合成批次，对Outbox权威事件、Stream重建长度、Inbox和副作用总数全量对账一致；重放无重复副作用。仅固定批次/测试consumer范围，不是全业务域对账。 |

DB01–12/14按既有S1-01报告证据复用；完整映射见`ACCEPTANCE_CRITERIA.md`。M01结论为DB01–14及EVT01–16在本地PoC明确限定范围内PASS，不外推为生产能力。

## 本轮测试与工程验证

- `conda run -n p311 python -m pytest tests/unit tests/integration/test_db13_backup_restore.py tests/integration/test_mysql_redis_events.py tests/integration/test_redis_noeviction.py -q` → exit 0，18 passed in 72.74s。
- `conda run -n p311 python -m pytest tests/integration/test_db13_backup_restore.py -q -s` → exit 0，1 passed。
- `docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet` → exit 0。
- `openspec validate complete-database-event-foundation --strict` → exit 0；`openspec validate --specs --strict` → exit 0。
- 测试失败及修正记录：首次relay实测发现MySQL秒精度DATETIME舍入问题，改为秒精度下取整；首次DB13容器内恢复连接方式不适配secret挂载，调整为容器内受保护secret读取后通过；最初Lua批量写未触发预期OOM，改为单命令RESP pipeline后观察到拒写且确认既存key未淘汰。1000事件重建对账亦修正为与权威Outbox完整集合比较。

## 限制与后续风险

- Redis完整SBOM/CVE/许可证审查（B02）仍OPEN，阻止生产使用；不阻断已批准的本地合成PoC。
- DB13不是实例级备份恢复；无真实AI、授权市场数据、真实订单、正式资格、HA、生产安全或性能容量结论。
- 生产使用前仍须按B02完成依赖审查与M16安全/可靠性验收。V1整体仍需完成后续里程碑。
