# M02 合成订单意图台账 — 限定实测（2026-12-12）

范围：M02-V / AT11 / REP-10 的本地 SQLite 切片。受信宿主从 `SafetyControl` 注入同一个权威 engine，测试专用 SQLite 文件使用 `BEGIN IMMEDIATE`。不启动 Docker，不连现有数据库，不发布 API，不做撮合、成交或真实订单。

| 实测 | 结果 |
| --- | --- |
| 当前围栏新写、幂等重试和冲突 | 首次持久化，同 payload 无重复行，不同 payload 拒绝；保留首次围栏。 |
| STOPPING、STOPPED、恢复 | 停机后原围栏、停机围栏及幂等重试均拒绝；直接查询库仅存原记录。恢复后旧围栏拒绝，新围栏写第二行，原记录保持。 |
| 订单与 STOP 竞争 | SQLite 实际事务及触发器写入顺序为 ORDER → STOP；STOP 获得权威写锁后不允许新增。 |
| 权威异常 | 文件库忙、无物理事务、缺失控制表均拒绝；没有把控制错误当作允许。 |

以项目根目录为工作目录，Python 3.11.17、pytest 8.3.3、SQLite 3.53.4、SQLAlchemy 2.1.9：

```powershell
& "$HOME/.conda/envs/p311/python.exe" -m pytest -q tests/unit/test_synthetic_order_intent.py tests/unit/test_m02_simulated_order_authority.py --junitxml=artifacts/m02-simulated-orders/targeted.xml
& "$HOME/.conda/envs/p311/python.exe" -m pytest -q tests/unit --basetemp=artifacts/m02-simulated-orders/tmp-full --junitxml=artifacts/m02-simulated-orders/unit-full.xml
```

专项 14 passed（1.49 秒），全单元 149 passed（13.39 秒），均 exit 0。对应日志和 JUnit XML 位于 `artifacts/m02-simulated-orders/`。全量和权威联测使用现有混合工作树（包括未跟踪 `poc/security/control.py`）；独立适配器和输入单测可在本地提交上运行，不能把完整回归归为该提交单独的结果。Ruff 0.17.7 初查 SIM117 已修，最终 check/format 通过。

未验：正式回放的所有订单路径、受保护身份和人工恢复、独立部署控制失联、MySQL 迁移/锁语义。不改变 AT11 的 PARTIAL、M02-V/V1.0 未验收状态，同 Docker 容器 STOP 联验仍受 B08 约束。不开放不可信执行入口。
